"""Nominal uang selalu Decimal, tidak pernah float."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# Format BCA: koma pemisah ribuan, titik desimal, selalu 2 desimal. Contoh: 42,765,438.00
AMOUNT_RE = re.compile(r"^\d{1,3}(?:,\d{3})*\.\d{2}$")

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def is_amount(text: str) -> bool:
    return bool(AMOUNT_RE.match(text))


def parse_amount(text: str) -> Decimal:
    if not is_amount(text):
        raise ValueError(f"Bukan nominal format BCA: {text!r}")
    try:
        return Decimal(text.replace(",", "")).quantize(CENT)
    except InvalidOperation as exc:  # pragma: no cover - regex sudah menyaring
        raise ValueError(f"Nominal tidak valid: {text!r}") from exc


def fmt(value: Decimal | None) -> str:
    """Tampilkan seperti di statement: 1,234,567.89."""
    if value is None:
        return ""
    return f"{value:,.2f}"
