"""Generate the application's catalog snapshot from the official NFS-e and IBGE publications."""

import argparse
import json
import subprocess
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

HOMOLOGATION = "https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/producao-restrita/"
RTC = "https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/rtc/"
SOURCES = {
    "services_nbs": HOMOLOGATION
    + "anexo_b-nbs2-lista_servico_nacional-snnfse-prodrest-v1-01-20260122.xlsx",
    "operations": RTC + "anexovii-indop_ibscbs_v1-03-00-nt009.xlsx",
    "correlation": RTC + "anexo_viii-tabela-correlacao-v01-02-00-20261026.xlsx",
    "municipalities": (
        "https://servicodados.ibge.gov.br/api/v1/localidades/municipios?view=nivelado"
    ),
    "activity": "https://servicodados.ibge.gov.br/api/v2/cnae/subclasses/6201501",
}
SOURCE_FILES = {
    "services_nbs": "services-nbs.xlsx",
    "operations": "indop-nt009.xlsx",
    "correlation": "correlation.xlsx",
    "municipalities": "municipalities.json",
    "activity": "activity.json",
}


def extract(source_dir: Path | None = None) -> dict:
    def source(key: str) -> bytes:
        if source_dir is not None:
            return (source_dir / SOURCE_FILES[key]).read_bytes()
        result = subprocess.run(
            ["curl", "-fsSL", "--compressed", "--max-time", "30", SOURCES[key]],
            check=True,
            stdout=subprocess.PIPE,
        )
        return result.stdout

    workbook = load_workbook(BytesIO(source("services_nbs")), read_only=True, data_only=True)
    try:
        services = {
            f"{code:06d}": label.strip()
            for code, _, _, _, label in workbook["LISTA.SERV.NAC."].iter_rows(
                min_row=2, values_only=True
            )
            if isinstance(code, int) and isinstance(label, str)
        }
        nbs = {}
        for code, label in workbook["LISTA.NBS_v2.0"].iter_rows(min_row=2, values_only=True):
            digits = str(code).strip().replace(".", "")
            if (
                len(digits) == 9
                and digits.isascii()
                and digits.isdigit()
                and isinstance(label, str)
            ):
                nbs[digits] = label.strip()
    finally:
        workbook.close()

    workbook = load_workbook(BytesIO(source("operations")), read_only=True, data_only=True)
    try:
        row = next(
            row
            for row in workbook["cIndOp Public"].iter_rows(min_row=2, values_only=True)
            if str(row[0]) == "100301"
        )
        operation = {"code": row[0], "label": row[1], "description": row[2]}
    finally:
        workbook.close()

    workbook = load_workbook(BytesIO(source("correlation")), read_only=True, data_only=True)
    try:
        rows = list(workbook["tabela geral"].iter_rows(min_row=2, values_only=True))
        index = next(i for i, row in enumerate(rows) if row[0] == "01.02")
        first = rows[index]
        group_end = next(i for i in range(index + 1, len(rows)) if rows[i][0] is not None)
        if (
            str(first[6]) != operation["code"]
            or first[8] != "000001"
            or not any(row[2] == "1.1502.90.00" for row in rows[index:group_end])
        ):
            raise ValueError(
                "The official programming correlation changed. Review the test profile."
            )
        tax = {"cst": first[8][:3], "classification": first[8], "label": first[9]}
    finally:
        workbook.close()

    municipalities = sorted(
        (str(item["municipio-id"]), item["municipio-nome"], item["UF-sigla"])
        for item in json.loads(source("municipalities"))
    )
    activity = json.loads(source("activity"))
    if isinstance(activity, list):
        activity = activity[0]
    assert str(activity["id"]) == "6201501"
    assert ("3550308", "São Paulo", "SP") in municipalities
    assert services["010201"].rstrip(".") == "Programação"
    assert "não classificados em subposições anteriores" in nbs["115029000"]
    return {
        "sources": SOURCES,
        "municipalities": municipalities,
        "services": sorted(services.items()),
        "nbs": sorted(nbs.items()),
        "programming": {
            "municipality": "3550308",
            "service_code": "010201",
            "nbs_code": "115029000",
            "activity": {
                "code": "6201501",
                "label": activity["descricao"].strip().capitalize(),
            },
            "operation": operation,
            "tax": tax,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path)
    options = parser.parse_args()
    out = Path(__file__).resolve().parents[1] / "src/clinical_organizer/data/nfse_catalog.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    catalog = extract(options.source_dir)
    with out.open("w", encoding="utf-8", newline="\n") as output:
        output.write("{\n")
        for index, (key, value) in enumerate(catalog.items()):
            output.write(f"  {json.dumps(key)}: ")
            tail = "," if index < len(catalog) - 1 else ""
            if isinstance(value, list):
                output.write("[\n")
                entries = ",\n".join("    " + json.dumps(row, ensure_ascii=False) for row in value)
                output.write(f"{entries}\n  ]{tail}\n")
            else:
                output.write(json.dumps(value, ensure_ascii=False) + tail + "\n")
        output.write("}\n")
