"""FastMCP transport bridge (Phase 7).

Wraps our :class:`Tool` instances as FastMCP-introspectable callables and
registers them with a :class:`fastmcp.FastMCP` server. The function-signature
trick is what makes FastMCP derive the right MCP-side JSON schema for each
tool without us hand-writing one — Pydantic's ``model_fields`` already has
the type info; we translate it into ``inspect.Parameter`` objects FastMCP
introspects.

Per-call lifecycle (AC-S10): every tool invocation opens a fresh Session
via :meth:`Session.from_settings`, runs through :func:`run_tool` (so the
AC-S08 span + log envelope and AC-S03 untrusted-data wrapping both fire),
and disposes the Session on exit. Two concurrent MCP requests therefore
get isolated MongoClient lifecycles, request_ids, and SecretRegistries.

OAuth/JWKS wiring lands in Slice 2; this slice serves stdio without auth.
"""

from __future__ import annotations

import inspect
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth import AccessToken
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.tools.base import Tool as FastMCPTool
from fastmcp.utilities.authorization import AuthCheck, require_scopes
from pydantic import BaseModel
from pydantic.fields import PydanticUndefined

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.logging.metrics import record_auth_failure
from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import ToolRegistry, run_tool
from mongodb_mcp_py.tools._tool import Tool


class _CountingJWTVerifier(JWTVerifier):
    """JWTVerifier subclass that increments the AC-O4 auth-failure counter.

    ``verify_token`` returns ``None`` whenever the token is rejected
    (bad signature, expired, audience mismatch, etc.) — we don't try to
    distinguish which reason here. The structured-logging side already
    captures the "why" via the parent class; the metric is for "is the
    server suddenly seeing a wall of 401s?" alerting.
    """

    async def verify_token(self, token: str) -> AccessToken | None:
        result = await super().verify_token(token)
        if result is None:
            record_auth_failure()
        return result


def _params_from_input_model(
    input_model: type[BaseModel],
) -> list[inspect.Parameter]:
    """Translate Pydantic v2 model fields into ``inspect.Parameter`` list.

    Required fields get ``Parameter.empty`` as default; optional fields
    carry their declared default (or a fresh call of ``default_factory``
    if that's what the model uses).
    """
    parameters: list[inspect.Parameter] = []
    for name, field in input_model.model_fields.items():
        annotation: Any = field.annotation if field.annotation is not None else Any
        if field.is_required():
            default: Any = inspect.Parameter.empty
        elif field.default is not PydanticUndefined:
            default = field.default
        elif field.default_factory is not None:
            default = field.default_factory()
        else:
            default = inspect.Parameter.empty
        parameters.append(
            inspect.Parameter(
                name,
                kind=inspect.Parameter.KEYWORD_ONLY,
                default=default,
                annotation=annotation,
            )
        )
    return parameters


def _build_callable(
    our_tool: Tool, settings: Settings, registry: ToolRegistry,
) -> Any:
    """Wrap one :class:`Tool` as a FastMCP-introspectable callable.

    Returns a sync function whose declared signature mirrors the tool's
    Pydantic input model. FastMCP will pick that up and produce a faithful
    MCP-side JSON schema for the tool's inputs.

    Both ``__signature__`` and ``__annotations__`` are populated:
    ``inspect.signature`` reads ``__signature__``, but
    ``typing.get_type_hints`` (which Pydantic / FastMCP use to build the
    JSON schema) reads ``__annotations__`` directly. Setting only one is
    a quiet way to make FastMCP fail with a ``KeyError`` on the first
    field name.
    """
    parameters = _params_from_input_model(our_tool.input_model)
    signature = inspect.Signature(
        parameters=parameters, return_annotation=str,
    )
    annotations: dict[str, Any] = {
        p.name: p.annotation
        for p in parameters
        if p.annotation is not inspect.Parameter.empty
    }
    annotations["return"] = str

    def _call(**kwargs: Any) -> str:
        with Session.from_settings(settings) as session:
            return run_tool(
                registry=registry,
                session=session,
                tool_name=our_tool.name,
                args=kwargs,
            )

    # Python identifiers can't include '-', and FastMCP reads __name__ as a
    # fallback if no explicit name is passed. We pass an explicit MCP-side
    # name via from_function below, so the underscore form is only seen by
    # Python internals (tracebacks, repr).
    _call.__name__ = our_tool.name.replace("-", "_")
    _call.__doc__ = (
        our_tool.input_model.__doc__ or f"MCP tool: {our_tool.name}"
    )
    _call.__signature__ = signature  # type: ignore[attr-defined]
    _call.__annotations__ = annotations
    return _call


