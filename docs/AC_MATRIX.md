# Acceptance Criteria Traceability Matrix

This document maps every acceptance criterion from the user story to the
file(s) and test(s) that satisfy it. **Update this when you add or change an
AC implementation** — it's the single source of truth for the comparison
review with the TypeScript implementation.

Status legend: ✅ done · ⚠️ partial · ⏳ planned · ❌ blocked

---

## Final tally (all 12 phases shipped)

- **✅ Fully closed (16):** AC-C1, AC-C2, AC-F1, AC-F3, AC-O1, AC-O2, AC-O3, AC-O4, AC-S01, AC-S02, AC-S04, AC-S05, AC-S06, AC-S07, AC-S08, AC-S09.
- **⚠️ Partial (3):**
  - **AC-F2** — Pydantic v2 input validation ✅ on every tool (`tools/*` schemas with `extra='forbid'`); the structured MCP error envelope is delegated to FastMCP's protocol layer rather than re-shaped by us.
  - **AC-S03** — `wrap_untrusted_data` ✅ + every shipped tool funnels through it via `run_tool`; the auto-enforcing linter rule (a custom ruff plugin) is still pending.
  - **AC-S10** — Session class + per-session redaction ✅ with unit-level concurrency test; the testcontainers concurrent-sessions integration test the AC text names is still pending (needs Docker in CI).

See [`COMPARISON.md`](COMPARISON.md) for the side-by-side scoring against
the TS implementation.

---

## Functional ACs

| AC | Requirement | Status | Implementation | Tests |
|---|---|---|---|---|
| AC-F1 | Server starts via `python -m`; exposes tools over stdio + Streamable HTTP | ✅ `__main__.py` calls `build_fastmcp_server(...).run(transport=settings.transport)`; both stdio and HTTP transports wired; OAuth attached on the HTTP path | `__main__.py`, `transport/fastmcp_server.py`, `tools/_default_registry.py` | `tests/unit/test_fastmcp_bridge.py`, `tests/unit/test_oauth_mock_oidc.py` |
| AC-F2 | Pydantic v2 validates all tool inputs; structured MCP errors | ⚠️ Partial — input-model validation ✅ on every shipped tool (`extra='forbid'` on each); the structured MCP error envelope is delegated to FastMCP's protocol layer | `tools/_tool.py::Tool.__call__`, `tools/list_databases.py::ListDatabasesInput`, every other `tools/*` input schema | `tests/unit/test_list_databases.py::TestInputModel`, `TestToolDispatch::test_validation_error_on_extra_kwarg`, `tests/unit/test_fastmcp_bridge.py` |
| AC-F3 | Output uses bson Extended JSON + untrusted-data delimiters | ✅ wrapper emits Extended JSON v2 RELAXED via `bson.json_util.default`; ObjectId/datetime/Decimal128/Regex/Int64/Timestamp preserve their type identity | `security/untrusted_data.py` | `tests/unit/test_untrusted_data.py::TestBsonExtendedJson` |

---

## OWASP MCP Top 10

### MCP01 — Token Mismanagement & Secret Exposure (AC-S01)

> All secrets loaded via pydantic-settings from env only; never written to logs;
> verified by a redaction test that greps captured log output for the secret;
> SecretRedactor strips registered secrets from messages + extras.

| Implementation | Tests |
|---|---|
| `config/settings.py` — every credential field is `SecretStr` | `tests/unit/test_settings.py::TestSecretStrSafety` |
| `logging/redaction.py` — `SecretRedactor`, `SecretRegistry`, `bind_session_registry` | `tests/unit/test_redaction.py` |
| `logging/setup.py` — redactor wired before JSONRenderer | `tests/unit/test_redaction.py::TestEndToEndRedaction` |
| End-to-end: capture log of a real tool call against testcontainers Mongo and grep for the URL | `tests/integration/test_list_databases_e2e.py::test_redaction_on_real_tool_call` |

Status: ✅ end-to-end. Infrastructure + final real-tool redaction test both in place.

---

### MCP02 — Privilege Escalation via Scope Creep (AC-S02)

