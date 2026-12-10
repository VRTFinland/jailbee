"""`SessionInfoStore` over the state database (`session_info_cache`).

Keeps the web dashboard's session-list rows across server restarts and
upgrades, so only a transcript that changed since is read again. A database
error degrades to "not stored": the row is read from the file instead.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from jailbee.db.models import SessionInfoRow
from jailbee.transcripts.base import SESSION_INFO_FORMAT, SessionInfo, Stamp

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)

_PRUNE_BATCH = 500


class DbSessionInfoStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def load_dir(self, directory: Path) -> dict[Path, tuple[Stamp, SessionInfo]]:
        # Rows are keyed by path: the paths below `directory/` sort between it
        # and `directory0` ('0' follows '/'), a range the primary key serves.
        low = f"{directory}/"
        high = f"{directory}0"
        try:
            with Session(self._engine) as db:
                rows = db.exec(
                    select(SessionInfoRow).where(
                        SessionInfoRow.path >= low,
                        SessionInfoRow.path < high,
                        SessionInfoRow.format == SESSION_INFO_FORMAT,
                    )
                ).all()
                found = {Path(row.path): _entry(row) for row in rows}
        except SQLAlchemyError:
            log.debug("session info cache unreadable", exc_info=True)
            return {}
        return {
            path: entry
            for path, entry in found.items()
            if entry is not None and path.parent == directory
        }

    def prune_missing(self) -> None:
        # os.path.exists answers False for a path it may not stat (on 3.12
        # Path.exists raises PermissionError): such a row is only re-read.
        table = SessionInfoRow.__table__  # type: ignore[attr-defined]  # SQLModel sets it on table classes
        try:
            with Session(self._engine) as db:
                paths = db.exec(select(SessionInfoRow.path)).all()
            gone = [path for path in paths if not os.path.exists(path)]
            with self._engine.begin() as conn:
                # One statement, so a row a live flush writes meanwhile (always
                # of the current format) is never caught; newer formats are kept.
                conn.execute(table.delete().where(table.c.format < SESSION_INFO_FORMAT))
                for at in range(0, len(gone), _PRUNE_BATCH):
                    batch = gone[at : at + _PRUNE_BATCH]
                    conn.execute(table.delete().where(table.c.path.in_(batch)))
        except SQLAlchemyError:
            log.debug("session info cache not pruned", exc_info=True)

    def save(self, entries: Sequence[tuple[Path, Stamp, SessionInfo]]) -> bool:
        rows = [
            {
                "path": str(path),
                "size": stamp[0],
                "mtime_ns": stamp[1],
                "format": SESSION_INFO_FORMAT,
                "session_id": info.session_id,
                "title": info.title,
                "title_is_fallback": info.title_is_fallback,
                "started": info.started,
                "last_activity": info.last_activity,
                "models": json.dumps(list(info.models)),
                "cwd": info.cwd,
                "git_branch": info.git_branch,
            }
            for path, stamp, info in entries
        ]
        if not rows:
            return True
        table = SessionInfoRow.__table__  # type: ignore[attr-defined]  # SQLModel sets it on table classes
        statement = sqlite_insert(table)
        statement = statement.on_conflict_do_update(
            index_elements=["path"],
            set_={key: statement.excluded[key] for key in rows[0] if key != "path"},
        )
        try:
            with self._engine.begin() as conn:
                conn.execute(statement, rows)
        except SQLAlchemyError:
            log.debug("session info cache not written", exc_info=True)
            return False
        return True


def _entry(row: SessionInfoRow) -> tuple[Stamp, SessionInfo] | None:
    try:
        models = json.loads(row.models)
    except ValueError:
        return None
    if not isinstance(models, list) or not all(isinstance(m, str) for m in models):
        return None
    info = SessionInfo(
        session_id=row.session_id,
        path=Path(row.path),
        title=row.title,
        title_is_fallback=row.title_is_fallback,
        started=row.started,
        last_activity=row.last_activity,
        models=tuple(models),
        cwd=row.cwd,
        git_branch=row.git_branch,
    )
    return (row.size, row.mtime_ns), info
