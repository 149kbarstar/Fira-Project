from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest
from reportlab.pdfgen import canvas

from app.parsers.bca_giro import StatementFormatError, parse_statement
from app.reconcile import reconcile
from tests.fixtures.bca_pdf import Row, make_statement_pdf, sample_like_rows


def test_sample_layout_parsed_exactly(tmp_path):
    opening, rows = sample_like_rows()
    pdf = make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening)
    st = parse_statement(pdf)

    assert st.account_number == "1234567890"
    assert st.account_name == "PT CONTOH SEJAHTERA"
    assert st.branch == "KCU CONTOH"
    assert st.product == "REKENING GIRO"
    assert st.currency == "IDR"
    assert (st.period_start, st.period_end) == (date(2025, 9, 1), date(2025, 9, 30))
    assert st.pages_declared == [(1, 1)]
    assert st.opening_row_balance == D("292777192.51")

    assert len(st.transactions) == 7
    first = st.transactions[0]
    assert first.tx_date == date(2025, 9, 2)
    assert first.description == "BYR VIA E-BANKING 02/09 95051 PENERIMAAN NEGARA 000000000000001"
    assert (first.amount, first.flag, first.printed_balance) == (D("484370.00"), "DB", D("292292822.51"))
    bunga = st.transactions[5]
    assert (bunga.description, bunga.flag, bunga.amount, bunga.printed_balance) == ("BUNGA", "CR", D("103035.09"), None)
    assert [t.flag for t in st.transactions] == ["DB", "DB", "DB", "DB", "DB", "CR", "DB"]

    s = st.summary
    assert (s.opening, s.credit, s.credit_count, s.debit, s.debit_count, s.closing) == (
        D("292777192.51"), D("103035.09"), 1, D("43558803.02"), 6, D("249321424.58"))


def test_sample_reconciles_and_every_row_has_balance(tmp_path):
    opening, rows = sample_like_rows()
    st = parse_statement(make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening))
    r = reconcile(st)
    assert r.blocking_failures == []
    assert r.running_balances == [
        D("292292822.51"), D("292059434.51"), D("249293996.51"), D("249268996.51"),
        D("249238996.51"), D("249342031.60"), D("249321424.58"),
    ]


def _many_rows(n: int, start_balance: D) -> list[Row]:
    rows, bal = [], start_balance
    for i in range(n):
        day = f"{(i % 28) + 1:02d}/09"
        if i % 3 == 0:
            amt, flag = D("1500000.00") + i, "CR"
            rows.append(Row(day, "TRSF E-BANKING CR", [f"0{i:03d}/FTSCY/WS95031", f"{amt:.2f}", "PT PELANGGAN ABC"],
                            amt, flag))
            bal += amt
        else:
            amt, flag = D("250000.50") + i, "DB"
            rows.append(Row(day, "TRSF E-BANKING DB", [f"0{i:03d}/FTSCY/WS95051", "PEMBAYARAN SUPPLIER"], amt, flag))
            bal -= amt
        if i % 5 == 4:
            rows[-1].saldo = bal
    rows.sort(key=lambda r: r.date[3:] + r.date[:2])  # urut tanggal; saldo dihitung ulang di bawah
    bal = start_balance
    for i, r in enumerate(rows):
        bal = bal + r.amount if r.flag == "CR" else bal - r.amount
        r.saldo = bal if (i % 5 == 4 or i == len(rows) - 1) else None
    return rows


def test_multi_page_statement_with_credit_transfers(tmp_path):
    opening = D("10000000.00")
    rows = _many_rows(60, opening)
    pdf = make_statement_pdf(tmp_path / "m.pdf", rows, opening=opening, rows_per_page=45)
    st = parse_statement(pdf)
    assert st.page_count >= 3
    assert sorted(p for p, _ in st.pages_declared) == list(range(1, st.page_count + 1))
    assert len(st.transactions) == 60
    assert sum(t.flag == "CR" for t in st.transactions) == 20
    # Nominal di dalam keterangan (kolom detail) tidak boleh terbaca sebagai mutasi.
    cr = next(t for t in st.transactions if t.flag == "CR")
    assert cr.description.startswith("TRSF E-BANKING CR ")
    assert f"{cr.amount:.2f}" in cr.description
    assert {t.source_page for t in st.transactions} == set(range(1, st.page_count + 1))
    r = reconcile(st)
    assert r.blocking_failures == [], [c.detail for c in r.blocking_failures]
    assert next(c for c in r.checks if c.code == "PAGES_COMPLETE").passed


def test_description_continued_on_next_page(tmp_path):
    opening = D("5000000.00")
    rows = _many_rows(30, opening)
    pdf = make_statement_pdf(tmp_path / "c.pdf", rows, opening=opening, rows_per_page=40,
                             split_last_detail_line=True)
    st = parse_statement(pdf)
    assert len(st.transactions) == 30
    page1_last = [t for t in st.transactions if t.source_page == 1][-1]
    original = rows[page1_last.seq - 1]
    assert page1_last.description == " ".join([original.main, *original.detail])
    assert any("berlanjut" in n for n in st.notes)
    assert reconcile(st).blocking_failures == []


def test_non_bca_pdf_rejected(tmp_path):
    path = tmp_path / "x.pdf"
    c = canvas.Canvas(str(path))
    c.drawString(100, 700, "Invoice nomor 123 total 1,000.00")
    c.showPage()
    c.save()
    with pytest.raises(StatementFormatError):
        parse_statement(path)


def test_corrupt_pdf_rejected():
    import io
    with pytest.raises(StatementFormatError):
        parse_statement(io.BytesIO(b"%PDF-1.4 rusak"))