> Every tool declares `operation_type` in `{metadata, read}`; pytest asserts the
> registry has no forbidden ops; runtime guard raises on forbidden registration.

| Implementation | Tests |
|---|---|
| `tools/_registry.py::ToolRegistry` — rejects forbidden + unknown `operation_type` | `tests/unit/test_registry.py` |
| `tools/list_databases.py` — first tool, `operation_type='metadata'`, registers cleanly through the guard | `tests/unit/test_list_databases.py::TestRunTool::test_registers_into_a_registry` |
| `scripts/check_no_destructive.sh` — CI grep gate as belt-and-braces | runs in `make security` |

Status: ✅ guard in place and exercised by the first tool. As tools land they register through the same gate.

---

### MCP03 — Tool Poisoning (AC-S03)

> `wrap_untrusted_data` helper with random per-call delimiters and warning;
> linter check that every DB-content tool uses it; accuracy/prompt-eval tests
> against Claude + GPT.

| Implementation | Tests |
|---|---|
| `security/untrusted_data.py::wrap_untrusted_data` — randomized per-call delimiters + warning | `tests/unit/test_untrusted_data.py` |
| Every shipped tool funnels output through `wrap_untrusted_data` via `tools/_runner.py::run_tool` | `tests/unit/test_runner.py`, per-tool tests under `tests/unit/test_*.py` |
| Pre-commit hook / ruff rule asserting helper usage (auto-enforcing call-site lint) | ⏳ |
| `tests/prompt_eval/` against Claude + GPT (model-side accuracy) | ⏳ |

Status: ⚠️ Partial — wrapper ✅ and every tool routes through it via the runner; the auto-enforcing linter rule and the prompt-eval suite are still pending.

---

### MCP04 — Software Supply Chain (AC-S04)

> Deps pinned in `uv.lock` (committed); CI runs `pip-audit` + `pip-licenses` on
> every PR and fails on HIGH/CRITICAL; CycloneDX SBOM on release; container
> signed with cosign; Dependabot weekly.

| Implementation | Tests |
|---|---|
| `pyproject.toml` (pinned ranges) + `uv.lock` (committed after first `uv sync`) | — |
| `.github/workflows/ci.yml` — `pip-audit --strict`, `pip-licenses`, CycloneDX | runs on PR |
| `.github/dependabot.yml` — weekly Python + Actions updates | — |
| `.github/workflows/release.yml` — cosign keyless signing + SLSA provenance + signed SBOM | `tests/unit/test_release_workflow.py` |

Status: ✅ end-to-end — pinned uv.lock + pip-audit + pip-licenses + CycloneDX in CI + cosign-signed images with SLSA provenance and CycloneDX SBOM attestations on release.

---

### MCP05 — Command Injection & Execution (AC-S05)

> No `subprocess` / `os.system` / `eval` / `exec` in runtime; enforced by CI;
> all queries native dict/BSON, no string concat; query timeouts via `maxTimeMS`
> with global cap; pydantic models `extra='forbid'`.

