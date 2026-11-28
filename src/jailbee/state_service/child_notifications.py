"""Read child report notifications from the orchestration broker's inbox."""

from __future__ import annotations

from datetime import UTC, datetime

from jailbee.orchestration.store import BrokerStore
from jailbee.state_service.notifications import source_key
from jailbee.state_service.protocol import UserNotification


def child_reports(
    store: BrokerStore, recipient_uuid: str, orchestrator: str, prefix: str, repo_root: str
) -> list[UserNotification]:
    reports = []
    for item in store.history(recipient_uuid):
        if item.type != "message" or item.kind_or_state not in ("done", "blocked"):
            continue
        if not item.from_name:
            continue
        body = item.item.get("body")
        reports.append(
            UserNotification(
                key=source_key("child", recipient_uuid, item.id),
                type="child",
                container=f"{prefix}-{item.from_name}" if prefix else item.from_name,
                session=None,
                title=f"{item.from_name} reported {item.kind_or_state} to {orchestrator}",
                body=body if isinstance(body, str) else None,
                created_at=datetime.fromtimestamp(item.created_at, UTC),
                prefix=prefix,
                repo_root=repo_root,
            )
        )
    return reports
