"""Worksheet Saldo Awal/Saldo Akhir/Mutasi DR/Mutasi CR, pemetaan kolom, dan spreadsheet pilihan pengguna."""

from __future__ import annotations

import copy
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from app.export import mapping
from app.export import service as es
from app.export.layout import build_workbook
from app.main import create_app
from app.services import ingest_pdf
from tests.fake_sheets import FakeSheets
from tests.fixtures.bca_pdf import Row, make_statement_pdf, sample_like_rows

USER_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


def _sample(session, tmp_path):
    opening, rows = sample_like_rows()
    return ingest_pdf(session, "s.pdf", make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening).read_bytes())


def _with_credit(session, tmp_path):
    rows = [
        Row("03/09", "TRSF E-BANKING CR", ["0309/FTSCY/WS95031", "PT PELANGGAN MAJU"], D("1500000.00"), "CR"),
        Row("05/09", "BIAYA ADM", [], D("30000.00"), "DB"),
    ]
    rows[-1].saldo = D("101470000.00")
    pdf = make_statement_pdf(tmp_path / "c.pdf", rows, opening=D("100000000.00"), account="5555555555")
    return ingest_pdf(session, "c.pdf", pdf.read_bytes())


def _by_title(specs):
    return {s.title: s for s in specs}


# ------------------------------------------------------------------ worksheet baru

def test_default_workbook_has_separate_balance_and_mutation_sheets(session, tmp_path):
    a, b = _sample(session, tmp_path), _with_credit(session, tmp_path)
    specs = _by_title(build_workbook([a, b]))
    assert list(specs) == ["Rek 1234567890", "Rek 5555555555", "Transaction", "Categorization", "Saldo Awal",
                           "Saldo Akhir", "Mutasi DR", "Mutasi CR", "Saldo"]

    awal = specs["Saldo Awal"].rows
    assert awal[0] == ["Statement ID", "No. Rekening", "Nama", "Periode", "Tanggal Awal", "Saldo Awal", "Mata Uang"]
    assert [r[5] for r in awal[1:]] == [a.opening_balance, D("100000000.00")]

    akhir = specs["Saldo Akhir"].rows
    assert akhir[0][5:8] == ["Saldo Akhir", "Saldo Akhir Hitung", "Selisih"]
    assert all(r[7] == D("0.00") for r in akhir[1:])

    dr, cr = specs["Mutasi DR"], specs["Mutasi CR"]
    # sampel: 6 DB + 1 CR (bunga); statement kedua: 1 CR + 1 DB
    assert len(dr.rows) - 1 == 6 + 1 and len(cr.rows) - 1 == 1 + 1
    assert "Debit (DB)" in dr.rows[0] and "Kredit (CR)" not in dr.rows[0]
    assert D("1500000.00") in [r[5] for r in cr.rows[1:]]
    # Total per worksheet cocok dengan ringkasan statement
    assert sum(r[5] for r in dr.rows[1:]) == a.total_debit + b.total_debit
    assert specs["Saldo Awal"].money_cols == [5] and specs["Saldo Awal"].date_cols == [4]


# ------------------------------------------------------------------ pemetaan

def test_custom_mapping_order_titles_headers_and_disabled_sheets(session, tmp_path):
    st = _sample(session, tmp_path)
    cfg = mapping.default_mapping()
    sheets = {s["key"]: s for s in cfg["sheets"]}
    sheets["transaction"]["title"] = "Data Transaksi"
    sheets["transaction"]["columns"] = [
        {"field": "date", "header": "Tgl"}, {"field": "description", "header": ""},
        {"field": "amount", "header": "Nominal"}, {"field": "flag", "header": "D/K"},
        {"field": "category", "header": "Akun"},
    ]
    sheets["account"]["title"] = "Rekening "
    for k in ("categorization", "saldo", "saldo_akhir"):
        sheets[k]["enabled"] = False
    cfg["sheets"] = [sheets["mutasi_dr"], sheets["transaction"], sheets["account"], sheets["saldo_awal"],
                     sheets["mutasi_cr"], sheets["categorization"], sheets["saldo"], sheets["saldo_akhir"]]
    saved = mapping.save(session, cfg)
    assert saved["sheets"][1]["columns"][1]["header"] == "Keterangan"  # judul kosong -> default

    specs = build_workbook([st], mapping.load(session))
    assert [s.title for s in specs] == ["Mutasi DR", "Data Transaksi", "Rekening 1234567890", "Saldo Awal",
                                        "Mutasi CR"]
    tx = specs[1]
    assert tx.rows[0] == ["Tgl", "Keterangan", "Nominal", "D/K", "Akun"]
    assert tx.rows[1][2] == st.transactions[0].amount and tx.rows[1][3] == "DB"
    assert (tx.flag_col, tx.colored_cols, tx.money_cols, tx.date_cols) == (3, [2], [2], [0])


@pytest.mark.parametrize("mutate, message", [
    (lambda c: c["sheets"][1].update(title="Saldo"), "dipakai oleh"),
    (lambda c: c["sheets"][1].update(title="Rek data"), "awalan"),
    (lambda c: c["sheets"][1].update(title="a/b"), "tidak valid"),
    (lambda c: c["sheets"][1].update(columns=[]), "minimal satu kolom"),
    (lambda c: c["sheets"][1]["columns"].append({"field": "date"}), "dua kali"),
    (lambda c: c["sheets"][3]["columns"].append({"field": "description"}), "tidak dikenal"),
    (lambda c: [s.update(enabled=False) for s in c["sheets"]], "Minimal satu"),
    (lambda c: c["sheets"].append({"key": "transaction"}), "dua kali"),
])
def test_mapping_validation(mutate, message):
    cfg = copy.deepcopy(mapping.default_mapping())
    mutate(cfg)
    with pytest.raises(mapping.MappingError, match=message):
        mapping.validate(cfg)


