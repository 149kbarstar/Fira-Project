"""Menyusun isi worksheet Google Sheets dari data di database.

Ekspor selalu menulis ulang seluruh worksheet yang dikelola aplikasi dari
database. Karena itu ekspor ulang tidak pernah menggandakan baris.

Worksheet:
- "Rek <no rekening>": satu per rekening; replika statement, semua periode
  ditumpuk berurutan (tanggal, keterangan, CBG, mutasi, CR/DB, saldo, halaman)
  dengan ringkasan rekonsiliasi di bawah setiap periode.
- "Transaction": satu baris per transaksi, debit dan kredit di kolom terpisah.
- "Categorization": transaksi beserta kategori, metode, skor, dan status review.
- "Saldo": satu baris per statement (saldo awal/akhir, total mutasi, status).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.models import ReviewStatus, Statement, StatementStatus, Transaction
from app.parsers.bca_giro import MONTHS

STATUS_LABEL = {
    StatementStatus.RECONCILED: "RECONCILED",
    StatementStatus.EXPORTED: "RECONCILED",
    StatementStatus.REQUIRES_REVIEW: "REQUIRES REVIEW",
}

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

    def add(self, row: list[Cell]) -> int:
        self.rows.append(row)
        return len(self.rows) - 1


def account_sheet_title(account_number: str) -> str:
    return f"Rek {account_number}"


def _period_label(st: Statement) -> str:
    name = next(k for k, v in MONTHS.items() if v == st.period_start.month)
    return f"{name} {st.period_start.year}"


def _accepted_note(st: Statement) -> str:
    accepted = [c for c in st.checks if c.accepted]
    if not accepted:
        return ""
    return f" · {len(accepted)} exception diterima: " + "; ".join(f"{c.label} ({c.accept_note})" for c in accepted)


def build_account_sheet(statements: list[Statement]) -> SheetSpec:
    """Replika statement untuk satu rekening. `statements` harus milik rekening yang sama."""
    statements = sorted(statements, key=lambda s: s.period_start)
    first = statements[-1]  # info rekening dari statement terbaru
    spec = SheetSpec(
        title=account_sheet_title(first.account_number),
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


REVIEW_LABEL = {
    ReviewStatus.AUTO_APPROVED: "Otomatis",
    ReviewStatus.APPROVED: "Disetujui",
    ReviewStatus.NEEDS_REVIEW: "Perlu Review",
    ReviewStatus.UNCATEGORIZED: "Uncategorized",
}
METHOD_LABEL = {
    "rule": "Rule", "historical_exact": "Histori (persis)", "historical_similar": "Histori (mirip)",
    "ai": "Saran AI", "manual": "Manual",
}


def category_parts(t: Transaction) -> tuple[str, str]:
    """(Kategori, Subkategori). Saran yang belum disetujui tidak ditampilkan sebagai kategori."""
    if t.category is None or t.review_status not in ReviewStatus.FINAL:
        return "Uncategorized", ""
    if t.category.parent is not None:
        return t.category.parent.name, t.category.name
    return t.category.name, ""


def build_transaction_sheet(statements: list[Statement]) -> SheetSpec:
    spec = SheetSpec(
        title="Transaction", money_cols=[5, 6, 8], date_cols=[3], center_cols=[3, 7, 9],
        flag_col=7, colored_cols=[5, 6], frozen_rows=1,
        col_widths=[170, 130, 100, 95, 520, 130, 130, 60, 140, 50, 120, 160, 200],
    )
    spec.header_rows.append(spec.add([
        "Transaction ID", "Statement ID", "No. Rekening", "Tanggal", "Keterangan",
        "Debit (DB)", "Kredit (CR)", "CR/DB", "Saldo", "Hal.", "Status Statement", "Kategori", "Subkategori",
    ]))
    for st in sorted(statements, key=lambda s: (s.account_number, s.period_start)):
        for t in st.transactions:
            spec.add([
                t.id, st.statement_key, st.account_number, t.tx_date, t.description,
                t.debit, t.credit, t.flag, t.running_balance, t.source_page,
                STATUS_LABEL.get(st.status, st.status.upper()), *category_parts(t),
            ])
    return spec


def build_categorization_sheet(statements: list[Statement]) -> SheetSpec:
    spec = SheetSpec(
        title="Categorization", money_cols=[5], date_cols=[1], center_cols=[1, 6, 9, 10],
        flag_col=6, colored_cols=[5], frozen_rows=1,
        col_widths=[170, 95, 460, 300, 130, 60, 60, 160, 200, 130, 60, 120, 320],
    )
    spec.header_rows.append(spec.add([
        "Transaction ID", "Tanggal", "Keterangan", "Normalized Description", "No. Rekening", "Mutasi", "CR/DB",
        "Kategori", "Subkategori", "Metode", "Skor", "Status", "Catatan",
    ]))
    for st in sorted(statements, key=lambda s: (s.account_number, s.period_start)):
        for t in st.transactions:
            kategori, sub = category_parts(t)
            suggestion = ""
            if t.review_status == ReviewStatus.NEEDS_REVIEW and t.category is not None:
                suggestion = f"Saran: {t.category.label}. "
            spec.add([
                t.id, t.tx_date, t.description, t.normalized_description or "", st.account_number,
                t.amount, t.flag, kategori, sub, METHOD_LABEL.get(t.classification_method or "", ""),
                "" if t.confidence_score is None else f"{t.confidence_score:.2f}",
                REVIEW_LABEL.get(t.review_status, t.review_status), suggestion + (t.classification_note or ""),
            ])
    return spec


def build_saldo_sheet(statements: list[Statement]) -> SheetSpec:
    spec = SheetSpec(
        title="Saldo", money_cols=[4, 5, 7, 9, 10, 11], date_cols=[], center_cols=[6, 8, 12],
        frozen_rows=1, col_widths=[150, 110, 220, 140, 140, 130, 60, 130, 60, 140, 140, 90, 130, 260],
    )
    spec.header_rows.append(spec.add([
        "Statement ID", "No. Rekening", "Nama", "Periode", "Saldo Awal", "Mutasi CR", "Jml CR",
        "Mutasi DB", "Jml DB", "Saldo Akhir", "Saldo Akhir Hitung", "Selisih", "Status", "File",
    ]))
    for st in sorted(statements, key=lambda s: (s.account_number, s.period_start)):
        diff = None
        if st.computed_closing is not None and st.closing_balance is not None:
            diff = st.computed_closing - st.closing_balance
        spec.add([
            st.statement_key, st.account_number, st.account_name, _period_label(st),
            st.opening_balance, st.total_credit, st.credit_count, st.total_debit, st.debit_count,
            st.closing_balance, st.computed_closing, diff,
            STATUS_LABEL.get(st.status, st.status.upper()), st.file_name,
        ])
    return spec


def build_workbook(statements: list[Statement]) -> list[SheetSpec]:
    by_account: dict[str, list[Statement]] = {}
    for st in statements:
        by_account.setdefault(st.account_number, []).append(st)
    sheets = [build_account_sheet(sts) for _, sts in sorted(by_account.items())]
    sheets.append(build_transaction_sheet(statements))
    sheets.append(build_categorization_sheet(statements))
    sheets.append(build_saldo_sheet(statements))
    return sheets
