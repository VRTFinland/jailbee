"""Immutable outbox inputs and presentation values."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from jailbee.orchestration.wire import OutboxKind
from jailbee.outbox_io import ContainerIdentity

Kind = OutboxKind  # one definition of the two outboxes, with the wire protocol
State = Literal[
    "pending", "partial", "applied", "uncertain", "invalid", "awaiting-pr", "awaiting-push"
]


def pr_push_argv(name: str, scope: dict[str, str] | None) -> list[str] | None:
    """The `jailbee` argv that publishes a PR creation of ``scope``, or None for no scope.

    A proposal awaiting its PR (scope ``repo`` or ``submodule``) or a pinned
    source awaiting its push (scope ``source``) is published by `pr push`,
    never by `outbox apply` itself.
    """
    if scope == {"kind": "repo"}:
        return ["pr", "push", name]
    if scope is not None and scope.get("kind") == "submodule" and scope.get("path"):
        return ["submodule", "pr", "push", name, scope["path"]]
    if scope is not None and scope.get("kind") == "source" and scope.get("manifest"):
        return ["pr", "push", name, "--source-manifest", scope["manifest"]]
    return None


class OutboxError(ValueError):
    """Invalid input or blocked local operation."""


class OutboxChanged(OutboxError):  # noqa: N818 - public refresh exception specified by the service API.
    """Refresh required before acting on a stale view."""


class OutboxExecutionError(RuntimeError):
    """An outbox operation could not be executed."""


@dataclass(frozen=True)
class ProposalId:
    kind: Kind
    name: str

    def __post_init__(self) -> None:
        if self.kind not in ("pr", "issue") or (
            not self.name.endswith(".json")
            or any(c in self.name for c in ("/", "\\", "\0"))
            or self.name in (".json", "..json")
            or any(ord(c) < 32 or ord(c) == 127 for c in self.name)
        ):
            raise OutboxError("expected pr/<manifest>.json or issue/<manifest>.json")

    @classmethod
    def parse(cls, value: str) -> ProposalId:
        kind, separator, name = value.partition("/")
        if not separator or kind not in ("pr", "issue"):
            raise OutboxError("expected pr/<manifest>.json or issue/<manifest>.json")
        return cls("pr" if kind == "pr" else "issue", name)

    def __str__(self) -> str:
        return f"{self.kind}/{self.name}"


@dataclass(frozen=True)
class CommentView:
    index: int
    label: str
    text: str
    path: str | None = None
    line: int | None = None
    start_line: int | None = None


@dataclass(frozen=True)
class ActionView:
    """One action of a proposal. `body` is Markdown only when `markdown` says so.

    A title is kept apart from the body because GitHub shows it as plain text:
    laying it out as Markdown would turn a `#` or `*` in it into styling.
    """

    index: int
    kind: str
    repo: str
    target: str
    title: str | None
    body: str | None
    markdown: bool
    state: Literal["pending", "applied", "uncertain"]
    receipt: str | None
    comments: tuple[CommentView, ...]
    reply_to: int | None = None

    @property
    def text(self) -> str:
        """Title and body as one plain text, for JSON and the plain-text views."""
        if self.title is None:
            return self.body or ""
        if self.body is None:
            return self.title
        return f"{self.title}\n\n{self.body}"


@dataclass(frozen=True)
class AttachmentUploadView:
    digest: str
    blob: str
    host: str
    repository_id: int
    name: str
    content_type: str
    size: int
    sha256: str
    state: str
    url: str | None


@dataclass(frozen=True)
class StoreSnapshot:
    kind: Kind
    files: tuple[tuple[str, str], ...]
    rejected: tuple[str, ...]
    warnings: tuple[str, ...]
    # Row versions of the host-store proposals (issue kind): (name, version).
    versions: tuple[tuple[str, int], ...] = ()
    attachment_uploads: tuple[tuple[str, AttachmentUploadView], ...] = ()
    created_at: tuple[tuple[str, str], ...] = ()

    def as_dict(self) -> dict[str, str]:
        """Return content only; retain this snapshot for strict progress interpretation."""
        return dict(self.files)


@dataclass(frozen=True)
class AttachmentUse:
    action_index: int
    line: int
    comment_index: int | None = None


@dataclass(frozen=True)
class AttachmentView:
    id: str
    name: str
    content_type: str
    size: int
    sha256: str
    uses: tuple[AttachmentUse, ...]


@dataclass(frozen=True)
class ProposalView:
    id: ProposalId
    revision: str
    raw_text: str
    actions: tuple[ActionView, ...]
    state: State
    error: str | None
    edit_block: str | None
    attachments: tuple[AttachmentView, ...] = ()
    uploads: tuple[AttachmentUploadView, ...] = ()
    created_at: str | None = None


@dataclass(frozen=True)
class ContainerView:
    identity: ContainerIdentity | None
    name: str
    available: bool
    error: str | None
    stores: tuple[StoreSnapshot, ...]
    proposals: tuple[ProposalView, ...]
    # The instance is gone: these are proposals its destroy kept because their
    # publication outcome is uncertain (``name`` is a ``full@uuid`` reference).
    destroyed: bool = False
