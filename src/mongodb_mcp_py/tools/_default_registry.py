"""Default tool registry — every tool the server ships with.

Imported by ``__main__`` at startup to wire the full set of read/metadata
tools into the FastMCP transport bridge. Each tool registers through the
:class:`ToolRegistry` guard, which is what enforces AC-S02 + AC-C1 at the
runtime boundary.

The list is hand-curated rather than auto-discovered so a developer can't
silently land a new tool without it appearing here — adding to this list
is a deliberate code change that surfaces in code review.
"""

from __future__ import annotations

from mongodb_mcp_py.tools._registry import ToolRegistry
from mongodb_mcp_py.tools._tool import Tool
from mongodb_mcp_py.tools.aggregate import aggregate
from mongodb_mcp_py.tools.atlas_get_cluster import get_cluster
from mongodb_mcp_py.tools.atlas_list_access_list import list_access_list
from mongodb_mcp_py.tools.atlas_list_alerts import list_alerts
from mongodb_mcp_py.tools.atlas_list_clusters import list_clusters
from mongodb_mcp_py.tools.atlas_list_db_users import list_db_users
from mongodb_mcp_py.tools.atlas_list_orgs import list_orgs
from mongodb_mcp_py.tools.atlas_list_projects import list_projects
from mongodb_mcp_py.tools.atlas_performance_advisor import performance_advisor
from mongodb_mcp_py.tools.collection_indexes import collection_indexes
from mongodb_mcp_py.tools.collection_schema import collection_schema
from mongodb_mcp_py.tools.count import count
from mongodb_mcp_py.tools.db_stats import db_stats
from mongodb_mcp_py.tools.explain import explain
from mongodb_mcp_py.tools.find import find
from mongodb_mcp_py.tools.list_collections import list_collections
from mongodb_mcp_py.tools.list_databases import list_databases

_ALL_TOOLS: tuple[Tool, ...] = (
    # Mongo metadata + read tools (Phases 4-5).
    list_databases,
    list_collections,
    collection_indexes,
    collection_schema,
    db_stats,
    count,
    explain,
    find,
    aggregate,
    # Atlas read tools (Phase 6).
    list_orgs,
    list_projects,
    list_clusters,
    get_cluster,
    list_alerts,
    list_db_users,
    list_access_list,
    performance_advisor,
)


def build_default_registry() -> ToolRegistry:
    """Construct a fresh :class:`ToolRegistry` with every shipped tool."""
    registry = ToolRegistry()
    for tool in _ALL_TOOLS:
        registry.register(tool)
    return registry
