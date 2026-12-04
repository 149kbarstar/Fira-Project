"""Fase 3: keamanan, audit, monitoring, retensi, dan ketahanan."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import config, retention
from app.main import create_app
from app.models import AuditLog, ErrorEvent, Statement, StatementStatus
from app.security import RedactingFilter, redact
from app.services import ingest_pdf
from tests.fake_sheets import FakeSheets
from tests.fixtures.bca_pdf import make_statement_pdf, sample_like_rows

SECRET = "rahasia-uji-yang-cukup-panjang-32b"
PUBLIC = {"/api/health", "/api/google/callback"}


def _pdf(tmp_path, name="s.pdf", **kw) -> bytes:
    opening, rows = sample_like_rows()
    return make_statement_pdf(tmp_path / name, rows, opening=opening, **kw).read_bytes()


def _client(fake=None, raise_server_exceptions=True) -> TestClient:
    fake = fake or FakeSheets()
    return TestClient(create_app(sheets_backend_dep=lambda: fake), raise_server_exceptions=raise_server_exceptions)


def _supabase(monkeypatch, **extra):
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.setenv("APP_SECRET_KEY", Fernet.generate_key().decode())
    for k, v in extra.items():
        monkeypatch.setenv(k, v)
    config.get_settings.cache_clear()


def _token(email="pemilik@contoh.id", key=SECRET):
    return jwt.encode({"sub": "u1", "aud": "authenticated", "email": email}, key, algorithm="HS256")


# ------------------------------------------------------------------ autentikasi

def test_every_api_route_requires_login(monkeypatch):
    _supabase(monkeypatch)
    client = _client()
    app = client.app
    checked = 0
    for route in app.routes:
        if not isinstance(route, APIRoute) or route.path in PUBLIC:
            continue
        path = route.path.replace("{statement_id}", "1").replace("{check_id}", "1").replace(
            "{cid}", "1").replace("{rid}", "1").replace("{tx_id}", "x")
        for method in route.methods - {"HEAD", "OPTIONS"}:
            r = client.request(method, path)
            assert r.status_code == 401, (method, path, r.status_code)
            checked += 1
    assert checked >= 30


def test_email_allowlist_and_actor_in_audit(monkeypatch, tmp_path):
    _supabase(monkeypatch, ALLOWED_EMAILS="Pemilik@Contoh.id, akuntan@contoh.id")
    client = _client()
    other = client.get("/api/statements", headers={"Authorization": f"Bearer {_token('orang@lain.id')}"})
    assert other.status_code == 403
    h = {"Authorization": f"Bearer {_token()}"}
    r = client.post("/api/statements", files={"file": ("s.pdf", _pdf(tmp_path), "application/pdf")}, headers=h)
    assert r.status_code == 200, r.text
    log = client.get("/api/audit", headers=h).json()["items"]
    assert log[0]["actor"] == "pemilik@contoh.id" and log[0]["action"] == "ingested"


def test_unsafe_production_config_refuses_to_start(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.delenv("APP_SECRET_KEY", raising=False)
    config.get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        with TestClient(create_app()):
            pass


# ------------------------------------------------------------------ header & error

def test_security_headers_and_request_id():
    r = _client().get("/api/statements", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"
    bad = _client().get("/api/statements", headers={"X-Request-ID": "<script>"})
    assert bad.headers["X-Request-ID"] != "<script>"


def test_unexpected_error_hides_details_and_is_recorded(session, monkeypatch):
    from app import main

    def boom(*a, **k):
        raise ValueError("detail internal access_token=ya29.rahasia-sekali")
    monkeypatch.setattr(main.export_service, "preview", boom)
    r = _client(raise_server_exceptions=False).get("/api/export/preview")
    assert r.status_code == 500
    body = r.json()
    assert "rahasia" not in r.text and "ValueError" not in r.text
    ev = session.scalars(select(ErrorEvent)).all()
    assert len(ev) == 1 and ev[0].request_id == body["request_id"] and ev[0].path == "/api/export/preview"
    assert "ya29" not in ev[0].message and "[REDACTED" in ev[0].message


def test_redaction():
    text = ('Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1MSJ9.abcdefg '
            '{"refresh_token": "1//0gabcdefghijklmnop", "client_secret": "GOCSPX-xyz"} '
            'key sk-ant-api03-AAAA ya29.a0AfB_byC gAAAAABlZ2V0dGluZ3N0YXJ0ZWQxMjM0NTY3ODkw==')
    out = redact(text)
    for secret in ("eyJzdWIi", "1//0gabc", "GOCSPX", "sk-ant-api03", "ya29.a0", "gAAAAABl"):
        assert secret not in out, secret
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "token %s", ("Bearer abc.def.ghi",), None)
    RedactingFilter().filter(rec)
    assert "abc.def" not in rec.getMessage()
    # Format access log uvicorn tetap utuh (args tetap tuple)
    acc = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1", "GET", "/api/google/callback?code=4/0Abc&state=xyz", "1.1", 200), None)
    RedactingFilter().filter(acc)
    line = acc.getMessage()
    assert "4/0Abc" not in line and "xyz" not in line and line.endswith("200")


# ------------------------------------------------------------------ file sumber & enkripsi

def test_pdf_encrypted_at_rest_and_downloadable(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_SECRET_KEY", Fernet.generate_key().decode())
    config.get_settings.cache_clear()
    client = _client()
    data = _pdf(tmp_path)
    st = client.post("/api/statements", files={"file": ("sep.pdf", data, "application/pdf")}).json()
    stored = list((tmp_path / "files").iterdir())
    assert len(stored) == 1 and stored[0].suffix == ".enc"
    assert not stored[0].read_bytes().startswith(b"%PDF") and b"1234567890" not in stored[0].read_bytes()
    assert st["file_encrypted"] and st["file_available"]
    r = client.get(f"/api/statements/{st['id']}/file")
    assert r.status_code == 200 and r.content == data
    assert r.headers["content-type"] == "application/pdf"


def test_corrupt_pdf_fails_cleanly(session, tmp_path):
    data = _pdf(tmp_path)
    st = ingest_pdf(session, "rusak.pdf", data[: len(data) // 3])
    assert st.status == StatementStatus.FAILED
    assert st.error_message
    r = _client().post("/api/statements", files={"file": ("x.pdf", b"%PDF-1.4 sampah", "application/pdf")})
    assert r.status_code == 200 and r.json()["status"] == "failed"


# ------------------------------------------------------------------ retensi

def test_retention_deletes_only_old_exported_files(session, tmp_path):
    fake = FakeSheets()
    client = _client(fake)
    a = client.post("/api/statements", files={"file": ("a.pdf", _pdf(tmp_path, "a.pdf"), "application/pdf")}).json()
    client.post("/api/export", json={})
    b = client.post("/api/statements", files={"file": ("b.pdf", _pdf(tmp_path, "b.pdf", account="9999999999"),
                                                        "application/pdf")}).json()

    assert client.get("/api/retention").json()["statements"] == []  # belum ada kebijakan
    assert client.put("/api/retention", json={"days": -1}).status_code == 400
    plan = client.put("/api/retention", json={"days": 30}).json()
    assert plan["statements"] == []  # baru diekspor

    later = datetime.now(timezone.utc) + timedelta(days=31)
    planned = retention.run(session, dry_run=True, now=later)
    assert [s["id"] for s in planned["statements"]] == [a["id"]]  # b belum diekspor: tidak disentuh
    retention.run(session, now=later)
    session.expire_all()
    sa, sb = session.get(Statement, a["id"]), session.get(Statement, b["id"])
    assert sa.file_path is None and sa.file_deleted_at is not None and len(sa.transactions) == 7
    assert sb.file_path and Path(sb.file_path).exists()
    assert client.get(f"/api/statements/{a['id']}/file").status_code == 410
    actions = [r.action for r in session.scalars(select(AuditLog))]
    assert "file_deleted_retention" in actions


# ------------------------------------------------------------------ monitoring, audit, dashboard

def test_monitoring_and_audit_endpoints(tmp_path):
    client = _client()
    client.post("/api/statements", files={"file": ("x.pdf", b"%PDF-1.4 sampah", "application/pdf")})
    from app.security import record_error
    record_error("export", RuntimeError("uji refresh_token=1//0gabcdefghijklmnop"))
    m = client.get("/api/monitoring").json()
    keys = {c["key"]: c for c in m["checks"]}
    assert keys["database"]["ok"] and keys["storage"]["ok"]
    assert not keys["encryption"]["ok"] and not keys["auth"]["ok"]  # mode lokal: peringatan tampil
    assert m["counts"]["failed_statements"] == 1 and len(m["failed_statements"]) == 1
    assert m["counts"]["errors_24h"] == 1
    assert m["errors"][0]["source"] == "export" and "1//0g" not in m["errors"][0]["message"]

    audit = client.get("/api/audit", params={"entity_type": "statement"}).json()
    assert audit["items"][0]["action"] == "ingest_failed" and audit["items"][0]["actor"] == "local"
    assert "statement" in audit["entity_types"]


def test_dashboard_totals_and_category_summary(tmp_path):
    client = _client()
    client.post("/api/statements", files={"file": ("s.pdf", _pdf(tmp_path), "application/pdf")})
    d = client.get("/api/dashboard").json()
    assert d["total_debit"] and d["total_credit"]
    labels = {r["label"]: r for r in d["by_category"]}
    assert labels["Beban › Pajak"]["count"] == 4
    assert "Uncategorized" not in labels


def test_health_is_public_and_minimal(monkeypatch):
    _supabase(monkeypatch)
    r = _client().get("/api/health")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_auth_dependency_rejects_bad_signature(monkeypatch):
    _supabase(monkeypatch)
    r = _client().get("/api/audit", headers={"Authorization": f"Bearer {_token(key='kunci-lain-yang-juga-panjang-32b')}"})
    assert r.status_code == 401
