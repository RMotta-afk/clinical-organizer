import os
from pathlib import Path
from unittest.mock import Mock

from lxml import etree

from clinical_organizer import gateway
from clinical_organizer.catalog import catalog
from clinical_organizer.credentials import load_credential
from clinical_organizer.dps import NS, InvoiceInput, IssuerProfile, load_schema, sign_dps

CNPJ = "12345678000195"
PASSWORD = b"synthetic-password"


def test_programming_profile_signs_the_recipient_address_and_indop(make_pfx) -> None:
    profile = catalog()["programming"]
    invoice = InvoiceInput.model_validate(
        {
            "recipient_document": "12345678909",
            "recipient_name": "Tomador de teste",
            "recipient_address": {
                "municipality": profile["municipality"],
                "postal_code": "01001000",
                "street": "Logradouro de teste",
                "number": "10",
                "district": "Bairro de teste",
            },
            "service_municipality": profile["municipality"],
            "service_code": profile["service_code"],
            "municipal_service_code": "001",
            "service_nbs_code": profile["nbs_code"],
            "activity_code": profile["activity"]["code"],
            "operation_code": profile["operation"]["code"],
            "amount": "150.00",
            "description": "Desenvolvimento de teste",
            "competence_date": "2026-11-22",
        }
    )
    issuer = IssuerProfile.model_validate(
        {"municipality": profile["municipality"], "series": 1, "simples_percentage": "6"}
    )
    credential = load_credential(make_pfx(CNPJ, PASSWORD), PASSWORD, CNPJ)
    xsd = os.environ.get("NFSE_TEST_XSD")
    document = etree.fromstring(
        sign_dps(issuer, CNPJ, 1, invoice, credential, load_schema(Path(xsd)) if xsd else None)
    )
    fields = {
        "toma/end/endNac/cMun": "3550308",
        "toma/end/endNac/CEP": "01001000",
        "serv/cServ/cTribNac": "010201",
        "serv/cServ/cTribMun": "001",
        "serv/cServ/cNBS": "115029000",
        "IBSCBS/cIndOp": "100301",
        "IBSCBS/valores/trib/CST": "000",
        "IBSCBS/valores/trib/cClassTrib": "000001",
    }
    for path, value in fields.items():
        assert document.findtext(f"infDPS/{path}", namespaces={None: NS}) == value


def test_municipal_code_requires_an_exact_confirmation_from_adn(make_pfx, monkeypatch) -> None:
    from datetime import date

    credential = load_credential(make_pfx(CNPJ, PASSWORD), PASSWORD, CNPJ)
    request = Mock(
        side_effect=[
            (200, {"aliquotas": {"01.02.01.002": [{"Incidencia": "SIM"}]}}),
            (200, {"aliquotas": {"01.02.01.001": [{"Incidencia": "SIM"}]}}),
        ]
    )
    monkeypatch.setattr(gateway, "_request", request)
    client = gateway.RestrictedGateway()
    competence = date(2026, 11, 22)
    assert client.programming_municipal_code(competence, credential) is None
    assert client.programming_municipal_code(competence, credential) == "001"
    request.assert_called_with(
        "GET",
        f"{gateway.ADN_PARAMETERS}/3550308/01.02.01.001/2026-11-22T12:00:00/aliquota",
        credential,
    )
