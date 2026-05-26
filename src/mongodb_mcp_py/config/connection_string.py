"""X.509 connection-string validator (AC-C2).

A MongoDB connection string accepted by this server MUST satisfy ALL of:

  1. Contains no username and no password.
  2. ``authMechanism=MONGODB-X509``.
  3. ``authSource=$external`` (URL-encoded as ``%24external``).
  4. ``tls=true``.
  5. ``tlsCertificateKeyFile`` is present and non-empty.

The file at ``tlsCertificateKeyFile`` is NOT required to exist at startup —
Azure mounts the cert via CSI driver after the pod is scheduled and the
filesystem may not yet contain it when we parse the URI. We only validate
that the parameter is *declared*.

This module is intentionally free of side effects so it can be unit-tested
in isolation with a matrix of positive/negative cases.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pymongo import uri_parser
from pymongo.errors import InvalidURI

REQUIRED_AUTH_MECHANISM: Final[str] = "MONGODB-X509"
REQUIRED_AUTH_SOURCE: Final[str] = "$external"


@dataclass(frozen=True, slots=True)
class ValidationFailure:
    """A single, named reason validation failed. Used in error messages."""

    code: str
    message: str


class X509ValidationError(ValueError):
    """Raised when a connection string fails the X.509-only contract.

    Carries a list of ``ValidationFailure`` so callers (and tests) can
    distinguish *why* it failed without parsing strings.
    """

    def __init__(self, failures: list[ValidationFailure]) -> None:
        self.failures = failures
        details = "; ".join(f"[{f.code}] {f.message}" for f in failures)
        super().__init__(f"Connection string rejected: {details}")


def _strip_empty_cert_file_option(uri: str) -> str:
    """Drop ``tlsCertificateKeyFile=`` (empty value) from the URI's query.

    pymongo's ``validate=True`` path calls ``open()`` on the cert path; an
    empty value raises FileNotFoundError before our own checks can run.
    Stripping the empty option lets pymongo parse the rest of the URI; the
    CERT_FILE_REQUIRED check below then fires on the now-absent option.
    """
    parts = urlsplit(uri)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept = [
        (k, v)
        for k, v in pairs
        if not (k.lower() == "tlscertificatekeyfile" and not v.strip())
    ]
    if len(kept) == len(pairs):
        return uri
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment)
    )


def validate_x509_connection_string(uri: str) -> None:
    """Validate that ``uri`` is X.509-only and acceptable.

    Raises:
        X509ValidationError: if ANY required condition is not met. All failures
            are collected before raising, so a single error message lists every
            problem at once — better DX for ops than fix-one-find-another.
    """
    failures: list[ValidationFailure] = []

    # First, parse. A malformed URI is its own failure mode.
    try:
        parsed = uri_parser.parse_uri(
            _strip_empty_cert_file_option(uri), validate=True
        )
    except (InvalidURI, ValueError) as exc:
        raise X509ValidationError(
            [ValidationFailure(code="MALFORMED_URI", message=str(exc))]
        ) from exc

    # 1. No username, no password.
    if parsed.get("username"):
        failures.append(
            ValidationFailure(
                code="USERNAME_FORBIDDEN",
                message="username/password auth is not supported; remove the username",
            )
        )
    if parsed.get("password"):
        failures.append(
            ValidationFailure(
                code="PASSWORD_FORBIDDEN",
                message="username/password auth is not supported; remove the password",
            )
        )

    # pymongo 4.17 returns options as a plain dict with camelCase keys
    # (e.g. "authMechanism"); older releases returned a case-insensitive dict,
    # which is what the lookups below originally assumed. Normalize to
    # lowercase so the checks read the same regardless of pymongo version.
    raw_options = parsed.get("options") or {}
    options = {k.lower(): v for k, v in raw_options.items()}

    # 2. authMechanism=MONGODB-X509
    auth_mechanism = options.get("authmechanism")
    if auth_mechanism != REQUIRED_AUTH_MECHANISM:
        failures.append(
            ValidationFailure(
                code="AUTH_MECHANISM_INVALID",
                message=(
                    f"authMechanism must be '{REQUIRED_AUTH_MECHANISM}', "
                    f"got '{auth_mechanism or '<missing>'}'"
                ),
            )
        )

    # 3. authSource=$external
    auth_source = options.get("authsource")
    if auth_source != REQUIRED_AUTH_SOURCE:
        failures.append(
            ValidationFailure(
                code="AUTH_SOURCE_INVALID",
                message=(
                    f"authSource must be '{REQUIRED_AUTH_SOURCE}' "
                    f"(URL-encode as %24external), got '{auth_source or '<missing>'}'"
                ),
            )
        )

    # 4. tls=true. PyMongo normalizes this to a bool.
    tls = options.get("tls")
    if tls is not True:
        failures.append(
            ValidationFailure(
                code="TLS_REQUIRED",
                message=f"tls must be 'true', got '{tls!r}'",
            )
        )

    # 5. tlsCertificateKeyFile declared and non-empty.
    cert_file = options.get("tlscertificatekeyfile")
    if not cert_file or not str(cert_file).strip():
        failures.append(
            ValidationFailure(
                code="CERT_FILE_REQUIRED",
                message=(
                    "tlsCertificateKeyFile must be present and non-empty; "
                    "the file itself need not exist yet (Azure CSI mounts late)"
                ),
            )
        )

    if failures:
        raise X509ValidationError(failures)
