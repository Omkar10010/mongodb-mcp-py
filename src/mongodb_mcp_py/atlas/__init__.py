"""MongoDB Atlas API client and read tools (Phase 6)."""

from mongodb_mcp_py.atlas.client import (
    AtlasAuthError,
    AtlasClient,
    AtlasClientError,
    AtlasNotFoundError,
    AtlasServerError,
)

__all__ = [
    "AtlasAuthError",
    "AtlasClient",
    "AtlasClientError",
    "AtlasNotFoundError",
    "AtlasServerError",
]
