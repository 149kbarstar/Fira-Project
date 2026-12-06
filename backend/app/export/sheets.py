"""Menulis SheetSpec ke Google Sheets.

`SheetsBackend` membungkus panggilan API yang dipakai agar alur ekspor bisa
diuji dengan backend palsu tanpa akses ke Google.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Protocol

from app.export import ledger
from app.export.layout import SheetSpec

SHEETS_EPOCH = date(1899, 12, 30)
# Hanya untuk spreadsheet lama (dibuat sebelum daftar worksheet terkelola dicatat).
LEGACY_PREFIXES = ("Rek ",)
LEGACY_TITLES = ("Transaction", "Categorization", "Saldo")
STALE_NOTE = ("Worksheet ini tidak lagi diisi oleh Fira (tidak ada data untuknya, atau dinonaktifkan/diganti "
              "nama di Pemetaan Sheet). Aman untuk dihapus.")

HEADER_BG = {"red": 0.09, "green": 0.31, "blue": 0.65}
SECTION_BG = {"red": 0.91, "green": 0.94, "blue": 0.99}
WHITE = {"red": 1, "green": 1, "blue": 1}
DB_RED = {"red": 0.70, "green": 0.15, "blue": 0.12}
CR_GREEN = {"red": 0.07, "green": 0.45, "blue": 0.20}


class SheetsBackend(Protocol):
    def create_spreadsheet(self, title: str, sheet_titles: list[str]) -> dict: ...
    def get_spreadsheet(self, spreadsheet_id: str) -> dict: ...
    def batch_update(self, spreadsheet_id: str, requests: list[dict]) -> dict: ...
    def values_batch_clear(self, spreadsheet_id: str, ranges: list[str]) -> dict: ...
    def values_batch_update(self, spreadsheet_id: str, data: list[dict], value_input_option: str = "RAW") -> dict: ...
    def values_get(self, spreadsheet_id: str, a1_range: str) -> list[list]: ...


class GoogleSheetsBackend:
    def __init__(self, credentials):
        from googleapiclient.discovery import build

        self._svc = build("sheets", "v4", credentials=credentials, cache_discovery=False).spreadsheets()

    def create_spreadsheet(self, title, sheet_titles):
        body = {
            "properties": {"title": title, "locale": "en_US"},
            "sheets": [{"properties": {"title": t}} for t in sheet_titles],
        }
        return self._svc.create(body=body, fields="spreadsheetId,spreadsheetUrl").execute()

    def get_spreadsheet(self, spreadsheet_id):
        return self._svc.get(
            spreadsheetId=spreadsheet_id,
            fields="spreadsheetId,spreadsheetUrl,properties.title,"
                   "sheets(properties(sheetId,title,index),conditionalFormats)",
        ).execute()

    def batch_update(self, spreadsheet_id, requests):
        if not requests:
            return {}
        return self._svc.batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": requests}).execute()

    def values_batch_clear(self, spreadsheet_id, ranges):
        return self._svc.values().batchClear(spreadsheetId=spreadsheet_id, body={"ranges": ranges}).execute()

    def values_batch_update(self, spreadsheet_id, data, value_input_option="RAW"):
        return self._svc.values().batchUpdate(
            spreadsheetId=spreadsheet_id, body={"valueInputOption": value_input_option, "data": data}
        ).execute()

    def values_get(self, spreadsheet_id, a1_range):
        r = self._svc.values().get(spreadsheetId=spreadsheet_id, range=a1_range,
                                   valueRenderOption="UNFORMATTED_VALUE").execute()
        return r.get("values", [])


def a1_sheet(title: str) -> str:
    return "'" + title.replace("'", "''") + "'"


def to_cell(value):
    """Nilai untuk valueInputOption=RAW. Tanggal ditulis sebagai serial number
    (bukan teks) supaya tidak ditafsirkan ulang oleh locale spreadsheet."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return (value - SHEETS_EPOCH).days
    return value


def legacy_managed(titles: list[str]) -> set[str]:
    return {t for t in titles if t in LEGACY_TITLES or t.startswith(LEGACY_PREFIXES)}


