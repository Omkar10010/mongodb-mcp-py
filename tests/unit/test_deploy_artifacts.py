"""Deploy artifact validation tests (AC-O1, AC-O2, Phase 10).

These tests assert structural invariants on the Dockerfile and Helm
chart — they don't actually build the image or render the chart with
the ``helm`` CLI (CI does that). The point is to catch obvious
regressions: someone removing ``USER nonroot``, dropping the distroless
base, or stripping the readiness probe.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.unit, pytest.mark.security]

# Project root walks up from tests/unit/.
_ROOT = Path(__file__).resolve().parents[2]
_DOCKERFILE = _ROOT / "deploy" / "docker" / "Dockerfile"
_HELM_DIR = _ROOT / "deploy" / "helm" / "mongodb-mcp-py"


# --------------------------------------------------------------------------- #
# Dockerfile (AC-O1)
# --------------------------------------------------------------------------- #
class TestDockerfile:
    @pytest.fixture(scope="class")
    def dockerfile(self) -> str:
        assert _DOCKERFILE.exists(), f"missing {_DOCKERFILE}"
        return _DOCKERFILE.read_text(encoding="utf-8")

    def test_builder_uses_python_312_slim(self, dockerfile: str) -> None:
        assert "FROM python:3.12-slim AS builder" in dockerfile

    def test_final_stage_uses_distroless_nonroot(self, dockerfile: str) -> None:
        # AC-O1: distroless, no shell.
        assert "FROM gcr.io/distroless/python3-debian12:nonroot" in dockerfile

    def test_runs_as_nonroot(self, dockerfile: str) -> None:
        assert "USER nonroot" in dockerfile

    def test_entrypoint_runs_mongodb_mcp_py_module(self, dockerfile: str) -> None:
        assert 'ENTRYPOINT ["python", "-m", "mongodb_mcp_py"]' in dockerfile

    def test_carries_oci_labels(self, dockerfile: str) -> None:
        """AC-S09: image identifies itself for admission-controller scans."""
        assert "org.opencontainers.image.source" in dockerfile
        assert "org.opencontainers.image.title" in dockerfile

    def test_no_apt_or_pip_in_final_stage(self, dockerfile: str) -> None:
        """The distroless final stage must not invoke apt-get / pip / curl —
        the base image lacks those binaries entirely; the test catches a
        regression where someone accidentally added an extra builder layer
        before the COPY --from=builder."""
        # Find the second FROM (final stage) and check everything after.
        froms = [
            i for i, line in enumerate(dockerfile.splitlines())
            if line.startswith("FROM ")
        ]
        assert len(froms) >= 2, "Dockerfile must be multi-stage"
        final_stage = "\n".join(dockerfile.splitlines()[froms[1]:])
        for forbidden in ("apt-get", "apt install", "pip install", "curl ", "wget "):
            assert forbidden not in final_stage, (
                f"final stage uses forbidden binary {forbidden!r}"
            )

    def test_uses_uv_sync_frozen(self, dockerfile: str) -> None:
        """Builder must use the committed uv.lock (no on-the-fly re-resolution)."""
        assert "uv sync --frozen" in dockerfile


def test_dockerignore_excludes_secrets() -> None:
    """Defense in depth: even if .gitignore drifts, the build context
    explicitly excludes .env and cert material."""
    dockerignore = _DOCKERFILE.parent / ".dockerignore"
    text = dockerignore.read_text(encoding="utf-8")
    for entry in (".env", "*.pem", "*.key", ".venv/"):
        assert entry in text, f".dockerignore missing {entry!r}"


# --------------------------------------------------------------------------- #
# Helm chart (AC-O2)
# --------------------------------------------------------------------------- #
class TestHelmChart:
    def test_chart_yaml_parses_with_required_keys(self) -> None:
        chart = yaml.safe_load((_HELM_DIR / "Chart.yaml").read_text())
        assert chart["apiVersion"] == "v2"
        assert chart["name"] == "mongodb-mcp-py"
        assert "version" in chart
        assert "appVersion" in chart

    def test_values_yaml_has_expected_sections(self) -> None:
        values = yaml.safe_load((_HELM_DIR / "values.yaml").read_text())
        for key in (
            "image", "replicaCount", "settings", "service",
            "azure", "livenessProbe", "readinessProbe", "resources",
            "podSecurityContext", "containerSecurityContext", "serviceAccount",
        ):
            assert key in values, f"values.yaml missing top-level {key!r}"

    def test_values_yaml_settings_block_is_complete(self) -> None:
        """The Settings env vars referenced by the Deployment must all
        appear in the values.yaml settings block."""
        values = yaml.safe_load((_HELM_DIR / "values.yaml").read_text())
        settings = values["settings"]
        for key in (
            "connectionString", "transport", "httpHost", "httpPort",
            "logLevel", "maxTimeMs", "maxDocumentsPerQuery",
            "maxResponseBytes",
        ):
            assert key in settings, f"values.yaml settings missing {key!r}"
        assert "oauth" in settings
        assert "atlas" in settings

    def test_pod_security_runs_as_nonroot(self) -> None:
        """Belt-and-braces over the Dockerfile USER nonroot directive."""
        values = yaml.safe_load((_HELM_DIR / "values.yaml").read_text())
        psc = values["podSecurityContext"]
        assert psc["runAsNonRoot"] is True
        assert psc["runAsUser"] == 65532  # distroless `nonroot` uid

    def test_container_security_drops_all_capabilities(self) -> None:
        values = yaml.safe_load((_HELM_DIR / "values.yaml").read_text())
        csc = values["containerSecurityContext"]
        assert csc["allowPrivilegeEscalation"] is False
        assert csc["readOnlyRootFilesystem"] is True
        assert csc["capabilities"]["drop"] == ["ALL"]

    def test_probes_target_operational_endpoints(self) -> None:
        """/healthz and /readyz come from transport/operational.py — the
        Deployment must wire them, otherwise pods never become ready."""
        values = yaml.safe_load((_HELM_DIR / "values.yaml").read_text())
        assert values["livenessProbe"]["httpGet"]["path"] == "/healthz"
        assert values["readinessProbe"]["httpGet"]["path"] == "/readyz"

    @pytest.mark.parametrize(
        "template",
        ["deployment.yaml", "service.yaml", "serviceaccount.yaml",
         "secretproviderclass.yaml"],
    )
    def test_template_file_exists_and_is_nonempty(self, template: str) -> None:
        path = _HELM_DIR / "templates" / template
        assert path.exists(), f"missing template {template}"
        assert path.read_text(encoding="utf-8").strip(), (
            f"template {template} is empty"
        )

    def test_deployment_template_references_health_and_ready_probes(self) -> None:
        text = (_HELM_DIR / "templates" / "deployment.yaml").read_text()
        assert ".Values.livenessProbe" in text
        assert ".Values.readinessProbe" in text

    def test_deployment_csi_volume_mount_at_expected_path(self) -> None:
        """The Mongo cert lands at /mnt/secrets — must match the URI's
        tlsCertificateKeyFile path that ops configures via Settings."""
        text = (_HELM_DIR / "templates" / "deployment.yaml").read_text()
        assert "/mnt/secrets" in text
        assert "secrets-store.csi.k8s.io" in text

    def test_secretproviderclass_uses_workload_identity_pattern(self) -> None:
        """Primary CSI auth path is workload identity per Q3 in PLAN.md."""
        text = (_HELM_DIR / "templates" / "secretproviderclass.yaml").read_text()
        # Both legacy paths must be explicitly disabled.
        assert 'usePodIdentity: "false"' in text
        assert 'useVMManagedIdentity: "false"' in text

    def test_helpers_define_standard_names(self) -> None:
        text = (_HELM_DIR / "templates" / "_helpers.tpl").read_text()
        for tpl in (
            "mongodb-mcp-py.name",
            "mongodb-mcp-py.fullname",
            "mongodb-mcp-py.labels",
            "mongodb-mcp-py.selectorLabels",
            "mongodb-mcp-py.serviceAccountName",
        ):
            assert f'define "{tpl}"' in text, f"missing helper {tpl}"
