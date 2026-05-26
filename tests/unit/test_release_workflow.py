"""Release workflow structural tests (AC-S09, Phase 11).

The actual workflow only runs in CI on a tag push, but we can catch
obvious regressions to its structure as a unit test — someone removing
``id-token: write`` would silently break cosign keyless signing; losing
the SLSA attestation step would silently weaken supply-chain posture.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.unit, pytest.mark.security]

_ROOT = Path(__file__).resolve().parents[2]
_RELEASE_YML = _ROOT / ".github" / "workflows" / "release.yml"
_VERIFY_MD = _ROOT / "docs" / "IMAGE_VERIFICATION.md"


@pytest.fixture(scope="module")
def workflow() -> dict:
    return yaml.safe_load(_RELEASE_YML.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# Triggers and permissions
# --------------------------------------------------------------------------- #
class TestTriggersAndPermissions:
    def test_workflow_file_exists_and_parses(self, workflow: dict) -> None:
        assert workflow["name"] == "Release"

    def test_triggers_on_tag_push(self, workflow: dict) -> None:
        # YAML parses bare `on:` as the key `True` (a Python literal); both
        # forms appear depending on PyYAML version. Accept either.
        on = workflow.get("on") or workflow.get(True)
        assert on is not None
        push = on["push"]
        assert "v*" in push["tags"]

    def test_required_permissions_present(self, workflow: dict) -> None:
        """Cosign keyless needs id-token; SLSA attest needs attestations
        write; pushing to GHCR needs packages write. Missing any breaks
        the release pipeline silently — verify the matrix here."""
        perms = workflow["permissions"]
        assert perms["id-token"] == "write"
        assert perms["attestations"] == "write"
        assert perms["packages"] == "write"
        assert perms["contents"] == "read"


# --------------------------------------------------------------------------- #
# The build-sign-attest job
# --------------------------------------------------------------------------- #
class TestBuildSignAttestJob:
    @pytest.fixture
    def steps(self, workflow: dict) -> list[dict]:
        job = workflow["jobs"]["build-sign-attest"]
        return job["steps"]

    def _uses(self, steps: list[dict]) -> list[str]:
        return [
            step["uses"].split("@")[0]
            for step in steps
            if "uses" in step
        ]

    def test_runs_on_ubuntu(self, workflow: dict) -> None:
        assert workflow["jobs"]["build-sign-attest"]["runs-on"] == "ubuntu-latest"

    def test_uses_buildx_for_image_build(self, steps: list[dict]) -> None:
        assert "docker/setup-buildx-action" in self._uses(steps)

    def test_logs_in_to_ghcr(self, steps: list[dict]) -> None:
        login = next(
            s for s in steps
            if s.get("uses", "").startswith("docker/login-action")
        )
        assert login["with"]["registry"] == "ghcr.io"

    def test_build_push_action_targets_phase10_dockerfile(
        self, steps: list[dict],
    ) -> None:
        """Build context + Dockerfile path must match the actual file."""
        build = next(
            s for s in steps
            if s.get("uses", "").startswith("docker/build-push-action")
        )
        assert build["with"]["file"] == "./deploy/docker/Dockerfile"
        assert build["with"]["push"] is True

    def test_cosign_installer_and_sign_step_present(
        self, steps: list[dict],
    ) -> None:
        uses = self._uses(steps)
        assert "sigstore/cosign-installer" in uses
        # The actual signing step uses `run:`, not `uses:`. Look for it.
        sign_step = next(
            (s for s in steps if "cosign sign" in s.get("run", "")),
            None,
        )
        assert sign_step is not None, "no `cosign sign` run step"
        assert "--yes" in sign_step["run"], "non-interactive signing requires --yes"

    def test_slsa_provenance_attestation_step(
        self, steps: list[dict],
    ) -> None:
        slsa = next(
            s for s in steps
            if s.get("uses", "").startswith("actions/attest-build-provenance")
        )
        assert slsa["with"]["push-to-registry"] is True

    def test_sbom_attestation_step(self, steps: list[dict]) -> None:
        sbom_attest = next(
            s for s in steps
            if s.get("uses", "").startswith("actions/attest-sbom")
        )
        assert sbom_attest["with"]["sbom-path"] == "sbom.json"
        assert sbom_attest["with"]["push-to-registry"] is True

    def test_sbom_generation_step_runs_cyclonedx_py(
        self, steps: list[dict],
    ) -> None:
        sbom_gen = next(
            (s for s in steps if "cyclonedx-py" in s.get("run", "")),
            None,
        )
        assert sbom_gen is not None, "no SBOM generation step"
        assert "--output-file sbom.json" in sbom_gen["run"]


# --------------------------------------------------------------------------- #
# Operator verification docs
# --------------------------------------------------------------------------- #
class TestImageVerificationDoc:
    @pytest.fixture(scope="class")
    def doc(self) -> str:
        return _VERIFY_MD.read_text(encoding="utf-8")

    def test_document_exists(self) -> None:
        assert _VERIFY_MD.exists()

    def test_covers_cosign_verify(self, doc: str) -> None:
        assert "cosign verify" in doc

    def test_covers_slsa_provenance_attestation_verification(
        self, doc: str,
    ) -> None:
        assert "slsaprovenance" in doc
        assert "verify-attestation" in doc

    def test_covers_sbom_attestation_verification(self, doc: str) -> None:
        assert "cyclonedx" in doc.lower()

    def test_documents_identity_constraints(self, doc: str) -> None:
        """Verification without --certificate-identity-regexp would let a
        fork of this repo sign images that pass verification. Make sure
        the doc tells operators about it."""
        assert "--certificate-identity-regexp" in doc
        assert "--certificate-oidc-issuer" in doc

    def test_documents_at_least_one_admission_controller(
        self, doc: str,
    ) -> None:
        """Cluster-wide enforcement is the whole point — the doc must point
        at a real policy controller, not leave operators to invent one."""
        lowered = doc.lower()
        assert (
            "policy-controller" in lowered
            or "kyverno" in lowered
            or "opa" in lowered
        )
