from __future__ import annotations

from decimal import Decimal as D

from app.parsers.bca_giro import parse_statement
from app.reconcile import reconcile
from tests.fixtures.bca_pdf import Row, make_statement_pdf, sample_like_rows


def _failed_codes(result):
    return {c.code for c in result.blocking_failures}


def test_summary_total_mismatch_is_reported_not_adjusted(tmp_path):
    opening, rows = sample_like_rows()
    pdf = make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening,
                             summary={"debit": D("43558803.03")})  # selisih 1 sen
    r = reconcile(parse_statement(pdf))
    assert "TOTAL_DB" in _failed_codes(r)
    check = next(c for c in r.checks if c.code == "TOTAL_DB")
    assert check.difference == D("-0.01")
    # Saldo hasil hitung tetap murni dari transaksi; tidak ada adjustment.
    assert r.running_balances[-1] == D("249321424.58")


def test_missing_transaction_detected_by_count_and_balance(tmp_path):
    opening, rows = sample_like_rows()
    full_summary = {"debit": D("43558803.02"), "debit_count": 6, "closing": D("249321424.58")}
    dropped = rows[:4] + rows[5:]  # BIAYA ADM tidak terbaca
    pdf = make_statement_pdf(tmp_path / "s.pdf", dropped, opening=opening, summary=full_summary)
    r = reconcile(parse_statement(pdf))
    assert {"TOTAL_DB", "COUNT_DB", "CLOSING", "RUNNING_BALANCE"} <= _failed_codes(r)


def test_printed_balance_mismatch_flags_the_row(tmp_path):
    opening, rows = sample_like_rows()
    rows[3].saldo = D("249268996.50")
    r = reconcile(parse_statement(make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening)))
    bad = [c for c in r.blocking_failures if c.code == "RUNNING_BALANCE"]
    assert len(bad) == 1 and bad[0].transaction_seq == 4


def test_identical_consecutive_rows_are_warning_only(tmp_path):
    opening = D("1000.00")
    rows = [Row("05/09", "BIAYA ADM", [], D("10.00"), "DB"), Row("05/09", "BIAYA ADM", [], D("10.00"), "DB", D("980.00"))]
    r = reconcile(parse_statement(make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening, opening_date="01/09")))
    assert r.blocking_failures == []
    assert any(c.code == "POSSIBLE_DUPLICATE" and c.severity == "warning" for c in r.checks)
