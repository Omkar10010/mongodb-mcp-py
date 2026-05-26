"""``get-cluster`` — Atlas read tool.

Returns details for a single cluster by name. ``cluster_name`` is
user-defined at cluster creation; Atlas requires alphanumeric + hyphen
+ underscore, starting with alphanumeric, up to 64 chars.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool

_ATLAS_ID = r"^[a-f0-9]{24}$"
_CLUSTER_NAME = r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$"


class GetClusterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str = Field(..., pattern=_ATLAS_ID)
    cluster_name: str = Field(..., pattern=_CLUSTER_NAME)


def _run(session: Session, args: GetClusterInput) -> Any:
    return session.atlas.get(
        f"/groups/{args.group_id}/clusters/{args.cluster_name}",
    )


get_cluster = Tool(
    name="get-cluster",
    operation_type="read",
    input_model=GetClusterInput,
    fn=_run,
)