| Implementation | Tests |
|---|---|
| `pyproject.toml` — ruff `S` ruleset enabled, includes S102/S307/S602-S607 | CI `make lint` |
| `pyproject.toml` — bandit configured | CI `make security` |
| Settings `model_config = extra='forbid'` | `tests/unit/test_settings.py` |
| `Session.max_time_ms` / `max_documents_per_query` / `max_response_bytes` — caps surfaced to tools | `tests/unit/test_metadata_tools.py::TestSessionQueryCaps` |
| `tools/{db_stats,collection_schema,count,explain,find,aggregate}.py` — every query/command passes `maxTimeMS=session.max_time_ms` | `tests/unit/test_metadata_tools.py`, `test_count_explain.py`, `test_find_aggregate.py` |
| `tools/_cursor.py::collect_capped` — per-doc + per-byte caps on find/aggregate cursor outputs | `tests/unit/test_find_aggregate.py::TestFindTruncation`, `TestAggregateTruncation` |
| `tools/aggregate.py::AggregateInput` — pipeline validator rejects `$out` and `$merge` (belt-and-braces over the registry's `operation_type` gate) | `tests/unit/test_find_aggregate.py::TestAggregateInput` |
| Ruff/pre-commit rule auto-asserting `maxTimeMS=` on future find/aggregate call sites | ⏳ future hardening |

Status: ✅ runtime caps in place across every tool that issues a query or command; only the auto-enforcing lint rule remains (defense-in-depth on top of the working runtime gates).

---

### MCP06 — Prompt Injection via Contextual Payloads (AC-S06)

> ⚠ OWASP renamed this from "Intent Flow Subversion" during the beta.

> `elicitation.request_confirmation()` returns False and refuses execution when
> the client doesn't advertise the elicitation capability. Infrastructure
> exists even though no destructive tool ships in v1. Telemetry event
> `tool.confirmation_required` on the refusal path.

| Implementation | Tests |
|---|---|
| `security/elicitation.py::request_confirmation` — refuses in v1, distinguishes "client lacks capability" from "v1 stub" in the log's `reason` field | `tests/unit/test_elicitation.py` |
| `security/elicitation.py::_supports_elicitation` — duck-typed AttributeError-safe capability probe | `tests/unit/test_elicitation.py::TestSupportsElicitation` |
| `EventID.TOOL_CONFIRMATION_REQUIRED` — emitted on every confirmation attempt | `tests/unit/test_elicitation.py::test_telemetry_event_id_matches_eventid_enum` |

Status: ✅ helper + telemetry shipped; the wire-level `ctx.elicit(...)` call lands with the first destructive tool (none in v1 by AC-C1).

---

### MCP07 — Insufficient AuthN/AuthZ (AC-S07)

> HTTP transport requires `Authorization: Bearer <jwt>`; OIDC discovery; JWKS
> cached with TTL; required scopes per `operation_type`; 401 with proper
> `WWW-Authenticate`; 403 on insufficient scope; refuses to start with
> non-loopback HTTP without OAUTH_ISSUER; integration test with mock OIDC.

| Implementation | Tests |
|---|---|
| `config/settings.py::_validate_oauth_required_for_remote_http` — startup gate | `tests/unit/test_settings.py::TestOauthStartupGate` |
| `transport/fastmcp_server.py::_build_oauth_provider` — wires FastMCP's `JWTVerifier` from `oauth_issuer`/`oauth_audience` with JWKS at `{issuer}/.well-known/jwks.json` | `tests/unit/test_fastmcp_bridge.py::TestOauthProvider` |
| `transport/fastmcp_server.py::_build_auth_check_for_operation_type` — per-tool `require_scopes(...)` driven by `oauth_required_scopes_{read,metadata}` | `tests/unit/test_fastmcp_bridge.py::TestAuthCheckForOperationType` |
| Mock-OIDC end-to-end via respx-mocked JWKS + ASGITransport: rejects missing/expired/wrong-aud/bad-sig tokens with 401; accepts valid token through the auth boundary | `tests/unit/test_oauth_mock_oidc.py` |

Status: ✅ JWT validation, JWKS fetch, scope-per-tool, audience+issuer+sig+exp checks all in place. Auth fires before the MCP protocol layer (verified by the 5-case mock-OIDC test).

---

### MCP08 — Lack of Audit and Telemetry (AC-S08)

> structlog JSON; every tool invocation logs `tool_name`, `operation_type`,
> `duration_ms`, `success`, `error_class`, `mcp_session_id`, `auth_sub`;
> OpenTelemetry traces with same attributes; `EventID` centralized; startup
> and config events also logged.

| Implementation | Tests |
|---|---|
| `logging/setup.py`, `logging/events.py` | `tests/unit/test_redaction.py` (verifies JSON output) |
| `logging/setup.py::configure_tracing` + startup span in `__main__.py` (phase 2) | `tests/unit/test_tracing.py` |
| `tools/_runner.py::run_tool` — span + invoked/completed/failed log envelope with the AC-S08 standard fields | `tests/unit/test_runner.py` |

Status: ✅ JSON pipeline + EventID + OTel SDK + startup span + per-tool wrapper all in place. Each tool registered through the runner emits the full attribute set.

---

### MCP09 — Shadow MCP Servers (AC-S09)

> Single supported install path = signed container image; README states no
> `pip install` for end users; image labels include `org.opencontainers.image.source`;
> SLSA L3 build provenance attestation.

| Implementation | Tests |
|---|---|
| `README.md` — IMPORTANT callout at top stating no `pip install` for end users | ✅ |
| `deploy/docker/Dockerfile` — distroless final stage + OCI labels (`org.opencontainers.image.source` etc.) | `tests/unit/test_deploy_artifacts.py::TestDockerfile` |
| `.github/workflows/release.yml` — cosign keyless signing + SLSA build provenance + CycloneDX SBOM attestation, all pushed to GHCR per release | `tests/unit/test_release_workflow.py` |
| `docs/IMAGE_VERIFICATION.md` — operator-facing guide for `cosign verify` with identity-regexp constraints + cluster admission policy examples (sigstore/policy-controller, Kyverno) | `tests/unit/test_release_workflow.py::TestImageVerificationDoc` |

Status: ✅ end-to-end. Signed container image is the only supported install path; verification instructions ship alongside the build pipeline.

---

### MCP10 — Context Injection & Over-Sharing (AC-S10)

> No module-level mutable state; per-request `Session` with its own
> `MongoClient`, `SecretRegistry`, request-scoped logger context; pytest test
> runs two concurrent sessions with different connection strings and asserts
> no log cross-contamination.

| Implementation | Tests |
|---|---|
| `session/session.py` — per-request `Session` (MongoClient + SecretRegistry + contextvars) | `tests/unit/test_session.py` |
| `logging/redaction.py::bind_session_registry` + `SecretRedactor` union | `tests/unit/test_redaction.py::TestSessionRegistryBinding`, `tests/unit/test_session.py::TestConcurrentSessionIsolation` |
| `logging/setup.py` — `structlog.contextvars` in processor chain | ✅ (infrastructure) |
| `tests/integration/test_concurrent_sessions.py` (testcontainers; needs Docker in CI) | ⏳ |

Status: ⚠️ Partial — Session class + per-session redaction ✅ with unit-level concurrency test (`test_session.py::TestConcurrentSessionIsolation`); the testcontainers concurrent-sessions integration test the AC text names is still pending.

---

## Custom requirements

### AC-C1 — No destructive code paths

> No code paths implement `deleteMany`, `dropCollection`, `dropDatabase`,
> `dropIndex`, `deleteDeployment`, or stream teardown. Tool-registration code
> raises if any tool declares `operation_type='delete'`. CI grep step fails
> the build if forbidden patterns appear in `src/`.

| Implementation | Tests |
|---|---|
| `scripts/check_no_destructive.sh` — CI grep gate | `make security` and CI workflow |
| `tools/_registry.py::ToolRegistry` — runtime registration guard | `tests/unit/test_registry.py::TestForbiddenOperationTypes` |

Status: ✅ both layers in place — static (CI grep) and runtime (registration guard).

---

### AC-C2 — X.509-only connection strings

> Startup parses URI with `pymongo.uri_parser` and rejects: non-empty username,
> non-empty password, missing `authMechanism=MONGODB-X509`, `authSource ≠ $external`,
> `tls ≠ true`, missing `tlsCertificateKeyFile`. File existence at path is NOT
> required (Azure mounts late). Unit-tested with matrix.

| Implementation | Tests |
|---|---|
| `config/connection_string.py` | `tests/unit/test_connection_string.py` (full matrix) |
| `config/settings.py::_validate_x509` | `tests/unit/test_settings.py::TestX509GateAtLoadTime` |

Status: ✅ **Done.**

---

## Operational

| AC | Requirement | Status |
|---|---|---|
| AC-O1 | Multi-stage Dockerfile, distroless, non-root, no shell | ✅ `deploy/docker/Dockerfile` — builder on `python:3.12-slim` runs `uv sync --frozen --no-dev --no-editable` into `/opt/venv`, final stage on `gcr.io/distroless/python3-debian12:nonroot` carries only the venv. OCI labels per AC-S09; structural invariants asserted in `tests/unit/test_deploy_artifacts.py::TestDockerfile`. |
| AC-O2 | Helm/Kustomize example for AKS with CSI cert mounting | ✅ `deploy/helm/mongodb-mcp-py/` — Chart + values + deployment / service / serviceaccount / secretproviderclass templates. Azure CSI Secret Store via workload-identity binding (legacy managed-identity documented inline per PLAN.md Q3). PodSecurityContext: runAsNonRoot, uid 65532, fsGroup 65532, drop ALL capabilities, readOnlyRootFilesystem, seccompProfile=RuntimeDefault. Probes target `/healthz` and `/readyz`. Structural invariants in `tests/unit/test_deploy_artifacts.py::TestHelmChart`. |
| AC-O3 | `/healthz` + `/readyz` (gated on JWKS + Mongo ping) | ✅ `transport/operational.py` mounts `/healthz` (process-alive only, never touches Mongo) + `/readyz` (Session.mongo.admin.command("ping") via asyncio.to_thread; 200 ready, 503 not_ready) on the FastMCP Starlette app. Tests in `tests/unit/test_operational.py`. JWKS readiness is implicit — Settings rejects HTTP-on-non-loopback without oauth_issuer at boot. |
| AC-O4 | `/metrics` Prometheus with tool latency + auth failure counters | ✅ `mcp_tool_duration_seconds` histogram (tool_name, operation_type, success labels; runner records on every call) + `mcp_auth_failures_total` counter (`_CountingJWTVerifier` subclass increments on every None from `verify_token`). `/metrics` returns Prometheus text format via `render_metrics`. Tests in `tests/unit/test_metrics.py` and `tests/unit/test_operational.py`. |

---

## Phase summary

| Phase | Status |
|---|---|
| 0. Foundations (pyproject, CI, lint) | ✅ |
| 1. Config + secrets + X.509 + logging skeleton | ✅ |
| 2. Telemetry (full OTel) | ✅ |
| 3. Session + untrusted-data + registration guard | ✅ (infra) — concurrent-sessions integration test + ruff rules for wrap_untrusted_data / maxTimeMS deferred to Phase 4 alongside the first tools |
| 4. First read tool end-to-end | ✅ list-databases tool + run_tool envelope + testcontainers integration test + real-Mongo redaction test |
| 5. Remaining Mongo tools | ✅ all 8 tools shipped — metadata wave + bson Extended JSON foundation + count + explain + find + aggregate, with collect_capped enforcing per-doc and per-byte caps on cursor outputs. |
| 6. Atlas client + tools | ✅ AtlasClient + Session.atlas + 8 read tools (list-orgs, list-projects, list-clusters, get-cluster, list-alerts, list-db-users, list-access-list, performance-advisor). respx-mocked wire-level tests cover the call shape, ID-pattern validators prevent path injection, and Session.__enter__ registers atlas_client_secret with the per-session SecretRegistry so the redactor scrubs it. |
| 7. HTTP transport + OAuth | ✅ Stdio + Streamable-HTTP transports wired through FastMCP bridge; JWTVerifier auth provider; per-tool scope checks (mcp:read / mcp:metadata); mock-OIDC end-to-end test covering 401 on missing/expired/wrong-aud/bad-sig and auth-pass on valid tokens. |
| 8. Elicitation infra | ✅ `request_confirmation` + capability probe + `tool.confirmation_required` telemetry. Returns False unconditionally in v1 (no destructive tools to call it). |
| 9. Operational endpoints | ✅ `/healthz` `/readyz` `/metrics` on the HTTP transport; tool-latency histogram + auth-failure counter wired through the runner and JWTVerifier subclass. |
| 10. Container + Helm | ✅ Distroless multi-stage Dockerfile + AKS Helm chart with CSI Secret Store driver wired to Azure Key Vault via workload identity. |
| 11. Supply chain signing | ✅ Release workflow signs with cosign keyless via GitHub OIDC, attaches SLSA build provenance + CycloneDX SBOM attestations; operator verification guide in `docs/IMAGE_VERIFICATION.md`. |
| 12. Traceability + comparison doc | ✅ `docs/COMPARISON.md` is the TS-vs-Python scoring framework with the Python column populated; awaits TS team input + team meeting for the production pick. |
