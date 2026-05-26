# =============================================================================
# Hardened production image for mongodb-mcp-py (AC-O1, AC-S09).
#
# Two stages:
#   1. builder: python:3.12-slim with uv. Resolves the FROZEN uv.lock and
#      installs every dep + the package itself into a virtualenv at
#      /opt/venv. No editable install — the final image carries the
#      package's source under site-packages, not as a bind-mount.
#   2. final: gcr.io/distroless/python3-debian12:nonroot. No shell, no
#      package manager, no apt — the entire attack surface is `python` +
#      the installed wheels. Runs as the distroless `nonroot` user
#      (uid 65532).
#
# OCI labels per AC-S09 so the image identifies itself when scanned by
# the cluster's admission controller / SBOM tooling.
# =============================================================================

# -----------------------------------------------------------------------------
# Builder stage — has shell, pip, uv. Discarded.
# -----------------------------------------------------------------------------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON=python3.12 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

# Pin uv so the dep resolution matches CI's. Bump deliberately.
RUN pip install --no-cache-dir "uv==0.11.16"

WORKDIR /build

# Copy lock/manifest first so layer caching survives source changes.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

# --frozen: refuse to re-resolve; --no-dev: skip dev extras;
# --no-editable: install as a regular package so the final image doesn't
# depend on a writable working directory.
RUN uv venv "$VIRTUAL_ENV" --python "$UV_PYTHON" \
    && uv sync --frozen --no-dev --no-editable

# -----------------------------------------------------------------------------
# Final stage — distroless Python 3, non-root, no shell.
# -----------------------------------------------------------------------------
FROM gcr.io/distroless/python3-debian12:nonroot

# OCI image identification (AC-S09 — admission controllers can verify the
# source the image was built from).
LABEL org.opencontainers.image.source="https://github.com/your-org/mongodb-mcp-py" \
      org.opencontainers.image.title="mongodb-mcp-py" \
      org.opencontainers.image.description="Hardened Python MCP server for MongoDB" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.documentation="https://github.com/your-org/mongodb-mcp-py#readme"

# Copy the populated venv. The package is installed inside it as a regular
# wheel (no source-mount), so PATH is the only thing that needs to know
# where Python looks.
COPY --from=builder /opt/venv /opt/venv

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Distroless `nonroot` user is uid 65532. No useradd/groupadd needed —
# the user already exists in the base image.
USER nonroot

# Streamable HTTP transport listens here. Stdio mode doesn't use the port
# but EXPOSE is documentation-only anyway.
EXPOSE 8080

ENTRYPOINT ["python", "-m", "mongodb_mcp_py"]
