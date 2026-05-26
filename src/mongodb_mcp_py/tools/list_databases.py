"""``list-databases`` — read-only metadata tool.

Returns the names of databases visible to the connected MongoDB role. This is
the Phase 4 vertical slice: the first tool that goes from MCP-side input
schema, through Session + MongoClient, back through the untrusted-data
wrapper to the caller.

Operation type is ``metadata`` (AC-S02 allowed). No input arguments are
accepted; ``extra='forbid'`` rejects any kwargs to keep the contract explicit
(AC-F2, AC-S05).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class ListDatabasesInput(BaseModel):
    """No input arguments. Any extra kwarg is rejected."""

    model_config = ConfigDict(extra="forbid")


def _run(session: Session, _args: ListDatabasesInput) -> list[str]:
    """Return the names of databases the connected role can see."""
    return session.mongo.list_database_names()


list_databases = Tool(
    name="list-databases",
    operation_type="metadata",
    input_model=ListDatabasesInput,
    fn=_run,
)
