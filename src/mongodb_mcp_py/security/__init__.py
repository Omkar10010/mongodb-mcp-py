"""Cross-cutting security helpers (AC-S03, AC-S06)."""

from mongodb_mcp_py.security.untrusted_data import wrap_untrusted_data

__all__ = ["wrap_untrusted_data"]
