import base64
import gzip
import hashlib
import io
import json
import re
import ssl
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from urllib.parse import urlsplit

from requests import Session
from requests_pkcs12 import Pkcs12Adapter

from clinical_organizer.credentials import Credential

SEFIN = "https://sefin.producaorestrita.nfse.gov.br/API/SefinNacional"
ADN = "https://adn.producaorestrita.nfse.gov.br/contribuintes"
ADN_PARAMETERS = "https://adn.producaorestrita.nfse.gov.br/parametrizacao"
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
ACCESS_KEY = re.compile(r"[A-Z0-9]{50}")
ERROR_CODE = re.compile(r"[A-Z][0-9]{3,7}")


class UpstreamError(Exception):
    """The response did not establish a successful result."""


class Rejected(UpstreamError):
    def __init__(self, code: str):
        super().__init__("SEFIN rejected the DPS.")
        self.code = code


@dataclass(frozen=True)
class IssuedInvoice:
    access_key: str
    xml: bytes


@dataclass(frozen=True)
class Document:
    nsu: int
    kind: str
    access_key: str
    xml: bytes


class Gateway(Protocol):
    def issue(self, dps_id: str, xml: bytes, credential: Credential) -> IssuedInvoice: ...
    def reconcile(self, dps_id: str, credential: Credential) -> IssuedInvoice | None: ...
    def fetch(self, cnpj: str, after: int, credential: Credential) -> list[Document]: ...
    def programming_municipal_code(
        self, competence: date, credential: Credential
    ) -> str | None: ...


def _decode_xml(encoded: str) -> bytes:
    with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(encoded, validate=True))) as stream:
        xml = stream.read(MAX_DOCUMENT_BYTES + 1)
    if not xml or len(xml) > MAX_DOCUMENT_BYTES:
        raise ValueError("Invalid fiscal document size.")
    return xml


def _request(method: str, url: str, credential: Credential, **kwargs) -> tuple[int, dict]:
    try:
        adapter = Pkcs12Adapter(
            pkcs12_data=credential.pfx,
            pkcs12_password=credential.password,
            ssl_protocol=ssl.PROTOCOL_TLS_CLIENT,
        )
        with Session() as session:
            session.trust_env = False
            session.mount(f"https://{urlsplit(url).netloc}/", adapter)
            with session.request(
                method,
                url,
                headers={"Accept": "application/json"},
                timeout=(15, 60),
                verify=True,
                allow_redirects=False,
                stream=True,
                **kwargs,
            ) as response:
                payload = bytearray()
                for chunk in response.iter_content(65536):
                    payload.extend(chunk)
                    if len(payload) > MAX_RESPONSE_BYTES:
                        raise UpstreamError("Government response exceeded the size limit.")
                data = json.loads(payload)
                if not isinstance(data, dict):
                    raise ValueError("Expected an object.")
                return response.status_code, data
    except (OSError, ValueError):
        raise UpstreamError("Government API did not return a usable response.") from None


def _issued(data: dict) -> IssuedInvoice:
    try:
        key = data["chaveAcesso"]
        if not ACCESS_KEY.fullmatch(key):
            raise ValueError("Invalid access key.")
        return IssuedInvoice(key, _decode_xml(data["nfseXmlGZipB64"]))
    except (KeyError, TypeError, ValueError, OSError, EOFError):
        raise UpstreamError("SEFIN did not return an invoice and access key.") from None


def _rejection_code(errors: list) -> str:
    for error in errors:
        if not isinstance(error, dict):
            continue
        code = error.get("codigo") or error.get("Codigo")
        if isinstance(code, str) and ERROR_CODE.fullmatch(code):
            return f"sefin_{code}"
    return "sefin_rejected"


