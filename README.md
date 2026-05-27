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

* **All 12 phases complete.**
* **388 unit tests** + **15 testcontainers integration tests**; **98.74%**
  line + branch coverage. Integration tests are SKIPPED locally without
  Docker; CI runs them on Linux.
* **16 of 19 ACs fully closed**; 3 partial — see [Known gaps](#known-gaps)
  below and [`docs/COMPARISON.md`](docs/COMPARISON.md) for the full
  side-by-side.
* **17 read/metadata tools** ship: 9 Mongo (list-databases, list-collections,
  collection-indexes, collection-schema, db-stats, count, explain, find,
  aggregate) and 8 Atlas (list-orgs, list-projects, list-clusters,
  get-cluster, list-alerts, list-db-users, list-access-list,
  performance-advisor).
* **Verified working end-to-end against real MongoDB Atlas** with an X.509
  client certificate; stdio transport drives Claude Desktop, HTTP transport
  passes the mock-OIDC OAuth suite.
* Signed container image on every release: cosign keyless via GitHub OIDC
  + SLSA build provenance + CycloneDX SBOM attestation, all pushed to the
  registry. Operator verification guide at
  [`docs/IMAGE_VERIFICATION.md`](docs/IMAGE_VERIFICATION.md).

---

## How to run

Four steps to a running server against your own Atlas cluster.

**1. Seed your environment file:**

```bash
cp .env.example .env
```

**2. Set the X.509 connection string.** It must include `authMechanism=MONGODB-X509`,
`authSource=$external`, `tls=true`, and `tlsCertificateKeyFile=<path>`; the
load-time gate (AC-C2) rejects everything else.

```bash
# .env
MDB_MCP_CONNECTION_STRING="mongodb+srv://cluster0.example.mongodb.net/?authMechanism=MONGODB-X509&authSource=%24external&tls=true&tlsCertificateKeyFile=/secrets/x509/client.pem"
```

**3. Run over stdio** (for Claude Desktop and other local MCP clients):

```bash
uv run python -m mongodb_mcp_py
```

**4. Run over Streamable HTTP** (for remote clients). On a non-loopback host
the OAuth issuer + audience are required at startup (AC-S07):

```bash
# .env (additions)
MDB_MCP_TRANSPORT=http
MDB_MCP_HTTP_HOST=0.0.0.0
MDB_MCP_HTTP_PORT=8080
MDB_MCP_OAUTH_ISSUER=https://login.microsoftonline.com/<tenant>/v2.0
MDB_MCP_OAUTH_AUDIENCE=api://mongodb-mcp-py

uv run python -m mongodb_mcp_py
```

---

## Known gaps

Three acceptance criteria are partially closed. None block the v1 production
pick; each has its working core in place and a precisely-scoped follow-up.

* **AC-F2 — structured MCP errors.** Pydantic v2 input validation is fully
  in place on every tool (`extra='forbid'`, type-checked, unit-tested), and
  validation failures bubble up cleanly. The remaining piece — the wire-level
  MCP error envelope — is delegated to FastMCP's protocol layer rather than
  re-shaped by this server. A reviewer call: own it or trust the framework.

* **AC-S03 — auto-enforcing linter for `wrap_untrusted_data`.** Every shipped
  tool already routes output through `wrap_untrusted_data` via
  `tools/_runner.py::run_tool`; the wrapper itself is exhaustively tested.
  What's missing is a custom ruff plugin that fails CI if a future tool
  forgets the call site. Belt-and-braces over the working runtime path.

* **AC-S10 — testcontainers concurrent-sessions integration test.** The
  per-request `Session`, per-session `SecretRegistry`, and `contextvars`
  binding all ship and are covered by a unit-level concurrency test
  (`test_session.py::TestConcurrentSessionIsolation`). The AC text names a
  specific testcontainers integration test that runs two concurrent sessions
  against a real MongoDB; that test is still pending and needs Docker in CI.

---

## License

Apache-2.0.
