from getpass import getpass
from requests_pkcs12 import get

CNPJ = "61493992000120"
CERTIFICATE = r"C:\_college\std\certificates\up-leg-certificate (1).pfx"
LAST_NSU = 0  # Start here; use the returned highest NSU for the next batch.

response = get(
    f"https://adn.nfse.gov.br/contribuintes/DFe/{LAST_NSU}",
    params={"cnpjConsulta": CNPJ, "lote": "true"},
    pkcs12_filename=CERTIFICATE,
    pkcs12_password=getpass("Certificate password: "),
    headers={"Accept": "application/json"},
    timeout=(15, 60),
    verify=True,
    allow_redirects=False,
)

print("HTTP:", response.status_code)

try:
    data = response.json()
except ValueError:
    print(response.text[:2000])
else:
    print("Status:", data.get("StatusProcessamento"))
    print("Errors:", data.get("Erros"))

    documents = data.get("LoteDFe") or []
    for document in documents:
        print({
            "NSU": document.get("NSU"),
            "type": document.get("TipoDocumento"),
            "access_key": document.get("ChaveAcesso"),
        })

    if documents:
        print("Next LAST_NSU:", max(int(d["NSU"]) for d in documents))