"""``count`` — read-only tool.

Returns the number of documents in a collection that match a filter. Uses
``count_documents`` (not the deprecated ``count``), capped by
``session.max_time_ms`` so a missing index can't peg the server (AC-S05).

Filter defaults to ``{}`` (count all documents in the collection). The
filter itself isn't validated beyond being a JSON object — Mongo's role
permissions are what gate dangerous operators like ``$where``.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class CountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)
    collection: str = Field(..., min_length=1, max_length=128)
    filter: dict[str, Any] = Field(default_factory=dict)


def _run(session: Session, args: CountInput) -> int:
    coll = session.mongo[args.database][args.collection]
    return coll.count_documents(args.filter, maxTimeMS=session.max_time_ms)


count = Tool(
    name="count",
    operation_type="read",
    input_model=CountInput,
    fn=_run,
)
