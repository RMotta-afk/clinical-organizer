import os
from dataclasses import dataclass, field
from datetime import UTC, datetime

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ObjectIdentifier

CNPJ_OID = ObjectIdentifier("2.16.76.1.3.3")
MAX_PFX_BYTES = 1024 * 1024


class InvalidCertificate(ValueError):
    pass


@dataclass(frozen=True, repr=False)
class Credential:
    pfx: bytes
    password: bytes
    key: rsa.RSAPrivateKey
    certificate: x509.Certificate

    @property
    def fingerprint(self) -> str:
        return self.certificate.fingerprint(hashes.SHA256()).hex()


def load_credential(pfx: bytes, password: bytes, cnpj: str) -> Credential:
    if not 0 < len(pfx) <= MAX_PFX_BYTES or not 0 < len(password) <= 1024:
        raise InvalidCertificate("Provide a PFX up to 1 MiB and its password.")
    try:
        key, certificate, _ = pkcs12.load_key_and_certificates(pfx, password)
    except ValueError:
        raise InvalidCertificate("The PFX or its password is invalid.") from None
    if not isinstance(key, rsa.RSAPrivateKey) or certificate is None:
        raise InvalidCertificate("The PFX must contain an RSA private key and certificate.")
    if key.public_key() != certificate.public_key():
        raise InvalidCertificate("The PFX private key must match its certificate.")

    now = datetime.now(UTC)
    if not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc:
        raise InvalidCertificate("The certificate is outside its validity period.")
    try:
        san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        other_names = san.get_values_for_type(x509.OtherName)
    except x509.ExtensionNotFound:
        other_names = []

    # ICP-Brasil stores a 14-character CNPJ inside a DER string in OtherName.
    expected = cnpj.encode("ascii")
    der_strings = {bytes((tag, len(expected))) + expected for tag in (4, 12, 19, 22)}
    if not any(name.type_id == CNPJ_OID and name.value in der_strings for name in other_names):
        raise InvalidCertificate("The certificate CNPJ must match the issuer.")
    return Credential(pfx, password, key, certificate)


@dataclass(frozen=True)
class CredentialVault:
    encryption_key: bytes = field(repr=False)
    scope: str

    def _context(self, cnpj: str) -> bytes:
        return f"clinical-organizer:credential:v1:{self.scope}:{cnpj}".encode("ascii")

    def seal(self, credential: Credential, cnpj: str) -> bytes:
        nonce = os.urandom(12)
        payload = len(credential.password).to_bytes(2, "big") + credential.password + credential.pfx
        return nonce + AESGCM(self.encryption_key).encrypt(nonce, payload, self._context(cnpj))

    def open(self, sealed: bytes, cnpj: str) -> Credential:
        payload = AESGCM(self.encryption_key).decrypt(sealed[:12], sealed[12:], self._context(cnpj))
        password_length = int.from_bytes(payload[:2], "big")
        offset = 2 + password_length
        return load_credential(payload[offset:], payload[2:offset], cnpj)
