"""``list-access-list`` — Atlas read tool.

Lists the IP access list entries (CIDR ranges + AWS security groups)
authorized to reach the project's clusters.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool

_ATLAS_ID = r"^[a-f0-9]{24}$"


class ListAccessListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str = Field(..., pattern=_ATLAS_ID)
    page_num: int = Field(default=1, ge=1)
    items_per_page: int = Field(default=100, ge=1, le=500)


def _run(session: Session, args: ListAccessListInput) -> Any:
    return session.atlas.get(
        f"/groups/{args.group_id}/accessList",
        params={
            "pageNum": args.page_num,
            "itemsPerPage": args.items_per_page,
        },
    )


list_access_list = Tool(
    name="list-access-list",
    operation_type="read",
    input_model=ListAccessListInput,
    fn=_run,
)