def sheet_titles(spreadsheet: dict) -> list[str]:
    return [s["properties"]["title"] for s in spreadsheet.get("sheets", [])]


def overwrite_conflicts(spreadsheet: dict, specs: list[SheetSpec], managed: set[str]) -> list[str]:
    """Worksheet yang sudah ada, bukan milik Fira, tetapi namanya akan dipakai ekspor."""
    # Worksheet buku kas hanya ditambah di bawah, jadi tidak pernah dianggap "ditimpa".
    wanted = {s.title for s in specs if not s.append_only}
    return [t for t in sheet_titles(spreadsheet) if t in wanted and t not in managed]


def _grid(sheet_id: int, r0: int | None = None, r1: int | None = None, c0: int | None = None, c1: int | None = None) -> dict:
    rng = {"sheetId": sheet_id}
    for k, v in (("startRowIndex", r0), ("endRowIndex", r1), ("startColumnIndex", c0), ("endColumnIndex", c1)):
        if v is not None:
            rng[k] = v
    return rng


def format_requests(spec: SheetSpec, sheet_id: int, existing_cf_count: int) -> list[dict]:
    reqs: list[dict] = []
    # Bersihkan format lama dan aturan conditional formatting lama (dari ekspor sebelumnya).
    reqs.append({"updateCells": {"range": _grid(sheet_id), "fields": "userEnteredFormat"}})
    for _ in range(existing_cf_count):
        reqs.append({"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": 0}})

    n_cols = max((len(r) for r in spec.rows), default=1)
    reqs.append({"updateSheetProperties": {
        "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": spec.frozen_rows}},
        "fields": "gridProperties.frozenRowCount",
    }})
    for col in spec.money_cols:
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, c0=col, c1=col + 1),
            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"},
                                           "horizontalAlignment": "RIGHT"}},
            "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
        }})
    for col in spec.date_cols:
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, c0=col, c1=col + 1),
            "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "dd/mm/yyyy"}}},
            "fields": "userEnteredFormat.numberFormat",
        }})
    for col in spec.center_cols:
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, c0=col, c1=col + 1),
            "cell": {"userEnteredFormat": {"horizontalAlignment": "CENTER"}},
            "fields": "userEnteredFormat.horizontalAlignment",
        }})
    for row in spec.header_rows:
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, row, row + 1, 0, n_cols),
            "cell": {"userEnteredFormat": {"backgroundColor": HEADER_BG,
                                           "textFormat": {"bold": True, "foregroundColor": WHITE}}},
            "fields": "userEnteredFormat(backgroundColor,textFormat)",
        }})
    for row in spec.section_rows:
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, row, row + 1, 0, n_cols),
            "cell": {"userEnteredFormat": {"backgroundColor": SECTION_BG, "textFormat": {"bold": True}}},
            "fields": "userEnteredFormat(backgroundColor,textFormat)",
        }})
    for row in spec.bold_rows:
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, row, row + 1, 0, n_cols),
            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
            "fields": "userEnteredFormat.textFormat.bold",
        }})
    if spec.flag_col is not None:
        letter = chr(ord("A") + spec.flag_col)
        targets = [_grid(sheet_id, c0=c, c1=c + 1) for c in [*spec.colored_cols, spec.flag_col]]
        for flag, color in (("DB", DB_RED), ("CR", CR_GREEN)):
            reqs.append({"addConditionalFormatRule": {"index": 0, "rule": {
                "ranges": targets,
                "booleanRule": {
                    "condition": {"type": "CUSTOM_FORMULA",
                                  "values": [{"userEnteredValue": f'=${letter}1="{flag}"'}]},
                    "format": {"textFormat": {"foregroundColor": color, "bold": False}},
                },
            }}})
    for col, width in enumerate(spec.col_widths):
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": col, "endIndex": col + 1},
            "properties": {"pixelSize": width}, "fields": "pixelSize",
        }})
    return reqs


