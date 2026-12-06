from __future__ import annotations

import json
from decimal import Decimal as D

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import category_service as cs
from app.ai_suggest import SYSTEM_PROMPT
from app.categorize import Method, normalize, similarity
from app.export import service as export_service
from app.export.layout import build_categorization_sheet, build_transaction_sheet
from app.main import create_app
from app.models import Category, ClassificationRule, ReviewStatus, Transaction
from app.services import ingest_pdf
from tests.fake_sheets import FakeSheets
from tests.fixtures.bca_pdf import Row, make_statement_pdf, sample_like_rows


def cat(session, label: str) -> Category:
    return next(c for c in session.scalars(select(Category)) if c.label == label)


def ingest_sample(session, tmp_path):
    opening, rows = sample_like_rows()
    return ingest_pdf(session, "s.pdf", make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening).read_bytes())


def transfers_statement(session, tmp_path, name="t.pdf", account="1234567890"):
    """Transfer masuk/keluar dengan pihak lawan yang berulang."""
    D_ = D
    rows = [
        Row("03/09", "TRSF E-BANKING CR", ["0309/FTSCY/WS95031", "15000000.00", "PT PELANGGAN MAJU"], D_("15000000.00"), "CR"),
        Row("05/09", "TRSF E-BANKING DB", ["0509/FTSCY/WS95051", "PT SUPPLIER BAJA"], D_("2500000.00"), "DB"),
        Row("10/09", "TRSF E-BANKING CR", ["1009/FTSCY/WS95031", "7500000.00", "PT PELANGGAN MAJU"], D_("7500000.00"), "CR"),
        Row("12/09", "TRSF E-BANKING CR", ["1209/FTSCY/WS95031", "1000000.00", "PT PELANGGAN MAJUJAYA"], D_("1000000.00"), "CR"),
        Row("15/09", "TARIKAN ATM", ["1509/ATM/123456"], D_("500000.00"), "DB"),
    ]
    bal = D_("100000000.00")
    for r in rows:
        bal = bal + r.amount if r.flag == "CR" else bal - r.amount
    rows[-1].saldo = bal
    pdf = make_statement_pdf(tmp_path / name, rows, opening=D_("100000000.00"), account=account)
    return ingest_pdf(session, name, pdf.read_bytes())


# ------------------------------------------------------------------ normalisasi

def test_normalize_removes_references_dates_amounts():
    assert normalize("BYR VIA E-BANKING 02/09 95051 PENERIMAAN NEGARA 000000000000001") == \
        "BYR VIA E-BANKING PENERIMAAN NEGARA"
    assert normalize("TRSF E-BANKING CR 0309/FTSCY/WS95031 15000000.00 PT PELANGGAN MAJU") == \
        "TRSF E-BANKING CR PT PELANGGAN MAJU"
    assert similarity("TRSF E-BANKING CR PT PELANGGAN MAJU", "TRSF E-BANKING CR PT PELANGGAN MAJU") == 1.0


# ------------------------------------------------------------------ rule + histori

def test_seeded_rules_categorize_sample_automatically(session, tmp_path):
    st = ingest_sample(session, tmp_path)
    labels = [(t.category.label, t.classification_method, t.review_status, t.confidence_score) for t in st.transactions]
    assert [l[0] for l in labels] == ["Beban › Pajak"] * 4 + ["Beban › Biaya Bank", "Pendapatan › Pendapatan Bunga",
                                                              "Beban › Pajak Bunga"]
    assert all(m == Method.RULE and s == ReviewStatus.AUTO_APPROVED and score is None for _, m, s, score in labels)


