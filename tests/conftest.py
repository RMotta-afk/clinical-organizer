from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12
from cryptography.x509.oid import NameOID

from clinical_organizer.credentials import CNPJ_OID


@pytest.fixture
def make_pfx():
    def create(cnpj: str, password: bytes) -> bytes:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic NFS-e test")])
        now = datetime.now(UTC)
        san = x509.SubjectAlternativeName(
            [x509.OtherName(CNPJ_OID, b"\x0c\x0e" + cnpj.encode("ascii"))]
        )
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=7))
            .add_extension(san, critical=False)
            .sign(key, hashes.SHA256())
        )
        return pkcs12.serialize_key_and_certificates(
            b"test", key, certificate, None, BestAvailableEncryption(password)
        )

    return create
