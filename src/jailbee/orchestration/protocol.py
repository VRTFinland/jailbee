"""Manifest (outbox) and inbox message models for container orchestration."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)

from jailbee.config.models_services import SERVICE_NAME_RE
from jailbee.orchestration.grant import ChildRights
from jailbee.orchestration.runner import Runner

MAX_PROMPT_BYTES = 64 * 1024

OnDone = Literal["destroy", "keep"]
Checkpoint = Literal["fresh", "compact", "none", "off"]
FINISH_SUFFIX = ".finish.json"

ORCHESTRATOR_TYPES = frozenset(
    {
        "spawn",
        "cancel",
        "message",
        "import",
        "update",
        "restart",
        "stop",
        "destroy",
        "rights",
        "refresh",
        "publish",
    }
)
CHILD_TYPES = frozenset({"message"})

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_BODY_FILE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}[.]md$")

# manifest type -> (inline key, file key) of the text field that may live in a file
_TEXT_FIELDS: dict[str, tuple[str, str]] = {
    "spawn": ("prompt", "prompt_file"),
    "restart": ("prompt", "prompt_file"),
    "message": ("body", "body_file"),
}


class ManifestError(ValueError):
    """A manifest cannot be accepted; the message is a one-line reason."""


def _checked_id(v: str) -> str:
    if not _ID_RE.match(v):
        raise ValueError(f"id {v!r} does not match {_ID_RE.pattern}")
    return v


_REF_FORBIDDEN = frozenset("~^:?*[\\")
MAX_REF_BYTES = 255


def _checked_ref(v: str) -> str:
    """A branch name safe to hand to git and the host: `git check-ref-format`-like.

    Refuses what git refuses in a branch name, plus a leading ``-`` (it
    would read as an option on a command line).
    """
    if not v or len(v.encode("utf-8")) > MAX_REF_BYTES:
        raise ValueError(f"must be 1..{MAX_REF_BYTES} bytes")
    if v.startswith("-"):
        raise ValueError(f"{v!r} must not start with '-'")
    if any(ord(c) < 0x20 or c == "\x7f" or c.isspace() for c in v):
        raise ValueError(f"{v!r} must not contain whitespace or control characters")
    if bad := sorted(set(v) & _REF_FORBIDDEN):
        raise ValueError(f"{v!r} must not contain {''.join(bad)!r}")
    if ".." in v or "@{" in v or v == "@":
        raise ValueError(f"{v!r} must not contain '..' or '@{{' or be '@'")
    if v.endswith(("/", ".")):
        raise ValueError(f"{v!r} must not end with '/' or '.'")
    for part in v.split("/"):
        if not part:
            raise ValueError(f"{v!r} must not have an empty path component")
        if part.startswith(".") or part.endswith(".lock"):
            raise ValueError(f"{v!r}: a component must not start with '.' or end with '.lock'")
    return v


def _checked_source_ref(v: str) -> str:
    """An explicit source shared by spawn and update."""
    if not re.fullmatch(r"[0-9a-fA-F]{40}", v):
        if not v.startswith("refs/"):
            raise ValueError("ref must be a full refs/ name or 40-hex commit")
        _checked_ref(v)
    return v


def _checked_text(v: str) -> str:
    if len(v.encode("utf-8")) > MAX_PROMPT_BYTES:
        raise ValueError(f"text exceeds {MAX_PROMPT_BYTES} bytes")
    return v


class _Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return _checked_id(v)


class _ServicesManifest(_Manifest):
    services: list[str] | None = None

    @field_validator("services")
    @classmethod
    def _services(cls, value: list[str] | None) -> list[str] | None:
        if value is not None:
            if len(value) > 32:
                raise ValueError("at most 32 services are allowed")
            for name in value:
                if not SERVICE_NAME_RE.fullmatch(name):
                    raise ValueError(f"invalid service name: {name!r}")
        return value


class RefreshManifest(_ServicesManifest):
    version: Literal[1]
    type: Literal["refresh"]
    child: str
    services: list[str]
    force: bool = False

    @field_validator("services")
    @classmethod
    def _refresh_services(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("at least one service is required")
        return list(dict.fromkeys(value))


class SpawnManifest(_ServicesManifest):
    # Only spawn changed in v2; v1 remains valid for legacy fork/new requests.
    version: Literal[1, 2]
    type: Literal["spawn"]
    kind: Literal["fork", "new", "pr"]
    branch: str
    base: str | None = None
    ref: str | None = None
    pr: Annotated[int, Field(strict=True, gt=0)] | None = None
    prompt: str
    rights: ChildRights
    runner: Runner | None = None
    on_done: OnDone | None = None
    checkpoint: Checkpoint | None = None
    autostart_profile: str | None = None
    note: str | None = None
    warm_paths: list[str] | None = None

    @field_validator("warm_paths")
    @classmethod
    def _warm_paths(cls, value: list[str] | None) -> list[str] | None:
        from jailbee.fork_warm import validate_pattern

        return None if value is None else [validate_pattern(p) for p in value]

    @field_validator("prompt")
    @classmethod
    def _prompt(cls, v: str) -> str:
        return _checked_text(v)

    @field_validator("branch", "base")
    @classmethod
    def _ref(cls, v: str | None) -> str | None:
        return None if v is None else _checked_ref(v)

    @field_validator("ref")
    @classmethod
    def _source_ref(cls, v: str | None) -> str | None:
        return None if v is None else _checked_source_ref(v)

    @model_validator(mode="after")
    def _spawn_fields(self) -> Self:
        if self.version == 1 and (
            self.kind == "pr" or {"ref", "pr", "warm_paths"} & self.model_fields_set
        ):
            raise ValueError("ref, pr and warm_paths require spawn version 2")
        if self.warm_paths is not None and self.kind != "fork":
            raise ValueError("warm_paths is only valid for kind 'fork'")
        if self.base is not None and self.kind != "new":
            raise ValueError("base is only valid for kind 'new'")
        if self.ref is not None and self.kind != "fork":
            raise ValueError("ref is only valid for kind 'fork'")
        if (self.pr is not None) != (self.kind == "pr"):
            raise ValueError("pr is required only for kind 'pr'")
        return self


class MessageManifest(_Manifest):
    version: Literal[1]
    type: Literal["message"]
    to: str | None = None
    body: str
    kind: (
        Literal["note", "question", "done", "blocked", "checkpoint", "decline", "defer"] | None
    ) = None
    in_reply_to: str | None = None
    # The broker request that a checkpoint, decline or defer answers. A checkpoint
    # without it is only relayed; the others are refused.
    request: str | None = None

    @field_validator("body")
    @classmethod
    def _body(cls, v: str) -> str:
        return _checked_text(v)

    @model_validator(mode="after")
    def _checkpoint_text(self) -> Self:
        if self.kind == "checkpoint" and not self.body.strip():
            raise ValueError("checkpoint text is required")
        if self.kind in ("decline", "defer") and not self.body.strip():
            raise ValueError(f"a {self.kind} needs a reason")
        if self.request is not None and self.kind not in ("checkpoint", "decline", "defer"):
            raise ValueError("request is only valid for kinds 'checkpoint', 'decline' and 'defer'")
        return self

    @field_validator("in_reply_to", "request")
    @classmethod
    def _reply_to(cls, v: str | None) -> str | None:
        # Relayed verbatim into the other container's inbox: an id, nothing else.
        return None if v is None else _checked_id(v)


class RightsSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    loose: bool = False
    mounts: tuple[str, ...] = ()
    egress: tuple[str, ...] = ()

    @field_validator("mounts", "egress")
    @classmethod
    def _entries(cls, v: tuple[str, ...], info: Any) -> tuple[str, ...]:
        rights = ChildRights.model_validate({info.field_name: v})
        return rights.mounts if info.field_name == "mounts" else rights.egress

    def items(self) -> tuple[str, ...]:
        return (
            *(("loose",) if self.loose else ()),
            *(f"mount:{m}" for m in self.mounts),
            *(f"egress:{e}" for e in self.egress),
        )


class RightsGrant(RightsSet):
    for_: str = Field(alias="for")

    @field_validator("for_")
    @classmethod
    def _duration(cls, v: str) -> str:
        from jailbee.config import parse_ttl

        parse_ttl(v)
        return v


class RightsManifest(_Manifest):
    version: Literal[1]
    type: Literal["rights"]
    child: str | None = None
    grant: RightsGrant | None = None
    revoke: RightsSet | None = None

    @model_validator(mode="after")
    def _rights(self) -> Self:
        granted = set(self.grant.items()) if self.grant else set()
        revoked = set(self.revoke.items()) if self.revoke else set()
        if not granted | revoked:
            raise ValueError("at least one right is required")
        if granted & revoked:
            raise ValueError("the same right cannot be granted and revoked")
        return self


class ImportManifest(_Manifest):
    version: Literal[1]
    type: Literal["import"]
    child: str


class UpdateManifest(_Manifest):
    version: Literal[1]
    type: Literal["update"]
    child: str
    ref: str | None = None
    base: str | None = None
    merge: bool = False

    @field_validator("ref")
    @classmethod
    def _source_ref(cls, v: str | None) -> str | None:
        return None if v is None else _checked_source_ref(v)

    @field_validator("base")
    @classmethod
    def _base(cls, v: str | None) -> str | None:
        return None if v is None else _checked_ref(v)

    @model_validator(mode="after")
    def _source(self) -> Self:
        if self.ref is not None and self.base is not None:
            raise ValueError("ref and base are mutually exclusive")
        return self


class RestartManifest(_ServicesManifest):
    version: Literal[1]
    type: Literal["restart"]
    child: str
    prompt: str
    agent_only: bool = False
    # Absent keeps the child's runner; an explicit null clears it
    # (see `restart_sets_runner`).
    runner: Runner | None = None
    on_done: OnDone | None = None
    checkpoint: Checkpoint | None = None
    autostart_profile: str | None = None
    resume: str | None = None

    @field_validator("resume")
    @classmethod
    def _resume(cls, v: str | None) -> str | None:
        from jailbee.orchestration.labels import valid_session_id

        if v is not None and v != "last" and not valid_session_id(v):
            raise ValueError("resume must be last or a lowercase UUID")
        return v

    @field_validator("prompt")
    @classmethod
    def _prompt(cls, v: str) -> str:
        return _checked_text(v)


def restart_sets_runner(m: RestartManifest) -> bool:
    """True when the manifest names a runner, even ``null`` (which clears it)."""
    return "runner" in m.model_fields_set


class CancelManifest(_Manifest):
    version: Literal[1]
    type: Literal["cancel"]
    request: str | None = None
    child: str | None = None

    @model_validator(mode="after")
    def _selector(self) -> Self:
        if (self.request is None) == (self.child is None):
            raise ValueError("cancel needs exactly one of request or child")
        if self.request is not None:
            _checked_id(self.request)
        if self.child is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", self.child):
            raise ValueError("child must be a container short name")
        return self


class StopManifest(_Manifest):
    version: Literal[1]
    type: Literal["stop"]
    child: str


class DestroyManifest(_Manifest):
    version: Literal[1]
    type: Literal["destroy"]
    child: str
    force: bool = False


class PublishManifest(_Manifest):
    version: Literal[1]
    type: Literal["publish"]
    outbox: Literal["issue", "pr"]
    manifest: str

    @field_validator("manifest")
    @classmethod
    def _manifest(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.json", value) or value.endswith(
            ".progress.json"
        ):
            raise ValueError("manifest must be a bare outbox JSON file name, not a progress file")
        return value


Manifest = (
    SpawnManifest
    | MessageManifest
    | ImportManifest
    | UpdateManifest
    | RestartManifest
    | RefreshManifest
    | StopManifest
    | CancelManifest
    | DestroyManifest
    | RightsManifest
    | PublishManifest
)

_MANIFEST_ADAPTER: TypeAdapter[Manifest] = TypeAdapter(
    Annotated[Manifest, Field(discriminator="type")]
)


class InboxMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    version: Literal[1]
    id: str
    type: Literal["message"]
    from_: str = Field(alias="from")
    body: str
    kind: str | None = None
    in_reply_to: str | None = None
    # The id the sender gave the manifest this item relays (`h-…` ids are the
    # host's own). Lets the recipient's reply be mapped back to it.
    origin_id: str | None = None
    imported_ref: str | None = None
    imported_sha: str | None = None
    merged_head: str | None = None
    import_error: str | None = None
    on_done: OnDone | None = None
    checkpoint: Checkpoint | None = None
    autostart_profile: str | None = None
    services: list[str] | None = None
    on_done_reason: str | None = None
    # True on a notice the broker writes on a supervised child's behalf (agent
    # exit, API error, idle); such a notice is obsolete once the child is gone,
    # finished or restarted. Child-authored messages never carry it.
    broker_generated: bool | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        result: dict[str, Any] = handler(self)
        # Absent rather than null when unset, so older readers see no new key.
        for key in ("merged_head", "origin_id", "broker_generated"):
            if getattr(self, key) is None:
                result.pop(key, None)
        return result

    @field_validator("merged_head")
    @classmethod
    def _merged_head(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError("merged_head must be a 40-character lowercase commit id")
        return value


def is_broker_blocked(item: Mapping[str, object]) -> bool:
    """A `blocked` the broker wrote for a child (agent exit, API error), not one it sent.

    Rows stored before the `broker_generated` marker fall back to "no
    `origin_id`": every message relayed from a child carries one.
    """
    if item.get("type") != "message" or item.get("kind") != "blocked":
        return False
    return item.get("broker_generated") is True or not item.get("origin_id")


class PendingFinish(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1]
    type: Literal["finish"]
    id: str
    child_full: str
    child_short: str
    branch: str
    done_sha: str
    body: str
    in_reply_to: str | None
    uid: int | None


def finish_file_name(item: PendingFinish, now: datetime, *, seq: int = 0) -> str:
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{seq:08d}-{item.id}{FINISH_SUFFIX}"


class InboxStatus(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1]
    id: str
    type: Literal["status"]
    ref: str
    state: Literal["queued", "started", "done", "refused", "failed"]
    detail: str
    results: list[dict[str, object]] = Field(default_factory=list)


InboxItem = InboxMessage | InboxStatus


def new_host_id() -> str:
    return "h-" + secrets.token_hex(4)


def inbox_file_name(item: InboxItem, now: datetime, *, seq: int = 0) -> str:
    """Host spool name ``<stamp>-<seq:08d>-<id>.json``, in emission order.

    The stamp has one-second resolution and ids are random, so `seq` — a
    per-process counter the broker owns (`BrokerMemory.seq`) — orders the
    items written within one second. The stamp leads, so a counter reset
    by a broker restart cannot reorder anything across seconds.
    """
    return inbox_file_name_for(item.id, now, seq=seq)


def inbox_file_name_for(item_id: str, now: datetime, *, seq: int = 0) -> str:
    """`inbox_file_name` for a bare id (an item known only as stored JSON)."""
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{seq:08d}-{item_id}.json"


def _load_object(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ManifestError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ManifestError("manifest must be a JSON object")
    return data


def _resolve_text(data: dict[str, Any], files: Mapping[str, str]) -> None:
    """Replace ``*_file`` with the inline text field, in place."""
    fields = _TEXT_FIELDS.get(str(data.get("type")))
    if fields is None:
        return
    inline, file_key = fields
    if (inline in data) == (file_key in data):
        raise ManifestError(f"exactly one of {inline!r} / {file_key!r} is required")
    if file_key not in data:
        return
    name = data.pop(file_key)
    if not isinstance(name, str) or not _BODY_FILE_RE.match(name):
        raise ManifestError(f"{file_key} {name!r} does not match {_BODY_FILE_RE.pattern}")
    if name not in files:
        raise ManifestError(f"{file_key} {name!r} not found next to the manifest")
    data[inline] = files[name]


def parse_manifest(file_name: str, text: str, files: Mapping[str, str]) -> Manifest:
    data = _load_object(text)
    stem = PurePosixPath(file_name).stem
    ident = data.get("id")
    if not isinstance(ident, str) or ident != stem:
        raise ManifestError(f"id {ident!r} must equal the file stem {stem!r}")
    _resolve_text(data, files)
    try:
        return _MANIFEST_ADAPTER.validate_python(data)
    except ValidationError as e:
        err = e.errors()[0]
        loc = ".".join(str(p) for p in err["loc"])
        raise ManifestError(f"{loc}: {err['msg']}" if loc else str(err["msg"])) from e


def body_file_of(file_name: str, text: str) -> str | None:
    """The body/prompt file a manifest references, or None (also if unparseable)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    for key in ("prompt_file", "body_file"):
        name = data.get(key)
        if isinstance(name, str) and _BODY_FILE_RE.match(name):
            return name
    return None
