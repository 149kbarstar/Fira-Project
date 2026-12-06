from __future__ import annotations

import jwt
from fastapi.testclient import TestClient

from app import config
from app.main import create_app
from tests.fake_sheets import FakeSheets
from tests.fixtures.bca_pdf import make_statement_pdf, sample_like_rows


def _client(fake: FakeSheets | None = None) -> TestClient:
    fake = fake or FakeSheets()
    return TestClient(create_app(sheets_backend_dep=lambda: fake))


def _upload(client, tmp_path, **kw):
    opening, rows = sample_like_rows()
    pdf = make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening, **kw)
    return client.post("/api/statements", files={"file": ("sep.pdf", pdf.read_bytes(), "application/pdf")})


def test_upload_detail_and_money_as_strings(tmp_path):
    client = _client()
    r = _upload(client, tmp_path)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "reconciled"
    assert body["difference"] == "0.00"
    assert body["transactions"][0]["amount"] == "484370.00"
    assert body["transactions"][0]["balance_ok"] is True
    assert body["transactions"][1]["balance_checked"] is False
    assert body["transactions"][1]["balance"] == "292059434.51"

    again = _upload(client, tmp_path)
    assert again.status_code == 409
    assert again.json()["detail"]["existing_id"] == body["id"]

    assert len(client.get("/api/statements").json()) == 1
    dash = client.get("/api/dashboard").json()
    assert dash["transactions_total"] == 7 and dash["accounts"][0]["account_number"] == "1234567890"


def test_rejects_non_pdf(tmp_path):
    r = _client().post("/api/statements", files={"file": ("a.txt", b"hello", "text/plain")})
    assert r.status_code == 400


def test_accept_exception_flow(tmp_path):
    from decimal import Decimal
    client = _client()
    body = _upload(client, tmp_path, summary={"credit": Decimal("103035.10")}).json()
    assert body["status"] == "requires_review" and body["open_exceptions"] >= 1
    bad = [c for c in body["checks"] if not c["passed"] and c["severity"] == "error"]
    r = client.post(f"/api/statements/{body['id']}/checks/{bad[0]['id']}/accept", json={"note": ""})
    assert r.status_code == 400  # alasan wajib
    for c in bad:
        r = client.post(f"/api/statements/{body['id']}/checks/{c['id']}/accept", json={"note": "dicek manual"})
    assert r.json()["status"] == "reconciled"


def test_preview_and_export(tmp_path):
    fake = FakeSheets()
    client = _client(fake)
    _upload(client, tmp_path)
    prev = client.get("/api/export/preview").json()
    assert [s["title"] for s in prev["sheets"]] == ["Rek 1234567890", "Transaction", "Categorization", "Saldo Awal", "Saldo Akhir", "Mutasi DR", "Mutasi CR", "Saldo"]
    r = client.post("/api/export", json={})
    assert r.status_code == 200, r.text
    assert r.json()["spreadsheet_url"].startswith("https://docs.google.com/spreadsheets/d/")
    assert client.get("/api/statements").json()[0]["status"] == "exported"
    assert len(client.get("/api/export/batches").json()) == 1


def test_google_start_requires_configuration():
    r = _client().post("/api/google/start")
    assert r.status_code == 409


def test_supabase_auth_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", "rahasia-uji-yang-cukup-panjang-32b")
    config.get_settings.cache_clear()
    client = _client()
    assert client.get("/api/statements").status_code == 401
    token = jwt.encode({"sub": "u1", "aud": "authenticated"}, "rahasia-uji-yang-cukup-panjang-32b", algorithm="HS256")
    assert client.get("/api/statements", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    bad = jwt.encode({"sub": "u1", "aud": "authenticated"}, "kunci-lain-yang-juga-cukup-panjang-32", algorithm="HS256")
    assert client.get("/api/statements", headers={"Authorization": f"Bearer {bad}"}).status_code == 401
    assert client.get("/api/health").status_code == 200
