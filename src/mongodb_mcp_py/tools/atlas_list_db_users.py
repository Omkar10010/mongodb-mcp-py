"""``list-db-users`` — Atlas read tool.

Lists Atlas database users (the SCRAM accounts the project knows about —
note this is distinct from the X.509-only auth the MCP server itself uses
to talk to Mongo).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool

_ATLAS_ID = r"^[a-f0-9]{24}$"


class ListDbUsersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str = Field(..., pattern=_ATLAS_ID)
    page_num: int = Field(default=1, ge=1)
    items_per_page: int = Field(default=100, ge=1, le=500)


def _run(session: Session, args: ListDbUsersInput) -> Any:
    return session.atlas.get(
        f"/groups/{args.group_id}/databaseUsers",
        params={
            "pageNum": args.page_num,
            "itemsPerPage": args.items_per_page,
        },
    )


list_db_users = Tool(
    name="list-db-users",
    operation_type="read",
    input_model=ListDbUsersInput,
    fn=_run,
)
