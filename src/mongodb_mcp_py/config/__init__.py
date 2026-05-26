"""Configuration and settings.

Everything is env-driven via pydantic-settings (AC-S01: secrets never on disk
under our control). The X.509 connection-string validator lives in
``connection_string`` and is the gating check for AC-C2.
"""

from mongodb_mcp_py.config.settings import Settings, SettingsError

__all__ = ["Settings", "SettingsError"]
