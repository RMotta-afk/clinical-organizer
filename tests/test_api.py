import os
import time
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx2
import pytest

BASE_URL = os.environ.get("NFSE_TEST_BASE_URL")
pytestmark = pytest.mark.skipif(not BASE_URL, reason="Start the Compose mock stack for this test.")


def test_compose_workflow(make_pfx) -> None:
    cnpj = f"{uuid4().int % 10**14:014d}"
    root = f"/api/v1/nfse/issuers/{cnpj}"
    password = "synthetic password"
    pfx = make_pfx(cnpj, password.encode())
    profile = {"municipality": "3550308", "series": 1, "simples_percentage": "6.00"}
    invoice = {
        "recipient_document": "12345678909",
        "recipient_name": "Test recipient",
        "service_municipality": "3550308",
        "service_code": "041601",
        "amount": "200.00",
        "description": "Synthetic service",
        "competence_date": datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat(),
    }

    with httpx2.Client(base_url=BASE_URL, timeout=10) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").json() == {"status": "ready", "mode": "mock"}
        assert client.put(root, json=profile).status_code == 401
        client.headers["Authorization"] = f"Bearer {os.environ['NFSE_API_TOKEN']}"
        assert client.put(root, json=profile).status_code == 204
        assert client.put(root, json=profile).status_code == 204
        headers = {"Idempotency-Key": "first-invoice"}
        assert client.post(f"{root}/invoices", json=invoice, headers=headers).status_code == 409

        response = client.put(
            f"{root}/certificate",
            files={"pfx": ("fixture.pfx", pfx)},
            data={"password": password},
        )
        assert response.status_code == 200, response.text
        assert set(response.json()) == {"id", "fingerprint", "expires_at"}
        bad = client.put(
            f"{root}/certificate",
            files={"pfx": ("fixture.pfx", pfx)},
            data={"password": "wrong-password"},
        )
        assert bad.status_code == 422
        assert "wrong-password" not in bad.text

        response = client.post(f"{root}/invoices", json=invoice, headers=headers)
        assert response.status_code == 202, response.text
        queued = response.json()
        location = response.headers["location"]
        replay = client.post(f"{root}/invoices", json={**invoice, "amount": "200"}, headers=headers)
        assert replay.status_code == 202 and replay.json()["id"] == queued["id"]
        conflicting = client.post(
            f"{root}/invoices", json={**invoice, "amount": "201.00"}, headers=headers
        )
        assert conflicting.status_code == 409

        deadline = time.monotonic() + 15
        while True:
            result = client.get(location).json()
            if result["status"] not in ("queued", "processing") or time.monotonic() >= deadline:
                break
            time.sleep(0.15)
        assert result["status"] == "issued", result
        assert result["access_key"].startswith("MOCK-")
        assert b"MockNFSe" in client.get(f"{location}/xml").content

        sync = client.post(f"{root}/sync")
        assert sync.status_code == 200, sync.text
        assert sync.json() == {"saved": 1, "last_nsu": 1}
        assert client.post(f"{root}/sync").json() == {"saved": 0, "last_nsu": 1}
        assert client.get(f"{root}/documents").json() == [
            {"nsu": 1, "kind": "NFSE", "access_key": "MOCK-ADN-1"}
        ]
        assert b'MockNFSe source="ADN"' in client.get(f"{root}/documents/1").content
