"""Parser E-Statement BCA (Laporan Mutasi Rekening, contoh: REKENING GIRO).

Pendekatan: membaca text layer PDF beserta posisi setiap kata, lalu menentukan
kolom berdasarkan posisi judul kolom (TANGGAL, KETERANGAN, CBG, MUTASI, SALDO)
di halaman itu. Tidak ada OCR: format ini berupa PDF digital.

Aturan format yang diketahui dari sample (BCA Giro, September 2025):
- Tanggal hanya DD/MM; tahun diambil dari PERIODE.
- Satu transaksi bisa terdiri dari beberapa baris keterangan.
- Mutasi debit diberi tanda "DB"; mutasi kredit TIDAK diberi tanda.
- Saldo hanya dicetak di sebagian baris.
- Baris "SALDO AWAL" di tabel adalah posisi saldo, bukan transaksi.
- Ringkasan di akhir: SALDO AWAL, MUTASI CR (+jumlah), MUTASI DB (+jumlah), SALDO AKHIR.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import BinaryIO

import pdfplumber

from app.money import is_amount, parse_amount

BANK_CODE = "BCA"

MONTHS = {
    "JANUARI": 1, "FEBRUARI": 2, "MARET": 3, "APRIL": 4, "MEI": 5, "JUNI": 6,
    "JULI": 7, "AGUSTUS": 8, "SEPTEMBER": 9, "OKTOBER": 10, "NOVEMBER": 11, "DESEMBER": 12,
}
DATE_RE = re.compile(r"^(\d{2})/(\d{2})$")
COLUMN_HEADERS = ("TANGGAL", "KETERANGAN", "CBG", "MUTASI", "SALDO")
SUMMARY_KEYS = {
    ("SALDO", "AWAL"): "opening",
    ("MUTASI", "CR"): "credit",
    ("MUTASI", "DB"): "debit",
    ("SALDO", "AKHIR"): "closing",
}
LINE_TOLERANCE = 2.0  # pt: kata dengan selisih 'top' sekecil ini dianggap satu baris


class StatementFormatError(ValueError):
    """Dokumen bukan format E-Statement BCA yang didukung, atau strukturnya rusak."""


@dataclass
class ParsedTransaction:
    seq: int
    day: int
    month: int
    description: str
    amount: Decimal
    flag: str  # "DB" atau "CR"
    printed_balance: Decimal | None
    source_page: int
    cbg: str = ""
    tx_date: date | None = None
    raw_lines: list[str] = field(default_factory=list)


@dataclass
class StatementSummary:
    opening: Decimal | None = None
    credit: Decimal | None = None
    credit_count: int | None = None
    debit: Decimal | None = None
    debit_count: int | None = None
    closing: Decimal | None = None


@dataclass
class ParsedStatement:
    bank: str
    product: str
    account_number: str
    account_name: str
    address_lines: list[str]
    branch: str
    currency: str
    period_start: date
    period_end: date
    page_count: int
    pages_declared: list[tuple[int, int]]  # (halaman, total) dari header tiap halaman
    opening_row_balance: Decimal | None
    opening_row_page: int | None
    summary: StatementSummary
    transactions: list[ParsedTransaction]
    notes: list[str] = field(default_factory=list)

    @property
    def period_label(self) -> str:
        name = next(k for k, v in MONTHS.items() if v == self.period_start.month)
        return f"{name} {self.period_start.year}"


@dataclass
class _Word:
    text: str
    x0: float
    x1: float
    top: float


@dataclass
class _Columns:
    header_top: float
    date_max_x1: float
    cbg_x0: float
    mutasi_x0: float
    saldo_x0: float

    def zone(self, w: _Word) -> str:
        if DATE_RE.match(w.text) and w.x1 <= self.date_max_x1:
            return "date"
        if is_amount(w.text) or w.text in ("DB", "CR"):
            if w.x1 >= self.saldo_x0:
                return "saldo"
            if w.x1 > self.mutasi_x0:
                return "mutasi"
        if w.x0 >= self.cbg_x0 - 15 and w.x1 <= self.mutasi_x0 - 5:
            return "cbg"
        return "ket"


def _group_lines(words: list[_Word]) -> list[list[_Word]]:
    lines: list[list[_Word]] = []
    for w in sorted(words, key=lambda w: (w.top, w.x0)):
        if lines and abs(lines[-1][0].top - w.top) <= LINE_TOLERANCE:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(line, key=lambda w: w.x0) for line in lines]


def _line_text(line: list[_Word]) -> str:
    return " ".join(w.text for w in line)


def _value_after_colon(line: list[_Word]) -> str:
    texts = [w.text for w in line]
    if ":" not in texts:
        return ""
    return " ".join(texts[texts.index(":") + 1:]).strip()


def _find_columns(lines: list[list[_Word]]) -> _Columns | None:
    for line in lines:
        by_text = {w.text: w for w in line}
        if all(h in by_text for h in COLUMN_HEADERS):
            tanggal = by_text["TANGGAL"]
            return _Columns(
                header_top=tanggal.top,
                date_max_x1=tanggal.x1 + 10,
                cbg_x0=by_text["CBG"].x0,
                mutasi_x0=by_text["MUTASI"].x0,
                saldo_x0=by_text["SALDO"].x0,
            )
    return None


def _summary_key(line: list[_Word]) -> str | None:
    texts = [w.text for w in line]
    if len(texts) >= 3 and texts[2] == ":":
        return SUMMARY_KEYS.get((texts[0], texts[1]))
    return None


def _is_table_end(line: list[_Word]) -> bool:
    text = _line_text(line).upper()
    return _summary_key(line) is not None or text.startswith("BERSAMBUNG")


def _parse_period(text: str) -> tuple[date, date]:
    parts = text.upper().split()
    if len(parts) != 2 or parts[0] not in MONTHS or not parts[1].isdigit():
        raise StatementFormatError(f"PERIODE tidak dikenali: {text!r}")
    month, year = MONTHS[parts[0]], int(parts[1])
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    return start, date.fromordinal(end.toordinal() - 1)


def _read_words(page) -> list[_Word]:
    return [
        _Word(w["text"], w["x0"], w["x1"], w["top"])
        for w in page.extract_words(x_tolerance=1.5, keep_blank_chars=False)
    ]


def parse_statement(source: str | Path | BinaryIO) -> ParsedStatement:
    try:
        pdf = pdfplumber.open(source)
    except Exception as exc:  # pdfminer melempar berbagai tipe error
        raise StatementFormatError(f"PDF tidak dapat dibuka: {exc}") from exc

    with pdf:
        if not pdf.pages:
            raise StatementFormatError("PDF tidak memiliki halaman.")

        header: dict[str, str] = {}
        left_block: list[str] = []
        product = ""
        branch = ""
        pages_declared: list[tuple[int, int]] = []
        summary = StatementSummary()
        transactions: list[ParsedTransaction] = []
        notes: list[str] = []
        opening_row_balance: Decimal | None = None
        opening_row_page: int | None = None
        current: dict | None = None

        def flush() -> None:
            nonlocal current
            if current is None:
                return
            amounts = current["amounts"]
            if len(amounts) != 1:
                raise StatementFormatError(
                    f"Transaksi halaman {current['page']} ({current['lines'][0]!r}) "
                    f"memiliki {len(amounts)} nilai mutasi; seharusnya 1."
                )
            if len(current["saldo"]) > 1:
                raise StatementFormatError(
                    f"Transaksi halaman {current['page']} memiliki lebih dari satu saldo."
                )
            transactions.append(
                ParsedTransaction(
                    seq=len(transactions) + 1,
                    day=current["day"],
                    month=current["month"],
                    description=" ".join(current["ket"]),
                    amount=amounts[0],
                    flag=current["flag"],
                    printed_balance=current["saldo"][0] if current["saldo"] else None,
                    source_page=current["page"],
                    cbg=" ".join(current["cbg"]),
                    raw_lines=current["lines"],
                )
            )
            current = None

        for page_no, page in enumerate(pdf.pages, start=1):
            lines = _group_lines(_read_words(page))
            cols = _find_columns(lines)
            if cols is None:
                raise StatementFormatError(
                    f"Halaman {page_no}: judul kolom TANGGAL/KETERANGAN/CBG/MUTASI/SALDO tidak ditemukan. "
                    "Dokumen bukan format E-Statement BCA yang didukung."
                )

            # ---- Header halaman (di atas tabel) ----
            in_notes = False
            for line in lines:
                if line[0].top >= cols.header_top:
                    break
                text = _line_text(line)
                upper = text.upper()
                if upper.startswith("REKENING ") and not product:
                    product = text
                right = [w for w in line if w.x0 >= 300]
                left = [w for w in line if w.x0 < 300]
                rtext = _line_text(right).upper()
                for key in ("NO. REKENING", "HALAMAN", "PERIODE", "MATA UANG"):
                    if rtext.startswith(key):
                        header.setdefault(key, _value_after_colon(right))
                        if key == "HALAMAN":
                            m = re.match(r"(\d+)\s*/\s*(\d+)", _value_after_colon(right))
                            if m:
                                pages_declared.append((int(m[1]), int(m[2])))
                if page_no == 1 and left:
                    ltext = _line_text(left)
                    if ltext.upper().startswith("CATATAN"):
                        in_notes = True  # setelah ini hanya teks catatan bank
                    if in_notes:
                        continue
                    if ltext.upper().startswith("KCU ") or ltext.upper().startswith("KCP "):
                        branch = branch or ltext
                    elif branch and ltext != product and not ltext.startswith("•"):
                        left_block.append(ltext)

            # ---- Tabel transaksi ----
            in_summary = False
            for line in lines:
                if line[0].top <= cols.header_top + 1:
                    continue
                if not in_summary and _is_table_end(line):
                    flush()
                    in_summary = True
                if in_summary:
                    key = _summary_key(line)
                    if key:
                        values = [w.text for w in line[3:]]
                        amounts = [v for v in values if is_amount(v)]
                        counts = [v for v in values if v.isdigit()]
                        if amounts:
                            setattr(summary, key, parse_amount(amounts[0]))
                        if key in ("credit", "debit") and counts:
                            setattr(summary, f"{key}_count", int(counts[0]))
                    continue

                zones: dict[str, list[_Word]] = {"date": [], "ket": [], "cbg": [], "mutasi": [], "saldo": []}
                for w in line:
                    zones[cols.zone(w)].append(w)

                ket_text = " ".join(w.text for w in zones["ket"])
                saldo_vals = [parse_amount(w.text) for w in zones["saldo"] if is_amount(w.text)]

                if zones["date"]:
                    m = DATE_RE.match(zones["date"][0].text)
                    day, month = int(m[1]), int(m[2])
                    if ket_text.upper() == "SALDO AWAL" and not zones["mutasi"]:
                        flush()
                        opening_row_balance = saldo_vals[0] if saldo_vals else None
                        opening_row_page = page_no
                        continue
                    flush()
                    current = {
                        "day": day, "month": month, "page": page_no, "ket": [], "cbg": [],
                        "amounts": [], "flag": "CR", "saldo": [], "lines": [],
                    }
                elif current is None:
                    if transactions and page_no > transactions[-1].source_page:
                        # Lanjutan keterangan yang terpotong ke halaman berikutnya.
                        last = transactions[-1]
                        last.description = f"{last.description} {ket_text}".strip()
                        last.raw_lines.append(_line_text(line))
                        notes.append(
                            f"Keterangan transaksi #{last.seq} berlanjut ke halaman {page_no}."
                        )
                        continue
                    raise StatementFormatError(
                        f"Halaman {page_no}: baris tanpa tanggal sebelum transaksi pertama: {_line_text(line)!r}"
                    )

                if ket_text:
                    current["ket"].append(ket_text)
                current["cbg"].extend(w.text for w in zones["cbg"])
                for w in zones["mutasi"]:
                    if is_amount(w.text):
                        current["amounts"].append(parse_amount(w.text))
                    elif w.text == "DB":
                        current["flag"] = "DB"
                current["saldo"].extend(saldo_vals)
                current["lines"].append(_line_text(line))
            flush()

    missing = [k for k in ("NO. REKENING", "PERIODE") if not header.get(k)]
    if missing:
        raise StatementFormatError(f"Header statement tidak lengkap: {', '.join(missing)} tidak ditemukan.")

    period_start, period_end = _parse_period(header["PERIODE"])
    for tx in transactions:
        # Statement Januari bisa memuat tanggal 31/12 tahun sebelumnya.
        year = period_start.year - 1 if (period_start.month == 1 and tx.month == 12) else period_start.year
        try:
            tx.tx_date = date(year, tx.month, tx.day)
        except ValueError as exc:
            raise StatementFormatError(f"Tanggal transaksi tidak valid: {tx.day:02d}/{tx.month:02d}") from exc

    return ParsedStatement(
        bank=BANK_CODE,
        product=product or "REKENING",
        account_number=header["NO. REKENING"].replace(" ", ""),
        account_name=left_block[0] if left_block else "",
        address_lines=left_block[1:],
        branch=branch,
        currency=header.get("MATA UANG", "") or "IDR",
        period_start=period_start,
        period_end=period_end,
        page_count=len(pdf.pages),
        pages_declared=pages_declared,
        opening_row_balance=opening_row_balance,
        opening_row_page=opening_row_page,
        summary=summary,
        transactions=transactions,
        notes=notes,
    )
