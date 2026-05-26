"""``db-stats`` — read-only metadata tool.

Runs ``db.command('dbStats')`` against a named database, capped by
``session.max_time_ms`` (AC-S05). Returns the stats dict with all numeric
fields (``collections``, ``objects``, ``dataSize``, ``storageSize``, ...).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class DbStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)


def _run(session: Session, args: DbStatsInput) -> dict[str, Any]:
    db = session.mongo[args.database]
    stats = db.command("dbStats", maxTimeMS=session.max_time_ms)
    return dict(stats)


db_stats = Tool(
    name="db-stats",
    operation_type="metadata",
    input_model=DbStatsInput,
    fn=_run,
)
