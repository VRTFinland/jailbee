"""Container-local quota reporting without host account access."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from jailbee import quota_records


def quota(*, profile: str | None = None, as_json: bool = False) -> int:
    """Report the selected agent's quota, restricted to its current grant."""
    if (
        profile is not None
        or os.environ.get("JAILBEE_LITELLM_PROFILE")
        or os.environ.get("ANTHROPIC_BASE_URL")
        or os.environ.get("JAILBEE_DEFAULT_AGENT") == "claude-jb"
    ):
        from jailbee.litellm_quota import quota as proxy_quota

        return proxy_quota(profile=profile, as_json=as_json)
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    secure_home = Path(os.environ.get("CLAUDE_SECURESTORAGE_CONFIG_DIR") or home)
    fingerprint = None
    try:
        data = json.loads((secure_home / ".credentials.json").read_text(encoding="utf-8"))
        oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
        token = oauth.get("refreshToken") if isinstance(oauth, dict) else None
        fingerprint = quota_records.fingerprint_token(token if isinstance(token, str) else None)
    except (OSError, UnicodeError, ValueError, RecursionError):
        pass

    now = datetime.now(UTC)
    records = []
    if fingerprint is not None:
        for path in home.joinpath(*quota_records.QUOTA_DIR).glob("*.json"):
            record = quota_records.read_record(path)
            if record and record.grant_fingerprint == fingerprint and record.observed_at <= now:
                records.append(record)
    newest = max(records, key=lambda record: record.observed_at, default=None)
    windows = [window for window in newest.windows if window.resets_at > now] if newest else []
    if as_json:
        print(
            json.dumps(
                [
                    {
                        "name": w.name,
                        "used_percentage": w.used_percentage,
                        "resets_at": w.resets_at.isoformat(),
                    }
                    for w in windows
                ]
            )
        )
    elif windows:
        for window in windows:
            print(
                f"{window.name}: {window.used_percentage:g}% used, "
                f"resets {window.resets_at:%Y-%m-%d %H:%M UTC}"
            )
    else:
        print("No current agent quota data.")
    return 0
