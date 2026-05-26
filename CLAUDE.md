# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

A hardened Python MCP server for MongoDB — **read/metadata only**, **X.509-only auth**, targeting the OWASP MCP Top 10 (2025). Built in parallel with a hardened fork of the TS upstream `mongodb-js/mongodb-mcp-server`; one will be picked for prod and the other archived. Currently at **Phase 1 of 12** (see `docs/PLAN.md`) — Phase 1 = config + secrets + X.509 + logging skeleton. Most modules under `src/mongodb_mcp_py/` (session, security, tools, atlas, transport) are still empty packages waiting on later phases.

## Common commands

Use the Makefile — `make ci` is exactly what GitHub Actions runs (`.github/workflows/ci.yml`).

```bash
uv sync --all-extras                  # setup; uv.lock is committed and CI uses --frozen
uv run pre-commit install             # installs the AC-C1 grep + ruff + secret-scan hooks

make ci                               # lint + typecheck + tests + bandit + pip-audit + AC-C1 gate
make test                             # full pytest with coverage; fails under 80%
make test-unit                        # uv run pytest -m unit
make test-integration                 # uv run pytest -m integration  (requires Docker / testcontainers)
make lint                             # ruff check + ruff format --check
make typecheck                        # mypy --strict on src and tests
make security                         # bandit + ./scripts/check_no_destructive.sh
make audit                            # pip-audit --strict on the locked tree
make run-stdio                        # python -m mongodb_mcp_py
make run-http                         # MDB_MCP_TRANSPORT=http python -m mongodb_mcp_py

# Single test:
uv run pytest tests/unit/test_connection_string.py::TestRejection::test_tls_false_is_rejected -v

# Standalone AC-C1 check (also runs in pre-commit + CI):
./scripts/check_no_destructive.sh src
```

Python 3.12+. uv is the only supported package manager (decision D6 in `docs/PLAN.md`). Test markers: `unit`, `integration`, `security` — `--strict-markers` is on, so any new marker must be declared in `pyproject.toml`.

## Architecture — the load-time security gate

`__main__.py` is intentionally thin: instantiate `Settings()`, configure logging, hand off. **Anything that can fail must fail here, before any tool runs.** The Settings pipeline (`src/mongodb_mcp_py/config/settings.py`) enforces three acceptance criteria during construction:

1. **AC-C2 (X.509-only):** `field_validator("connection_string")` calls `validate_x509_connection_string` (`config/connection_string.py`). It runs pymongo's `parse_uri(validate=True)` and asserts: no username, no password, `authMechanism=MONGODB-X509`, `authSource=$external`, `tls=true`, non-empty `tlsCertificateKeyFile`. **All** failures are collected before raising — operators get one error listing every problem, not fix-one-find-another. Two pymongo gotchas that future-you will trip over:
    - pymongo 4.17 returns `parsed["options"]` as a plain dict with **camelCase** keys; the validator normalizes to lowercase right after parsing.
    - pymongo's `validate=True` calls `open()` on `tlsCertificateKeyFile`; an empty value would raise `FileNotFoundError`. The validator pre-strips an empty cert option from the URI via `_strip_empty_cert_file_option` so the CERT_FILE_REQUIRED check fires cleanly instead.
    - The docstring claims the cert file need not exist at startup (Azure CSI mounts late). In practice `validate=True` still does `open()`, so a declared-but-missing path will still raise — only an empty/whitespace value is handled gracefully. If you need to support late-mount paths, this is a deeper fix.

2. **AC-S07 (OAuth required for remote HTTP):** `model_validator(mode="after")` rejects `transport=http` on any host outside `_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}` unless both `oauth_issuer` and `oauth_audience` are set.

3. **AC-S05 (extra='forbid') and AC-S10 (immutability):** `SettingsConfigDict(extra="forbid", frozen=True)`. Unknown env vars are ignored (pydantic-settings behavior); unknown kwargs in code raise. The frozen flag is what makes per-request scoping real in later phases.

Pydantic's `ValidationError` is wrapped to `SettingsError` in `Settings.__init__` so `__main__.py` doesn't need to import pydantic.

## Architecture — secrets and logging

Two layers of defense, both required:

