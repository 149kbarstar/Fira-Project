"""Validasi dan rekonsiliasi statement hasil parsing.

Tidak pernah membuat adjustment buatan: jika angka tidak cocok, selisihnya
dilaporkan sebagai exception dan statement butuh review.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.money import ZERO, fmt
from app.parsers.bca_giro import ParsedStatement

ERROR = "error"      # memblokir status Reconciled sampai diperbaiki atau diterima pengguna
WARNING = "warning"  # informasi; tidak memblokir


@dataclass
class CheckResult:
    code: str
    label: str
    passed: bool
    severity: str = ERROR
    expected: Decimal | int | None = None
    actual: Decimal | int | None = None
    detail: str = ""
    transaction_seq: int | None = None

    @property
    def difference(self) -> Decimal | None:
        if isinstance(self.expected, Decimal) and isinstance(self.actual, Decimal):
            return self.actual - self.expected
        return None


@dataclass
class ReconciliationResult:
    running_balances: list[Decimal]  # saldo setelah setiap transaksi, urut seq
    total_credit: Decimal
    total_debit: Decimal
    credit_count: int
    debit_count: int
    opening: Decimal | None
    computed_closing: Decimal | None
    checks: list[CheckResult]

    @property
    def blocking_failures(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.passed and c.severity == ERROR]


def _amount_check(code: str, label: str, expected: Decimal | None, actual: Decimal | None) -> CheckResult:
    if expected is None:
        return CheckResult(code, label, False, detail="Nilai tidak ditemukan pada statement.", actual=actual)
    if actual is None:
        return CheckResult(code, label, False, detail="Nilai tidak dapat dihitung.", expected=expected)
    ok = expected == actual
    detail = "" if ok else f"Statement {fmt(expected)}, hasil hitung {fmt(actual)}, selisih {fmt(actual - expected)}."
    return CheckResult(code, label, ok, expected=expected, actual=actual, detail=detail)


def reconcile(st: ParsedStatement) -> ReconciliationResult:
    s = st.summary
    checks: list[CheckResult] = []

    opening = s.opening if s.opening is not None else st.opening_row_balance

    # Saldo awal di tabel harus sama dengan ringkasan.
    if st.opening_row_balance is not None and s.opening is not None:
        checks.append(_amount_check(
            "OPENING_ROW", "Saldo awal di tabel = saldo awal di ringkasan", s.opening, st.opening_row_balance,
        ))

    total_cr = sum((t.amount for t in st.transactions if t.flag == "CR"), ZERO)
    total_db = sum((t.amount for t in st.transactions if t.flag == "DB"), ZERO)
    n_cr = sum(1 for t in st.transactions if t.flag == "CR")
    n_db = sum(1 for t in st.transactions if t.flag == "DB")

    checks.append(_amount_check("TOTAL_CR", "Total mutasi CR", s.credit, total_cr))
    checks.append(_amount_check("TOTAL_DB", "Total mutasi DB", s.debit, total_db))
    for code, label, expected, actual in (
        ("COUNT_CR", "Jumlah transaksi CR", s.credit_count, n_cr),
        ("COUNT_DB", "Jumlah transaksi DB", s.debit_count, n_db),
    ):
        if expected is None:
            checks.append(CheckResult(code, label, True, WARNING, actual=actual,
                                      detail="Statement tidak mencantumkan jumlah transaksi."))
        else:
            ok = expected == actual
            checks.append(CheckResult(code, label, ok, expected=expected, actual=actual,
                                      detail="" if ok else f"Statement {expected}, terbaca {actual}. "
                                      "Kemungkinan ada transaksi terlewat atau terbaca ganda."))

    # Persamaan bank sendiri: Saldo Awal + CR - DB = Saldo Akhir (semua dari ringkasan).
    if None not in (s.opening, s.credit, s.debit, s.closing):
        checks.append(_amount_check(
            "SUMMARY_EQUATION", "Ringkasan bank: Saldo Awal + CR − DB = Saldo Akhir",
            s.closing, s.opening + s.credit - s.debit,
        ))

    # Saldo berjalan per transaksi + cek di setiap titik saldo yang dicetak bank.
    running: list[Decimal] = []
    balance = opening
    if balance is None:
        checks.append(CheckResult("OPENING_MISSING", "Saldo awal", False, detail="Saldo awal tidak ditemukan."))
    else:
        mismatches = 0
        checkpoints = 0
        for t in st.transactions:
            balance = balance + t.amount if t.flag == "CR" else balance - t.amount
            running.append(balance)
            if t.printed_balance is not None:
                checkpoints += 1
                if t.printed_balance != balance:
                    mismatches += 1
                    checks.append(CheckResult(
                        "RUNNING_BALANCE", f"Saldo setelah transaksi #{t.seq}", False,
                        expected=t.printed_balance, actual=balance, transaction_seq=t.seq,
                        detail=f"Bank mencetak {fmt(t.printed_balance)}, hasil hitung {fmt(balance)}.",
                    ))
        if mismatches == 0:
            checks.append(CheckResult(
                "RUNNING_BALANCE", "Saldo berjalan di titik yang dicetak bank", True,
                expected=checkpoints, actual=checkpoints, detail=f"{checkpoints} titik saldo cocok.",
            ))

    computed_closing = running[-1] if running else opening
    checks.append(_amount_check("CLOSING", "Saldo akhir hasil hitung = saldo akhir bank", s.closing, computed_closing))

    # Tanggal harus di dalam periode statement.
    outside = [t for t in st.transactions if not (st.period_start <= t.tx_date <= st.period_end)]
    checks.append(CheckResult(
        "DATE_IN_PERIOD", "Tanggal transaksi dalam periode", not outside,
        detail="" if not outside else "Di luar periode: " + ", ".join(f"#{t.seq} {t.tx_date:%d/%m/%Y}" for t in outside),
    ))

    # Kelengkapan halaman: 1/N ... N/N.
    if st.pages_declared:
        total = st.pages_declared[0][1]
        seen = sorted(p for p, _ in st.pages_declared)
        ok = seen == list(range(1, total + 1)) and st.page_count == total
        checks.append(CheckResult(
            "PAGES_COMPLETE", "Halaman lengkap", ok, expected=total, actual=st.page_count,
            detail="" if ok else f"Header menyatakan {total} halaman; terbaca halaman {seen}.",
        ))

    # Baris identik berurutan: bisa sah (mis. dua pembayaran sama), jadi hanya peringatan.
    for prev, cur in zip(st.transactions, st.transactions[1:]):
        if (prev.tx_date, prev.description, prev.amount, prev.flag) == (cur.tx_date, cur.description, cur.amount, cur.flag):
            checks.append(CheckResult(
                "POSSIBLE_DUPLICATE", f"Transaksi #{prev.seq} dan #{cur.seq} identik", False, WARNING,
                transaction_seq=cur.seq,
                detail="Tanggal, keterangan, dan nominal sama. Periksa apakah memang dua transaksi.",
            ))

    return ReconciliationResult(
        running_balances=running,
        total_credit=total_cr,
        total_debit=total_db,
        credit_count=n_cr,
        debit_count=n_db,
        opening=opening,
        computed_closing=computed_closing,
        checks=checks,
    )
