"""One attribution rule for REST and followed transcript file links."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from jailbee.config.common import CONTAINER_USERNAME
from jailbee.web.container_sessions import live_session_containers, session_containers
from jailbee.web.file_links import LinkBase, valid_path

if TYPE_CHECKING:
    from jailbee.web.context import WebContext


def session_link_base(
    ctx: WebContext,
    prefix: str,
    agent: str,
    session_id: str,
    subagent_id: str | None = None,
) -> LinkBase | None:
    if not ctx.deps.files.enabled or not ctx.scope.allows(prefix):
        return None
    row = ctx.repo_sessions.rows(prefix, [(agent, session_id)]).get((agent, session_id))
    if row is None or not row.cwd or not row.cwd.startswith("/") or not valid_path(row.cwd):
        return None
    containers = session_containers(ctx.hub.latest(), prefix, ctx.deps.engine, [row])
    container = live_session_containers(ctx.hub.latest(), prefix).get(
        (agent, session_id), containers.get((agent, session_id))
    )
    if container is None:
        return None
    route = (
        f"/repos/{quote(prefix, safe='')}/sessions/"
        f"{quote(agent, safe='')}/{quote(session_id, safe='')}"
    )
    if subagent_id:
        route += f"/subagents/{quote(subagent_id, safe='')}"
    return LinkBase(row.cwd, route, container, f"/home/{CONTAINER_USERNAME}")
