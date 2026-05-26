"""``performance-advisor`` — Atlas read tool.

Returns the Performance Advisor's suggested-indexes report for a single
Atlas process (one ``host:port`` of a deployment). Optional ``namespaces``
narrows the report to specific ``db.collection`` namespaces; ``since`` is
an epoch-millisecond cutoff for "show me what's happened since then".
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool

_ATLAS_ID = r"^[a-f0-9]{24}$"
# Atlas process IDs look like "shard-00-00.abc123.mongodb.net:27017".
_PROCESS_ID = r"^[a-zA-Z0-9.-]+:\d+$"


class PerformanceAdvisorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str = Field(..., pattern=_ATLAS_ID)
    process_id: str = Field(..., pattern=_PROCESS_ID)
    namespaces: list[str] | None = Field(default=None)
    since: int | None = Field(default=None, ge=0)


def _run(session: Session, args: PerformanceAdvisorInput) -> Any:
    params: dict[str, Any] = {}
    if args.namespaces:
        # Atlas expects a comma-separated list for this query param.
        params["namespaces"] = ",".join(args.namespaces)
    if args.since is not None:
        params["since"] = args.since
    return session.atlas.get(
        f"/groups/{args.group_id}/processes/{args.process_id}"
        f"/performanceAdvisor/suggestedIndexes",
        params=params if params else None,
    )


performance_advisor = Tool(
    name="performance-advisor",
    operation_type="read",
    input_model=PerformanceAdvisorInput,
    fn=_run,
)
