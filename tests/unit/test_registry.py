"""Tool registration guard tests (AC-S02, AC-C1 runtime, Phase 3).

The guard is the runtime half of AC-C1; the CI grep gate
(``scripts/check_no_destructive.sh``) is the static half. Either alone catches
most regressions; together they catch all of them.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from mongodb_mcp_py.tools._registry import (
    ALLOWED_OPERATION_TYPES,
    FORBIDDEN_OPERATION_TYPES,
    DuplicateToolError,
    ForbiddenOperationTypeError,
    ToolRegistrationError,
    ToolRegistry,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


@dataclass(frozen=True)
class _FakeTool:
    """Minimal stand-in for a real tool. Phase 4 will land actual Tool objects.

    Frozen so instances are hashable — lets the iter test compare via ``set``.
    """

    name: str
    operation_type: str


# --------------------------------------------------------------------------- #
# Happy path
# --------------------------------------------------------------------------- #
class TestAllowedOperationTypes:
    @pytest.mark.parametrize("op", sorted(ALLOWED_OPERATION_TYPES))
    def test_allowed_op_types_register(self, op: str) -> None:
        registry = ToolRegistry()
        tool = _FakeTool(name=f"some-tool-{op}", operation_type=op)
        registry.register(tool)
        assert tool.name in registry
        assert registry.get(tool.name) is tool

    def test_allowed_set_matches_user_story(self) -> None:
        """Belt-and-braces: the constants must stay aligned with the docs."""
        assert ALLOWED_OPERATION_TYPES == frozenset({"metadata", "read"})


# --------------------------------------------------------------------------- #
# Rejection — AC-S02 + AC-C1
# --------------------------------------------------------------------------- #
class TestForbiddenOperationTypes:
    @pytest.mark.parametrize("op", sorted(FORBIDDEN_OPERATION_TYPES))
    def test_each_forbidden_op_type_is_rejected(self, op: str) -> None:
        registry = ToolRegistry()
        tool = _FakeTool(name=f"evil-{op}", operation_type=op)
        with pytest.raises(ForbiddenOperationTypeError) as ei:
            registry.register(tool)
        msg = str(ei.value)
        # Error message must name BOTH the tool and the offending op_type so
        # a CI failure points the developer at the right line.
        assert "evil-" + op in msg
        assert op in msg
        # And it must cite the ACs so the policy is self-documenting.
        assert "AC-S02" in msg
        assert "AC-C1" in msg

    def test_unknown_op_type_is_rejected(self) -> None:
        """Any value outside ALLOWED is rejected — typos fail closed."""
        registry = ToolRegistry()
        with pytest.raises(ForbiddenOperationTypeError) as ei:
            registry.register(_FakeTool(name="typo-tool", operation_type="reed"))
        assert "reed" in str(ei.value)

    def test_forbidden_set_matches_user_story(self) -> None:
        assert FORBIDDEN_OPERATION_TYPES == frozenset(
            {"create", "update", "delete", "connect"}
        )

    def test_forbidden_and_allowed_sets_are_disjoint(self) -> None:
        assert ALLOWED_OPERATION_TYPES.isdisjoint(FORBIDDEN_OPERATION_TYPES)

    def test_subclass_of_value_error(self) -> None:
        """Callers can catch the base ToolRegistrationError or ValueError."""
        assert issubclass(ForbiddenOperationTypeError, ToolRegistrationError)
        assert issubclass(ForbiddenOperationTypeError, ValueError)


# --------------------------------------------------------------------------- #
# Duplicate names
# --------------------------------------------------------------------------- #
class TestDuplicateRegistration:
    def test_duplicate_name_raises(self) -> None:
        registry = ToolRegistry()
        registry.register(_FakeTool(name="find", operation_type="read"))
        with pytest.raises(DuplicateToolError) as ei:
            registry.register(_FakeTool(name="find", operation_type="read"))
        assert "find" in str(ei.value)

    def test_duplicate_is_value_error(self) -> None:
        assert issubclass(DuplicateToolError, ToolRegistrationError)
        assert issubclass(DuplicateToolError, ValueError)


# --------------------------------------------------------------------------- #
# Read-side surface: get, __contains__, __iter__, __len__
# --------------------------------------------------------------------------- #
class TestRegistryAccessors:
    def test_empty_registry_reports_zero_length(self) -> None:
        assert len(ToolRegistry()) == 0

    def test_get_raises_keyerror_for_unknown_name(self) -> None:
        registry = ToolRegistry()
        with pytest.raises(KeyError) as ei:
            registry.get("nothing-here")
        assert "nothing-here" in str(ei.value)

    def test_contains_returns_false_for_unknown_name(self) -> None:
        assert "missing" not in ToolRegistry()

    def test_contains_returns_false_for_non_string(self) -> None:
        assert 42 not in ToolRegistry()

    def test_iter_yields_all_registered_tools(self) -> None:
        registry = ToolRegistry()
        a = _FakeTool(name="aggregate", operation_type="read")
        b = _FakeTool(name="list-databases", operation_type="metadata")
        registry.register(a)
        registry.register(b)
        assert set(registry) == {a, b}
        assert len(registry) == 2
