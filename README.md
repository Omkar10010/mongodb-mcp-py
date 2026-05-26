# mongodb-mcp-py

> Hardened Python MCP server for MongoDB. Read/metadata-only. X.509 client
> certificate authentication. Targets the OWASP MCP Top 10.

This is a **proof-of-concept** built in parallel with a hardened fork of the
upstream TypeScript `mongodb-js/mongodb-mcp-server`. After both implementations
land, the team will pick one for production based on security posture,
operability, performance, and team familiarity. The other will be archived.

> [!IMPORTANT]
> **There is no `pip install` path for end users.** The only supported install
> is the signed container image — see [AC-S09](docs/AC_MATRIX.md#mcp09-shadow-mcp-servers).

---

## What this server does (and doesn't)

| Capability | In v1 |
|---|---|
| Read tools: `find`, `aggregate`, `count`, `explain` | ✅ |
| Metadata tools: `list-databases`, `list-collections`, `collection-schema`, `collection-indexes`, `db-stats` | ✅ |
| Atlas read tools: orgs, projects, clusters, alerts, performance advisor, db users, access list | ✅ |
| Stdio transport | ✅ |
| Streamable HTTP transport with OAuth/OIDC | ✅ |
| Update tools (`update-many`, `rename-collection`) | ❌ Not in v1 |
| Destructive tools (`drop-*`, `delete-many`) | ❌ Code does not exist |
| Atlas write tools (`create-cluster`, `create-db-user`, ...) | ❌ Not in v1 |
| Username/password connection strings | ❌ Rejected at startup |
| Interactive setup CLI | ❌ Env-var only |
| MCP-UI components | ❌ |

The TS upstream toggles destructive tools off with a `readOnly` flag. **This
implementation removes them entirely** — the registration code raises if a tool
declares a forbidden `operation_type`, and a CI grep gate catches anyone who
tries to reintroduce them.

---

## Security model

Every requirement in the user story maps to a specific file or test. See
[`docs/AC_MATRIX.md`](docs/AC_MATRIX.md) for the full traceability table.

The OWASP MCP Top 10 (2025) categories we target:

| ID | Category | Where it's enforced |
|---|---|---|
| MCP01 | Token Mismanagement & Secret Exposure | `config/settings.py` (SecretStr), `logging/redaction.py` |
| MCP02 | Privilege Escalation via Scope Creep | `tools/_registry.py` (no `create/update/delete` ops) |
| MCP03 | Tool Poisoning | `security/untrusted_data.py` wrapper + linter check |
| MCP04 | Supply Chain | `uv.lock`, pip-audit, CycloneDX SBOM, cosign signing |
| MCP05 | Command Injection | ruff `S` rules, no `subprocess`/`eval`/`exec`, native BSON only |
| MCP06 | Prompt Injection via Contextual Payloads ¹ | wrapper helper, accuracy tests against Claude + GPT |
| MCP07 | Insufficient AuthN/AuthZ | `transport/oauth.py` JWKS validator, scope mapping |
| MCP08 | Lack of Audit & Telemetry | `logging/setup.py`, OpenTelemetry tracer |
| MCP09 | Shadow MCP Servers | Signed image only, no `pip install`, image labels |
| MCP10 | Context Injection & Over-Sharing | Per-request `Session`, no module-level state |

¹ OWASP renamed this from "Intent Flow Subversion" during the beta. Both names
appear in their docs as of writing; we use the current title and keep the old
one in this README for grep-ability.

---

## Getting started (developers)

### Prerequisites

* Python 3.12+
* [uv](https://github.com/astral-sh/uv) (`pip install uv` or [installer](https://docs.astral.sh/uv/getting-started/installation/))
* Docker (for integration tests via testcontainers)

### Setup

```bash
uv sync --all-extras
cp .env.example .env
# edit .env with a real X.509 connection string and cert path
```

### Run

```bash
# Stdio transport (for desktop MCP clients):
make run-stdio

# Streamable HTTP transport (loopback, no OAuth):
make run-http
```

### Test

```bash
make test            # full suite with coverage gate
make test-unit       # unit tests only (fast)
make test-integration  # spins up MongoDB via testcontainers
```

### CI checks (run locally before pushing)

```bash
make ci              # lint + typecheck + tests + bandit + pip-audit
```

The `make ci` target is what GitHub Actions runs. If it passes locally it
should pass in CI; if it doesn't, file an issue.

---

## Project layout

```
src/mongodb_mcp_py/
├── __main__.py              # console entry point; loads settings, configures logging
├── config/
│   ├── settings.py          # pydantic-settings; load-time gates for AC-C2 + AC-S07
│   └── connection_string.py # X.509 validator (AC-C2)
├── logging/
│   ├── setup.py             # structlog JSON pipeline (AC-S08)
│   ├── redaction.py         # SecretRedactor processor (AC-S01)
│   └── events.py            # EventID enum
├── session/                 # phase 3: per-request Session (AC-S10)
├── security/                # phase 3: untrusted-data wrapper (AC-S03), elicitation (AC-S06)
├── tools/                   # phases 4-6: Mongo + Atlas tool implementations
├── atlas/                   # phase 6: Atlas API client
└── transport/               # phase 7: OAuth, Streamable HTTP wiring
```

See [`docs/PLAN.md`](docs/PLAN.md) for the phase-by-phase build order.

---

## Status

All 12 phases of the build plan have shipped. The phase-by-phase log is in
[`docs/PLAN.md`](docs/PLAN.md); the AC traceability matrix is
[`docs/AC_MATRIX.md`](docs/AC_MATRIX.md); the side-by-side comparison
framework for the production-pick decision is in
[`docs/COMPARISON.md`](docs/COMPARISON.md).

Headline numbers:

* **17 read/metadata tools** ship: 9 Mongo (list-databases, list-collections,
  collection-indexes, collection-schema, db-stats, count, explain, find,
  aggregate) and 8 Atlas (list-orgs, list-projects, list-clusters,
  get-cluster, list-alerts, list-db-users, list-access-list, performance-advisor).
* **356 unit tests**, 98.7% line + branch coverage. 15 testcontainers
  integration tests (SKIPPED locally without Docker; CI runs them on Linux).
* **16 of 19 ACs fully closed**; 3 partial (AC-F2 input validation ✅ +
  structured MCP errors deferred to FastMCP, AC-S03 wrapper ✅ + linter
  rule pending, AC-S10 Session ✅ + testcontainers concurrent-sessions
  integration test pending).
* Signed container image on every release: cosign keyless via GitHub OIDC
  + SLSA build provenance + CycloneDX SBOM attestation, all pushed to the
  registry. Operator verification guide at
  [`docs/IMAGE_VERIFICATION.md`](docs/IMAGE_VERIFICATION.md).

## What's next

The Python and TS implementations are both at the team-review point. See
[`docs/COMPARISON.md`](docs/COMPARISON.md) for the scoring framework and
open questions for the TS team. The team meeting picks one for
production; the other gets archived.

---

## License

Apache-2.0.
