"""AC-C2 — X.509-only connection string validator.

Matrix of positive + negative cases covering every individual failure code
plus the supplied example string.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mongodb_mcp_py.config.connection_string import (
    X509ValidationError,
    validate_x509_connection_string,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


# --------------------------------------------------------------------------- #
# Positive cases
# --------------------------------------------------------------------------- #
class TestValidUris:
    def test_supplied_example_string_is_accepted(self, valid_x509_uri: str) -> None:
        """The exact format ops gave us must pass."""
        validate_x509_connection_string(valid_x509_uri)  # no exception

    def test_unencoded_dollar_external_is_accepted(self, dummy_cert_path: str) -> None:
        """Some clients pass '$external' literally; PyMongo accepts either form."""
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?authSource=$external"
            "&authMechanism=MONGODB-X509"
            "&tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        validate_x509_connection_string(uri)

    def test_non_srv_scheme_is_accepted(self, dummy_cert_path: str) -> None:
        """Self-hosted Mongo uses plain mongodb:// — still valid if X.509."""
        uri = (
            "mongodb://node-1:27017,node-2:27017/"
            "?authSource=%24external"
            "&authMechanism=MONGODB-X509"
            "&tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        validate_x509_connection_string(uri)


# --------------------------------------------------------------------------- #
# Negative cases — one per ValidationFailure code
# --------------------------------------------------------------------------- #
class TestRejection:
    def test_username_is_rejected(self, dummy_cert_path: str) -> None:
        uri = (
            "mongodb+srv://alice@example.mongodb.net/"
            "?authSource=%24external"
            "&authMechanism=MONGODB-X509"
            "&tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        codes = {f.code for f in ei.value.failures}
        assert "USERNAME_FORBIDDEN" in codes

    def test_password_is_rejected(self, dummy_cert_path: str) -> None:
        uri = (
            "mongodb+srv://alice:hunter2@example.mongodb.net/"
            "?authSource=%24external"
            "&authMechanism=MONGODB-X509"
            "&tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        codes = {f.code for f in ei.value.failures}
        assert {"USERNAME_FORBIDDEN", "PASSWORD_FORBIDDEN"} <= codes

    def test_wrong_auth_mechanism_is_rejected(self, dummy_cert_path: str) -> None:
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?authSource=%24external"
            "&authMechanism=SCRAM-SHA-256"
            "&tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        assert any(f.code == "AUTH_MECHANISM_INVALID" for f in ei.value.failures)

    def test_missing_auth_mechanism_is_rejected(self, dummy_cert_path: str) -> None:
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?authSource=%24external"
            "&tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        assert any(f.code == "AUTH_MECHANISM_INVALID" for f in ei.value.failures)

    def test_wrong_auth_source_is_rejected(self, dummy_cert_path: str) -> None:
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?authSource=admin"
            "&authMechanism=MONGODB-X509"
            "&tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        assert any(f.code == "AUTH_SOURCE_INVALID" for f in ei.value.failures)

    def test_tls_false_is_rejected(self, dummy_cert_path: str) -> None:
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?authSource=%24external"
            "&authMechanism=MONGODB-X509"
            "&tls=false"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        assert any(f.code == "TLS_REQUIRED" for f in ei.value.failures)

    def test_missing_cert_file_is_rejected(self) -> None:
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?authSource=%24external"
            "&authMechanism=MONGODB-X509"
            "&tls=true"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        assert any(f.code == "CERT_FILE_REQUIRED" for f in ei.value.failures)

    def test_empty_cert_file_is_rejected(self) -> None:
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?authSource=%24external"
            "&authMechanism=MONGODB-X509"
            "&tls=true"
            "&tlsCertificateKeyFile="
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        assert any(f.code == "CERT_FILE_REQUIRED" for f in ei.value.failures)

    def test_malformed_uri_is_rejected(self) -> None:
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string("not://a/valid/mongo uri")
        assert any(f.code == "MALFORMED_URI" for f in ei.value.failures)

    def test_multiple_failures_are_reported_together(self) -> None:
        """A URI with several problems should list ALL of them in one error."""
        uri = "mongodb+srv://alice:pw@example.mongodb.net/?authSource=admin&tls=false"
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        codes = {f.code for f in ei.value.failures}
        # At minimum: user, password, authMechanism, authSource, tls, cert file
        assert {
            "USERNAME_FORBIDDEN",
            "PASSWORD_FORBIDDEN",
            "AUTH_MECHANISM_INVALID",
            "AUTH_SOURCE_INVALID",
            "TLS_REQUIRED",
            "CERT_FILE_REQUIRED",
        } <= codes

    def test_error_message_names_failures(self, dummy_cert_path: str) -> None:
        """Error message must name *what* failed so ops can fix it."""
        uri = (
            "mongodb+srv://example.mongodb.net/"
            "?tls=true"
            f"&tlsCertificateKeyFile={dummy_cert_path}"
        )
        with pytest.raises(X509ValidationError) as ei:
            validate_x509_connection_string(uri)
        msg = str(ei.value)
        assert "authMechanism" in msg
        assert "authSource" in msg


# --------------------------------------------------------------------------- #
# Parametrised positive sweep — every variation of the supplied template
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "host_part",
    [
        "example.mongodb.net",
        "cluster0.abc123.mongodb.net",
        "my-self-hosted.internal:27017",
    ],
)
@pytest.mark.parametrize(
    "cert_filename",
    ["client.pem", "x509.pem", "cert.pem"],
)
def test_valid_uri_variations(
    host_part: str, cert_filename: str, tmp_path: Path,
) -> None:
    cert_file = tmp_path / cert_filename
    cert_file.write_text("dummy cert content\n")
    scheme = "mongodb+srv" if "mongodb.net" in host_part else "mongodb"
    uri = (
        f"{scheme}://{host_part}/"
        f"?authSource=%24external"
        f"&authMechanism=MONGODB-X509"
        f"&tls=true"
        f"&tlsCertificateKeyFile={cert_file.as_posix()}"
    )
    validate_x509_connection_string(uri)
