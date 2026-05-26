"""Operational HTTP endpoints (AC-O3, AC-O4).

Mounted on the FastMCP HTTP transport as custom routes. They live OUTSIDE
the ``/mcp`` JSON-RPC path so kubelet/Prometheus/load balancers can hit
them without needing an MCP client.

  * ``GET /healthz`` — process is alive. Doesn't touch any dependency;
    intentionally trivial so kubelet's liveness probe doesn't cascade into
    a restart loop when Mongo is the actual problem.

  * ``GET /readyz`` — dependencies reachable. Opens a fresh ``Session``,
    pings Mongo's ``admin`` database, returns 200 with ``{"status":
    "ready"}`` on success or 503 with the error class on failure. Run from
    a worker thread via ``asyncio.to_thread`` so the event loop doesn't
    block during the (sync) PyMongo call.

  * ``GET /metrics`` — Prometheus text format from
    :func:`logging.metrics.render_metrics`. The tool-latency histogram
    and auth-failure counter both surface here (AC-O4).
"""

from __future__ import annotations

import asyncio

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.logging.metrics import render_metrics
from mongodb_mcp_py.session import Session


def add_operational_routes(server: FastMCP, settings: Settings) -> None:
    """Attach /healthz, /readyz, /metrics to ``server`` (Phase 9)."""

    @server.custom_route("/healthz", methods=["GET"], include_in_schema=False)
    async def healthz(_request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    @server.custom_route("/readyz", methods=["GET"], include_in_schema=False)
    async def readyz(_request: Request) -> Response:
        def _ping() -> None:
            # Open a short-lived Session so the ping reuses all the
            # connection-string and X.509 plumbing instead of forking a
            # parallel happy path.
            with Session.from_settings(settings) as session:
                session.mongo.admin.command("ping")

        try:
            await asyncio.to_thread(_ping)
        except Exception as exc:  # noqa: BLE001 — any ping failure means not ready
            return JSONResponse(
                {"status": "not_ready", "error_class": type(exc).__name__},
                status_code=503,
            )
        return JSONResponse({"status": "ready"})

    @server.custom_route("/metrics", methods=["GET"], include_in_schema=False)
    async def metrics(_request: Request) -> Response:
        body, content_type = render_metrics()
        return Response(content=body, media_type=content_type)
