# Contributing

This is a security-critical proof of concept. Some of the usual "move fast"
norms don't apply. Read this before opening your first PR.

## Local setup

```bash
uv sync --all-extras
uv run pre-commit install
```

Then verify everything works:

```bash
make ci
```

If `make ci` is red on `main`, it's a bug — file an issue.

## Where to start

1. Read [`docs/PLAN.md`](docs/PLAN.md) to understand the phase you're working
   on and the phases it depends on. Don't skip ahead.
2. Read [`docs/AC_MATRIX.md`](docs/AC_MATRIX.md) to find the acceptance criteria
   you're implementing.
3. Every PR must update the AC matrix if it touches an AC. Reviewers check.

## House rules

### Never bypass the AC-C1 grep gate

If you genuinely need a destructive operation in a test fixture (e.g. cleaning
up a testcontainers Mongo instance), put it in `tests/` and use the
`# AC-C1-OK: <reason>` marker on the line. Reviewers will scrutinize every
new use of that marker. Production code under `src/` must never have one.

### Never log a raw secret

* All secret fields in `Settings` are `SecretStr`. Don't add a `str` field
  for anything that names a credential.
* When a secret is loaded, register it with `get_global_registry().register(...)`
  immediately. The redactor is the second line of defense, not the first.
* If your log line has a value you're not sure about, redact at the source:
  pass `redacted_uri=mask(uri)` rather than `uri=uri`.

### Every new tool needs:

1. A Pydantic input model with `model_config = ConfigDict(extra='forbid')`.
2. `operation_type` declared and ∈ {`metadata`, `read`}.
3. Output wrapped with `wrap_untrusted_data(...)`.
4. A unit test against a testcontainers Mongo.
5. An entry in `docs/AC_MATRIX.md` if it touches an AC's implementation list.

### Pydantic v2 only

We're on v2. Don't import from `pydantic.v1`.

### Async vs sync

The server runs PyMongo sync. Tools are sync functions. If you have a strong
reason to add an async tool, propose it in an issue first — mixing the two
in one FastMCP server has gotchas around the session lifecycle.

## PR checklist

- [ ] `make ci` passes locally
- [ ] AC matrix updated if applicable
- [ ] New tools have input model, operation_type, untrusted-data wrapper, tests
- [ ] No new secrets logged
- [ ] No new use of the `AC-C1-OK` marker without reviewer sign-off