def test_user_approval_becomes_history_and_correction_suggests_rule(session, tmp_path):
    st = transfers_statement(session, tmp_path)
    txs = {t.seq: t for t in st.transactions}
    assert all(t.review_status == ReviewStatus.UNCATEGORIZED for t in txs.values())

    penjualan = cat(session, "Pendapatan › Penjualan / Pendapatan Usaha")
    result = cs.approve(session, txs[1], penjualan.id)
    assert result["corrected"] is True
    assert result["rule_suggestion"] == {"pattern": "TRSF E-BANKING CR PT PELANGGAN MAJU",
                                         "match_type": "contains", "direction": "CR", "category_id": penjualan.id}
    session.expire_all()
    # Pelanggan yang sama -> histori persis, otomatis
    t3 = session.get(Transaction, txs[3].id)
    assert (t3.category_id, t3.classification_method, t3.review_status) == (
        penjualan.id, Method.HISTORICAL_EXACT, ReviewStatus.AUTO_APPROVED)
    # Pelanggan berbeda tapi mirip -> saran, perlu review, ada skor
    t4 = session.get(Transaction, txs[4].id)
    assert t4.classification_method == Method.HISTORICAL_SIMILAR
    assert t4.review_status == ReviewStatus.NEEDS_REVIEW
    assert 0.80 <= t4.confidence_score < 0.95
    # Arah berbeda tidak ikut
    assert session.get(Transaction, txs[2].id).review_status == ReviewStatus.UNCATEGORIZED


def test_rule_beats_history_but_never_overrides_user_approval(session, tmp_path):
    st = transfers_statement(session, tmp_path)
    txs = {t.seq: t for t in st.transactions}
    penjualan = cat(session, "Pendapatan › Penjualan / Pendapatan Usaha")
    lain = cat(session, "Pendapatan › Pendapatan Lain-lain")
    cs.approve(session, txs[1], penjualan.id)

    cs.create_rule(session, pattern="PELANGGAN MAJU", match_type="contains", direction="CR", category_id=lain.id)
    session.expire_all()
    assert session.get(Transaction, txs[1].id).category_id == penjualan.id  # disetujui pengguna: tetap
    t3 = session.get(Transaction, txs[3].id)
    assert (t3.category_id, t3.classification_method) == (lain.id, Method.RULE)  # rule menang atas histori


def test_deleting_rule_reverts_its_automatic_results(session, tmp_path):
    st = ingest_sample(session, tmp_path)
    rule = session.scalar(select(ClassificationRule).where(ClassificationRule.pattern == "PENERIMAAN NEGARA"))
    cs.delete_rule(session, rule)
    session.expire_all()
    first = session.get(Transaction, st.transactions[0].id)
    assert first.review_status == ReviewStatus.UNCATEGORIZED and first.category_id is None


def test_conflicting_history_needs_review(session, tmp_path):
    st = transfers_statement(session, tmp_path)
    txs = {t.seq: t for t in st.transactions}
    a = cat(session, "Pendapatan › Penjualan / Pendapatan Usaha")
    b = cat(session, "Pendapatan › Pendapatan Lain-lain")
    cs.approve(session, txs[1], a.id)
    st2 = transfers_statement(session, tmp_path, "t2.pdf", account="5555555555")
    cs.approve(session, next(t for t in st2.transactions if t.seq == 1), b.id)
    session.expire_all()
    t3 = session.get(Transaction, txs[3].id)
    assert t3.review_status == ReviewStatus.NEEDS_REVIEW and t3.classification_method == Method.HISTORICAL_EXACT
    assert "tidak konsisten" in t3.classification_note


def test_rule_validation_and_preview(session, tmp_path):
    ingest_sample(session, tmp_path)
    import pytest
    with pytest.raises(cs.CategoryError):
        cs.test_rule(session, "([", "regex", "DB")
    res = cs.test_rule(session, "BUNGA", "contains", "ANY")
    assert res["count"] == 2  # BUNGA dan PAJAK BUNGA


# ------------------------------------------------------------------ AI

class FakeAI:
    def __init__(self, answer):
        self.answer = answer
        self.prompts: list[str] = []

    def classify(self, system, user):
        assert system == SYSTEM_PROMPT
        self.prompts.append(user)
        return json.dumps(self.answer(user))


