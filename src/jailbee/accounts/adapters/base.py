"""What an agent must tell the engine about its credentials.

The engine owns everything that is the same for every agent: the store, the
slot names, and the rule that a switch moves files rather than copying them.
An adapter owns what differs — where the credential lives, how an account is
named, which parts of the file belong to the machine rather than the account,
and whether a running session survives a switch.

**What an adapter may borrow from the engine.** The dependency runs both ways:
`engine.py` calls an adapter through the protocol below, and an adapter calls
back into these engine helpers, which are public precisely so it can. They are
the sanctioned set, and a new adapter should reach for them rather than
reimplement them:

- `engine.atomic_write(path, text)` — write a file beside a credential
  atomically, durably and at mode 0600. Every such file holds or names a
  secret; its docstring carries the fsync-and-rename reasoning that a
  per-adapter reimplementation would quietly drop.
- `engine.login_of(adapter, path)` — the login block of a credential file, as
  this adapter's own `grant_block` defines it. None means "cannot tell", never
  "different".
- `engine.grant_fingerprint(adapter, login)` — a stable id for a login's
  refresh-token lineage, for an adapter that keeps a note beside the credential
  and needs it to stop being read once that grant is gone.
- `engine.credential_in(adapter, holder)` and `engine.holder_dir(adapter, cfg)`
  — where a holder's live credential is, and which holder a repo reads.

Anything else in `engine.py` spelled with a leading underscore is the engine's
own business and is not part of this contract.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime
    from pathlib import Path

    from jailbee.accounts.models import (
        ActivityPaths,
        AgentActivity,
        AgentSession,
        CommandShell,
        Compaction,
        CompactPrompt,
        LiveAccount,
        Member,
        OfferedTurn,
        Screen,
        Slot,
        SubmittedCompaction,
    )
    from jailbee.config import Config
    from jailbee.incus import Incus


@dataclass(frozen=True)
class Wiring:
    """What a container needs so the agent reads this holder's credential.

    `devices` are Incus disk devices keyed by device name; `env` are
    `environment.*` values. `profiles.py` renders both. An adapter that needs
    nothing returns empty dicts, which is the no-group case for every agent.
    """

    devices: dict[str, dict[str, str]] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class AccountAdapter(Protocol):
    name: str
    """The agent's name; also the store root prefix (`<name>-credentials`)."""

    credential_file: str
    """Filename the agent reads a login from, inside its holder."""

    refresh_token_key: str
    """Key inside `grant_block` naming the refresh token.

    The engine compares and fingerprints refresh-token lineages; it must never
    need to know the shape of a particular agent's credential to do it.
    """

    live_switch: bool
    """Whether a running session survives a switch.

    False means the engine refuses a switch while `blockers` names anything.
    """

    def config_home(self, cfg: Config) -> Path:
        """Where this agent keeps *one repo's* own state, on the host.

        A repo's, never a holder's: one config home is shared by every
        container of the repo whatever credential group each reads, which is
        why it can describe the live login only "usually" (see `account_at`).
        It is also the holder of last resort — `engine.holder_dir` falls back
        to it for a repo that shares no credential group.

        Must be derivable from `cfg` alone and must not touch the filesystem:
        the engine calls it for every registered repo when building a
        host-wide listing, including repos whose directory no longer exists.
        """
        ...

    def holder_override(self, cfg: Config) -> Path | None:
        """The credential directory this repo shares, or None for its own.

        Derived from the agent-agnostic `Config.credential_group`: a group name
        is one value shared by every pooled agent, and each adapter turns it
        into its own holder directory. `ClaudeAdapter` uses
        `engine.group_dir`, which is why the on-disk Claude tree is unchanged.

        **An implementation must return exactly
        `engine.group_dir(self.name, cfg.credential_group)`** (or None). This
        is an invariant, not a convention: `groups.set_container_group` mounts
        `engine.group_dir(adapter.name, name)` and `accounts.overview` reads
        the same path, and neither asks the adapter. An adapter that derives
        its holder some other way would have `group use` mount one directory
        while `park`/`switch`/`ls` operate on another — the container then
        reads an empty holder and the user is silently logged out, with
        nothing raising anywhere. Layout below that directory is the adapter's
        own business; the directory itself is not.
        """
        ...

    def grant_block(self, raw: str | None) -> dict[str, Any] | None:
        """The login inside credential *text*, or None when there is none.

        The engine never parses a credential itself: it asks for this dict and
        then only ever reads `refresh_token_key` out of it, to tell one
        refresh-token lineage from another and to fingerprint it. Return the
        block verbatim rather than a summary — the engine compares whole
        blocks for equality before falling back to the token.

        **Every unreadable shape is None**, `raw is None` included: a torn
        file, a managed API key, an opaque legacy blob. None means "cannot
        tell", and every caller fails closed on it; it must never be returned
        for a credential whose login could have been read.
        """
        ...

    def compose(self, target_raw: str, live_raw: str | None) -> str:
        """The credential text to activate, from the slot and what is live.

        Most of a credential belongs to the account and travels with the slot.
        Some of it belongs to the *machine* — an agent's OAuth integrations,
        say — and rotates independently of any login; those fields come from
        `live_raw`, which is None when the holder was empty. Anything jailbee
        wrote into the parked file for its own bookkeeping is stripped here:
        what this returns is handed straight to the agent.

        Pure: it is called under the credential locks, between the target
        leaving the store and the new login being written, and must not touch
        the filesystem or raise for a blob it does not recognize — activate
        such a target verbatim.
        """
        ...

    def locks(self, holder: Path) -> AbstractContextManager[None]:
        """Exclude everything else that writes `holder`'s credential.

        Held across the whole move — park, compose, write, `on_activate` —
        so no agent process in any container can refresh a token into a file
        that is being replaced. Must cover whatever lock the agent itself
        takes for its own rotation, or the exclusion is one-sided. An agent
        with no such lock returns `nullcontext()`.

        The engine creates `holder` before entering the context, and never
        calls this when it has nothing to write.
        """
        ...

    def account_at(
        self,
        holder: Path,
        found: Sequence[Member],
        *,
        prefer: str,
        authoritative: Collection[str],
    ) -> LiveAccount | None:
        """Which account `holder`'s live credential belongs to, with its record.

        `holder` is a directory, not a `Config`: the engine asks this about
        holders the calling repo does not resolve to — another group's, or
        another repo's config home — and `accounts.overview` asks it about
        every holder on the host in one pass.

        `found` are the member repos sharing the holder and `prefer` names the
        one to consult first; `authoritative` is the subset whose config home
        may be trusted to describe *this* holder, because a repo whose
        containers span two groups has one config home naming whichever
        account ran last. Reading a non-authoritative member would park one
        account's grant under another's name.

        The engine uses the answer for two things: to name a parked file, and
        to show the live account in a listing. **None is a fact, not an
        error** — a fresh group, or the window a switch opens before any
        container has run the agent again — and the engine then names the file
        `unknown-<timestamp>`. Reads only; nothing here may write.
        """
        ...

    def record_for(self, slot: Slot, raw: str) -> dict[str, Any] | None:
        """The account record a slot carries, if it can be trusted.

        Read before the slot moves, and handed back to `on_activate` and
        `on_switch` so an activation restores what the login was carrying
        instead of merely invalidating what the previous one left. None when
        the slot carries no record — a login jailbee never parked — and the
        engine falls back to invalidating.

        The **slot's name stays authoritative**: a file renamed by hand keeps
        the record it was written with, so an implementation that stores a
        record must return None when the two disagree rather than write one
        account's identity under another's name.
        """
        ...

    def on_park(self, cfg: Config, holder: Path, parked: Path, account: LiveAccount | None) -> None:
        """The login has just moved from `holder` into the file `parked`.

        Called under the credential locks. Where an agent keeps anything
        describing the grant, this is where it travels with it: Claude stamps
        the account into `parked` and deletes the note `holder` no longer has
        a credential for.

        **Best-effort, and must not raise.** The login is already safely in
        the store by the time this runs; an exception here would report a
        failed park that had in fact landed.
        """
        ...

    def on_activate(self, holder: Path, record: dict[str, Any] | None, credential_raw: str) -> None:
        """Record, beside the credential just written, which account it holds.

        The counterpart of `on_park`, called under the credential locks once
        the new login is in place — and again on a rollback, with the login
        being restored. Claude writes its account note here; an agent that
        keeps nothing beside the credential does nothing.

        Separate from `on_switch`, which runs outside the locks and rewrites
        *members*: this one describes the holder itself, and must not exist
        before the credential it names does.
        """
        ...

    def on_switch(
        self,
        found: Sequence[Member],
        unreachable: Sequence[str],
        record: dict[str, Any] | None,
        authoritative: Collection[str],
    ) -> tuple[list[str], list[str]]:
        """Point every member repo's recorded account at the login now live.

        Runs *outside* the locks, after the credential is in place, and is the
        counterpart of `on_activate`: that one describes the holder, this one
        rewrites the repos. Without it every member goes on naming the
        previous account. `record` is `record_for`'s answer — write it where
        it can be trusted, and where it cannot (a member outside
        `authoritative`, or no record at all) clear the member's instead, so
        the agent repopulates it from the credential it actually reads.

        Returns `(updated, not_updated)` as container prefixes, so the caller
        can name the repos still naming the previous account. `unreachable`
        — members whose config could not be loaded — belongs in
        `not_updated`. **Must not raise**: the switch has already landed.
        """
        ...

    def sessions(self, found: Sequence[Member]) -> list[str]:
        """Members that look like they have a session of this agent running.

        A warning input, never a refusal: the engine puts the prefixes in
        `PoolChange.live_sessions` so the user can be told their session may
        now be holding a credential that has moved. `blockers` is the one that
        refuses. Evidence the host can read without asking the daemon — a file
        the agent leaves behind, say — so a stale one reads as live, which is
        the right way round for a warning. An agent that leaves no such trace
        returns `[]`.
        """
        ...

    def read_sessions(self, home: Path) -> list[AgentSession]:
        """Every session this agent has recorded under one session home.

        `home` is a `session_home` — one container's, never a repo's shared
        config home. The input to the AGENT column. `agent_status` decides
        which of these are live, so an implementation reports what the agent
        wrote and nothing more. A file left behind by a dead process is
        returned like any other.

        **Never raises.** A missing directory is `[]`. Each unreadable,
        non-JSON or wrongly typed file is skipped on its own, so one torn file
        never hides the rest. An unrecognised state string is kept raw rather
        than dropped. The files are written from inside a container, so treat
        them as untrusted: bound what is read, and never block on something
        that is not a regular file.

        Distinct from `sessions`: "any file counts" is right for a warning and
        wrong for a status column. An agent that records no sessions returns
        `[]`.
        """
        ...

    def locate_activity(self, config_home: Path, session: AgentSession) -> ActivityPaths | None:
        """Where `session`'s transcript lives, under the repo's shared `config_home`.

        The input to the details panel's activity lines. `session` is one of
        the container's *own* sessions (`read_sessions`), and the answer must
        be derived from what that session names, never from a directory
        listing of other containers' data. The name is untrusted text:
        refuse anything that is not what the agent itself would have
        written. None when there is nothing to read (no transcript yet, an
        agent that keeps none). **Never raises.**
        """
        ...

    def read_activity(self, paths: ActivityPaths, *, now: float) -> AgentActivity | None:
        """What the agent last did, from the files `locate_activity` found.

        `now` is epoch seconds, for the agents whose liveness is judged by a
        file's age. Reads are bounded and never follow links or block on a
        non-regular file (the files are written from a container). `shells`
        stays None: the caller knows the process tree. None when the files
        cannot be read. **Never raises.**
        """
        ...

    def latest_compaction(
        self, cfg: Config, session: AgentSession, *, now: float
    ) -> Compaction | None:
        """Read the latest manual compaction of this session; unknown is not completion."""
        ...

    def submitted_compaction(
        self,
        cfg: Config,
        session_id: str,
        command: str,
        *,
        at: datetime,
        now: float,
        sends: int = 1,
    ) -> SubmittedCompaction:
        """What followed a compaction `command` that was typed at rest, at `at`.

        Only the command's own echo, with its boundary, completes it; without one it
        failed. `sends` is how often it may have been typed: of so many the last counts,
        and any further one is somebody else's. A command that starts no model turn is
        not newer work. Newer work is
        reported before and after the boundary, however far the session has gone on.
        Unreadable records are `pending`. **Never raises.**
        """
        ...

    def compact_prompt(
        self, cfg: Config, session: AgentSession, *, shells: Sequence[CommandShell] | None
    ) -> CompactPrompt | None:
        """Whether the main agent is at a prompt where a compaction loses no work.

        `shells` are the agent's command shells besides the inbox waiters, or None
        when unknown: the caller must then refuse. The result is None when it is not
        verified for this agent or its version that background work survives: the
        stricter restart check applies then.
        """
        ...

    def input_blocker(self, screen: Screen) -> str | None:
        """Why text typed into this pane now would not arrive alone, if so.

        Nothing but the main agent's empty input box is clear; an appearance that is not
        recognised is a blocker too.
        """
        ...

    def offered_turn(
        self, cfg: Config, session_id: str, request: str, *, accepted_at: datetime, now: float
    ) -> OfferedTurn:
        """What followed the command that sent the checkpoint for `request`.

        The command is the last one naming the request before `accepted_at`.
        Anything not recognised is `unproven`. **Never raises.**
        """
        ...

    def compacted_since(
        self, cfg: Config, session_id: str, since: datetime, *, now: float
    ) -> datetime | None:
        """When this session was last compacted, by anyone, if that was after `since`."""
        ...

    def session_home(self, cfg: Config, container: str) -> Path:
        """Where `container` records this agent's sessions, on the host.

        Per container, not per repo: a registry every container of a repo
        writes lets one container's agent see, adopt or forge another's
        sessions. What `read_sessions` is given. An agent that records no
        sessions may return any path; its `read_sessions` answers `[]`.
        """
        ...

    def resume_args(self, session_id: str) -> str | None:
        """Return shell words to resume; None means this agent cannot resume a recorded session."""
        ...

    def session_exists(self, cfg: Config, container: str, session_id: str) -> bool:
        """Return whether the recorded session exists for this agent."""
        ...

    def resume_directory_error(self, paths: ActivityPaths, repo_dir: str) -> str | None:
        """Explain why a located transcript cannot resume from `repo_dir`, if applicable."""
        ...

    def blockers(self, cfg: Config, incus: Incus, containers: Sequence[str]) -> list[str]:
        """Containers whose running agent makes a park or switch unsafe.

        Consulted **only** when `live_switch` is False, and then before
        anything is written: a non-empty list aborts the operation naming
        these containers. An agent whose process re-reads its credential —
        Claude — returns `[]` and never blocks.

        `containers` are the holder's containers, already resolved by the
        caller; `incus` is how to look inside them and is guaranteed non-None
        on this path (`engine._required_incus` makes sure of it). Reads only.

        A container the daemon will not answer about is the case to decide
        deliberately: calling it a blocker makes an unreachable container
        wedge the pool, and not calling it one lets a running session through.
        Whichever an implementation picks, it should say so here.
        """
        ...

    def wiring(self, cfg: Config, group_dir: Path | None) -> Wiring:
        """What a container needs so this agent reads `group_dir`'s credential.

        `profiles.py` renders the result into the repo's Incus profiles, so
        this is the one thing here that is not about the store at all. It is
        also the only protocol method whose output reaches a *file jailbee
        writes for the user*: changing it changes what `jb apply` produces,
        which is an `UPGRADE_NOTES` entry.

        `group_dir` is None when the repo shares no credential — return an
        empty `Wiring` then, and whenever the agent is disabled. An env value
        that would be empty is omitted rather than written: an empty variable
        and an unset one are rarely the same thing to an agent.
        """
        ...

    def prepare_config_home(self, cfg: Config, home: Path) -> None:
        """Make `home` usable before a container first runs the agent.

        The seam for whatever an agent needs seeded into a fresh config home —
        an onboarding flag, a trust record — so the user is not sent through a
        first-run wizard for an account they are already logged into. Claude's
        implementation is the credential reconciliation: it makes its holder
        hold the repo's login, once, before Incus mounts it.

        Called by `prepare_config_homes` after the repo's shared mounts exist.
        An implementation must never overwrite a config home the agent has
        already written to.
        """
        ...

    def profile_has_group(self, cfg: Config) -> bool:
        """Whether this repo's rendered profile mounts this agent's credential.

        Derived from `cfg` alone and never read back from Incus, so it cannot
        disagree with what the next `jailbee apply` writes. `groups.py` asks
        this to decide whether a container override must *shadow* a profile
        device or *add* one of its own (`incus.config_device_override` fails
        when there is nothing to override).
        """
        ...

    def set_container_group(
        self,
        cfg: Config,
        incus: Incus,
        container: str,
        group_dir: Path | None,
    ) -> None:
        """Point `container`'s instance-local wiring at `group_dir`'s credential.

        `group_dir` is the directory `groups.py` computed and created for this
        adapter's group, or None for an explicit "no group" override. None is
        not the same as an empty value: the device that mounted the shared
        credential has to go, and the agent must be pointed back at its own
        config home rather than merely left unset.

        Every write here is instance-level, so it outranks the profile and a
        later `jailbee apply` may re-render freely without disturbing it.
        """
        ...

    def clear_container_group(self, cfg: Config, incus: Incus, container: str) -> None:
        """Drop `container`'s instance-local wiring so it inherits the profile.

        The counterpart of `set_container_group`: remove what that method may
        have written and unset what it may have set. `groups.py` unsets the
        shared label itself once every pooled adapter has been asked.
        """
        ...


