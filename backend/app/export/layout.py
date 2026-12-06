"""Menyusun isi worksheet Google Sheets dari data di database.

Ekspor selalu menulis ulang seluruh worksheet yang dikelola aplikasi dari
database. Karena itu ekspor ulang tidak pernah menggandakan baris.

Worksheet (nama, urutan, dan kolom diatur di app.export.mapping):
- "Rek <no rekening>": satu per rekening; replika statement, semua periode
  ditumpuk berurutan dengan ringkasan rekonsiliasi di bawah setiap periode.
  Tata letak tetap.
- Worksheet tabel: Transaction, Categorization, Saldo Awal, Saldo Akhir,
  Mutasi DR, Mutasi CR, Saldo (ringkasan).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.export import ledger, mapping
from app.export.mapping import METHOD_LABEL, REVIEW_LABEL, STATUS_LABEL, category_parts  # noqa: F401
from app.models import Statement

Cell = str | int | Decimal | date | None


@dataclass
class SheetSpec:
    title: str
    rows: list[list[Cell]] = field(default_factory=list)
    header_rows: list[int] = field(default_factory=list)  # baris judul kolom (biru, teks putih)
    bold_rows: list[int] = field(default_factory=list)
    section_rows: list[int] = field(default_factory=list)  # judul periode
    money_cols: list[int] = field(default_factory=list)
    date_cols: list[int] = field(default_factory=list)
    center_cols: list[int] = field(default_factory=list)
    flag_col: int | None = None  # kolom berisi "DB"/"CR"
    colored_cols: list[int] = field(default_factory=list)  # diwarnai merah (DB) / hijau (CR) mengikuti flag_col
    col_widths: list[int] = field(default_factory=list)
    frozen_rows: int = 0
    # Worksheet "buku kas": hanya menambah baris di bawah, tidak pernah dikosongkan/ditimpa.
    append_only: bool = False
    ledger_rows: list[ledger.LedgerRow] = field(default_factory=list)
    ledger_accounts: list[str] = field(default_factory=list)
    dropdowns: list[tuple] | None = None  # daftar dropdown buku kas (lihat ledger.dropdown_lists)

    def add(self, row: list[Cell]) -> int:
        self.rows.append(row)
        return len(self.rows) - 1


def account_sheet_title(account_number: str, prefix: str = "Rek ") -> str:
    return f"{prefix}{account_number}"


_period_label = mapping.period_label


def _accepted_note(st: Statement) -> str:
    accepted = [c for c in st.checks if c.accepted]
    if not accepted:
        return ""
    return f" · {len(accepted)} exception diterima: " + "; ".join(f"{c.label} ({c.accept_note})" for c in accepted)


def build_account_sheet(statements: list[Statement], prefix: str = "Rek ") -> SheetSpec:
    """Replika statement untuk satu rekening. `statements` harus milik rekening yang sama."""
    statements = sorted(statements, key=lambda s: s.period_start)
    first = statements[-1]  # info rekening dari statement terbaru
    spec = SheetSpec(
        title=account_sheet_title(first.account_number, prefix),
        money_cols=[3, 5], date_cols=[0], center_cols=[0, 2, 4, 6],
        flag_col=4, colored_cols=[3], col_widths=[95, 520, 60, 130, 60, 140, 50],
    )
    i = spec.add([f"LAPORAN MUTASI REKENING — {first.product or ''}".strip(" —")])
    spec.bold_rows.append(i)
    spec.add(["Nama", first.account_name, "", "No. Rekening", first.account_number, "Cabang", first.branch])
    spec.add(["Bank", first.bank, "", "Mata Uang", first.currency, "", ""])
    spec.frozen_rows = 0

    for st in statements:
        spec.add([])
        i = spec.add([
            f"PERIODE {_period_label(st)} ({st.period_start:%d/%m/%Y} – {st.period_end:%d/%m/%Y})",
            f"File: {st.file_name} · {st.page_count} halaman",
        ])
        spec.section_rows.append(i)
        spec.header_rows.append(spec.add(["Tanggal", "Keterangan", "CBG", "Mutasi", "CR/DB", "Saldo", "Hal."]))
        spec.add([st.period_start, "SALDO AWAL", "", None, "—", st.opening_balance, 1])
        for t in st.transactions:
            spec.add([t.tx_date, t.description, t.cbg or "", t.amount, t.flag, t.running_balance, t.source_page])

        computed_cr = sum((t.amount for t in st.transactions if t.flag == "CR"), Decimal("0.00"))
        computed_db = sum((t.amount for t in st.transactions if t.flag == "DB"), Decimal("0.00"))
        n_cr = sum(1 for t in st.transactions if t.flag == "CR")
        n_db = sum(1 for t in st.transactions if t.flag == "DB")

        def cek(a, b) -> str:
            return "✓" if a is not None and a == b else "✗"

        spec.add([])
        spec.bold_rows.append(spec.add(["", "RINGKASAN", "Jml", "Statement", "Cek", "Hasil Hitung"]))
        spec.add(["", "SALDO AWAL", "", st.opening_balance, "✓", st.opening_balance])
        spec.add(["", "MUTASI CR", f"{n_cr} / {st.credit_count if st.credit_count is not None else '?'}",
                  st.total_credit, cek(st.total_credit, computed_cr), computed_cr])
        spec.add(["", "MUTASI DB", f"{n_db} / {st.debit_count if st.debit_count is not None else '?'}",
                  st.total_debit, cek(st.total_debit, computed_db), computed_db])
        spec.add(["", "SALDO AKHIR", "", st.closing_balance, cek(st.closing_balance, st.computed_closing),
                  st.computed_closing])
        checkpoints = [t for t in st.transactions if t.printed_balance is not None]
        ok_points = sum(1 for t in checkpoints if t.printed_balance == t.running_balance)
        spec.add(["", "Titik saldo yang dicetak bank", f"{ok_points} / {len(checkpoints)}",
                  "cocok dengan saldo hitung" if ok_points == len(checkpoints) else "ada yang TIDAK cocok"])
        spec.bold_rows.append(spec.add([
            "", "STATUS STATEMENT", STATUS_LABEL.get(st.status, st.status.upper()),
            "Saldo Awal + CR − DB = Saldo Akhir" + _accepted_note(st),
        ]))
    return spec


def _sort(statements: list[Statement]) -> list[Statement]:
    return sorted(statements, key=lambda s: (s.account_number, s.period_start))


def build_table_sheet(sheet: dict, statements: list[Statement]) -> SheetSpec:
    """Worksheet tabel sesuai pemetaan: satu baris judul lalu satu baris per transaksi/statement."""
    stype = mapping.SHEET_TYPES[sheet["key"]]
    fields = mapping.fields_for(sheet["key"])
    cols = [(fields[c["field"]], c["field"]) for c in sheet["columns"]]
    spec = SheetSpec(title=sheet["title"], frozen_rows=1, col_widths=[f.width for f, _ in cols])
    for i, (f, key) in enumerate(cols):
        if f.kind == "money":
            spec.money_cols.append(i)
            if key in ("amount", "debit", "credit"):
                spec.colored_cols.append(i)
        elif f.kind == "date":
            spec.date_cols.append(i)
            spec.center_cols.append(i)
        elif f.kind in ("center", "flag"):
            spec.center_cols.append(i)
        if f.kind == "flag" and spec.flag_col is None:
            spec.flag_col = i
    if spec.flag_col is None:
        spec.colored_cols = []
    spec.header_rows.append(spec.add([c["header"] for c in sheet["columns"]]))
    for st in _sort(statements):
        if stype.source == "statements":
            spec.add([f.get(st) for f, _ in cols])
            continue
        for t in st.transactions:
            if stype.flag and t.flag != stype.flag:
                continue
            spec.add([f.get(st, t) for f, _ in cols])
    return spec


def ledger_category(t) -> tuple[str, str]:
    """(K, M) dari kategori sistem. Saran yang belum disetujui (mis. dari AI) tetap dipakai: pengguna
    memvalidasinya sesudahnya di spreadsheet."""
    c = t.category
    if c is None:
        return "", ""
    if c.parent is not None:
        return c.parent.name, c.name
    return c.name, ""


def build_ledger_sheet(sheet: dict, statements: list[Statement], dropdowns: list[tuple] | None = None) -> SheetSpec:
    """Buku kas format CDN. `rows` hanya untuk preview: semua baris kandidat (yang sudah ada di sheet
    akan dilewati saat penulisan)."""
    wanted = (sheet.get("account_number") or "").strip()
    chosen = [s for s in _sort(statements) if not wanted or s.account_number == wanted]
    spec = SheetSpec(title=sheet["title"], append_only=True, frozen_rows=ledger.HEADER_ROW,
                     money_cols=[5, 7], col_widths=list(ledger.COL_WIDTHS))
    spec.ledger_accounts = sorted({s.account_number for s in chosen})
    spec.dropdowns = dropdowns
    for st in chosen:
        for t in st.transactions:
            k, m = ledger_category(t)
            spec.ledger_rows.append(ledger.LedgerRow(
                tx_date=t.tx_date, description=(t.description or "").strip(), amount=t.amount, flag=t.flag,
                balance=t.running_balance, account_number=st.account_number, category=k, subcategory=m))
    spec.add([])
    spec.header_rows.append(spec.add(list(ledger.HEADERS)))
    for r in spec.ledger_rows:
        spec.add([r.tx_date.year, ledger.month_label(r.tx_date), f"{r.tx_date.day:02d}", r.description, "",
                  r.amount, r.flag, r.balance, "", "", r.category, "", r.subcategory])
    return spec


def _default_sheet(key: str) -> dict:
    return next(s for s in mapping.default_mapping()["sheets"] if s["key"] == key)


def build_transaction_sheet(statements: list[Statement]) -> SheetSpec:
    return build_table_sheet(_default_sheet("transaction"), statements)


def build_categorization_sheet(statements: list[Statement]) -> SheetSpec:
    return build_table_sheet(_default_sheet("categorization"), statements)


def build_saldo_sheet(statements: list[Statement]) -> SheetSpec:
    return build_table_sheet(_default_sheet("saldo"), statements)


def build_workbook(statements: list[Statement], config: dict | None = None,
                   dropdowns: list[tuple] | None = None) -> list[SheetSpec]:
    """Worksheet sesuai urutan dan pengaturan di pemetaan (default jika None)."""
    config = config or mapping.default_mapping()
    sheets: list[SheetSpec] = []
    for sheet in config["sheets"]:
        if not sheet["enabled"]:
            continue
        if sheet["key"] == "account":
            by_account: dict[str, list[Statement]] = {}
            for st in statements:
                by_account.setdefault(st.account_number, []).append(st)
            sheets += [build_account_sheet(sts, sheet["title"]) for _, sts in sorted(by_account.items())]
        elif sheet["key"] == "ledger":
            sheets.append(build_ledger_sheet(sheet, statements, dropdowns))
        else:
            sheets.append(build_table_sheet(sheet, statements))
    return sheets
