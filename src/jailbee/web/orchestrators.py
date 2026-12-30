"""Whether a viewer may know a child's orchestrator by name."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from jailbee.lifecycle import sync_target_text

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

HIDDEN = "hidden orchestrator"


@dataclass(frozen=True)
class Orchestrators:
    """The one place that decides if an orchestrator's name is shown or `HIDDEN`."""

    scope: RemoteRepoScope
    prefixes: Sequence[str]
    """Every known repository prefix, excluded ones included, the longest first."""
    repos: Mapping[str, str]
    """The repository of each container in the snapshot."""

    @classmethod
    def of(cls, groups: Sequence[RepoGroup], scope: RemoteRepoScope) -> Orchestrators:
        return cls(
            scope,
            sorted({g.prefix for g in groups} | set(scope.excluded), key=len, reverse=True),
            {c.name: g.prefix for g in groups for c in g.containers},
        )

    def _repo(self, info: ContainerInfo, parent: str) -> str:
        """The repository of ``parent``: by its row, or for one that is gone by its name."""
        return self.repos.get(parent) or next(
            (p for p in self.prefixes if parent.startswith(f"{p}-")), info.repo or ""
        )

    def hidden(self, info: ContainerInfo) -> bool:
        """Whether ``info``'s orchestrator belongs to a repository the viewer may not see."""
        if info.child is None:
            # A parent known only from the git status cannot be placed.
            return bool(self.scope.excluded)
        return not self.scope.allows(self._repo(info, info.child.orchestrator))

    def name(self, info: ContainerInfo) -> str | None:
        """The orchestrator's full name; None without one or when it is hidden."""
        return None if info.child is None or self.hidden(info) else info.child.orchestrator

    def short_name(self, info: ContainerInfo) -> str:
        name = self.name(info)
        if name is None:
            return HIDDEN
        return name.removeprefix(f"{self._repo(info, name)}-")

    def sync_text(self, info: ContainerInfo) -> str:
        """What ``info``'s sync facts compare with, as one plain sentence."""
        return sync_target_text(info.git_status, hidden_parent=self.hidden(info))