def test_mapping_change_triggers_reexport(session, tmp_path):
    _sample(session, tmp_path)
    fake = FakeSheets()
    b1 = es.run_export(session, fake)
    assert es.run_export(session, fake).id == b1.id  # tidak ada perubahan
    cfg = mapping.load(session)
    cfg["sheets"][1]["columns"][0]["header"] = "ID"
    mapping.save(session, cfg)
    b2 = es.run_export(session, fake)
    assert b2.id != b1.id
    assert fake.values(b2.spreadsheet_id, "Transaction")[0][0] == "ID"


# ------------------------------------------------------------------ spreadsheet pilihan pengguna

def test_selected_spreadsheet_keeps_user_sheets_and_asks_before_overwriting(session, tmp_path):
    _sample(session, tmp_path)
    fake = FakeSheets()
    fake.add_user_spreadsheet(USER_ID, "Pembukuan 2025", {
        "Catatan": [["jangan diubah"]],
        "Saldo": [["data milik pengguna"]],
    })
    with pytest.raises(es.TargetError):
        es.select_spreadsheet(session, fake, "https://docs.google.com/spreadsheets/d/1TidakAdaAksesKeFileIni00/edit")
    es.select_spreadsheet(session, fake, f"https://docs.google.com/spreadsheets/d/{USER_ID}/edit#gid=0")

    info = es.target_info(session, fake)
    states = {w["title"]: w["state"] for w in info["worksheets"]}
    assert info["title"] == "Pembukuan 2025" and info["conflicts"] == ["Saldo"]
    assert states["Catatan"] == "untouched" and states["Transaction"] == "new"

    with pytest.raises(es.OverwriteConflict) as e:
        es.run_export(session, fake)
    assert e.value.titles == ["Saldo"]
    assert fake.values(USER_ID, "Saldo") == [["data milik pengguna"]]  # belum ada yang ditulis
    assert session.query(es.ExportBatch).count() == 0

    batch = es.run_export(session, fake, confirm_overwrite=True)
    assert batch.status == "succeeded" and batch.spreadsheet_id == USER_ID
    assert fake.values(USER_ID, "Catatan") == [["jangan diubah"]]
    assert fake.values(USER_ID, "Saldo")[0][0] == "Statement ID"
    assert fake.titles(USER_ID)[-1] == "Catatan"  # worksheet pengguna diletakkan setelah worksheet Fira
    # Ekspor berikutnya tidak bertanya lagi: Saldo kini milik Fira.
    cfg = mapping.load(session)
    cfg["sheets"][1]["title"] = "Transaksi"
    mapping.save(session, cfg)
    es.run_export(session, fake)
    assert fake.values(USER_ID, "Transaction")[0][0].startswith("Worksheet ini tidak lagi diisi")
    assert fake.values(USER_ID, "Transaksi")[0][0] == "Transaction ID"
    assert fake.values(USER_ID, "Catatan") == [["jangan diubah"]]


def test_failed_write_does_not_turn_own_sheets_into_conflicts(session, tmp_path):
    _sample(session, tmp_path)
    fake = FakeSheets()
    fake.add_user_spreadsheet(USER_ID, "Kosong", {"Sheet1": []})
    es.select_spreadsheet(session, fake, USER_ID)
    fake.fail_next_values_update = True
    with pytest.raises(RuntimeError):
        es.run_export(session, fake)
    assert es.run_export(session, fake).status == "succeeded"  # tanpa konfirmasi ulang


def test_switch_back_to_new_spreadsheet(session, tmp_path):
    _sample(session, tmp_path)
    fake = FakeSheets()
    fake.add_user_spreadsheet(USER_ID, "Milik saya", {"Sheet1": []})
    es.select_spreadsheet(session, fake, USER_ID)
    es.use_new_spreadsheet(session)
    batch = es.run_export(session, fake)
    assert batch.spreadsheet_id != USER_ID and "create" in fake.calls


def test_api_mapping_target_and_conflict(tmp_path):
    fake = FakeSheets()
    client = TestClient(create_app(sheets_backend_dep=lambda: fake))
    opening, rows = sample_like_rows()
    pdf = make_statement_pdf(tmp_path / "s.pdf", rows, opening=opening).read_bytes()
    client.post("/api/statements", files={"file": ("s.pdf", pdf, "application/pdf")})

    m = client.get("/api/export/mapping").json()
    assert m["config"] == m["default"] and {t["key"] for t in m["catalog"]["sheet_types"]} >= {"mutasi_dr", "saldo_awal"}
    bad = client.put("/api/export/mapping", json={"sheets": [{"key": "nope"}]})
    assert bad.status_code == 400
    cfg = m["config"]
    cfg["sheets"][1]["title"] = "Transaksi"
    assert client.put("/api/export/mapping", json=cfg).status_code == 200
    assert "Transaksi" in [s["title"] for s in client.get("/api/export/preview").json()["sheets"]]

    fake.add_user_spreadsheet(USER_ID, "Laporan", {"Transaksi": [["lama"]]})
    r = client.post("/api/google/spreadsheet", json={"spreadsheet": "bukan url"})
    assert r.status_code == 400
    info = client.post("/api/google/spreadsheet", json={"spreadsheet": USER_ID}).json()
    assert info["source"] == "selected" and info["conflicts"] == ["Transaksi"]
    r = client.post("/api/export", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "overwrite_conflict"
    assert client.post("/api/export", json={"confirm_overwrite": True}).status_code == 200
    assert client.get("/api/google/picker").json() == {"enabled": False}
    assert client.delete("/api/export/mapping").json()["config"] == m["default"]
