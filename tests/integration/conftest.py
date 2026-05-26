"""Integration test fixtures.

Requires a running Docker daemon. If Docker isn't reachable (e.g. local
Windows dev where Docker Desktop isn't running) the ``mongo_container``
fixture calls ``pytest.skip`` so the whole integration suite is skipped
cleanly rather than failing with an opaque connection error.

CI runs these on Linux where Docker is present.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest


@pytest.fixture(scope="session")
def mongo_container() -> Iterator[Any]:
    """Start a MongoDB container for the duration of the test session.

    Pinned image so CI runs and local runs see the same Mongo version. The
    container's default credentials (test/test) and ``test`` database are
    fine for our purposes — the tests only read default DB names.
    """
    pytest.importorskip("testcontainers.mongodb")
    from testcontainers.mongodb import MongoDbContainer

    # Construction of MongoDbContainer / its internal Docker client AND .start()
    # can both raise DockerException when the daemon is unreachable, so wrap
    # the whole setup in one try/except.
    try:
        container = MongoDbContainer("mongo:7.0")
        container.start()
    except Exception as exc:  # noqa: BLE001 — any failure here is "Docker not usable"
        pytest.skip(f"Could not start MongoDB testcontainer (Docker reachable?): {exc}")

    try:
        yield container
    finally:
        try:
            container.stop()
        except Exception:  # noqa: BLE001 — teardown is best-effort
            pass
