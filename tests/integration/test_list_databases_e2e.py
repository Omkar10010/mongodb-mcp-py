"""End-to-end list-databases against a testcontainers MongoDB (AC-F1, AC-S08).

The unit version of this tool's tests stubs MongoClient. These tests run the
full path:

  * a real Mongo container is started via testcontainers;
  * Session is constructed via the explicit ``connection_string=`` path
    (bypassing the X.509 gate, which the production Settings still enforces);
  * the registered ``list-databases`` tool runs through ``run_tool``;
  * the redaction test additionally captures stdout and asserts the
    connection URL never appears in any emitted log line.

Skipped when Docker isn't available (see tests/integration/conftest.py).
"""

from __future__ import annotations

from typing import Any

import pytest
import structlog
from pymongo import MongoClient

from mongodb_mcp_py.logging.setup import configure_logging
from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import ToolRegistry, run_tool
from mongodb_mcp_py.tools.list_databases import list_databases

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
def registry() -> ToolRegistry:
    """Fresh registry with list-databases registered."""
    r = ToolRegistry()
    r.register(list_databases)
    return r


def test_list_databases_returns_default_db_names(
    mongo_container: Any, registry: ToolRegistry,
) -> None:
    """A vanilla Mongo standalone always has ``admin`` visible."""
    url = mongo_container.get_connection_url()
    client = MongoClient(url)
    try:
        with Session(
            connection_string=url,
            mongo_client=client,
            request_id="e2e-list-1",
        ) as session:
            output = run_tool(
                registry=registry,
                session=session,
                tool_name="list-databases",
            )
        assert isinstance(output, str)
        # Wrapped via wrap_untrusted_data + JSON-encoded list of DB names.
        assert '"admin"' in output
    finally:
        client.close()


def test_redaction_on_real_tool_call(
    mongo_container: Any,
    registry: ToolRegistry,
    capsys: pytest.CaptureFixture[str],
    reset_secret_registry: None,
) -> None:
    """The connection URL must never appear in logs emitted inside the session.

    Emits an explicit log line containing the URL (worst case) and runs the
    tool (which may itself log via the runner + stdlib pymongo). After the
    session exits we grep all captured stderr (where logs now go) for the URL.
    """
    configure_logging(level="debug")
    url = mongo_container.get_connection_url()
    client = MongoClient(url)
    try:
        with Session(
            connection_string=url,
            mongo_client=client,
            request_id="e2e-redact-1",
        ) as session:
            structlog.get_logger("redaction.smoke").info(
                "connecting", uri=url,
            )
            run_tool(
                registry=registry,
                session=session,
                tool_name="list-databases",
            )
        captured = capsys.readouterr().err
        assert url not in captured, (
            f"Connection URL leaked into log output: {captured!r}"
        )
        # And the explicit log line should have been written and redacted.
        assert "***REDACTED***" in captured
    finally:
        client.close()
