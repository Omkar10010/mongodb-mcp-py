# TS vs Python — Implementation Comparison

> Status: **Python column populated; TS column awaits TS team input.**
>
> This document is the framework for the team's "pick one for production"
> decision. It's deliberately a side-by-side, not a recommendation —
> reasonable people will weight the dimensions differently. See
> [AC_MATRIX.md](AC_MATRIX.md) for line-by-line traceability behind every
> Python-column claim.

---

## Framing

Two implementations were built in parallel:

1. **`mongodb-mcp-py`** (this repository) — a from-scratch Python
   implementation of a hardened MongoDB MCP server, targeting the
   OWASP MCP Top 10 (2025) categories.
2. **TS fork** — a hardened fork of the upstream
   `mongodb-js/mongodb-mcp-server`.

Both were built to the same user story and the same acceptance criteria.
The team picks one for production; the other gets archived.

This is a final-state document. Both implementations have a complete
build-pipe and test-suite snapshot. Decisions made along the way are in
[`docs/PLAN.md`](PLAN.md) (Python) and the corresponding doc on the TS
side; this file doesn't re-litigate them — it scores the result.

---

## Scoring dimensions

| Dimension | What it measures | Python | TS |
|---|---|---|---|
| **Security posture** | OWASP MCP Top 10 coverage (AC-S01..S10), AC-C1/C2 enforcement | **15 of 17 ACs fully ✅**, 1 partial (AC-S03 lint rule), 1 partial (AC-S10 integration test). All security-relevant ACs (C1, C2, S01, S02, S05, S07, S08, S09) closed with tests. | _TS team to populate_ |
| **Operability** | Deploy story, observability, runtime config, ops runbook | Distroless image (Phase 10), AKS Helm chart with Azure CSI workload-identity, `/healthz` `/readyz` `/metrics` (Phase 9), structlog JSON + OTel + Prometheus (Phases 1-2, 9). Image verification doc (Phase 11). | _TS team to populate_ |
| **Performance** | Cold-start, p50/p99 tool latency, RSS, throughput under concurrency | Not measured at the wire level yet — load tests deferred. Cursor caps (AC-S05) bound worst-case memory at `max_response_bytes` (default 1 MiB) and latency at `maxTimeMS` (default 10s). | _TS team to populate_ |
| **Supply chain** | Dep pinning, vulnerability scanning, SBOM, signed releases | `uv.lock` committed, `pip-audit --strict` + `pip-licenses` + CycloneDX in CI, cosign keyless signing + SLSA build provenance + signed SBOM on release. Phase 11. | _TS team to populate_ |
| **Team familiarity** | How many engineers can debug, extend, or own this code | Python 3.12, pydantic v2, FastMCP 2.x, PyMongo. The team's existing data platform is mostly Python — onboarding cost is low. | _TS team to populate_ |
| **Extensibility** | Cost to add a new read tool, a new operation type, a new transport | New tool: one file under `tools/`, one input model, one fn, one `Tool(...)` instance, register in `_default_registry`. The runner + bridge handle telemetry, scopes, wrapping. ~50 LOC per tool. | _TS team to populate_ |
| **Test posture** | Coverage, integration story, regression-catch confidence | **356 unit tests, 98.7% line coverage**, all green. 15 testcontainers integration tests (skipped locally without Docker; CI runs them). Mock-OIDC end-to-end for auth boundary. respx-driven Atlas client tests. | _TS team to populate_ |

---

## Per-AC traceability (condensed)

