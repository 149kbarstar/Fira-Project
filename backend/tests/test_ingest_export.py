from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest
from reportlab.pdfgen import canvas

from app.export import service as export_service
from app.export.layout import build_account_sheet
from app.export.sheets import SHEETS_EPOCH
from app.google_auth import get_setting
from app.models import AuditLog, StatementStatus
from app.services import DuplicateUpload, PeriodConflict, accept_exception, ingest_pdf
from tests.fake_sheets import FakeSheets
from tests.fixtures.bca_pdf import make_statement_pdf, sample_like_rows


def _pdf_bytes(tmp_path, file="s.pdf", **kw) -> bytes:
    opening, rows = sample_like_rows()
    kw.setdefault("opening", opening)
    return make_statement_pdf(tmp_path / file, rows, **kw).read_bytes()


def test_ingest_stores_statement_with_deterministic_ids(session, tmp_path):
    st = ingest_pdf(session, "sep.pdf", _pdf_bytes(tmp_path))
    assert st.status == StatementStatus.RECONCILED
    assert st.statement_key == "1234567890-202509"
    assert [t.id for t in st.transactions][:2] == ["1234567890-202509-001", "1234567890-202509-002"]
    assert st.transactions[-1].running_balance == D("249321424.58")
    assert st.computed_closing == st.closing_balance
    assert session.query(AuditLog).filter_by(action="ingested").count() == 1


def test_duplicate_file_and_period_conflict(session, tmp_path):
    data = _pdf_bytes(tmp_path)
    ingest_pdf(session, "sep.pdf", data)
    with pytest.raises(DuplicateUpload):
        ingest_pdf(session, "sep-copy.pdf", data)
    # File berbeda, rekening + periode sama
    other = _pdf_bytes(tmp_path, "o.pdf", name="PT CONTOH SEJAHTERA TBK")
    with pytest.raises(PeriodConflict):
        ingest_pdf(session, "sep-v2.pdf", other)
    replaced = ingest_pdf(session, "sep-v2.pdf", other, replace=True)
    assert replaced.account_name == "PT CONTOH SEJAHTERA TBK"
    assert session.query(AuditLog).filter_by(action="replaced").count() == 1


def test_unsupported_pdf_marked_failed(session, tmp_path):
    path = tmp_path / "x.pdf"
    c = canvas.Canvas(str(path))
    c.drawString(100, 700, "Bukan statement")
    c.showPage()
    c.save()
    st = ingest_pdf(session, "x.pdf", path.read_bytes())
    assert st.status == StatementStatus.FAILED
    assert "tidak ditemukan" in st.error_message


def test_exception_must_be_accepted_explicitly(session, tmp_path):
    st = ingest_pdf(session, "sep.pdf", _pdf_bytes(tmp_path, summary={"debit": D("43558803.03")}))
    assert st.status == StatementStatus.REQUIRES_REVIEW
    failing = [c for c in st.checks if not c.passed and c.severity == "error"]
    for c in failing:
        accept_exception(session, st, c.id, "Selisih pembulatan dikonfirmasi ke bank")
    assert st.status == StatementStatus.RECONCILED
    assert all(c.accepted for c in failing)


def test_account_sheet_matches_approved_mockup(session, tmp_path):
    st = ingest_pdf(session, "sep.pdf", _pdf_bytes(tmp_path))
    spec = build_account_sheet([st])
    header_idx = spec.header_rows[0]
    assert spec.rows[header_idx] == ["Tanggal", "Keterangan", "CBG", "Mutasi", "CR/DB", "Saldo", "Hal."]
    saldo_awal = spec.rows[header_idx + 1]
    assert saldo_awal[1:] == ["SALDO AWAL", "", None, "—", D("292777192.51"), 1]
    first = spec.rows[header_idx + 2]
    assert first[1:] == ["BYR VIA E-BANKING 02/09 95051 PENERIMAAN NEGARA 000000000000001", "",
                         D("484370.00"), "DB", D("292292822.51"), 1]
    # Setiap transaksi punya saldo
    tx_rows = spec.rows[header_idx + 2: header_idx + 9]
    assert all(isinstance(r[5], D) for r in tx_rows)
    assert [r[4] for r in tx_rows] == ["DB", "DB", "DB", "DB", "DB", "CR", "DB"]


