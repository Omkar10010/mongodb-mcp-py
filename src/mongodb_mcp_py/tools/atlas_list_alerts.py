"""``list-alerts`` — Atlas read tool.

Lists alerts on a project, optionally filtered by status. Atlas alert
statuses are an enum; we mirror it as a ``Literal`` so an unknown value
fails at the input layer rather than reaching Atlas.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool

_ATLAS_ID = r"^[a-f0-9]{24}$"


class ListAlertsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str = Field(..., pattern=_ATLAS_ID)
    status: Literal["OPEN", "CLOSED", "TRACKING", "CANCELLED"] | None = Field(
        default=None
    )
    page_num: int = Field(default=1, ge=1)
    items_per_page: int = Field(default=100, ge=1, le=500)


def _run(session: Session, args: ListAlertsInput) -> Any:
    params: dict[str, Any] = {
        "pageNum": args.page_num,
        "itemsPerPage": args.items_per_page,
    }
    if args.status is not None:
        params["status"] = args.status
    return session.atlas.get(
        f"/groups/{args.group_id}/alerts", params=params,
    )


list_alerts = Tool(
    name="list-alerts",
    operation_type="read",
    input_model=ListAlertsInput,
    fn=_run,
)
