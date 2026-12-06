"""Worksheet "buku kas" dengan format spreadsheet pengguna (tab CDN 441).

Tata letak: baris 1 dibiarkan, judul kolom di baris 2, data mulai baris 3. Kolom A–G
(+ rumus H, J) serta K dan M (kategori sistem) diisi Fira; kolom lain (I, L, N–Z; R dan S hanya judul) adalah isian manual atau milik
pengguna dan TIDAK PERNAH ditulis. Worksheet ini hanya ditambah di bawah: baris yang sudah
ada tidak diubah, dan transaksi yang sudah ada di sheet (tanggal + nominal + CR/DB sama)
dilewati, sehingga ekspor ulang tidak menggandakan baris.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

HEADER_ROW = 2   # nomor baris di Sheets (1-based)
FIRST_DATA_ROW = 3

MONTHS_ID = ["JAN", "FEB", "MAR", "APR", "MEI", "JUN", "JUL", "AGU", "SEP", "OKT", "NOV", "DES"]

HEADERS = [
    "YYYY", "MMM", "DATE", "DESCRIPTION", "CBG", "TRANSACTION AMOUNT", "CR/DB", "BALANCE",
    "PLOT ALLOCATION (ANGEL)", "INCOME / OUTCOME", "CATEGORY", "Kategori Manual", "SUBCATEGORY",
    "SUPPLIER CODE", "SUPPLIER NAME", "REMARKS", "INVOICE LINK", "NIA CHECK SALDO", "VARIANCE", "ACCOUNT",
    "HIDE \nKETERANGAN U NIA (PLEASE IGNORE) ", "PLOT U ACCOUNTANT", "HIDE\nPLOT U NIA  2 (PLEASE IGNORE)",
    "BUKTI INVOICE", "QUESTION FROM CDN", "ANSWER FROM SAS",
]
COL_WIDTHS = [66, 78, 78, 210, 70, 120, 70, 110, 140, 150, 130, 100, 150, 90, 110, 80, 105, 95, 95,
              120, 240, 125, 150, 95, 90, 95]
HIDDEN_FROM = 19  # kolom T (indeks 19) sampai Z disembunyikan, seperti di spreadsheet asli

# Daftar dropdown (dari spreadsheet pengguna). Kolom L (Kategori Manual) sengaja tanpa dropdown:
# diisi manual oleh checker saat rekonsiliasi.
PLOT_LIST = ["ALL", "TBC", "NEW PROJECT", "SESEH - PLOT 1", "SESEH - PLOT 2", "SESEH - PLOT 3", "SESEH - PLOT 4",
             "SESEH - ALL PLOT", "BINGIN"]
IO_LIST = ["INCOME", "OUTCOME"]
CATEGORY_LIST = [
    "Biaya Admin", "Biaya PT dan pelaporan akunting", "Deposito - Setor", "Deposito - Tarik",
    "Design (Including concept, detailed architecture, MEP, structured, 3D marketing tools, IMB drawing, IMB SKA)",
    "Hutang", "Interior,electronics and amenities", "Marketing Fee (Photographer, Socmed, KOL)",
    "Operational (starting from land acquisition)", "Other Income", "Pajak Sewa Tanah", "Payment from buyer",
    "SBO Construction", "TBC", "Harga Tanah", "Notary Fee", "Sondir", "Topo", "Construction cost", "Entertaiment",
    "Management Fee", "Buffer", "PBB", "Pajak Sewa (sales)", "Pajak Project Management", "Reimbursement",
    "Investment",
]
SUBCATEGORY_LIST = [
    "AC", "Admin operational", "Aksesoris Pintu", "Arsitek", "Biaya Admin", "BPJS TENAGA KERJA", "Bunga Bank",
    "CCTV", "Conwood", "DEPOSITO", "Drafter", "Ekspedisi", "Electrical", "Elektronik", "Graphic Designer",
    "Interior", "Karpet", "Keramik lantai", "Keramik Dinding", "Konsultan", "Konsultan Pajak", "Lampu hias",
    "Lanscape", "Listrik", "Ongkos kirim", "Pajak Bunga", "Pajak Sewa Tanah", "Payment from Buyer",
    "Photographer", "Pintu", "Pintu Alumunium", "Sanitary", "Setoran Awal", "Setoran Modal Oom BC", "Sumur",
    "WIFI", "TBC", "Operational - Tiket Pesawat", "Operational - Penginapan", "Operational - Meal",
    "Operatinal - MISCELLANEOUS", "SBO - MISCELLANEOUS", "Kontraktor", "Amenities", "Jasa Potong Marmer",
    "Rumput Sintetis", "Jasa Cleaning", "Plunge Pool", "Grafik Tim", "Iklan", "Pajak", "Operational - Transport",
    "Reimburse", "Sumbangan", "Design", "Notaris", "Tanah",
]


class LedgerError(Exception):
    pass


@dataclass(frozen=True)
class LedgerRow:
    tx_date: date
    description: str
    amount: Decimal
    flag: str  # "DB" | "CR"
    balance: Decimal | None  # saldo berjalan; dipakai hanya jika ini baris pertama di sheet kosong
    account_number: str = ""
    category: str = ""     # kolom K (induk kategori); kosong jika belum terkategori
    subcategory: str = ""  # kolom M


def month_label(d: date) -> str:
    return MONTHS_ID[d.month - 1]


def row_key(year: int, month: int, day: int, amount: Decimal, flag: str) -> tuple:
    return (year, month, day, Decimal(amount).quantize(Decimal("0.01")), flag.upper())


def tx_key(r: LedgerRow) -> tuple:
    return row_key(r.tx_date.year, r.tx_date.month, r.tx_date.day, r.amount, r.flag)


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_sheet_row(row: list) -> tuple | None:
    """Kunci dari baris A–G di sheet, atau None bila bukan baris transaksi yang bisa dibaca."""
    row = list(row) + [""] * (7 - len(row))
    year, month, day, amount, flag = _num(row[0]), str(row[1]).strip().upper(), _num(row[2]), _num(row[5]), \
        str(row[6]).strip().upper()
    if year is None or day is None or amount is None or month not in MONTHS_ID or flag not in ("DB", "CR"):
        return None
    return row_key(int(year), MONTHS_ID.index(month) + 1, int(day), Decimal(str(amount)), flag)


def check_headers(values: list[list]) -> None:
    """Tab yang sudah ada harus berformat sama; kalau tidak, jangan menulis apa pun."""
    row = values[HEADER_ROW - 1] if len(values) >= HEADER_ROW else []
    row = [str(c).strip().upper() for c in row] + [""] * 7
    want = {0: "YYYY", 1: "MMM", 2: "DATE", 3: "DESCRIPTION", 5: "TRANSACTION AMOUNT", 6: "CR/DB"}
    bad = [f"{chr(65 + i)}2 harus “{w}”" for i, w in want.items() if row[i] != w]
    if bad:
        raise LedgerError("Format tab buku kas tidak sesuai (" + "; ".join(bad) + "). Fira tidak menulis apa pun "
                          "agar data Anda aman. Samakan judul kolom di baris 2, atau ganti nama tab di Pemetaan Sheet.")


@dataclass
class LedgerPlan:
    fresh: bool
    start_row: int
    rows: list[LedgerRow]
    skipped: int


def plan_append(values: list[list], candidates: list[LedgerRow]) -> LedgerPlan:
    """Tentukan baris yang ditambahkan. `values` = isi A1:G… yang ada di sheet."""
    has_header = len(values) >= HEADER_ROW and any(str(c).strip() for c in values[HEADER_ROW - 1])
    if has_header:
        check_headers(values)
    existing: Counter = Counter()
    last = HEADER_ROW
    for i, row in enumerate(values):
        if i < HEADER_ROW:
            continue
        if any(str(c).strip() for c in row):
            last = i + 1
        key = parse_sheet_row(row)
        if key is not None:
            existing[key] += 1
    new, skipped = [], 0
    for r in candidates:
        k = tx_key(r)
        if existing[k] > 0:
            existing[k] -= 1
            skipped += 1
        else:
            new.append(r)
    return LedgerPlan(fresh=not has_header, start_row=max(last, HEADER_ROW) + 1, rows=new, skipped=skipped)


def sheet_values(plan: LedgerPlan) -> dict:
    """Sel yang ditulis, per jenis: nilai biasa (RAW) dan rumus (USER_ENTERED), per rentang kolom."""
    first = plan.start_row
    raw_rows, h, j, k, m = [], [], [], [], []
    for i, r in enumerate(plan.rows):
        n = first + i
        raw_rows.append([
            r.tx_date.year, month_label(r.tx_date), f"{r.tx_date.day:02d}", r.description, "",
            float(r.amount), r.flag,
        ])
        if n == FIRST_DATA_ROW and r.balance is not None:
            h.append([float(r.balance)])  # baris pertama di sheet kosong: saldo dari statement
        else:
            h.append([f'=IF(G{n}="DB",H{n - 1}-F{n},IF(G{n}="CR",H{n - 1}+F{n},"Error"))'])
        j.append([f'=IF(G{n}="db","OUTCOME","INCOME")'])
        k.append([r.category])
        m.append([r.subcategory])
    return {"raw": raw_rows, "h": h, "j": j, "k": k, "m": m}


def _grid(sheet_id: int, r0=None, r1=None, c0=None, c1=None) -> dict:
    rng = {"sheetId": sheet_id}
    for k, v in (("startRowIndex", r0), ("endRowIndex", r1), ("startColumnIndex", c0), ("endColumnIndex", c1)):
        if v is not None:
            rng[k] = v
    return rng


BLUE = {"red": 0.11, "green": 0.27, "blue": 0.53}
YELLOW = {"red": 1, "green": 1, "blue": 0}
PINK = {"red": 0.96, "green": 0.80, "blue": 0.80}
WHITE = {"red": 1, "green": 1, "blue": 1}


def fresh_format_requests(sheet_id: int) -> list[dict]:
    """Format untuk tab baru saja: judul berwarna, kolom, dan beku seperti spreadsheet asli."""
    reqs: list[dict] = [{"updateSheetProperties": {
        "properties": {"sheetId": sheet_id,
                       "gridProperties": {"frozenRowCount": HEADER_ROW, "frozenColumnCount": 4}},
        "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount"}}]
    for c0, c1, bg, fg in ((0, 8, BLUE, WHITE), (8, 17, YELLOW, None), (17, 19, PINK, None)):
        fmt = {"backgroundColor": bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER",
               "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP"}
        if fg:
            fmt["textFormat"]["foregroundColor"] = fg
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, HEADER_ROW - 1, HEADER_ROW, c0, c1),
            "cell": {"userEnteredFormat": fmt},
            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
        }})
    reqs.append({"repeatCell": {
        "range": _grid(sheet_id, HEADER_ROW - 1, HEADER_ROW, 19, len(HEADERS)),
        "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "wrapStrategy": "WRAP"}},
        "fields": "userEnteredFormat(textFormat,wrapStrategy)"}})
    for col, pattern, align in ((5, "#,##0.00", "RIGHT"), (7, "#,##0.00", "RIGHT"), (17, "#,##0", "CENTER"),
                                (18, "#,##0.00", "CENTER")):
        reqs.append({"repeatCell": {
            "range": _grid(sheet_id, FIRST_DATA_ROW - 1, None, col, col + 1),
            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": pattern},
                                           "horizontalAlignment": align}},
            "fields": "userEnteredFormat(numberFormat,horizontalAlignment)"}})
    reqs.append({"repeatCell": {
        "range": _grid(sheet_id, FIRST_DATA_ROW - 1, None, 3, 4),
        "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP"}}, "fields": "userEnteredFormat.wrapStrategy"}})
    for col, w in enumerate(COL_WIDTHS):
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": col, "endIndex": col + 1},
            "properties": {"pixelSize": w}, "fields": "pixelSize"}})
    reqs.append({"updateDimensionProperties": {
        "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": HIDDEN_FROM,
                  "endIndex": len(HEADERS)},
        "properties": {"hiddenByUser": True}, "fields": "hiddenByUser"}})
    return reqs


def dropdown_lists(categories: list[str] | None = None, subcategories: list[str] | None = None) -> list[tuple]:
    """Daftar dropdown: K dan M dari master kategori bila sudah terisi, kalau tidak dari daftar bawaan
    (dari spreadsheet pengguna), sehingga dropdown tidak pernah kosong."""
    return [(8, PLOT_LIST), (9, IO_LIST), (10, categories or CATEGORY_LIST), (12, subcategories or SUBCATEGORY_LIST)]


def validation_requests(sheet_id: int, first_row: int, last_row: int, dropdowns: list[tuple] | None = None) -> list[dict]:
    """Dropdown untuk baris baru (nomor baris Sheets, inklusif). L (Kategori Manual) sengaja tidak ada."""
    return [{"setDataValidation": {
        "range": _grid(sheet_id, first_row - 1, last_row, col, col + 1),
        "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in items]},
                 "showCustomUi": True, "strict": False},
    }} for col, items in (dropdowns or dropdown_lists())]


def append_rows(backend, spreadsheet: dict, title: str, a1: str, candidates: list[LedgerRow],
                dropdowns: list[tuple] | None = None) -> int:
    """Tambahkan transaksi baru ke tab `title`. Mengembalikan jumlah baris yang ditambahkan."""
    sid = spreadsheet["spreadsheetId"]
    sheet = next(s for s in spreadsheet["sheets"] if s["properties"]["title"] == title)
    sheet_id = sheet["properties"]["sheetId"]
    values = backend.values_get(sid, f"{a1}!A1:G")
    plan = plan_append(values, candidates)

    data = []
    fmt: list[dict] = []
    if plan.fresh:
        data.append({"range": f"{a1}!A{HEADER_ROW}", "values": [list(HEADERS)]})
        fmt += fresh_format_requests(sheet_id)
    if plan.rows:
        cells = sheet_values(plan)
        first, last = plan.start_row, plan.start_row + len(plan.rows) - 1
        backend.values_batch_update(sid, data + [{"range": f"{a1}!A{first}:G{last}", "values": cells["raw"]}])
        backend.values_batch_update(sid, [
            {"range": f"{a1}!H{first}:H{last}", "values": cells["h"]},
            {"range": f"{a1}!J{first}:J{last}", "values": cells["j"]},
        ], value_input_option="USER_ENTERED")
        # Kategori dari sistem (K, M) sebagai teks biasa; kolom L dan lainnya tidak disentuh.
        backend.values_batch_update(sid, [
            {"range": f"{a1}!K{first}:K{last}", "values": cells["k"]},
            {"range": f"{a1}!M{first}:M{last}", "values": cells["m"]},
        ])
        fmt += validation_requests(sheet_id, first, last, dropdowns)
    elif data:
        backend.values_batch_update(sid, data)
    if fmt:
        backend.batch_update(sid, fmt)
    return len(plan.rows)
