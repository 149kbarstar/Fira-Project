"""Worksheet buku kas (format CDN): hanya menambah baris di bawah dan tidak menyentuh kolom manual."""

from __future__ import annotations

import copy
from decimal import Decimal as D

import pytest

from app.export import ledger, mapping
from app.export import service as es
from app.services import ingest_pdf
from tests.fake_sheets import FakeSheets
from tests.fixtures.bca_pdf import Row, make_statement_pdf, sample_like_rows

USER_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
TAB = "CDN 441"
ACCOUNT = "1234567890"


def _sample(session, tmp_path):
    opening, rows = sample_like_rows()
    return ingest_pdf(session, "s.pdf", make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening).read_bytes())


def _other_account(session, tmp_path):
    rows = [Row("03/09", "TRSF E-BANKING CR", ["0309/FTSCY/WS95031", "PT PELANGGAN MAJU"], D("1500000.00"), "CR"),
            Row("05/09", "BIAYA ADM", [], D("30000.00"), "DB")]
    rows[-1].saldo = D("101470000.00")
    pdf = make_statement_pdf(tmp_path / "c.pdf", rows, opening=D("100000000.00"), account="5555555555")
    return ingest_pdf(session, "c.pdf", pdf.read_bytes())


def _enable(session, account=ACCOUNT, title=TAB):
    cfg = mapping.load(session)
    for s in cfg["sheets"]:
        if s["key"] == "ledger":
            s.update(enabled=True, title=title, account_number=account)
    mapping.save(session, cfg)


def _user_tab(rows):
    """Tab milik pengguna: baris 1 (subtotal), baris 2 judul, lalu baris data apa adanya."""
    return {TAB: [["", "", "", "", "", "=SUBTOTAL(9,F3:F531)"], list(ledger.HEADERS), *rows]}


# Baris yang sudah ada: BIAYA ADM 30/09/2025 (cocok dengan sampel) + 31/08/2025 (tidak ada di sampel),
# lengkap dengan isian manual di I, K, L, M, N, P dan rumus.
EXISTING = [
    [2025, "AGU", "31", "BIAYA ADM", "", 25000.0, "DB", '=IF(G3="DB",H2-F3,"Error")', "ALL",
     '=IF(G3="db","OUTCOME","INCOME")', "Biaya Admin", "catatan checker", "Biaya Admin", "S046", "", "BUKU CHECK"],
    [2025, "SEP", "30", "BIAYA ADM", "", 30000.0, "DB", '=IF(G4="DB",H3-F4,"Error")', "TBC",
     '=IF(G4="db","OUTCOME","INCOME")', "Biaya Admin", "", "Biaya Admin", "S046"],
]


def test_fresh_tab_gets_header_rows_formulas_and_dropdowns(session, tmp_path):
    st = _sample(session, tmp_path)
    _enable(session)
    fake = FakeSheets()
    batch = es.run_export(session, fake)
    vals = fake.values(batch.spreadsheet_id, TAB)

    assert vals[0] == [] and vals[1][:8] == ["YYYY", "MMM", "DATE", "DESCRIPTION", "CBG", "TRANSACTION AMOUNT",
                                              "CR/DB", "BALANCE"]
    assert len(vals) == 2 + 7
    first = vals[2]
    assert first[:7] == [2025, "SEP", "02", st.transactions[0].description, "", 484370.0, "DB"]
    assert first[7] == float(st.transactions[0].running_balance)       # baris pertama: saldo dari statement
    assert vals[3][7] == '=IF(G4="DB",H3-F4,IF(G4="CR",H3+F4,"Error"))'  # selanjutnya: rumus berantai
    assert vals[3][9] == '=IF(G4="db","OUTCOME","INCOME")'
    assert vals[3][17].startswith("=SUMIFS($F$3:$F4,") and vals[3][18] == "=H4-R4"
    assert all(len(r) <= 19 and not any(r[8:9] + r[10:17]) for r in vals[2:])  # kolom manual tidak ditulis
    assert "USER_ENTERED" in fake.input_options

    cols = {r["setDataValidation"]["range"]["startColumnIndex"] for r in fake.requests if "setDataValidation" in r}
    assert cols == {8, 9, 10, 12}  # I, J, K, M; L (Kategori Manual) tanpa dropdown
    props = [r["updateSheetProperties"]["properties"]["gridProperties"] for r in fake.requests
             if "updateSheetProperties" in r and "gridProperties" in r["updateSheetProperties"]["properties"]]
    assert {"frozenRowCount": 2, "frozenColumnCount": 4} in props


