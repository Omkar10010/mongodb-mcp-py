"""Unit tests for the 8 Atlas read tools (Phase 6 slice 2).

Each test uses respx to intercept the httpx exchange (OAuth token + the
specific Atlas endpoint) so we can assert on the wire-level URL and query
params without touching the real Atlas API.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import respx
from httpx import Response
from pydantic import ValidationError

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import Tool, ToolRegistry
from mongodb_mcp_py.tools.atlas_get_cluster import GetClusterInput, get_cluster
from mongodb_mcp_py.tools.atlas_list_access_list import (
    ListAccessListInput,
    list_access_list,
)
from mongodb_mcp_py.tools.atlas_list_alerts import ListAlertsInput, list_alerts
from mongodb_mcp_py.tools.atlas_list_clusters import (
    ListClustersInput,
    list_clusters,
)
from mongodb_mcp_py.tools.atlas_list_db_users import (
    ListDbUsersInput,
    list_db_users,
)
from mongodb_mcp_py.tools.atlas_list_orgs import ListOrgsInput, list_orgs
from mongodb_mcp_py.tools.atlas_list_projects import (
    ListProjectsInput,
    list_projects,
)
from mongodb_mcp_py.tools.atlas_performance_advisor import (
    PerformanceAdvisorInput,
    performance_advisor,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


TOKEN_URL = "https://cloud.mongodb.com/api/oauth/token"
API_PREFIX = "https://cloud.mongodb.com/api/atlas/v2"
ORG_ID = "abcdef0123456789abcdef01"
GROUP_ID = "fedcba9876543210fedcba98"


def _stub_token() -> None:
    respx.post(TOKEN_URL).mock(
        return_value=Response(
            200, json={"access_token": "tk", "expires_in": 3600},
        )
    )


@pytest.fixture
def session() -> Iterator[Session]:
    s = Session(
        connection_string="mongodb://test:27017",
        atlas_client_id="cid",
        atlas_client_secret="csecret_long_enough_to_register",
    )
    s.__enter__()
    try:
        yield s
    finally:
        s.__exit__(None, None, None)


# --------------------------------------------------------------------------- #
# Tool metadata + registry smoke
# --------------------------------------------------------------------------- #
_ALL_TOOLS = [
    (list_orgs, "list-orgs", ListOrgsInput),
    (list_projects, "list-projects", ListProjectsInput),
    (list_clusters, "list-clusters", ListClustersInput),
    (get_cluster, "get-cluster", GetClusterInput),
    (list_alerts, "list-alerts", ListAlertsInput),
    (list_db_users, "list-db-users", ListDbUsersInput),
    (list_access_list, "list-access-list", ListAccessListInput),
    (performance_advisor, "performance-advisor", PerformanceAdvisorInput),
]


@pytest.mark.parametrize(("tool", "name", "input_model"), _ALL_TOOLS)
def test_tool_metadata(tool: Tool, name: str, input_model: type) -> None:
    assert isinstance(tool, Tool)
    assert tool.name == name
    assert tool.operation_type == "read"
    assert tool.input_model is input_model


def test_all_atlas_tools_register() -> None:
    registry = ToolRegistry()
    for tool, _, _ in _ALL_TOOLS:
        registry.register(tool)
    assert len(registry) == 8


# --------------------------------------------------------------------------- #
# Input validation (a representative sample)
# --------------------------------------------------------------------------- #
class TestInputValidation:
    def test_list_orgs_rejects_extra_kwarg(self) -> None:
        with pytest.raises(ValidationError):
            ListOrgsInput.model_validate({"extra": "x"})

    def test_list_orgs_rejects_invalid_pagination(self) -> None:
        with pytest.raises(ValidationError):
            ListOrgsInput.model_validate({"page_num": 0})
        with pytest.raises(ValidationError):
            ListOrgsInput.model_validate({"items_per_page": 501})

    def test_atlas_id_pattern_rejects_non_hex(self) -> None:
        with pytest.raises(ValidationError):
            ListProjectsInput.model_validate({"org_id": "not-a-real-id"})
        with pytest.raises(ValidationError):
            ListProjectsInput.model_validate({"org_id": "../path/injection"})

    def test_atlas_id_pattern_accepts_24_hex(self) -> None:
        m = ListProjectsInput.model_validate({"org_id": ORG_ID})
        assert m.org_id == ORG_ID

    def test_cluster_name_pattern_rejects_special_chars(self) -> None:
        with pytest.raises(ValidationError):
            GetClusterInput.model_validate(
                {"group_id": GROUP_ID, "cluster_name": "../etc/passwd"}
            )
        with pytest.raises(ValidationError):
            GetClusterInput.model_validate(
                {"group_id": GROUP_ID, "cluster_name": "has spaces"}
            )

    def test_cluster_name_pattern_accepts_typical_names(self) -> None:
        for name in ("Cluster0", "my-prod-cluster", "abc_123"):
            GetClusterInput.model_validate(
                {"group_id": GROUP_ID, "cluster_name": name}
            )

    def test_alerts_status_must_be_enum(self) -> None:
        ListAlertsInput.model_validate(
            {"group_id": GROUP_ID, "status": "OPEN"}
        )
        with pytest.raises(ValidationError):
            ListAlertsInput.model_validate(
                {"group_id": GROUP_ID, "status": "PENDING"}
            )

    def test_performance_advisor_rejects_bad_process_id(self) -> None:
        with pytest.raises(ValidationError):
            PerformanceAdvisorInput.model_validate(
                {"group_id": GROUP_ID, "process_id": "no-port-here"}
            )
        with pytest.raises(ValidationError):
            PerformanceAdvisorInput.model_validate(
                {
                    "group_id": GROUP_ID,
                    "process_id": "../etc/passwd:27017",
                }
            )

    def test_performance_advisor_accepts_host_port(self) -> None:
        PerformanceAdvisorInput.model_validate(
            {
                "group_id": GROUP_ID,
                "process_id": "shard-00-00.abc.mongodb.net:27017",
            }
        )


# --------------------------------------------------------------------------- #
# Wire-level call shape via respx
# --------------------------------------------------------------------------- #
def _api_call(path_substring: str) -> Any:
    """Return the first respx call whose URL contains the substring."""
    matches = [
        c for c in respx.calls if path_substring in str(c.request.url)
    ]
    assert matches, (
        f"no API call for {path_substring!r}; "
        f"got {[str(c.request.url) for c in respx.calls]}"
    )
    return matches[0]


class TestAtlasCallShape:
    @respx.mock
    def test_list_orgs_hits_orgs_with_pagination(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(f"{API_PREFIX}/orgs").mock(
            return_value=Response(200, json={"results": []})
        )
        list_orgs(session, page_num=2, items_per_page=50)
        call = _api_call("/orgs")
        assert "pageNum=2" in str(call.request.url)
        assert "itemsPerPage=50" in str(call.request.url)

    @respx.mock
    def test_list_projects_uses_org_id_in_path(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(f"{API_PREFIX}/orgs/{ORG_ID}/groups").mock(
            return_value=Response(200, json={"results": []})
        )
        list_projects(session, org_id=ORG_ID)
        call = _api_call(f"/orgs/{ORG_ID}/groups")
        assert f"/orgs/{ORG_ID}/groups" in str(call.request.url)

    @respx.mock
    def test_list_clusters_uses_group_id_in_path(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(f"{API_PREFIX}/groups/{GROUP_ID}/clusters").mock(
            return_value=Response(200, json={"results": []})
        )
        list_clusters(session, group_id=GROUP_ID)
        _api_call(f"/groups/{GROUP_ID}/clusters")

    @respx.mock
    def test_get_cluster_uses_group_id_and_cluster_name(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(
            f"{API_PREFIX}/groups/{GROUP_ID}/clusters/MyCluster"
        ).mock(return_value=Response(200, json={"name": "MyCluster"}))
        result = get_cluster(
            session, group_id=GROUP_ID, cluster_name="MyCluster",
        )
        assert result == {"name": "MyCluster"}

    @respx.mock
    def test_list_alerts_passes_status_filter_when_set(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(f"{API_PREFIX}/groups/{GROUP_ID}/alerts").mock(
            return_value=Response(200, json={"results": []})
        )
        list_alerts(session, group_id=GROUP_ID, status="OPEN")
        call = _api_call("/alerts")
        assert "status=OPEN" in str(call.request.url)

    @respx.mock
    def test_list_alerts_omits_status_when_unset(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(f"{API_PREFIX}/groups/{GROUP_ID}/alerts").mock(
            return_value=Response(200, json={"results": []})
        )
        list_alerts(session, group_id=GROUP_ID)
        call = _api_call("/alerts")
        assert "status=" not in str(call.request.url)

    @respx.mock
    def test_list_db_users_hits_database_users_endpoint(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(
            f"{API_PREFIX}/groups/{GROUP_ID}/databaseUsers"
        ).mock(return_value=Response(200, json={"results": []}))
        list_db_users(session, group_id=GROUP_ID)
        _api_call("/databaseUsers")

    @respx.mock
    def test_list_access_list_hits_access_list_endpoint(
        self, session: Session,
    ) -> None:
        _stub_token()
        respx.get(f"{API_PREFIX}/groups/{GROUP_ID}/accessList").mock(
            return_value=Response(200, json={"results": []})
        )
        list_access_list(session, group_id=GROUP_ID)
        _api_call("/accessList")

    @respx.mock
    def test_performance_advisor_builds_suggested_indexes_url(
        self, session: Session,
    ) -> None:
        _stub_token()
        process_id = "shard-00-00.abc.mongodb.net:27017"
        respx.get(
            f"{API_PREFIX}/groups/{GROUP_ID}/processes/{process_id}"
            f"/performanceAdvisor/suggestedIndexes"
        ).mock(return_value=Response(200, json={"suggestions": []}))
        performance_advisor(
            session,
            group_id=GROUP_ID,
            process_id=process_id,
            namespaces=["app.users", "app.orders"],
            since=1700000000000,
        )
        call = _api_call("/performanceAdvisor/suggestedIndexes")
        assert "namespaces=app.users%2Capp.orders" in str(call.request.url)
        assert "since=1700000000000" in str(call.request.url)

    @respx.mock
    def test_performance_advisor_omits_optional_params_when_unset(
        self, session: Session,
    ) -> None:
        _stub_token()
        process_id = "shard-00-00.abc.mongodb.net:27017"
        respx.get(
            f"{API_PREFIX}/groups/{GROUP_ID}/processes/{process_id}"
            f"/performanceAdvisor/suggestedIndexes"
        ).mock(return_value=Response(200, json={}))
        performance_advisor(
            session, group_id=GROUP_ID, process_id=process_id,
        )
        call = _api_call("/performanceAdvisor/suggestedIndexes")
        assert "namespaces" not in str(call.request.url)
        assert "since" not in str(call.request.url)