def test_ai_suggestions_are_reviewed_never_auto(session, tmp_path):
    st = transfers_statement(session, tmp_path)
    supplier = cat(session, "Beban › Pembayaran Supplier")
    penjualan = cat(session, "Pendapatan › Penjualan / Pendapatan Usaha")
    tarik = cat(session, "Transfer & Kas › Penarikan Tunai")

    def answer(user):
        lines = [l for l in user.splitlines() if l.startswith("t") and " | " in l]
        out = []
        for line in lines:
            ref, flag, desc = [p.strip() for p in line.split("|", 2)]
            if "SUPPLIER" in desc:
                out.append({"ref": ref, "category_id": supplier.id, "confidence": 0.9, "reason": "Pembayaran ke supplier"})
            elif "ATM" in desc:
                out.append({"ref": ref, "category_id": tarik.id, "confidence": 0.6, "reason": "Tarik tunai"})
            elif "MAJUJAYA" in desc:
                out.append({"ref": ref, "category_id": supplier.id, "confidence": 0.95, "reason": "arah salah"})
            else:
                out.append({"ref": ref, "category_id": 9999, "confidence": 0.99, "reason": "id tidak ada"})
        return {"results": out}

    ai = FakeAI(answer)
    res = cs.run_ai(session, ai)
    assert res == {"requested": 5, "suggested": 1, "below_threshold": 4}
    session.expire_all()
    by_seq = {t.seq: session.get(Transaction, t.id) for t in st.transactions}
    assert (by_seq[2].category_id, by_seq[2].review_status, by_seq[2].classification_method) == (
        supplier.id, ReviewStatus.NEEDS_REVIEW, Method.AI)
    assert by_seq[5].review_status == ReviewStatus.UNCATEGORIZED and "di bawah ambang" in by_seq[5].classification_note
    assert by_seq[4].category_id is None and "arah kategori" in by_seq[4].classification_note
    assert by_seq[1].category_id is None  # ID kategori tidak dikenal ditolak
    assert penjualan.id  # kategori tetap ada

    # Data yang dikirim: tanpa nomor rekening, nama, nominal, ID transaksi
    sent = "\n".join(ai.prompts)
    assert "1234567890" not in sent and "PT CONTOH" not in sent
    assert "1234567890-202509" not in sent and "2,500,000.00" not in sent
    assert "15000000" not in sent and "WS95031" not in sent and "/" not in sent.split("Transaksi")[1]
    # Saran AI bertahan saat kategorisasi diulang
    cs.recategorize(session)
    session.expire_all()
    assert session.get(Transaction, by_seq[2].id).review_status == ReviewStatus.NEEDS_REVIEW


def test_approving_ai_suggestion(session, tmp_path):
    st = transfers_statement(session, tmp_path)
    supplier = cat(session, "Beban › Pembayaran Supplier")
    t2 = next(t for t in st.transactions if t.seq == 2)
    cs.run_ai(session, FakeAI(lambda u: {"results": [
        {"ref": "t1", "category_id": supplier.id, "confidence": 0.9, "reason": "ok"}]}), ids=[t2.id])
    assert cs.approve_suggestions(session, [t2.id]) == 1
    session.expire_all()
    t2 = session.get(Transaction, t2.id)
    assert t2.review_status == ReviewStatus.APPROVED and t2.classification_method == Method.AI


# ------------------------------------------------------------------ ekspor

def test_categorization_in_export_and_idempotency(session, tmp_path):
    st = transfers_statement(session, tmp_path)
    fake = FakeSheets()
    b1 = export_service.run_export(session, fake)
    sid = export_service.get_setting(session, "spreadsheet_id")
    cat_rows = fake.values(sid, "Categorization")
    assert cat_rows[0][:4] == ["Transaction ID", "Tanggal", "Keterangan", "Normalized Description"]
    assert {r[7] for r in cat_rows[1:]} == {"Uncategorized"}

    cs.approve(session, st.transactions[0], cat(session, "Pendapatan › Penjualan / Pendapatan Usaha").id)
    b2 = export_service.run_export(session, fake)
    assert b2.id != b1.id  # perubahan kategori memicu ekspor ulang
    tx_rows = fake.values(sid, "Transaction")
    assert tx_rows[0][-2:] == ["Kategori", "Subkategori"]
    assert tx_rows[1][-2:] == ["Pendapatan", "Penjualan / Pendapatan Usaha"]
    assert len(tx_rows) == 1 + 5


