import base64
import gzip
import json
from datetime import datetime, timezone, timedelta
from getpass import getpass
from pathlib import Path

from cryptography.hazmat.primitives.serialization import Encoding, pkcs12
from lxml import etree
from requests.exceptions import Timeout
from requests_pkcs12 import post
from signxml import XMLSigner, XMLVerifier, methods

# ---------- EDIT THESE ----------
PFX = r"C:\_college\std\certificates\up-leg-certificate (1).pfx"

CNPJ = "61493992000120"
RECIPIENT_DOCUMENT = "RECIPIENT_CPF_OR_CNPJ"  # Digits only
RECIPIENT_NAME = "Recipient name"

MUNICIPALITY = "3550308"  # São Paulo CITY
SERVICE_MUNICIPALITY = "3550308"

SERIES = 1
DPS_NUMBER = 1  # Use an unused number for a NEW DPS.

SERVICE_CODE = "041601"  # Psychology; change if testing another activity.
MUNICIPAL_SERVICE_CODE = ""  # Municipal subdivision, if required.
MUNICIPAL_REGISTRATION = ""  # IM, if required by your registration.

AMOUNT = "200.00"
DESCRIPTION = "Prestacao de servicos de psicologia"

# Fill with the company's applicable Simples percentage.
# This is NOT a universal fixed rate or just the ISS percentage.
SIMPLES_PERCENTAGE = "REPLACE_WITH_PERCENTAGE"
# --------------------------------

URL = (
    "https://sefin.producaorestrita.nfse.gov.br"
    "/API/SefinNacional/nfse"
)
NS = "http://www.sped.fazenda.gov.br/nfse"

if not (CNPJ.isdigit() and len(CNPJ) == 14):
    raise ValueError("Fill CNPJ with 14 digits.")

if not (
    RECIPIENT_DOCUMENT.isdigit()
    and len(RECIPIENT_DOCUMENT) in (11, 14)
):
    raise ValueError("Fill recipient CPF (11 digits) or CNPJ (14 digits).")

if SIMPLES_PERCENTAGE == "REPLACE_WITH_PERCENTAGE":
    raise ValueError("Fill SIMPLES_PERCENTAGE before running.")

now = datetime.now(timezone(timedelta(hours=-3)))
dps_id = (
    f"DPS{MUNICIPALITY}2{CNPJ}"
    f"{SERIES:05d}{DPS_NUMBER:015d}"
)


def add(parent, name, value=None, **attributes):
    element = etree.SubElement(parent, f"{{{NS}}}{name}", **attributes)
    if value is not None:
        element.text = str(value)
    return element


# 1. Build the unsigned DPS.
root = etree.Element(
    f"{{{NS}}}DPS",
    nsmap={None: NS},
    versao="1.01",
)
info = add(root, "infDPS", Id=dps_id)

for name, value in [
    ("tpAmb", "2"),  # Test environment
    ("dhEmi", now.isoformat(timespec="seconds")),
    ("verAplic", "PythonTest_1.0"),
    ("serie", SERIES),
    ("nDPS", DPS_NUMBER),
    ("dCompet", now.date().isoformat()),
    ("tpEmit", "1"),  # Service provider issues the DPS
    ("cLocEmi", MUNICIPALITY),
]:
    add(info, name, value)

provider = add(info, "prest")
add(provider, "CNPJ", CNPJ)
if MUNICIPAL_REGISTRATION:
    add(provider, "IM", MUNICIPAL_REGISTRATION)

regime = add(provider, "regTrib")
add(regime, "opSimpNac", "3")   # Simples Nacional ME/EPP
add(regime, "regApTribSN", "1") # Federal and municipal taxes through SN
add(regime, "regEspTrib", "0")  # No special municipal regime

recipient = add(info, "toma")
document_tag = "CPF" if len(RECIPIENT_DOCUMENT) == 11 else "CNPJ"
add(recipient, document_tag, RECIPIENT_DOCUMENT)
add(recipient, "xNome", RECIPIENT_NAME)

service = add(info, "serv")
location = add(service, "locPrest")
add(location, "cLocPrestacao", SERVICE_MUNICIPALITY)

classification = add(service, "cServ")
add(classification, "cTribNac", SERVICE_CODE)
if MUNICIPAL_SERVICE_CODE:
    add(classification, "cTribMun", MUNICIPAL_SERVICE_CODE)
add(classification, "xDescServ", DESCRIPTION)

values = add(info, "valores")
service_values = add(values, "vServPrest")
add(service_values, "vServ", AMOUNT)

taxes = add(values, "trib")
municipal_taxes = add(taxes, "tribMun")
add(municipal_taxes, "tribISSQN", "1")   # Taxable service
add(municipal_taxes, "tpRetISSQN", "1")  # No ISS withholding

total_taxes = add(taxes, "totTrib")
add(total_taxes, "pTotTribSN", SIMPLES_PERCENTAGE)

# 2. Load the certificate and private key into memory.
password = getpass("PFX password: ")
key, certificate, _ = pkcs12.load_key_and_certificates(
    Path(PFX).read_bytes(),
    password.encode() if password else None,
)
if key is None or certificate is None:
    raise ValueError("The PFX must contain a certificate and private key.")

certificate_pem = certificate.public_bytes(Encoding.PEM)

# 3. Sign infDPS; place Signature inside DPS.
signer = XMLSigner(
    method=methods.enveloped,
    signature_algorithm="rsa-sha256",
    digest_algorithm="sha256",
    c14n_algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315",
)
signed = signer.sign(
    root,
    key=key,
    cert=certificate_pem,
    reference_uri=f"#{dps_id}",
    id_attribute="Id",
)

# Verify the local signature. This is not fiscal/XSD validation.
XMLVerifier().verify(
    signed,
    x509_cert=certificate_pem,
    id_attribute="Id",
)

# Do not pretty-print or modify the XML after signing.
xml = etree.tostring(signed, encoding="UTF-8", xml_declaration=True)
Path("dps_assinada.xml").write_bytes(xml)
print("Signed DPS saved:", dps_id)

# 4. Submit to the test environment.
try:
    response = post(
        URL,
        json={
            "dpsXmlGZipB64": base64.b64encode(
                gzip.compress(xml)
            ).decode("ascii")
        },
        pkcs12_filename=PFX,
        pkcs12_password=password,
        headers={"Accept": "application/json"},
        timeout=(15, 60),
        verify=True,
        allow_redirects=False,
    )
except Timeout:
    raise SystemExit(
        f"Outcome unknown. Check GET /dps/{dps_id} before retrying."
    )

print("HTTP:", response.status_code)
try:
    print(json.dumps(response.json(), indent=2, ensure_ascii=False))
except ValueError:
    print(response.text)