def ensure_spreadsheet(backend: SheetsBackend, spreadsheet_id: str | None, title: str, first_titles: list[str]) -> dict:
    """Pakai spreadsheet yang tersimpan; jika belum ada atau sudah tidak dapat diakses, buat baru."""
    if spreadsheet_id:
        try:
            return backend.get_spreadsheet(spreadsheet_id)
        except Exception as exc:  # 404 / izin dicabut
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status not in (403, 404):
                raise
    created = backend.create_spreadsheet(title, first_titles)
    return backend.get_spreadsheet(created["spreadsheetId"])


def write_workbook(backend: SheetsBackend, spreadsheet: dict, specs: list[SheetSpec],
                   managed: set[str]) -> tuple[dict, int]:
    """Tulis ulang worksheet milik Fira. `managed` = worksheet yang pernah ditulis Fira di spreadsheet
    ini; worksheet lain milik pengguna tidak pernah disentuh (kecuali namanya dipakai spec dan sudah
    dikonfirmasi lewat overwrite_conflicts). Mengembalikan (spreadsheet terbaru, jumlah baris)."""
    sid = spreadsheet["spreadsheetId"]
    existing = {s["properties"]["title"]: s for s in spreadsheet.get("sheets", [])}

    # 1) Buat worksheet yang belum ada, urutkan sesuai spec.
    add = [{"addSheet": {"properties": {"title": s.title}}} for s in specs if s.title not in existing]
    if add:
        backend.batch_update(sid, add)
        spreadsheet = backend.get_spreadsheet(sid)
        existing = {s["properties"]["title"]: s for s in spreadsheet.get("sheets", [])}
    order = [{"updateSheetProperties": {
        "properties": {"sheetId": existing[s.title]["properties"]["sheetId"], "index": i}, "fields": "index"}}
        for i, s in enumerate(specs)]
    backend.batch_update(sid, order)

    # 2) Kosongkan isi worksheet yang akan ditulis dan worksheet lama milik Fira yang tidak dipakai lagi.
    wanted = {s.title for s in specs}
    append_titles = {s.title for s in specs if s.append_only}
    # Tab buku kas (append_only) tidak pernah dikosongkan, juga bila namanya ada di `managed`.
    to_clear = [a1_sheet(t) for t in existing if (t in wanted or t in managed) and t not in append_titles]
    if to_clear:
        backend.values_batch_clear(sid, to_clear)

    # 3) Tulis nilai.
    data = []
    rows_written = 0
    for spec in specs:
        if spec.append_only:
            continue
        values = [[to_cell(v) for v in row] for row in spec.rows]
        rows_written += len(values)
        data.append({"range": f"{a1_sheet(spec.title)}!A1", "values": values})
    if data:
        backend.values_batch_update(sid, data)
    for spec in specs:
        if spec.append_only:
            if len(spec.ledger_accounts) > 1:
                raise ledger.LedgerError(
                    f"Buku kas “{spec.title}” harus dibatasi ke satu rekening (saldo berjalan satu rantai), tetapi "
                    f"ada {len(spec.ledger_accounts)} rekening. Isi nomor rekening untuk worksheet ini di Pemetaan Sheet.")
            rows_written += ledger.append_rows(backend, spreadsheet, spec.title, a1_sheet(spec.title),
                                               spec.ledger_rows, spec.dropdowns)

    # 4) Format.
    fmt: list[dict] = []
    for spec in specs:
        if spec.append_only:
            continue  # format tab buku kas hanya diatur saat tab dibuat (ledger.append_rows)
        sheet = existing[spec.title]
        fmt += format_requests(spec, sheet["properties"]["sheetId"], len(sheet.get("conditionalFormats", [])))
    stale = [t for t in existing if t in managed and t not in wanted]
    for t in stale:  # tidak dihapus (bisa saja dipakai rumus pengguna): dikosongkan dan diberi catatan
        fmt.append({"updateCells": {
            "rows": [{"values": [{"userEnteredValue": {"stringValue": STALE_NOTE}}]}],
            "start": {"sheetId": existing[t]["properties"]["sheetId"], "rowIndex": 0, "columnIndex": 0},
            "fields": "userEnteredValue",
        }})
    backend.batch_update(sid, fmt)
    return spreadsheet, rows_written