def test_unapproved_suggestion_not_exported_as_category(session, tmp_path):
    st = transfers_statement(session, tmp_path)
    penjualan = cat(session, "Pendapatan › Penjualan / Pendapatan Usaha")
    cs.approve(session, st.transactions[0], penjualan.id)
    session.expire_all()
    spec = build_transaction_sheet([st])
    by_id = {r[0]: r for r in spec.rows[1:]}
    t4 = next(t for t in st.transactions if t.seq == 4)
    assert t4.review_status == ReviewStatus.NEEDS_REVIEW
    assert by_id[t4.id][-2:] == ["Uncategorized", ""]
    crow = {r[0]: r for r in build_categorization_sheet([st]).rows[1:]}[t4.id]
    assert crow[11] == "Perlu Review" and crow[12].startswith("Saran: Pendapatan › Penjualan")


# ------------------------------------------------------------------ migrasi

def test_phase1_database_is_migrated(tmp_path, monkeypatch):
    from app import config, db

    url = f"sqlite:///{tmp_path / 'old.db'}"
    engine = db.init_engine(url)
    with engine.begin() as conn:
        for col in ("normalized_description", "classification_method", "confidence_score",
                    "matched_rule_id", "classification_note"):
            conn.execute(text(f"ALTER TABLE transactions DROP COLUMN {col}"))
    engine.dispose()
    db.init_engine(url)  # tidak error; kolom ditambahkan kembali
    with db._engine.connect() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(transactions)"))}
    assert {"normalized_description", "classification_method", "confidence_score"} <= cols


# ------------------------------------------------------------------ API

def test_category_api_flow(tmp_path):
    client = TestClient(create_app(sheets_backend_dep=FakeSheets))
    opening, rows = sample_like_rows()
    pdf = make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening)
    st = client.post("/api/statements", files={"file": ("s.pdf", pdf.read_bytes(), "application/pdf")}).json()
    assert st["transactions"][0]["category_label"] == "Beban › Pajak"

    cats = client.get("/api/categories").json()
    assert any(c["label"] == "Beban › Pajak" and c["usage"] == 4 for c in cats)
    r = client.post("/api/categories", json={"name": "Pajak", "parent_id": next(c["id"] for c in cats if c["name"] == "Beban")})
    assert r.status_code == 400  # duplikat
    new = client.post("/api/categories", json={"name": "Retribusi", "parent_id": next(c["id"] for c in cats if c["name"] == "Beban"),
                                               "direction": "DB"}).json()

    tx = st["transactions"][0]["id"]
    res = client.post(f"/api/transactions/{tx}/category", json={"category_id": new["id"]}).json()
    assert res["corrected"] and res["rule_suggestion"]["pattern"] == "BYR VIA E-BANKING PENERIMAAN NEGARA"
    rule = client.post("/api/rules", json={**res["rule_suggestion"], "category_id": new["id"], "priority": 10}).json()
    assert rule["category_label"] == "Beban › Retribusi"
    listed = client.get("/api/transactions", params={"statement_id": st["id"]}).json()
    assert {t["category_label"] for t in listed[:4]} == {"Beban › Retribusi"}

    assert client.post("/api/rules", json={"pattern": "([", "match_type": "regex", "category_id": new["id"]}).status_code == 400
    assert client.post("/api/ai/suggest", json={}).status_code == 409  # AI belum diaktifkan
    assert client.get("/api/dashboard").json()["categorization"]["approved"] == 1
