"""``list-collections`` — read-only metadata tool.

Returns the names of collections in a named database. ``operation_type``
is ``metadata`` (AC-S02). Single argument: the database name.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class ListCollectionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)


def _run(session: Session, args: ListCollectionsInput) -> list[str]:
    return session.mongo[args.database].list_collection_names()


list_collections = Tool(
    name="list-collections",
    operation_type="metadata",
    input_model=ListCollectionsInput,
    fn=_run,
)