def _build_oauth_provider(settings: Settings) -> JWTVerifier | None:
    """Build the JWT auth provider from Settings, or None if OAuth isn't
    configured.

    JWKS URL convention: ``{issuer}/.well-known/jwks.json``. This is the
    standard OIDC location (Auth0, Azure AD, Keycloak, Okta all serve
    JWKS at that path). If your IdP uses a different path, point the
    issuer at the parent that does — JWTVerifier caches keys internally
    so the path only matters during the JWKS fetch.
    """
    if not settings.oauth_issuer or not settings.oauth_audience:
        return None
    issuer = settings.oauth_issuer.rstrip("/")
    return _CountingJWTVerifier(
        jwks_uri=f"{issuer}/.well-known/jwks.json",
        issuer=issuer,
        audience=settings.oauth_audience,
        algorithm="RS256",
    )


def _parse_scopes(comma_separated: str) -> list[str]:
    """Comma-separated → list, ignoring whitespace and empties."""
    return [s.strip() for s in comma_separated.split(",") if s.strip()]


def _build_auth_check_for_operation_type(
    operation_type: str, settings: Settings,
) -> AuthCheck | None:
    """Per-tool authorization check based on operation_type → required scopes.

    Mapping is fixed: ``read`` consumes ``oauth_required_scopes_read``,
    ``metadata`` consumes ``oauth_required_scopes_metadata``. Unknown
    operation_types (which the registry already rejects) get no check.
    """
    if operation_type == "read":
        scopes = _parse_scopes(settings.oauth_required_scopes_read)
    elif operation_type == "metadata":
        scopes = _parse_scopes(settings.oauth_required_scopes_metadata)
    else:
        return None
    if not scopes:
        return None
    return require_scopes(*scopes)


def build_fastmcp_server(
    settings: Settings,
    registry: ToolRegistry,
    *,
    name: str = "mongodb-mcp-py",
) -> FastMCP:
    """Build a FastMCP server with every tool from ``registry`` wired up.

    OAuth is wired in if Settings has ``oauth_issuer`` and ``oauth_audience``
    set (Settings already gates HTTP-on-non-loopback to require both).
    Per-tool scope checks (``mcp:read`` / ``mcp:metadata``) attach only
    when OAuth is in play — otherwise the no-auth dev path (stdio without
    a configured issuer) would fail every tool call on a missing token.

    Operational HTTP routes (``/healthz``, ``/readyz``, ``/metrics``) get
    attached regardless of transport. Stdio just ignores them; HTTP
    serves them under the same Starlette app as ``/mcp``.
    """
    # Local import to avoid a circular dependency: operational imports
    # ``Session`` which transitively imports this module's bridge target.
    from mongodb_mcp_py.transport.operational import add_operational_routes

    oauth_provider = _build_oauth_provider(settings)
    server: FastMCP = FastMCP(name, auth=oauth_provider)
    for our_tool in registry:
        callable_fn = _build_callable(our_tool, settings, registry)
        auth_check = (
            _build_auth_check_for_operation_type(our_tool.operation_type, settings)
            if oauth_provider is not None
            else None
        )
        mcp_tool = FastMCPTool.from_function(
            callable_fn, name=our_tool.name, auth=auth_check,
        )
        server.add_tool(mcp_tool)
    add_operational_routes(server, settings)
    return server