def test_export_creates_spreadsheet_and_is_idempotent(session, tmp_path):
    ingest_pdf(session, "sep.pdf", _pdf_bytes(tmp_path))
    fake = FakeSheets()

    b1 = export_service.run_export(session, fake)
    sid = get_setting(session, "spreadsheet_id")
    assert b1.status == "succeeded" and fake.calls.count("create") == 1
    assert fake.titles(sid) == ["Rek 1234567890", "Transaction", "Categorization", "Saldo Awal", "Saldo Akhir", "Mutasi DR", "Mutasi CR", "Saldo"]
    tx = fake.values(sid, "Transaction")
    assert len(tx) == 1 + 7
    assert tx[1][3] == (date(2025, 9, 2) - SHEETS_EPOCH).days  # tanggal sebagai serial, bukan teks
    assert tx[1][5] == 484370.0 and tx[1][6] == ""  # debit terisi, kredit kosong
    snapshot = {t: list(fake.values(sid, t)) for t in fake.titles(sid)}

    # Ekspor ulang tanpa perubahan: tidak menulis apa pun.
    calls_before = len(fake.calls)
    b2 = export_service.run_export(session, fake)
    assert b2.id == b1.id and len(fake.calls) == calls_before

    # Ekspor paksa: worksheet ditulis ulang, tidak ada baris ganda, conditional format tidak menumpuk.
    export_service.run_export(session, fake, force=True)
    assert {t: fake.values(sid, t) for t in fake.titles(sid)} == snapshot
    rek = next(s for s in fake.books[sid]["sheets"] if s["properties"]["title"] == "Rek 1234567890")
    assert len(rek["conditionalFormats"]) == 2


def test_new_month_appends_to_same_account_sheet(session, tmp_path):
    ingest_pdf(session, "sep.pdf", _pdf_bytes(tmp_path))
    fake = FakeSheets()
    export_service.run_export(session, fake)
    sid = get_setting(session, "spreadsheet_id")
    rows_sep = len(fake.values(sid, "Rek 1234567890"))

    ingest_pdf(session, "okt.pdf", _pdf_bytes(tmp_path, "okt.pdf", period="OKTOBER 2025", opening_date="01/10"))
    # Tanggal transaksi di sample adalah 09; untuk Oktober harus di luar periode -> butuh review
    # sehingga tidak ikut diekspor.
    preview = export_service.preview(session)
    assert preview["held"] and preview["held"][0]["statement_key"] == "1234567890-202510"

    # Statement Oktober yang benar dari rekening lain → worksheet baru.
    opening, rows = sample_like_rows()
    for r in rows:
        r.date = r.date[:3] + "10"
    make_statement_pdf(tmp_path / "b.pdf", rows, opening=opening, account="9876543210",
                       period="OKTOBER 2025", opening_date="01/10")
    ingest_pdf(session, "b.pdf", (tmp_path / "b.pdf").read_bytes())
    export_service.run_export(session, fake)
    assert fake.titles(sid) == ["Rek 1234567890", "Rek 9876543210", "Transaction", "Categorization", "Saldo Awal", "Saldo Akhir", "Mutasi DR", "Mutasi CR", "Saldo"]
    assert len(fake.values(sid, "Rek 1234567890")) == rows_sep
    assert len(fake.values(sid, "Transaction")) == 1 + 14


def test_failed_export_can_be_retried_without_duplicates(session, tmp_path):
    ingest_pdf(session, "sep.pdf", _pdf_bytes(tmp_path))
    fake = FakeSheets()
    fake.fail_next_values_update = True
    with pytest.raises(RuntimeError):
        export_service.run_export(session, fake)
    batch = export_service.run_export(session, fake)
    assert batch.status == "succeeded"
    sid = get_setting(session, "spreadsheet_id")
    assert fake.calls.count("create") == 1  # percobaan ulang memakai spreadsheet yang sama
    assert len(fake.values(sid, "Transaction")) == 8
