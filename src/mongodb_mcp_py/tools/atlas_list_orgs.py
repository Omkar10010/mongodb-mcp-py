"""``list-orgs`` — Atlas read tool.

Lists organizations the Atlas Service Account can access. Atlas paginates;
``page_num`` and ``items_per_page`` map onto Atlas's standard pagination
parameters.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class ListOrgsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_num: int = Field(default=1, ge=1)
    items_per_page: int = Field(default=100, ge=1, le=500)


def _run(session: Session, args: ListOrgsInput) -> Any:
    return session.atlas.get(
        "/orgs",
        params={
            "pageNum": args.page_num,
            "itemsPerPage": args.items_per_page,
        },
    )


list_orgs = Tool(
    name="list-orgs",
    operation_type="read",
    input_model=ListOrgsInput,
    fn=_run,
)
