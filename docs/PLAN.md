# Build Plan

This is the phase-by-phase build order. Each phase produces something
runnable and testable. **Don't merge phase N+1 until phase N is green.**

| Phase | Goal | Done when |
|---|---|---|
| 0 | Foundations | CI green on an empty repo with lint/typecheck/test scaffolding |
| 1 | Config + secrets + X.509 + logging skeleton | `python -m mongodb_mcp_py` loads settings, logs a startup line, exits cleanly |
| 2 | Telemetry | OTel SDK wired; sample span emitted; OTLP endpoint configurable |
| 3 | Session + safety scaffolding | `Session` class + `wrap_untrusted_data` + registration guard, all tested |
| 4 | First read tool — `list-databases` | End-to-end against testcontainers MongoDB; redaction test on a real tool call |
| 5 | Remaining Mongo read/metadata tools | All 9 Mongo tools shipped, each follows phase-4 pattern |
| 6 | Atlas client + Atlas read tools | All 8 Atlas tools shipped against a recorded VCR cassette |
| 7 | HTTP transport + OAuth | Streamable HTTP works; mock-OIDC integration test green |
| 8 | Elicitation infra | `request_confirmation` helper + telemetry; tested without destructive tools |
| 9 | Operational endpoints | `/healthz`, `/readyz`, `/metrics` |
| 10 | Container + Helm | distroless image builds, Helm chart deploys to a local kind cluster |
| 11 | Supply chain signing | cosign + SLSA provenance + SBOM published on release |
| 12 | Comparison doc | TS-vs-Python scoring rubric ready for the team review |

---

## Decision log

Decisions we've already made, and why. Future PRs that overturn one of these
should update this file and reference the new decision in the commit message.

### D1. FastMCP 2.0 over `mcp.server.fastmcp`

The bundled FastMCP 1.0 in the official MCP SDK is bare-bones; we'd build
OAuth, scope mapping, and JWKS caching ourselves. FastMCP 2.0 (jlowin/fastmcp)
has built-in enterprise auth providers including Azure, which matches our
deployment target. The OAuth quality difference is the deciding factor for
AC-S07.

### D2. PyMongo sync over Motor

The user story says "lean PyMongo sync for v1 simplicity" and we agree. The
per-request `MongoClient` lifecycle (AC-S10) is trivial with sync clients —
construct in the session, close in the session's `__exit__`. With Motor we'd
be juggling async cleanup across the FastMCP middleware boundary.

If we hit throughput limits later we can switch to Motor; the tool functions
will be small enough to convert mechanically.

### D3. `pyjwt[crypto]` + manual JWKS, not authlib

FastMCP 2.0's `JWTVerifier` covers this internally. `pyjwt` is here as a
fallback for any custom path we need (e.g. custom scope claims). One JWT
library, one JWKS cache; we don't want two competing implementations to audit.

### D4. distroless Python in the final image

The story says "distroless or :slim with shell removed". distroless is
simpler — Google maintains it, no shell to remove, no package manager to
chroot away. Build stage uses `python:3.12-slim`; final stage is
`gcr.io/distroless/python3-debian12`. Trade-off: harder to debug a running
container, but that's a feature for a security-critical service.

### D5. `update` tools are out of v1

The user story's "In scope" section listed `update tools (update-many,
rename-collection)` with no qualifier, but AC-S02 forbids
`operation_type='update'`. We treat the AC as authoritative and the in-scope
line as a draft leftover. No update tools ship in v1.

### D6. `uv` over Poetry

The story preferences `uv.lock`. uv resolves and locks faster, has better
CI caching, and the AC-S04 SBOM/license tooling integrates cleanly. The
lockfile must be committed.

### D7. AC-C1 enforced in three layers

Belt, braces, and a third belt:
1. **Runtime registration guard** (Phase 3) — raises if a tool declares
   `operation_type` in `{create, update, delete, connect}`.
2. **CI grep gate** (`scripts/check_no_destructive.sh`) — fails build if any
   pattern like `delete_one(`, `drop_database(` appears in `src/`.
3. **Code review** — the story is explicit; reviewers reject PRs that
   reintroduce destructive code.

Any one of these would catch most regressions; together they catch all of them.

### D8. Secret redaction by substring, not equality

Connection strings appear interpolated inside larger log messages
(`"connecting to mongodb://...@host"`). Equality matching misses these.
Substring matching with a length floor (8 chars) is robust to the cases that
actually matter in practice.

### D9. MCP06 naming

OWASP renamed MCP06 from "Intent Flow Subversion" to "Prompt Injection via
Contextual Payloads" during the beta. We use the current title in code/docs
and keep the old name in the README for grep-ability.

---

## Open questions

Things we'll have to decide as phases land. Add to this list when you spot one.

1. **Atlas API auth mechanism.** Atlas's HTTP API supports both Digest auth
   and Bearer token. Which is preferred for service accounts? Check ops docs
   before Phase 6.
2. **Healthz vs readyz semantics.** Should `/healthz` ping Mongo, or only
   `/readyz`? Story says readyz pings; healthz semantics unspecified — propose
   "healthz = process alive, readyz = dependencies reachable."
3. **CSI driver pattern.** Azure CSI for Key Vault has two common patterns
   (managed identity vs. workload identity). Pick one for the Helm example,
   document the other as a comment.
4. **Prompt-eval suite scope.** AC-S03 requires accuracy tests "against at
   least Claude and GPT." How many prompts, what budget? Propose a small
   golden set (~20 prompts × 2 models) with manual review of any drift.
