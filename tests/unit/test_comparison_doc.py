"""docs/COMPARISON.md structural tests (Phase 12).

The doc is the team-review input for the "pick TS vs Python" decision.
These tests catch the obvious regressions: the AC table dropping rows,
the doc becoming a recommendation instead of a framework, the gaps
section being deleted to make the project look more complete than it is.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.security]

_ROOT = Path(__file__).resolve().parents[2]
_COMPARISON = _ROOT / "docs" / "COMPARISON.md"

_ALL_ACS = (
    "AC-F1", "AC-F2", "AC-F3",
    "AC-O1", "AC-O2", "AC-O3", "AC-O4",
    "AC-S01", "AC-S02", "AC-S03", "AC-S04", "AC-S05",
    "AC-S06", "AC-S07", "AC-S08", "AC-S09", "AC-S10",
    "AC-C1", "AC-C2",
)


@pytest.fixture(scope="module")
def doc() -> str:
    assert _COMPARISON.exists(), f"missing {_COMPARISON}"
    return _COMPARISON.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Shape
# --------------------------------------------------------------------------- #
class TestStructure:
    def test_has_framing_section(self, doc: str) -> None:
        assert "## Framing" in doc

    def test_has_scoring_dimensions_table(self, doc: str) -> None:
        assert "## Scoring dimensions" in doc
        # Table includes both columns.
        assert "| Python | TS |" in doc

    def test_has_per_ac_traceability_table(self, doc: str) -> None:
        assert "## Per-AC traceability" in doc

    def test_has_strengths_section(self, doc: str) -> None:
        assert "## Strengths of the Python implementation" in doc

    def test_has_weaknesses_section(self, doc: str) -> None:
        """The doc is useless if it pretends Python has no holes — make
        sure the gaps section stays."""
        assert "## Weaknesses / open gaps" in doc

    def test_has_open_questions_for_ts(self, doc: str) -> None:
        assert "## Open questions for the TS team" in doc

    def test_has_decision_rubric(self, doc: str) -> None:
        assert "## Decision rubric" in doc

    def test_cites_ac_matrix_as_source_of_truth(self, doc: str) -> None:
        assert "AC_MATRIX.md" in doc


# --------------------------------------------------------------------------- #
# Per-AC coverage
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("ac", _ALL_ACS)
def test_every_ac_appears_in_traceability_table(ac: str, doc: str) -> None:
    """If a row gets accidentally deleted during a re-flow, this catches it."""
    assert ac in doc, f"{ac} missing from comparison doc"


# --------------------------------------------------------------------------- #
# Honesty about gaps — the three known partials must be called out by name
# --------------------------------------------------------------------------- #
class TestGapsAreHonest:
    def test_calls_out_ac_f2_structured_mcp_errors_gap(self, doc: str) -> None:
        # The exact wording can change; what shouldn't change is that the
        # gap is identified by AC reference + a recognizable summary.
        assert "AC-F2" in doc
        assert "structured MCP errors" in doc or "MCP error envelope" in doc

    def test_calls_out_ac_s03_lint_rule_gap(self, doc: str) -> None:
        assert "AC-S03" in doc
        assert "lint rule" in doc.lower()

    def test_calls_out_ac_s10_integration_test_gap(self, doc: str) -> None:
        assert "AC-S10" in doc
        # The pending piece is the testcontainers concurrent-sessions test.
        lowered = doc.lower()
        assert "testcontainers" in lowered
        assert "concurrent-sessions" in lowered or "concurrent sessions" in lowered


# --------------------------------------------------------------------------- #
# Not a recommendation — TS column must be marked as the TS team's to fill
# --------------------------------------------------------------------------- #
def test_ts_column_not_pre_filled(doc: str) -> None:
    """The doc is a side-by-side, not a verdict. The TS column has to be
    flagged as TS-team-input so the meeting actually compares both
    columns instead of rubber-stamping our self-assessment."""
    assert "_TS team to populate_" in doc or "TS team to populate" in doc


# --------------------------------------------------------------------------- #
# Readme link
# --------------------------------------------------------------------------- #
def test_readme_links_to_comparison_doc() -> None:
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/COMPARISON.md" in readme
