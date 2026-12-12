from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives.serialization import Encoding
from lxml import etree
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from signxml import XMLSigner, XMLVerifier, methods

from clinical_organizer.catalog import catalog
from clinical_organizer.credentials import Credential

NS = "http://www.sped.fazenda.gov.br/nfse"
CNPJ_PATTERN = r"^[0-9A-Z]{12}[0-9]{2}$"
MAX_DPS_NUMBER = 999_999_999_999_999


class IssuerProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    municipality: str = Field(pattern=r"^[0-9]{7}$")
    municipal_registration: str | None = Field(default=None, min_length=1, max_length=15)
    series: int = Field(ge=1, le=99999)
    first_dps_number: int = Field(default=1, ge=1, le=MAX_DPS_NUMBER)
    simples_percentage: Decimal = Field(ge=0, le=100, max_digits=5, decimal_places=2)


class DomesticAddress(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    municipality: str = Field(pattern=r"^[0-9]{7}$")
    postal_code: str = Field(pattern=r"^[0-9]{8}$")
    street: str = Field(min_length=1, max_length=255)
    number: str = Field(min_length=1, max_length=60)
    district: str = Field(min_length=1, max_length=60)
    complement: str | None = Field(default=None, min_length=1, max_length=156)


class InvoiceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    recipient_document: str = Field(pattern=r"^(?:[0-9]{11}|[0-9A-Z]{12}[0-9]{2})$")
    recipient_name: str = Field(min_length=1, max_length=150)
    recipient_address: DomesticAddress | None = None
    service_municipality: str = Field(pattern=r"^[0-9]{7}$")
    service_code: str = Field(pattern=r"^[0-9]{6}$")
    municipal_service_code: str | None = Field(default=None, pattern=r"^[0-9]{3}$")
    service_nbs_code: str | None = Field(default=None, pattern=r"^[0-9]{9}$")
    activity_code: str | None = Field(default=None, pattern=r"^[0-9]{7}$")
    operation_code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    description: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    competence_date: date

    @model_validator(mode="after")
    def validate_programming_profile(self) -> Self:
        if self.activity_code is None and self.operation_code is None:
            return self
        programming = catalog()["programming"]
        if self.service_code != programming["service_code"]:
            raise ValueError("This activity and operation are supported for Programação only.")
        if self.activity_code and self.activity_code != programming["activity"]["code"]:
            raise ValueError("Unsupported activity for the test profile.")
        if self.operation_code and (
            self.operation_code != programming["operation"]["code"]
            or self.service_nbs_code != programming["nbs_code"]
            or self.recipient_address is None
        ):
            raise ValueError("The test operation requires the matching NBS and domestic address.")
        return self


def dps_identifier(issuer: IssuerProfile, cnpj: str, number: int) -> str:
    return f"DPS{issuer.municipality}2{cnpj}{issuer.series:05d}{number:015d}"


def _add(parent, name: str, value: str | int | None = None, **attributes):
    element = etree.SubElement(parent, f"{{{NS}}}{name}", **attributes)
    if value is not None:
        element.text = str(value)
    return element


def _add_address(recipient, address: DomesticAddress) -> None:
    node = _add(recipient, "end")
    domestic = _add(node, "endNac")
    _add(domestic, "cMun", address.municipality)
    _add(domestic, "CEP", address.postal_code)
    _add(node, "xLgr", address.street)
    _add(node, "nro", address.number)
    if address.complement:
        _add(node, "xCpl", address.complement)
    _add(node, "xBairro", address.district)


def _add_operation(info, code: str) -> None:
    tax = catalog()["programming"]["tax"]
    ibscbs = _add(info, "IBSCBS")
    _add(ibscbs, "cIndOp", code)
    _add(ibscbs, "indDest", "0")
    taxes = _add(_add(ibscbs, "valores"), "trib")
    _add(taxes, "CST", tax["cst"])
    _add(taxes, "cClassTrib", tax["classification"])


def load_schema(path: Path | None) -> etree.XMLSchema | None:
    if path is None:
        return None
    return etree.XMLSchema(etree.parse(str(path), etree.XMLParser(no_network=True)))


def sign_dps(
    profile: IssuerProfile,
    cnpj: str,
    number: int,
    invoice: InvoiceInput,
    credential: Credential,
    schema: etree.XMLSchema | None,
) -> bytes:
    dps_id = dps_identifier(profile, cnpj, number)
    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    root = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS}, versao="1.01")
    info = _add(root, "infDPS", Id=dps_id)
    for name, value in (
        ("tpAmb", "2"),
        ("dhEmi", now.isoformat(timespec="seconds")),
        ("verAplic", "ClinicalOrg_0.1"),
        ("serie", profile.series),
        ("nDPS", number),
        ("dCompet", invoice.competence_date.isoformat()),
        ("tpEmit", "1"),
        ("finNFSe", "0"),
        ("cLocEmi", profile.municipality),
    ):
        _add(info, name, value)
    provider = _add(info, "prest")
    _add(provider, "CNPJ", cnpj)
    if profile.municipal_registration:
        _add(provider, "IM", profile.municipal_registration)
    regime = _add(provider, "regTrib")
    # The reference workflow covers a Simples Nacional ME/EPP service provider.
    _add(regime, "opSimpNac", "3")
    _add(regime, "regApTribSN", "1")
    _add(regime, "regEspTrib", "0")

    recipient = _add(info, "toma")
    document_tag = "CPF" if len(invoice.recipient_document) == 11 else "CNPJ"
    _add(recipient, document_tag, invoice.recipient_document)
    _add(recipient, "xNome", invoice.recipient_name)
    if invoice.recipient_address:
        _add_address(recipient, invoice.recipient_address)
    service = _add(info, "serv")
    _add(_add(service, "locPrest"), "cLocPrestacao", invoice.service_municipality)
    classification = _add(service, "cServ")
    _add(classification, "cTribNac", invoice.service_code)
    if invoice.municipal_service_code:
        _add(classification, "cTribMun", invoice.municipal_service_code)
    if invoice.service_nbs_code:
        _add(classification, "cNBS", invoice.service_nbs_code)
    _add(classification, "xDescServ", invoice.description)
    values = _add(info, "valores")
    _add(_add(values, "vServPrest"), "vServ", format(invoice.amount, ".2f"))
    taxes = _add(values, "trib")
    municipal_taxes = _add(taxes, "tribMun")
    _add(municipal_taxes, "tribISSQN", "1")
    _add(municipal_taxes, "tpRetISSQN", "1")
    _add(_add(taxes, "totTrib"), "pTotTribSN", format(profile.simples_percentage, ".2f"))
    if invoice.operation_code:
        _add_operation(info, invoice.operation_code)

    certificate_pem = credential.certificate.public_bytes(Encoding.PEM)
    signed = XMLSigner(
        method=methods.enveloped,
        signature_algorithm="rsa-sha256",
        digest_algorithm="sha256",
        c14n_algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315",
    ).sign(
        root,
        key=credential.key,
        cert=certificate_pem,
        reference_uri=f"#{dps_id}",
        id_attribute="Id",
    )
    xml = etree.tostring(signed, encoding="UTF-8", xml_declaration=True)
    XMLVerifier().verify(xml, x509_cert=certificate_pem, id_attribute="Id")
    if schema is not None:
        schema.assertValid(signed)
    return xml