- **Layer 1 — typing.** Every credential field is `SecretStr` (`connection_string`, `atlas_client_secret`). Accidental `str(settings)` prints `**********`. **Never add a `str` field for anything that names a credential**, even if it might also be a non-secret.
- **Layer 2 — the redactor.** `logging/redaction.py` owns a process-global, append-only `SecretRegistry` (`get_global_registry()`). The structlog processor `SecretRedactor` walks every `event_dict` and substring-replaces any registered secret with `***REDACTED***`. Substring (not equality) because connection strings appear interpolated inside larger messages. Values shorter than 8 chars are not registered (pathological-redaction guard).

When a secret is loaded (e.g. the connection string from Settings), it MUST be `.register()`'d with the global registry — the redactor is a safety net, not the first line. Prefer log-call shape `log.info("...", redacted_uri=mask(uri))` over `uri=uri`.

`logging/setup.py::configure_logging` configures both structlog **and** the stdlib root logger so PyMongo/uvicorn/OpenTelemetry output also flows through the JSON renderer. The redactor processor must run **before** `JSONRenderer` in the processor chain. Per-request context (`mcp_session_id`, `auth_sub`, `request_id`) flows via `structlog.contextvars.merge_contextvars` — that's what makes AC-S10 session isolation real later.

`logging/events.py::EventID` is a `StrEnum` of stable event names. Use the enum at log call sites — typos in raw event strings drift into prod queries.

## Hard rules (from `CONTRIBUTING.md` and decision log)

- **AC-C1 — no destructive MongoDB ops in `src/`.** Three layers enforce this: (a) the runtime registration guard rejecting `operation_type ∈ {create, update, delete, connect}` (Phase 3, not yet built), (b) `scripts/check_no_destructive.sh` greps `src/` for `delete_one(`, `drop_database(`, `deleteCluster`, etc. — runs in pre-commit and CI, (c) code review. The only escape hatch is the line marker `# AC-C1-OK: <reason>`; it's allowed in `tests/` for testcontainers cleanup and requires reviewer sign-off. **Never add it to `src/`.** Never bypass with `--no-verify`.

- **Pydantic v2 only.** Do not import from `pydantic.v1`.

- **Sync, not async.** PyMongo sync is the chosen path (decision D2). Tools are sync functions. Don't add an async tool without opening an issue first — mixing async/sync inside one FastMCP server has session-lifecycle gotchas.

- **Update tools are explicitly out of v1** (decision D5). AC-S02 forbids `operation_type='update'`. The in-scope line in the user story that mentions update tools is a draft leftover; the AC is authoritative.

- **Every new tool needs:** a Pydantic input model with `model_config = ConfigDict(extra='forbid')`; `operation_type` declared and ∈ `{metadata, read}`; output passed through `wrap_untrusted_data(...)` (Phase 3); a testcontainers unit test; and an entry in `docs/AC_MATRIX.md` if it touches an AC.

- **Phased build.** `docs/PLAN.md` is the build order. Don't merge phase N+1 until phase N is green. The "Decision log" in that file records choices already made (FastMCP 2.x not 1.x, PyMongo sync not Motor, distroless final image, uv not Poetry, etc.) — overturn a decision in a dedicated PR that updates the log, not as a side effect of feature work.

## Testing patterns worth knowing before writing tests

`tests/conftest.py` carries non-obvious fixtures that any test touching connection-string code needs:

- `dummy_cert_path` (session-scoped): writes a real `.pem` file under `tmp_path_factory` and returns its POSIX path. Use this for `tlsCertificateKeyFile=` — pymongo's `validate=True` path opens the file, so hardcoded paths like `/etc/mongodb/x509.pem` (POSIX-only, won't exist) will raise `FileNotFoundError` on Windows or any clean CI box.
- `_mock_pymongo_srv_resolver` (autouse): monkeypatches `pymongo.synchronous.uri_parser._SrvResolver` with a fake that returns a canned host derived from the fqdn. Without it, every `mongodb+srv://example.mongodb.net/...` URI tries live DNS and fails with `ConfigurationError`. Integration tests that need real SRV must override this fixture.
- `valid_x509_uri`: the reference URI using `dummy_cert_path`. Use it instead of constructing one inline.
- `clean_env`: strips `MDB_MCP_*` and `OTEL_*` so pydantic-settings doesn't inherit the developer's shell.
- `reset_secret_registry`: clears the append-only registry between tests — the only place this is allowed.

Coverage gate is `--cov-fail-under=80` (currently ~92%).