def test_existing_tab_is_only_appended_to_and_manual_cells_survive(session, tmp_path):
    _sample(session, tmp_path)
    _enable(session)
    fake = FakeSheets()
    fake.add_user_spreadsheet(USER_ID, "Sample Testing", _user_tab(EXISTING))
    es.select_spreadsheet(session, fake, USER_ID)

    info = es.target_info(session, fake)
    assert {w["title"]: w["state"] for w in info["worksheets"]}[TAB] == "append" and info["conflicts"] == []

    before = copy.deepcopy(fake.values(USER_ID, TAB))
    batch = es.run_export(session, fake)  # tanpa konfirmasi timpa: tab buku kas tidak pernah ditimpa
    after = fake.values(USER_ID, TAB)
    assert batch.status == "succeeded"
    assert after[:4] == before  # baris lama, termasuk isian manual dan rumus, tidak berubah
    assert len(after) == 4 + 6  # 7 transaksi sampel, 1 sudah ada di sheet (BIAYA ADM 30/09 30.000)
    assert after[4][:3] == [2025, "SEP", "02"] and after[4][7].startswith('=IF(G5="DB",H4-F5')
    assert all(len(r) <= 19 for r in after[4:])  # baris baru hanya berisi A–S; kolom manual tidak ditulis
    assert [r[8] if len(r) > 8 else "" for r in after[4:]] == [""] * 6  # I kosong

    # Ekspor ulang tidak menggandakan baris.
    es.run_export(session, fake, force=True)
    assert len(fake.values(USER_ID, TAB)) == 10 and fake.values(USER_ID, TAB)[:4] == before

    # Bukan worksheet milik Fira: tidak dicatat sebagai terkelola, jadi tidak pernah diberi catatan "stale".
    assert TAB not in es.get_managed(session, fake.get_spreadsheet(USER_ID))
    cfg = mapping.load(session)
    [s for s in cfg["sheets"] if s["key"] == "ledger"][0]["enabled"] = False
    mapping.save(session, cfg)
    es.run_export(session, fake)
    assert fake.values(USER_ID, TAB)[:4] == before and len(fake.values(USER_ID, TAB)) == 10


def test_wrong_header_row_writes_nothing(session, tmp_path):
    _sample(session, tmp_path)
    _enable(session)
    fake = FakeSheets()
    fake.add_user_spreadsheet(USER_ID, "Lain", {TAB: [["catatan pribadi"], ["Tanggal", "Ket"], ["x", "y"]]})
    es.select_spreadsheet(session, fake, USER_ID)
    before = copy.deepcopy(fake.values(USER_ID, TAB))
    with pytest.raises(es.TargetError, match="Format tab buku kas"):
        es.run_export(session, fake)
    assert fake.values(USER_ID, TAB) == before


def test_multiple_accounts_need_an_account_number(session, tmp_path):
    _sample(session, tmp_path)
    _other_account(session, tmp_path)
    _enable(session, account="")
    fake = FakeSheets()
    with pytest.raises(es.TargetError, match="satu rekening"):
        es.run_export(session, fake)

    _enable(session, account="5555555555")
    batch = es.run_export(session, fake)
    vals = fake.values(batch.spreadsheet_id, TAB)
    assert len(vals) == 2 + 2 and [r[6] for r in vals[2:]] == ["CR", "DB"]


def test_ledger_mapping_validation():
    def bad(**kw):
        cfg = copy.deepcopy(mapping.default_mapping())
        [s for s in cfg["sheets"] if s["key"] == "ledger"][0].update(**kw)
        return cfg

    with pytest.raises(mapping.MappingError, match="tidak valid"):
        mapping.validate(bad(account_number="12 34!"))
    with pytest.raises(mapping.MappingError, match="dipakai oleh"):
        mapping.validate(bad(enabled=True, title="Transaction"))
    ok = mapping.validate(bad(enabled=True, account_number=" 1234567890 "))
    led = [s for s in ok["sheets"] if s["key"] == "ledger"][0]
    assert led["account_number"] == "1234567890" and "columns" not in led


def test_parse_sheet_row_and_dedupe_counts():
    assert ledger.parse_sheet_row([2025, "SEP", "30", "BIAYA ADM", "", 30000.0, "db"]) == (
        2025, 9, 30, D("30000.00"), "DB")
    assert ledger.parse_sheet_row(["", "", "", "total"]) is None
    rows = [ledger.LedgerRow(__import__("datetime").date(2025, 9, 30), "A", D("30000.00"), "DB", None)] * 3
    values = [[], list(ledger.HEADERS), EXISTING[1]]  # satu yang sama sudah ada: dua lagi ditambahkan
    plan = ledger.plan_append(values, rows)
    assert (len(plan.rows), plan.skipped, plan.start_row, plan.fresh) == (2, 1, 4, False)
