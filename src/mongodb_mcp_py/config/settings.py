"""Application settings, loaded from environment variables.

All configuration lives here. Loading the ``Settings`` object is what enforces:

  * AC-C2  — X.509-only connection string contract.
  * AC-S07 — HTTP transport on a non-loopback host requires OAUTH_ISSUER.
  * AC-S01 — secrets are typed as ``SecretStr`` so accidental ``str(settings)``
             prints ``**********`` instead of the value. The redactor in
             ``mongodb_mcp_py.logging`` is the second line of defense.

If you add a setting, prefer ``SecretStr`` for anything that names a credential
even if technically it might also be a non-secret. Defense in depth wins.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from mongodb_mcp_py.config.connection_string import (
    X509ValidationError,
    validate_x509_connection_string,
)


class SettingsError(RuntimeError):
    """Raised when settings cannot be assembled. Wraps Pydantic and our own errors."""


# Loopback hosts that DON'T require OAuth — only local dev / health probes.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Settings(BaseSettings):
    """Strongly-typed application settings.

    Every field maps to an env var prefixed ``MDB_MCP_``; unprefixed fields
    follow standard env naming (``OTEL_*``).
    """

    model_config = SettingsConfigDict(
        env_prefix="MDB_MCP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",  # AC-S05: reject unknown fields rather than silently passing them
        frozen=True,     # AC-S10: per-request scoping; settings never mutate post-load
        case_sensitive=False,
        secrets_dir=None,  # we don't read /run/secrets — secrets come via env only
    )

    # ------------------------------------------------------------------ #
    # Connection
    # ------------------------------------------------------------------ #
    connection_string: SecretStr = Field(
        ...,
        description="MongoDB X.509 connection string. Validated at load time.",
    )

    # ------------------------------------------------------------------ #
    # Transport
    # ------------------------------------------------------------------ #
    transport: Literal["stdio", "http"] = Field(
        default="stdio",
        description="MCP transport. 'http' enables Streamable HTTP + OAuth.",
    )
    http_host: str = Field(default="127.0.0.1")
    http_port: int = Field(default=8080, ge=1, le=65535)

    # ------------------------------------------------------------------ #
    # OAuth / OIDC (AC-S07)
    # ------------------------------------------------------------------ #
    oauth_issuer: str | None = Field(default=None, description="OIDC issuer URL")
    oauth_audience: str | None = Field(default=None, description="Expected `aud` claim")
    oauth_required_scopes_read: str = Field(default="mcp:read")
    oauth_required_scopes_metadata: str = Field(default="mcp:metadata")

    # ------------------------------------------------------------------ #
    # Atlas API (optional)
    # ------------------------------------------------------------------ #
    atlas_client_id: str | None = Field(default=None)
    atlas_client_secret: SecretStr | None = Field(default=None)

    # ------------------------------------------------------------------ #
    # Query safety (AC-S05)
    # ------------------------------------------------------------------ #
    max_time_ms: int = Field(default=10_000, ge=100, le=300_000)
    max_documents_per_query: int = Field(default=1_000, ge=1, le=100_000)
    max_response_bytes: int = Field(default=1_048_576, ge=1024)

    # ------------------------------------------------------------------ #
    # Telemetry (AC-S08)
    # ------------------------------------------------------------------ #
    log_level: Literal["debug", "info", "warning", "error"] = Field(default="info")

    # ====================================================================
    # Validators
    # ====================================================================
    @field_validator("connection_string")
    @classmethod
    def _validate_x509(cls, value: SecretStr) -> SecretStr:
        """Enforce AC-C2 at load time. We MUST fail before any tool runs."""
        try:
            validate_x509_connection_string(value.get_secret_value())
        except X509ValidationError as exc:
            # Wrap as a Pydantic-compatible ValueError so the surrounding
            # ValidationError carries the message; the SettingsError shim
            # in __init__ flattens this for the operator.
            raise ValueError(str(exc)) from exc
        return value

    @model_validator(mode="after")
    def _validate_oauth_required_for_remote_http(self) -> Settings:
        """AC-S07: HTTP on a non-loopback host MUST have an OAuth issuer."""
        if self.transport == "http" and self.http_host not in _LOOPBACK_HOSTS:
            if not self.oauth_issuer or not self.oauth_audience:
                raise ValueError(
                    f"HTTP transport on non-loopback host '{self.http_host}' "
                    "requires both MDB_MCP_OAUTH_ISSUER and MDB_MCP_OAUTH_AUDIENCE"
                )
        return self

    def __init__(self, **data: object) -> None:
        # We wrap pydantic's ValidationError so callers get a single, clean
        # SettingsError rather than having to know about Pydantic internals.
        # This also means our __main__ doesn't need to import pydantic.
        try:
            super().__init__(**data)
        except ValidationError as exc:
            raise SettingsError(str(exc)) from exc
