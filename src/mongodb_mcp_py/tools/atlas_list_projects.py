"""``list-projects`` — Atlas read tool.

Lists projects (Atlas calls them "groups" in the API) within an
organization. The ``org_id`` is the 24-hex Atlas Org ID; the pattern
validator prevents path-injection by rejecting anything that doesn't
match.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool

_ATLAS_ID = r"^[a-f0-9]{24}$"


class ListProjectsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: str = Field(..., pattern=_ATLAS_ID)
    page_num: int = Field(default=1, ge=1)
    items_per_page: int = Field(default=100, ge=1, le=500)


def _run(session: Session, args: ListProjectsInput) -> Any:
    return session.atlas.get(
        f"/orgs/{args.org_id}/groups",
        params={
            "pageNum": args.page_num,
            "itemsPerPage": args.items_per_page,
        },
    )


list_projects = Tool(
    name="list-projects",
    operation_type="read",
    input_model=ListProjectsInput,
    fn=_run,
)