ADAPTERS: dict[str, AccountAdapter] = {}
"""Name → adapter. Populated by each adapter module at import time."""


def register(adapter: AccountAdapter) -> None:
    ADAPTERS[adapter.name] = adapter


def get_adapter(name: str) -> AccountAdapter:
    """The adapter for `name`, importing the module that registers it.

    Imported here rather than at module level so `base` stays free of every
    adapter's dependencies, and so a caller naming an agent that has no pool
    gets a `KeyError` it can turn into a user-facing message.
    """
    if name not in ADAPTERS:
        import importlib

        try:
            importlib.import_module(f"jailbee.accounts.adapters.{name}")
        except ModuleNotFoundError:
            pass
    return ADAPTERS[name]


def pooled_adapters(cfg: Config) -> list[AccountAdapter]:
    """Every enabled agent that has an adapter, `claude` first.

    `claude` first because it is the one every existing user has; the order is
    what `jailbee account ls` renders and what a picker offers.
    """
    found: list[AccountAdapter] = []
    for name in sorted(cfg.agents, key=lambda n: (n != "claude", n)):
        if not cfg.agents[name].enabled:
            continue
        try:
            found.append(get_adapter(name))
        except KeyError:
            continue
    return found


def wired_adapters(cfg: Config) -> list[AccountAdapter]:
    """Every agent that has an adapter, *including disabled ones*, `claude` first.

    The teardown-side counterpart to `pooled_adapters`. Writing wiring is for
    enabled agents only, but removing it must not be: an agent can be wired
    into a container instance-locally and *then* disabled, and disabling it
    does not unmount anything — an instance-level device outranks the profile,
    so re-rendering `<prefix>-binds` cannot reach it either. Filtering the
    removal on `enabled` would leave that container mounting a holder it was
    just told it no longer uses, with `jailbee account group unset` reporting
    success. So every removal path iterates this list and every write path
    iterates `pooled_adapters`.

    An adapter's removal is required to be idempotent for exactly this reason:
    it runs against containers that never carried its wiring.
    """
    found: list[AccountAdapter] = []
    for name in sorted(cfg.agents, key=lambda n: (n != "claude", n)):
        try:
            found.append(get_adapter(name))
        except KeyError:
            continue
    return found


def prepare_config_homes(cfg: Config) -> None:
    """Run every pooled adapter's config-home preparation.

    The single caller of `AccountAdapter.prepare_config_home`, shared by
    `init`/`apply` (`init_command._ensure_integration_shared_dirs`) and the
    repo-group change path (`cli._reapply_binds_profile`), so the adapter-owned
    seed cannot drift between them.

    `home.mkdir` first: an implementation may write a file into a fresh config
    home, and for a group-less repo that home is also the credential holder
    Incus is about to mount.

    An implementation may raise — `ClaudeAdapter.prepare_config_home` raises
    `ConfigError` when the holder and the repo each hold a different login, a
    conflict only the user can resolve. The raise aborts the loop, so a later
    adapter's home is not prepared until that one is settled. Deliberate: the
    alternative is reporting a half-done `jailbee apply` as a success.
    """
    for adapter in pooled_adapters(cfg):
        home = adapter.config_home(cfg)
        home.mkdir(parents=True, exist_ok=True)
        adapter.prepare_config_home(cfg, home)
