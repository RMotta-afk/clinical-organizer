import base64
import gzip
import hashlib
import json
import os
import ssl
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Address
from pathlib import Path
from threading import Thread
from unittest.mock import Mock
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from requests import Session

from clinical_organizer import gateway
from clinical_organizer.credentials import CredentialVault, InvalidCertificate, load_credential
from clinical_organizer.database import Store
from clinical_organizer.dps import InvoiceInput, IssuerProfile, dps_identifier, load_schema
from clinical_organizer.service import Service

CNPJ = "12345678000195"
PASSWORD = b"synthetic-password"


@pytest.fixture
def credential(make_pfx):
    return load_credential(make_pfx(CNPJ, PASSWORD), PASSWORD, CNPJ)


@pytest.fixture
def job():
    profile = IssuerProfile(municipality="3550308", series=1, simples_percentage="6.00")
    invoice = InvoiceInput(
        recipient_document="12345678909",
        recipient_name="Test recipient",
        service_municipality="3550308",
        service_code="041601",
        amount="200",
        description="Synthetic service",
        competence_date=datetime.now(ZoneInfo("America/Sao_Paulo")).date(),
    )
    return {
        "id": uuid4(),
        "cnpj": CNPJ,
        "certificate_id": uuid4(),
        "dps_number": 1,
        "dps_id": dps_identifier(profile, CNPJ, 1),
        "profile": profile.model_dump(mode="json"),
        "payload": invoice.model_dump(mode="json"),
    }


def test_credential_can_be_reloaded_but_is_bound_to_issuer_and_environment(credential) -> None:
    key = os.urandom(32)
    vault = CredentialVault(key, "mock")
    sealed = vault.seal(credential, CNPJ)
    assert PASSWORD not in sealed
    assert credential.pfx not in sealed
    assert CredentialVault(key, "mock").open(sealed, CNPJ).fingerprint == credential.fingerprint
    with pytest.raises(InvalidTag):
        CredentialVault(key, "restricted").open(sealed, CNPJ)
    with pytest.raises(InvalidTag):
        vault.open(sealed, "00000000000100")
    with pytest.raises(InvalidCertificate, match="CNPJ"):
        load_credential(credential.pfx, PASSWORD, "00000000000100")


def test_worker_saves_signed_dps_before_submit_and_reconciles_without_reposting(
    credential, job
) -> None:
    store = Mock(spec=Store)
    transport = Mock(spec=gateway.Gateway)
    store.claim.return_value = job
    store.submission.return_value = {**job, "status": "needs_reconciliation"}
    vault = CredentialVault(os.urandom(32), "mock")
    store.certificate.return_value = vault.seal(credential, CNPJ)
    xsd = os.environ.get("NFSE_TEST_XSD")
    service = Service(store, vault, transport, load_schema(Path(xsd)) if xsd else None)

    def lose_response(dps_id, xml, used_credential):
        store.save_signed.assert_called_once_with(job["id"], xml)
        assert dps_id == job["dps_id"]
        assert used_credential.fingerprint == credential.fingerprint
        assert (
            etree.fromstring(xml).find(".//{http://www.w3.org/2000/09/xmldsig#}Signature")
            is not None
        )
        raise gateway.UpstreamError("Connection lost.")

    transport.issue.side_effect = lose_response
    assert service.process_one()
    store.finish.assert_called_once_with(job["id"], None, "needs_reconciliation", "outcome_unknown")
    issued = gateway.IssuedInvoice("mock-reconciled", b"<NFSe/>")
    transport.reconcile.return_value = issued
    service.reconcile(CNPJ, job["id"])
    store.finish.assert_called_with(job["id"], issued, "issued")
    transport.issue.assert_called_once()


def test_restricted_client_preserves_api_contract(credential, monkeypatch) -> None:
    access_key = "7" * 50
    encoded = base64.b64encode(gzip.compress(b"<NFSe/>")).decode("ascii")
    upstream = Mock(
        side_effect=[
            (201, {"idDps": "DPS123", "chaveAcesso": access_key, "nfseXmlGZipB64": encoded}),
            (
                200,
                {
                    "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
                    "LoteDFe": [
                        {
                            "NSU": "1",
                            "TipoDocumento": "NFSE",
                            "ChaveAcesso": access_key,
                            "ArquivoXml": encoded,
                        }
                    ],
                },
            ),
            (404, {"StatusProcessamento": "NENHUM_DOCUMENTO_LOCALIZADO", "LoteDFe": []}),
        ]
    )
    monkeypatch.setattr(gateway, "_request", upstream)
    client = gateway.RestrictedGateway()
    assert client.issue("DPS123", b"<DPS/>", credential).xml == b"<NFSe/>"
    post = upstream.call_args_list[0]
    assert post.args == ("POST", f"{gateway.SEFIN}/nfse", credential)
    assert gzip.decompress(base64.b64decode(post.kwargs["json"]["dpsXmlGZipB64"])) == b"<DPS/>"

    assert client.fetch(CNPJ, 0, credential) == [
        gateway.Document(1, "NFSE", access_key, b"<NFSe/>")
    ]
    assert upstream.call_args.kwargs == {"params": {"cnpjConsulta": CNPJ, "lote": "true"}}
    assert client.fetch(CNPJ, 1, credential) == []


def test_http_transport_presents_the_uploaded_certificate(
    credential, monkeypatch, tmp_path
) -> None:
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local NFS-e TLS test")])
    now = datetime.now(UTC)
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address("127.0.0.1"))]), False
        )
        .sign(server_key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "certificate.pem", tmp_path / "tls.key"
    cert_file.write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    context.load_verify_locations(
        cadata=credential.certificate.public_bytes(serialization.Encoding.PEM).decode()
    )
    context.verify_mode = ssl.CERT_REQUIRED

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            fingerprint = hashlib.sha256(self.connection.getpeercert(binary_form=True)).hexdigest()
            body = json.dumps({"fingerprint": fingerprint}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class TestSession(Session):
        def request(self, method, url, **kwargs):
            assert kwargs["verify"] is True
            return super().request(method, url, **{**kwargs, "verify": str(cert_file)})

    monkeypatch.setattr(gateway, "Session", TestSession)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.timeout = 5
        thread = Thread(target=server.handle_request, daemon=True)
        thread.start()
        try:
            code, body = gateway._request(
                "GET", f"https://127.0.0.1:{server.server_port}/", credential
            )
        finally:
            thread.join(timeout=5)
    assert (code, body) == (200, {"fingerprint": credential.fingerprint})