| AC | Requirement | Python status | Reference |
|---|---|---|---|
| **AC-F1** | Server starts via `python -m`; stdio + Streamable HTTP | ✅ | `__main__.py`, `transport/fastmcp_server.py` |
| **AC-F2** | Pydantic v2 input validation; structured MCP errors | 🚧 input validation ✅; MCP error envelope is FastMCP's concern | `tools/_tool.py::Tool.__call__` |
| **AC-F3** | bson Extended JSON output + untrusted-data delimiters | ✅ | `security/untrusted_data.py` |
| **AC-O1** | Multi-stage Dockerfile, distroless, non-root | ✅ | `deploy/docker/Dockerfile` |
| **AC-O2** | Helm/Kustomize for AKS with CSI cert mount | ✅ | `deploy/helm/mongodb-mcp-py/` |
| **AC-O3** | `/healthz` + `/readyz` | ✅ | `transport/operational.py` |
| **AC-O4** | `/metrics` Prometheus with tool latency + auth failures | ✅ | `logging/metrics.py`, `transport/operational.py` |
| **AC-S01** | Secrets via `SecretStr`, redactor over substring match | ✅ | `config/settings.py`, `logging/redaction.py` |
| **AC-S02** | Tools constrained to `{metadata, read}` op types | ✅ | `tools/_registry.py` |
| **AC-S03** | `wrap_untrusted_data` + per-tool lint rule | 🚧 wrapper ✅; auto-enforcing lint rule pending | `security/untrusted_data.py` |
| **AC-S04** | Pinned deps, pip-audit, SBOM, signed releases | ✅ | CI workflow, `release.yml`, `uv.lock` |
| **AC-S05** | No shell/eval/exec; `maxTimeMS` + result caps; `extra='forbid'` | ✅ | `Settings`, `Session.max_*`, `tools/_cursor.py::collect_capped` |
| **AC-S06** | `request_confirmation` helper + `tool.confirmation_required` log | ✅ | `security/elicitation.py` |
| **AC-S07** | OAuth/JWKS on HTTP; scope-per-operation-type | ✅ | `transport/fastmcp_server.py::_build_oauth_provider` + `_build_auth_check_for_operation_type` |
| **AC-S08** | structlog JSON + OTel spans; per-tool envelope | ✅ | `logging/setup.py`, `tools/_runner.py` |
| **AC-S09** | Signed container image; no `pip install`; SLSA L3 | ✅ | `.github/workflows/release.yml`, `docs/IMAGE_VERIFICATION.md` |
| **AC-S10** | Per-request `Session` isolation; concurrent-sessions integration test | 🚧 Session class + per-session redaction ✅; testcontainers concurrent-sessions integration test pending | `session/session.py` |
| **AC-C1** | No destructive code paths (3-layer enforcement) | ✅ | `scripts/check_no_destructive.sh`, `tools/_registry.py` runtime guard |
| **AC-C2** | X.509-only connection strings | ✅ | `config/connection_string.py`, `config/settings.py::_validate_x509` |

**Closed: 16 of 19. Partial: 3 (AC-F2, AC-S03, AC-S10).**

---

## Strengths of the Python implementation

- **Single AC-per-slice phase plan was followed end-to-end.** Twelve phases,
  every one ships with tests + matrix update + commit. No "we'll add tests
  later" technical debt.
- **Coverage is consistently high.** 98.7% line + branch across the codebase.
  Tests focus on contracts (input validation, telemetry envelope shape,
  cap enforcement), not implementation details.
- **Defense-in-depth on the AC-C1 invariant.** Three independent layers
  reject destructive operations: the CI grep gate
  (`scripts/check_no_destructive.sh`), the runtime registration guard
  (`ToolRegistry.register`), and code review. The aggregate-pipeline
  validator adds a fourth layer specifically against `$out` / `$merge`
  smuggling through a read-typed tool.
- **Session isolation works at the unit level.** The
  `bind_session_registry` contextvar means two concurrent threads with
  different connection strings get isolated redaction sets. Unit-tested
  in `test_session.py::TestConcurrentSessionIsolation`.
- **bson Extended JSON v2 RELAXED for tool output.** ObjectId, datetime,
  Decimal128 keep their type identity over the wire instead of being
  stringified. Phase 5 wave 2.
- **Mock-OIDC auth tests exercise the real cosign-able shape.** RSA-2048
  keypair, respx-mocked JWKS, `ASGITransport(server.http_app())` — auth
  boundary verified end-to-end without needing a live OIDC.
- **Signed-release pipeline is operator-facing.** `IMAGE_VERIFICATION.md`
  is written for the cluster admin, with the load-bearing
  `--certificate-identity-regexp` flag called out specifically.

---

## Weaknesses / open gaps

The doc would be useless if it pretended the Python implementation has no
holes. Three are still open:

- **AC-F2 partial — "structured MCP errors".** Pydantic input validation
  fires correctly and raises `ValidationError`, which the runner records
  as `tool.failed` with `error_class="ValidationError"`. The MCP-protocol
  error envelope (how that surfaces back to the client) is FastMCP's
  responsibility; whether FastMCP's default mapping satisfies the AC text
  is a check the TS team or a reviewer should sign off on.