class RestrictedGateway:
    def programming_municipal_code(self, competence: date, credential: Credential) -> str | None:
        # Confirm this São Paulo PJ candidate with the homologation service for this competence.
        candidate = "01.02.01.001"
        status, data = _request(
            "GET",
            f"{ADN_PARAMETERS}/3550308/{candidate}/{competence.isoformat()}T12:00:00/aliquota",
            credential,
        )
        if status != 200:
            raise UpstreamError("ADN did not confirm the municipal code.")
        rates = data.get("aliquotas")
        if rates is None:
            return None
        if not isinstance(rates, dict):
            raise UpstreamError("ADN returned an invalid municipal parameter response.")
        entries = rates.get(candidate)
        return candidate[-3:] if isinstance(entries, list) and entries else None

    def issue(self, dps_id: str, xml: bytes, credential: Credential) -> IssuedInvoice:
        code, data = _request(
            "POST",
            f"{SEFIN}/nfse",
            credential,
            json={"dpsXmlGZipB64": base64.b64encode(gzip.compress(xml)).decode("ascii")},
        )
        errors = data.get("erros")
        if code in (400, 422) and isinstance(errors, list) and errors:
            # A duplicate DPS can also arrive as a business rejection.
            previous = self.reconcile(dps_id, credential)
            if previous is not None:
                return previous
            raise Rejected(_rejection_code(errors))
        if not 200 <= code < 300 or data.get("idDps") != dps_id:
            raise UpstreamError("SEFIN did not confirm this DPS.")
        return _issued(data)

    def reconcile(self, dps_id: str, credential: Credential) -> IssuedInvoice | None:
        code, data = _request("GET", f"{SEFIN}/dps/{dps_id}", credential)
        if code == 404 and data.get("erros"):
            return None
        key = data.get("chaveAcesso")
        if code != 200 or not isinstance(key, str) or not ACCESS_KEY.fullmatch(key):
            raise UpstreamError("SEFIN did not return a usable DPS lookup.")
        code, data = _request("GET", f"{SEFIN}/nfse/{key}", credential)
        if code != 200 or data.get("chaveAcesso") != key:
            raise UpstreamError("SEFIN did not confirm the retrieved invoice.")
        return _issued(data)

    def fetch(self, cnpj: str, after: int, credential: Credential) -> list[Document]:
        code, data = _request(
            "GET",
            f"{ADN}/DFe/{after}",
            credential,
            params={"cnpjConsulta": cnpj, "lote": "true"},
        )
        status = str(data.get("StatusProcessamento", "")).replace("_", "").upper()
        if code in (200, 404) and status == "NENHUMDOCUMENTOLOCALIZADO" and not data.get("LoteDFe"):
            return []
        batch = data.get("LoteDFe")
        if code != 200 or status != "DOCUMENTOSLOCALIZADOS" or not isinstance(batch, list):
            raise UpstreamError("ADN did not return a usable batch.")
        try:
            by_nsu = {}
            for item in batch:
                nsu = int(item["NSU"])
                kind, key = item["TipoDocumento"], item["ChaveAcesso"]
                if not 0 < nsu < 2**63 or kind not in ("NFSE", "EVENTO"):
                    raise ValueError("Invalid document metadata.")
                if not ACCESS_KEY.fullmatch(key):
                    raise ValueError("Invalid access key.")
                document = Document(nsu, kind, key, _decode_xml(item["ArquivoXml"]))
                if nsu in by_nsu and by_nsu[nsu] != document:
                    raise ValueError("Conflicting documents have the same NSU.")
                by_nsu[nsu] = document
            return list(by_nsu.values())
        except (KeyError, TypeError, ValueError, OSError, EOFError):
            raise UpstreamError("ADN returned invalid document data.") from None


class MockGateway:
    def programming_municipal_code(self, competence: date, credential: Credential) -> str | None:
        raise UpstreamError("Municipal lookup is available in Produção Restrita only.")

    def issue(self, dps_id: str, xml: bytes, credential: Credential) -> IssuedInvoice:
        key = "MOCK-" + hashlib.sha256(xml).hexdigest()[:45]
        return IssuedInvoice(key, f'<MockNFSe dps="{dps_id}" accessKey="{key}"/>'.encode())

    def reconcile(self, dps_id: str, credential: Credential) -> IssuedInvoice | None:
        return None

    def fetch(self, cnpj: str, after: int, credential: Credential) -> list[Document]:
        if after:
            return []
        return [Document(1, "NFSE", "MOCK-ADN-1", b'<MockNFSe source="ADN" nsu="1"/>')]
