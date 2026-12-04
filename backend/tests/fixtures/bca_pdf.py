"""Generator PDF sintetis yang meniru layout E-Statement BCA Rekening Giro.

Posisi kolom diambil dari sample asli (A4, satuan pt): tanggal x≈43, keterangan
x≈88.7 dan detail x≈194.3, judul CBG x≈308, mutasi rata kanan di x≈436.6 diikuti
"DB" di x≈442, saldo rata kanan di x≈569. Data identitas di sini fiktif.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

H = A4[1]
FONT = "Helvetica"
SIZE = 8


@dataclass
class Row:
    date: str
    main: str
    detail: list[str] = field(default_factory=list)
    amount: Decimal | None = None
    flag: str = "CR"  # "DB" dicetak; "CR" tidak dicetak (seperti BCA)
    saldo: Decimal | None = None  # saldo yang dicetak, jika ada
    cbg: str = ""


def fmt(v: Decimal) -> str:
    return f"{v:,.2f}"


def _text(c: canvas.Canvas, x: float, top: float, s: str, size: float = SIZE, right: bool = False) -> None:
    c.setFont(FONT, size)
    y = H - top - size
    if right:
        c.drawRightString(x, y, s)
    else:
        c.drawString(x, y, s)


def _header(c, page: int, pages: int, account: str, name: str, period: str, product: str) -> None:
    _text(c, 223, 30, product, 14)
    _text(c, 30, 62, "KCU CONTOH")
    for i, line in enumerate([name, "JL CONTOH NO 1", "JAKARTA 10000", "INDONESIA"]):
        _text(c, 31, 82 + i * 12, line)
    for i, (k, v) in enumerate([("NO. REKENING", account), ("HALAMAN", f"{page} / {pages}"),
                                ("PERIODE", period), ("MATA UANG", "IDR")]):
        _text(c, 324.4, 81 + i * 16.2, k)
        _text(c, 416.8, 81 + i * 16.2, ":")
        _text(c, 435.3, 81 + i * 16.2, v)
    _text(c, 23, 173, "CATATAN:")
    _text(c, 25, 188, "• Apabila nasabah tidak melakukan sanggahan atas Laporan Mutasi")
    _text(c, 34.4, 198, "Rekening ini sampai dengan akhir bulan berikutnya")
    _text(c, 305.9, 188, "• BCA berhak setiap saat melakukan koreksi")
    for x, label in ((33.1, "TANGGAL"), (163.9, "KETERANGAN"), (308.0, "CBG"), (380.3, "MUTASI"), (500.5, "SALDO")):
        _text(c, x, 240, label)


def make_statement_pdf(
    path: Path,
    rows: list[Row],
    *,
    account: str = "1234567890",
    name: str = "PT CONTOH SEJAHTERA",
    period: str = "SEPTEMBER 2025",
    product: str = "REKENING GIRO",
    opening: Decimal,
    opening_date: str = "01/09",
    summary: dict | None = None,
    rows_per_page: int = 40,
    split_last_detail_line: bool = False,
) -> Path:
    """Tulis PDF. `summary` default dihitung dari rows (bisa dioverride untuk uji selisih).

    rows_per_page dihitung dalam baris cetak (satu transaksi bisa beberapa baris).
    split_last_detail_line: baris detail terakhir dari transaksi terakhir di halaman
    dipindah ke halaman berikutnya (meniru keterangan yang terpotong).
    """
    cr = sum((r.amount for r in rows if r.flag == "CR"), Decimal("0"))
    db = sum((r.amount for r in rows if r.flag == "DB"), Decimal("0"))
    s = {
        "opening": opening, "credit": cr, "credit_count": sum(r.flag == "CR" for r in rows),
        "debit": db, "debit_count": sum(r.flag == "DB" for r in rows), "closing": opening + cr - db,
    }
    s.update(summary or {})

    # Susun baris cetak per halaman.
    printed: list[list[tuple]] = [[]]
    printed[0].append(("row", opening_date, "SALDO AWAL", None, None, opening, ""))
    used = 1
    for r in rows:
        lines = 1 + len(r.detail)
        if used + lines > rows_per_page:
            printed.append([])
            used = 0
        printed[-1].append(("row", r.date, r.main, r.detail, r, r.saldo, r.cbg))
        used += lines

    if split_last_detail_line and len(printed) > 1:
        # pindahkan baris detail terakhir dari transaksi terakhir halaman 1 ke awal halaman 2
        last = printed[0][-1]
        detail = list(last[3])
        moved = detail.pop()
        printed[0][-1] = (*last[:3], detail, *last[4:])
        printed[1].insert(0, ("cont", moved))

    pages = len(printed)
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setAuthor("PT. Bank Central Asia Tbk")
    for pi, items in enumerate(printed, start=1):
        _header(c, pi, pages, account, name, period, product)
        top = 260.8
        for item in items:
            if item[0] == "cont":
                _text(c, 194.3, top, item[1])
                top += 12.1
                continue
            _, d, main, detail, r, saldo, cbg = item
            _text(c, 43.0, top, d)
            _text(c, 88.7, top, main)
            detail = detail or []
            if detail:
                _text(c, 194.3, top, detail[0])
            if cbg:
                _text(c, 310.0, top, cbg)
            if r is not None and r.amount is not None:
                _text(c, 436.6, top, fmt(r.amount), right=True)
                if r.flag == "DB":
                    _text(c, 442.0, top, "DB")
            if saldo is not None:
                _text(c, 569.0, top, fmt(saldo), right=True)
            for extra in detail[1:]:
                top += 12.1
                _text(c, 194.3, top, extra)
            top += 14.2
        if pi < pages:
            _text(c, 230, top + 20, "Bersambung ke Halaman berikut")
        else:
            top += 30
            for label, amount, count in (
                ("SALDO AWAL", s["opening"], None), ("MUTASI CR", s["credit"], s["credit_count"]),
                ("MUTASI DB", s["debit"], s["debit_count"]), ("SALDO AKHIR", s["closing"], None),
            ):
                _text(c, 208.5, top, label)
                _text(c, 265.2, top, ":")
                _text(c, 368.2, top, fmt(amount), right=True)
                if count is not None:
                    _text(c, 416.5, top, str(count), right=True)
                top += 12.1
        c.showPage()
    c.save()
    return path


def sample_like_rows() -> tuple[Decimal, list[Row]]:
    """Data angka sama persis dengan sample September 2025 (identitas fiktif)."""
    D = Decimal
    det = lambda ref: ["02/09 95051", "PENERIMAAN NEGARA", ref]  # noqa: E731
    rows = [
        Row("02/09", "BYR VIA E-BANKING", det("000000000000001"), D("484370.00"), "DB", D("292292822.51")),
        Row("02/09", "BYR VIA E-BANKING", det("000000000000002"), D("233388.00"), "DB"),
        Row("02/09", "BYR VIA E-BANKING", det("000000000000003"), D("42765438.00"), "DB"),
        Row("02/09", "BYR VIA E-BANKING", det("000000000000004"), D("25000.00"), "DB", D("249268996.51")),
        Row("30/09", "BIAYA ADM", [], D("30000.00"), "DB"),
        Row("30/09", "BUNGA", [], D("103035.09"), "CR"),
        Row("30/09", "PAJAK BUNGA", [], D("20607.02"), "DB", D("249321424.58")),
    ]
    return D("292777192.51"), rows