- **AC-S03 partial — lint rule pending.** `wrap_untrusted_data` exists and
  every shipped tool funnels output through it via `run_tool`. But a new
  developer writing a tool that returns directly past `run_tool` (or a
  Phase-3+ ruff rule asserting wrapper usage on every DB-content tool)
  doesn't yet exist. Today the registration guard + the runner pattern
  enforce it by construction; an explicit lint rule would catch
  intentional bypass.
- **AC-S10 partial — concurrent-sessions integration test pending.** The
  Session class + per-session redaction are tested at the unit level
  (`TestConcurrentSessionIsolation`). The PLAN names a testcontainers
  integration test "with two concurrent sessions with different
  connection strings" that asserts no log cross-contamination across the
  wire. Lift from unit to integration is small; not yet done.

No prompt-eval suite (AC-S03 mentions tests against Claude + GPT). The
infrastructure for it doesn't exist — landing it is a Phase 5+ open item
that didn't make this build.

Performance was not measured. The cursor caps prove worst-case latency
and memory, but p50 / p99 numbers and cold-start time on real
infrastructure haven't been collected. Easy to fix with a `make load-test`
target once a target cluster exists.

---

## Open questions for the TS team

The fairest version of this comparison answers these for both
implementations:

1. **OWASP coverage**: which ACs is TS partial on, and what would close
   them?
2. **AC-S01 substantive proof**: does TS have an end-to-end log-capture
   test against a real tool call that greps for the connection string?
   (Python does — `test_list_databases_e2e.py::test_redaction_on_real_tool_call`.)
3. **AC-S07 scope-per-operation-type**: does TS map auth scopes to
   `operation_type` per tool, or is the entire server gated by a single
   scope? Per-tool is the AC text; uniform gating is easier to ship.
4. **AC-S10 concurrency proof**: same question — unit-level isolation
   or a real testcontainers run?
5. **AC-O3 readyz semantics**: does TS check Mongo ping AND JWKS, or just
   one? (Python checks Mongo ping; JWKS reachability is implicit via the
   Settings boot gate.)
6. **AC-O4 metric labels**: does TS distinguish read vs metadata in the
   latency histogram label set? (Python does.)
7. **Performance numbers**: cold-start + p50/p99/p99.9 on a known
   hardware profile, same workload on both sides.
8. **Supply-chain attestation type**: cosign + SLSA L3 + CycloneDX SBOM
   is what Python ships. Does TS attach the equivalent set? Through what
   GH Action versions?

---

## Decision rubric

The dimensions don't carry equal weight. A suggested weighting (the team
should debate this before the meeting, not after):

| Weight | Dimension | Rationale |
|---|---|---|
| **High** | Security posture | This is a security-critical proof of concept; OWASP coverage is the load-bearing reason for either implementation. |
| **High** | Supply chain | The signed-image-only install model (AC-S09) is non-negotiable. If either side can't sign + attest at release, it can't ship. |
| **High** | Team familiarity | The thing has to be debuggable at 2am by oncall. Language is the biggest input to that. |
| **Medium** | Operability | Both implementations target k8s. Differences in helm chart + observability are real but not deal-breakers. |
| **Medium** | Extensibility | New tools will land. Cost per tool matters but isn't the dominant cost. |
| **Lower** | Performance | Both are read/metadata workloads with maxTimeMS caps. Throughput differences inside the cap aren't user-visible. |
| **Lower** | Test posture | Both will keep adding tests after the decision. Today's count is a snapshot, not a destiny. |

If TS scores meaningfully higher on team familiarity (it's a fork of the
official upstream — already-known codebase), that's a reasonable basis
for picking TS even if Python scores higher on security posture, *as
long as* the TS team commits to closing the remaining ACs on the same
timeline.

If neither scores meaningfully higher across the weighted dimensions,
default to **Python** — it's the from-scratch implementation that
internalized the security model end-to-end, rather than retrofitting it
onto an upstream the team doesn't own.

---

## What "done" means

This document is "done" when:

- TS team has filled in their column in the scoring table.
- TS team has answered the open questions above.
- The team has met, picked one, and updated this document with a
  **DECISION** section at the top explaining the choice and the
  rationale.
- The other implementation's repo gets a top-level archive notice
  pointing at the chosen one.

Until then, both implementations stay green on CI.
