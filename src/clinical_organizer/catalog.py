import json
from functools import cache
from importlib.resources import files


@cache
def catalog() -> dict:
    path = files("clinical_organizer").joinpath("data", "nfse_catalog.json")
    return json.loads(path.read_text("utf-8"))
