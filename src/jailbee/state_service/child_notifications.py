"""Observe broker-owned child reports without acknowledging the orchestration inbox."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee.orchestration.store import BrokerStore, StoreError, store_path
from jailbee.state_service.notifications import MAX_RESOLVED_AGE, source_key
from jailbee.state_service.protocol import UserNotification

if TYPE_CHECKING:
    from jailbee.state_service.protocol import Snapshot

log = logging.getLogger(__name__)
REPORT_PAGE_SIZE = 100


def child_reports(
    store: BrokerStore,
    recipient_uuid: str,
    orchestrator: str,
    prefix: str,
    repo_root: str,
    *,
    children: set[str],
    after: int = 0,
    not_before: datetime | None = None,
) -> tuple[list[UserNotification], int]:
    """One page of reports after ``after``; reports created before ``not_before``
    are consumed silently, so a notice never announces stale history."""
    reports = []
    cursor = after
    for item in store.report_page(recipient_uuid, after=after, limit=REPORT_PAGE_SIZE):
        cursor = item.seq
        created_at = datetime.fromtimestamp(item.created_at, UTC)
        if not_before is not None and created_at < not_before:
            continue
        if item.recipient_full != orchestrator or not item.from_name:
            continue
        full = item.from_name
        if not full.startswith(f"{prefix}-"):
            full = f"{prefix}-{full}"
        # Completed reports carry broker-only finish metadata even after auto-destroy.
        finished = item.kind_or_state == "done" and item.item.get("on_done") in ("keep", "destroy")
        if full not in children and not finished:
            continue
        if not full.startswith(f"{prefix}-") or any(c in full for c in "/\\\0"):
            continue
        body = item.item.get("body")
        reports.append(
            UserNotification(
                key=source_key("child", recipient_uuid, item.id),
                type="child",
                container=full,
                session=None,
                title=f"{full} reported {item.kind_or_state} to {orchestrator}",
                body=body[:300] if isinstance(body, str) else None,
                created_at=created_at,
                prefix=prefix,
                repo_root=repo_root,
            )
        )
    return reports, cursor


def observe_reports(
    snapshot: Snapshot, cursors: dict[str, int]
) -> tuple[list[UserNotification], dict[str, int]]:
    """Read one page per recipient on the existing gather cadence, never poll.

    A recipient without a saved cursor adopts the store's current position
    silently: the reports already there predate this observer and are history,
    not news. Reports older than the notice retention are skipped likewise.
    """
    from jailbee.db import state_dir

    root = state_dir() / "orchestration"
    path = store_path(root)
    # No store yet means no report yet: position 0 is the current position.
    store = BrokerStore(path) if path.exists() else None
    reports = []
    updates = {}
    not_before = snapshot.gathered_at - MAX_RESOLVED_AGE
    for group in snapshot.groups:
        if not group.repo_root:
            continue
        for parent in group.containers:
            if not parent.uuid:
                continue
            key = source_key("child-reports", parent.uuid)
            if key not in cursors:
                try:
                    updates[key] = store.last_report_seq(parent.uuid) if store else 0
                except StoreError:
                    log.warning("Could not read child reports for %s", parent.name, exc_info=True)
                continue
            if store is None:
                continue
            children = {
                c.name
                for c in group.containers
                if c.child is not None and c.child.orchestrator == parent.name
            }
            # The host-owned snapshot may outlive a child that just auto-destroyed.
            try:
                saved = json.loads((root / "inbox-state" / f"{parent.name}.json").read_text())
                if saved.get("owner") == parent.uuid:
                    children.update(
                        c["full"]
                        for c in saved.get("children", [])
                        if isinstance(c, dict) and isinstance(c.get("full"), str)
                    )
            except (OSError, ValueError, TypeError, AttributeError):
                pass
            try:
                notices, cursor = child_reports(
                    store,
                    parent.uuid,
                    parent.name,
                    group.prefix,
                    str(group.repo_root),
                    children=children,
                    after=cursors[key],
                    not_before=not_before,
                )
            except (StoreError, ValueError, OverflowError):
                log.warning("Could not observe child reports for %s", parent.name, exc_info=True)
                continue
            reports.extend(notices)
            if cursor != cursors[key]:
                updates[key] = cursor
    return reports, updates
