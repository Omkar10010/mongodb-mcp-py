"""Secret redaction (AC-S01).

The ``SecretRegistry`` collects literal secret values at startup. The
``SecretRedactor`` is a structlog processor that walks every event dict and
replaces any registered secret value with ``"***REDACTED***"`` — even when it
appears inside a string, a list, or a nested dict.

Design notes
------------
* Registration is **append-only**. Removing a secret would create a TOCTOU
  hole where a log line emitted between removal and re-add would leak.
* We redact by *substring match*, not equality, because connection strings
  often appear interpolated inside longer messages (e.g. ``"connecting to
  mongodb+srv://..."``).
* Very short values (< 8 chars) are NOT registered, to avoid pathological
  redaction of common substrings. Callers must trim or skip such values.
* The redactor is the SECOND line of defense. The first is ``SecretStr``
  in settings, plus never passing raw values to log calls.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

REDACTED: Final[str] = "***REDACTED***"
_MIN_SECRET_LEN: Final[int] = 8


class SecretRegistry:
    """Append-only set of secret strings to redact.

    Thread-safe. Constructed once per process and shared by the redactor.
    """

    def __init__(self) -> None:
        self._secrets: set[str] = set()
        self._lock = threading.Lock()

    def register(self, secret: str | None) -> None:
        """Add ``secret`` to the redaction set. No-op for None/empty/too-short."""
        if not secret or len(secret) < _MIN_SECRET_LEN:
            return
        with self._lock:
            self._secrets.add(secret)

    def snapshot(self) -> tuple[str, ...]:
        """Return the current set as an immutable tuple (sorted longest-first).

        Sort order matters: if a secret is a substring of another, we want
        to redact the longer one first so its leftover doesn't get partially
        replaced.
        """
        with self._lock:
            return tuple(sorted(self._secrets, key=len, reverse=True))


_CURRENT_SESSION_REGISTRY: ContextVar[SecretRegistry | None] = ContextVar(
    "mongodb_mcp_py.current_session_registry", default=None
)


@contextmanager
def bind_session_registry(registry: SecretRegistry) -> Iterator[None]:
    """Bind ``registry`` as the active per-session registry for this context.

    The redactor reads this contextvar at log time and unions its snapshot with
    the global registry's. This is what makes AC-S10 isolation real: two
    concurrent sessions, each with its own connection string, get distinct
    redaction sets because contextvars are coroutine/thread-local.
    """
    token = _CURRENT_SESSION_REGISTRY.set(registry)
    try:
        yield
    finally:
        _CURRENT_SESSION_REGISTRY.reset(token)


class SecretRedactor:
    """structlog processor that walks an event dict and redacts secret values.

    Sources its redaction set from two registries:
      * the global registry passed at construction (process-wide secrets, e.g.
        the connection string loaded from settings at startup);
      * the per-session registry bound via :func:`bind_session_registry`
        (per-request secrets such as OAuth tokens) if one is active.

    Both are read at every log call, so a session that registers a secret
    mid-flight starts redacting it on the next log line.
    """

    def __init__(self, registry: SecretRegistry) -> None:
        self._registry = registry

    def __call__(
        self,
        _logger: Any,
        _method_name: str,
        event_dict: dict[str, Any],
    ) -> dict[str, Any]:
        global_secrets = self._registry.snapshot()
        session_registry = _CURRENT_SESSION_REGISTRY.get()
        session_secrets = (
            session_registry.snapshot() if session_registry is not None else ()
        )
        if not global_secrets and not session_secrets:
            return event_dict
        # Re-sort the union longest-first. Snapshot already sorts each registry
        # but unioning them needs a fresh pass so a long session-specific value
        # is replaced before a shorter global one it might contain.
        all_secrets = tuple(
            sorted(set(global_secrets) | set(session_secrets), key=len, reverse=True)
        )
        return _scrub(event_dict, all_secrets)  # type: ignore[return-value]


def _scrub(value: Any, secrets: tuple[str, ...]) -> Any:
    """Recursively replace any secret substring inside ``value``."""
    if isinstance(value, str):
        out = value
        for secret in secrets:
            if secret in out:
                out = out.replace(secret, REDACTED)
        return out
    if isinstance(value, dict):
        return {k: _scrub(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v, secrets) for v in value]
    if isinstance(value, tuple):
        return tuple(_scrub(v, secrets) for v in value)
    # Numbers, bools, None, custom objects: leave alone. str(obj) elsewhere
    # is a separate concern — callers should not log raw objects that might
    # contain secrets in their repr.
    return value


# Process-global registry. We intentionally expose this as a singleton because
# structlog processors are configured once and need to share state with the
# settings loader that registers the connection-string value at startup.
_GLOBAL_REGISTRY = SecretRegistry()


def get_global_registry() -> SecretRegistry:
    """Return the process-wide secret registry."""
    return _GLOBAL_REGISTRY
