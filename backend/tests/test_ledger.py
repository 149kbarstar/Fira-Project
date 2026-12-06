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
    assert all(len(r) <= 13 and not r[8] for r in vals[2:])  # I (manual) tidak ditulis; L dan N–Z juga tidak
    # K dan M dari kategori sistem (rule BIAYA ADM -> Beban / Biaya Bank); transaksi tanpa kategori: kosong.
    by_desc = {r[3]: (r[10], r[12]) for r in vals[2:]}
    assert by_desc["BIAYA ADM"] == ("Beban", "Biaya Bank") and by_desc["PAJAK BUNGA"] == ("Beban", "Pajak Bunga")
    assert all(r[11] == "" for r in vals[2:] if len(r) > 11)  # L (Kategori Manual) kosong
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
    assert all(len(r) <= 13 for r in after[4:])  # baris baru hanya berisi A–M; kolom manual tidak ditulis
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


def test_dropdowns_use_master_categories_or_fall_back_to_the_defaults(session, tmp_path):
    _sample(session, tmp_path)
    _enable(session)
    fake = FakeSheets()
    es.run_export(session, fake)

    def lists():
        return {r["setDataValidation"]["range"]["startColumnIndex"]:
                [v["userEnteredValue"] for v in r["setDataValidation"]["rule"]["condition"]["values"]]
                for r in fake.requests if "setDataValidation" in r}

    assert lists()[10] == ["Beban", "Pendapatan", "Transfer & Kas"]  # master terisi: dipakai untuk K
    assert "Biaya Bank" in lists()[12] and lists()[9] == ["INCOME", "OUTCOME"]

    # Master kosong: dropdown tidak kosong, memakai daftar dari spreadsheet pengguna.
    from app.models import Category, ClassificationRule, Transaction
    session.query(ClassificationRule).delete()
    session.query(Transaction).update({"category_id": None})
    session.query(Category).update({"parent_id": None})
    session.query(Category).delete()
    session.commit()
    assert es.ledger_dropdowns(session)[2][1] == ledger.CATEGORY_LIST
    assert es.ledger_dropdowns(session)[3][1] == ledger.SUBCATEGORY_LIST


def test_next_month_continues_below_the_previous_month(session, tmp_path):
    st = _sample(session, tmp_path)
    _enable(session)
    fake = FakeSheets()
    batch = es.run_export(session, fake)
    sid = batch.spreadsheet_id
    assert len(fake.values(sid, TAB)) == 2 + 7  # September: baris 3–9

    rows = [Row("02/10", "BIAYA ADM", [], D("30000.00"), "DB"), Row("05/10", "BUNGA", [], D("1000.00"), "CR")]
    rows[-1].saldo = st.closing_balance - D("30000.00") + D("1000.00")
    pdf = make_statement_pdf(tmp_path / "o.pdf", rows, opening=st.closing_balance, period="OKTOBER 2025",
                             opening_date="01/10")
    ingest_pdf(session, "o.pdf", pdf.read_bytes())
    b2 = es.run_export(session, fake)
    assert b2.spreadsheet_id == sid  # spreadsheet yang sama, bukan yang baru
    vals = fake.values(sid, TAB)
    assert len(vals) == 2 + 9 and [r[1] for r in vals[9:]] == ["OKT", "OKT"]
    assert vals[9][7] == '=IF(G10="DB",H9-F10,IF(G10="CR",H9+F10,"Error"))'  # baris 10 melanjutkan baris 9
    assert fake.calls.count("create") == 1


def test_default_master_is_empty_unless_seeding_is_enabled(tmp_path, monkeypatch):
    from app import config, db
    from app.models import Category

    monkeypatch.setenv("SEED_DEFAULT_CATEGORIES", "false")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'empty.db'}")
    config.get_settings.cache_clear()
    db.init_engine()
    s = next(db.get_session())
    assert s.query(Category).count() == 0


def test_upload_runs_ai_when_enabled_and_never_fails_the_upload(tmp_path, monkeypatch):
    import json

    from fastapi.testclient import TestClient

    from app import ai_suggest, config
    from app.main import create_app
    from app.models import Transaction

    monkeypatch.setenv("AI_SUGGESTIONS_ENABLED", "true")
    config.get_settings.cache_clear()

    class FakeAI:
        def __init__(self):
            self.calls = 0

        def classify(self, system, user):
            self.calls += 1
            cats = {line.split(": ", 1)[1].split(" [")[0]: int(line.split(":")[0])
                    for line in user.split("Transaksi")[0].splitlines() if line[:1].isdigit()}
            ref = next(l.split("|")[0].strip() for l in user.splitlines() if l.startswith("t1 |"))
            return json.dumps({"results": [{"ref": ref, "category_id": cats["Beban › Pembayaran Supplier"],
                                            "confidence": 0.9, "reason": "supplier"}]})

    rows = [Row("03/09", "TRSF E-BANKING DB", ["0309/FTSCY/WS95031", "SUPPLIER MAJU"], D("500000.00"), "DB")]
    rows[0].saldo = D("99500000.00")
    pdf = make_statement_pdf(tmp_path / "u.pdf", rows, opening=D("100000000.00")).read_bytes()

    ai = FakeAI()
    client = TestClient(create_app(sheets_backend_dep=FakeSheets, ai_client_dep=lambda: ai))
    r = client.post("/api/statements", files={"file": ("u.pdf", pdf, "application/pdf")})
    assert r.status_code == 200 and ai.calls == 1
    from app import db
    with next(db.get_session()) as s:
        t = s.query(Transaction).one()
        assert t.classification_method == "ai" and t.category.label == "Beban › Pembayaran Supplier"

    # AI gagal: upload tetap berhasil, kategori dikosongkan.
    def broken():
        raise ai_suggest.AISuggestionError("kredensial belum diatur")

    client = TestClient(create_app(sheets_backend_dep=FakeSheets, ai_client_dep=broken))
    pdf2 = make_statement_pdf(tmp_path / "u2.pdf", rows, opening=D("100000000.00"), account="7777777777").read_bytes()
    assert client.post("/api/statements", files={"file": ("u2.pdf", pdf2, "application/pdf")}).status_code == 200
