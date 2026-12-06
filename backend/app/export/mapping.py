"""Pemetaan worksheet dan kolom untuk ekspor Google Sheets.

Pengguna memilih worksheet mana yang diekspor, nama tab-nya, urutannya, serta
kolom (field, urutan, dan judul kolom) untuk setiap worksheet tabel. Worksheet
replika per rekening ("Rek <no>") memiliki tata letak tetap karena harus sama
dengan statement; yang bisa diatur hanya awalan nama dan aktif/tidaknya.

Konfigurasi disimpan sebagai JSON di app_settings["sheet_mapping"].
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import ReviewStatus, Statement, Transaction
from app.parsers.bca_giro import MONTHS

SETTING = "sheet_mapping"


class MappingError(ValueError):
    pass


# ------------------------------------------------------------------ katalog field

STATUS_LABEL = {"reconciled": "RECONCILED", "exported": "RECONCILED", "requires_review": "REQUIRES REVIEW"}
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


def period_label(st: Statement) -> str:
    name = next(k for k, v in MONTHS.items() if v == st.period_start.month)
    return f"{name} {st.period_start.year}"


def status_label(st: Statement) -> str:
    return STATUS_LABEL.get(st.status, st.status.upper())


def category_parts(t: Transaction) -> tuple[str, str]:
    """(Kategori, Subkategori). Saran yang belum disetujui tidak ditampilkan sebagai kategori."""
    if t.category is None or t.review_status not in ReviewStatus.FINAL:
        return "Uncategorized", ""
    if t.category.parent is not None:
        return t.category.parent.name, t.category.name
    return t.category.name, ""


def _note(t: Transaction) -> str:
    suggestion = ""
    if t.review_status == ReviewStatus.NEEDS_REVIEW and t.category is not None:
        suggestion = f"Saran: {t.category.label}. "
    return suggestion + (t.classification_note or "")


def _diff(st: Statement) -> Decimal | None:
    if st.computed_closing is None or st.closing_balance is None:
        return None
    return st.computed_closing - st.closing_balance


@dataclass(frozen=True)
class Field:
    label: str        # judul kolom default
    kind: str         # text | money | date | flag | center
    width: int
    get: Callable


# Field transaksi: get(statement, transaction)
TX_FIELDS: dict[str, Field] = {
    "transaction_id": Field("Transaction ID", "text", 170, lambda s, t: t.id),
    "statement_id": Field("Statement ID", "text", 130, lambda s, t: s.statement_key),
    "account_number": Field("No. Rekening", "text", 100, lambda s, t: s.account_number),
    "account_name": Field("Nama Rekening", "text", 220, lambda s, t: s.account_name),
    "period": Field("Periode", "text", 130, lambda s, t: period_label(s)),
    "date": Field("Tanggal", "date", 95, lambda s, t: t.tx_date),
    "description": Field("Keterangan", "text", 520, lambda s, t: t.description),
    "normalized_description": Field("Normalized Description", "text", 300, lambda s, t: t.normalized_description or ""),
    "cbg": Field("CBG", "center", 60, lambda s, t: t.cbg or ""),
    "amount": Field("Mutasi", "money", 130, lambda s, t: t.amount),
    "debit": Field("Debit (DB)", "money", 130, lambda s, t: t.debit),
    "credit": Field("Kredit (CR)", "money", 130, lambda s, t: t.credit),
    "flag": Field("CR/DB", "flag", 60, lambda s, t: t.flag),
    "balance": Field("Saldo", "money", 140, lambda s, t: t.running_balance),
    "printed_balance": Field("Saldo Dicetak Bank", "money", 140, lambda s, t: t.printed_balance),
    "page": Field("Hal.", "center", 50, lambda s, t: t.source_page),
    "statement_status": Field("Status Statement", "text", 120, lambda s, t: status_label(s)),
    "category": Field("Kategori", "text", 160, lambda s, t: category_parts(t)[0]),
    "subcategory": Field("Subkategori", "text", 200, lambda s, t: category_parts(t)[1]),
    "method": Field("Metode", "center", 130, lambda s, t: METHOD_LABEL.get(t.classification_method or "", "")),
    "score": Field("Skor", "center", 60,
                   lambda s, t: "" if t.confidence_score is None else f"{t.confidence_score:.2f}"),
    "review_status": Field("Status", "text", 120, lambda s, t: REVIEW_LABEL.get(t.review_status, t.review_status)),
    "note": Field("Catatan", "text", 320, lambda s, t: _note(t)),
    "file_name": Field("File", "text", 260, lambda s, t: s.file_name),
}

# Field statement: get(statement)
ST_FIELDS: dict[str, Field] = {
    "statement_id": Field("Statement ID", "text", 150, lambda s: s.statement_key),
    "account_number": Field("No. Rekening", "text", 110, lambda s: s.account_number),
    "account_name": Field("Nama", "text", 220, lambda s: s.account_name),
    "bank": Field("Bank", "center", 60, lambda s: s.bank),
    "product": Field("Produk", "text", 140, lambda s: s.product),
    "branch": Field("Cabang", "text", 140, lambda s: s.branch),
    "currency": Field("Mata Uang", "center", 80, lambda s: s.currency),
    "period": Field("Periode", "text", 140, lambda s: period_label(s)),
    "period_start": Field("Tanggal Awal", "date", 100, lambda s: s.period_start),
    "period_end": Field("Tanggal Akhir", "date", 100, lambda s: s.period_end),
    "opening_balance": Field("Saldo Awal", "money", 140, lambda s: s.opening_balance),
    "total_credit": Field("Mutasi CR", "money", 130, lambda s: s.total_credit),
    "credit_count": Field("Jml CR", "center", 60, lambda s: s.credit_count),
    "total_debit": Field("Mutasi DB", "money", 130, lambda s: s.total_debit),
    "debit_count": Field("Jml DB", "center", 60, lambda s: s.debit_count),
    "closing_balance": Field("Saldo Akhir", "money", 140, lambda s: s.closing_balance),
    "computed_closing": Field("Saldo Akhir Hitung", "money", 140, lambda s: s.computed_closing),
    "difference": Field("Selisih", "money", 90, _diff),
    "status": Field("Status", "center", 130, status_label),
    "file_name": Field("File", "text", 260, lambda s: s.file_name),
    "page_count": Field("Jml Halaman", "center", 80, lambda s: s.page_count),
}


@dataclass(frozen=True)
class SheetType:
    label: str
    source: str  # account | transactions | statements
    description: str
    flag: str | None = None  # filter DB/CR untuk sumber transaksi


SHEET_TYPES: dict[str, SheetType] = {
    "account": SheetType("Replika statement per rekening", "account",
                         "Satu worksheet per rekening, tata letak sama dengan E-Statement (kolom tetap)."),
    "ledger": SheetType("Buku kas (format CDN)", "ledger",
                        "Mengikuti format spreadsheet Anda: judul di baris 2, data mulai baris 3, kolom A–G diisi Fira "
                        "(plus rumus H, J, R, S). Hanya MENAMBAH baris di bawah; kolom isian manual dan baris yang "
                        "sudah ada tidak pernah ditimpa. Transaksi yang sudah ada di sheet dilewati."),
    "transaction": SheetType("Transaction", "transactions", "Semua transaksi, satu baris per transaksi."),
    "categorization": SheetType("Categorization", "transactions",
                                "Transaksi beserta normalized description, kategori, metode, dan status review."),
    "mutasi_dr": SheetType("Mutasi DR", "transactions", "Hanya transaksi debit (dana keluar).", "DB"),
    "mutasi_cr": SheetType("Mutasi CR", "transactions", "Hanya transaksi kredit (dana masuk).", "CR"),
    "saldo_awal": SheetType("Saldo Awal", "statements", "Saldo awal per statement/periode."),
    "saldo_akhir": SheetType("Saldo Akhir", "statements", "Saldo akhir per statement/periode dan hasil rekonsiliasi."),
    "saldo": SheetType("Saldo (ringkasan)", "statements",
                       "Ringkasan per statement: saldo awal, mutasi, saldo akhir, selisih, status."),
}


def _cols(fields: dict[str, Field], keys: list[str]) -> list[dict]:
    return [{"field": k, "header": fields[k].label} for k in keys]


def default_mapping() -> dict:
    return {"sheets": [
        {"key": "account", "enabled": True, "title": "Rek "},
        {"key": "transaction", "enabled": True, "title": "Transaction", "columns": _cols(TX_FIELDS, [
            "transaction_id", "statement_id", "account_number", "date", "description", "debit", "credit", "flag",
            "balance", "page", "statement_status", "category", "subcategory"])},
        {"key": "categorization", "enabled": True, "title": "Categorization", "columns": _cols(TX_FIELDS, [
            "transaction_id", "date", "description", "normalized_description", "account_number", "amount", "flag",
            "category", "subcategory", "method", "score", "review_status", "note"])},
        {"key": "saldo_awal", "enabled": True, "title": "Saldo Awal", "columns": _cols(ST_FIELDS, [
            "statement_id", "account_number", "account_name", "period", "period_start", "opening_balance",
            "currency"])},
        {"key": "saldo_akhir", "enabled": True, "title": "Saldo Akhir", "columns": _cols(ST_FIELDS, [
            "statement_id", "account_number", "account_name", "period", "period_end", "closing_balance",
            "computed_closing", "difference", "status"])},
        {"key": "mutasi_dr", "enabled": True, "title": "Mutasi DR", "columns": _cols(TX_FIELDS, [
            "transaction_id", "statement_id", "account_number", "date", "description", "debit", "balance", "page",
            "category", "subcategory"])},
        {"key": "mutasi_cr", "enabled": True, "title": "Mutasi CR", "columns": _cols(TX_FIELDS, [
            "transaction_id", "statement_id", "account_number", "date", "description", "credit", "balance", "page",
            "category", "subcategory"])},
        {"key": "saldo", "enabled": True, "title": "Saldo", "columns": _cols(ST_FIELDS, [
            "statement_id", "account_number", "account_name", "period", "opening_balance", "total_credit",
            "credit_count", "total_debit", "debit_count", "closing_balance", "computed_closing", "difference",
            "status", "file_name"])},
        # Nonaktif secara bawaan: perlu satu nomor rekening (saldo berjalan satu rantai) dan nama tab Anda.
        {"key": "ledger", "enabled": False, "title": "CDN 441", "account_number": ""},
    ]}


# ------------------------------------------------------------------ validasi

_BAD_TITLE = re.compile(r"[\[\]*?:/\\]")


def fields_for(key: str) -> dict[str, Field]:
    return ST_FIELDS if SHEET_TYPES[key].source == "statements" else TX_FIELDS


def validate(config: dict) -> dict:
    """Normalisasi dan validasi. Mengembalikan konfigurasi bersih atau melempar MappingError."""
    if not isinstance(config, dict) or not isinstance(config.get("sheets"), list):
        raise MappingError("Format pemetaan tidak valid.")
    clean, seen_keys, titles = [], set(), {}
    prefix = None
    for raw in config["sheets"]:
        key = raw.get("key")
        if key not in SHEET_TYPES:
            raise MappingError(f"Jenis worksheet tidak dikenal: {key}")
        if key in seen_keys:
            raise MappingError(f"Worksheet {SHEET_TYPES[key].label} muncul dua kali.")
        seen_keys.add(key)
        title = str(raw.get("title") or "")
        title = title if key == "account" else title.strip()
        enabled = bool(raw.get("enabled", True))
        label = SHEET_TYPES[key].label
        if key == "account":
            if not title.strip():
                raise MappingError("Awalan nama worksheet rekening wajib diisi.")
            if len(title) > 40 or _BAD_TITLE.search(title):
                raise MappingError("Awalan nama worksheet rekening tidak valid (maks 40 karakter, tanpa [ ] * ? : / \\).")
            if enabled:
                prefix = title
            clean.append({"key": key, "enabled": enabled, "title": title})
            continue
        if not title or len(title) > 100 or _BAD_TITLE.search(title):
            raise MappingError(f"Nama worksheet {label} tidak valid (1–100 karakter, tanpa [ ] * ? : / \\).")
        if key == "ledger":
            acct = str(raw.get("account_number") or "").strip()
            if len(acct) > 40 or not re.fullmatch(r"[0-9A-Za-z-]*", acct):
                raise MappingError("Nomor rekening untuk buku kas tidak valid.")
            if enabled:
                low = title.lower()
                if low in titles:
                    raise MappingError(f"Nama worksheet “{title}” dipakai oleh {titles[low]} dan {label}.")
                titles[low] = label
            clean.append({"key": key, "enabled": enabled, "title": title, "account_number": acct})
            continue
        fields = fields_for(key)
        cols = raw.get("columns")
        if not isinstance(cols, list) or not cols:
            raise MappingError(f"Worksheet {label} harus punya minimal satu kolom.")
        out_cols, seen_fields = [], set()
        for c in cols:
            f = c.get("field")
            if f not in fields:
                raise MappingError(f"Kolom tidak dikenal di {label}: {f}")
            if f in seen_fields:
                raise MappingError(f"Kolom {fields[f].label} dipakai dua kali di {label}.")
            seen_fields.add(f)
            header = str(c.get("header") or "").strip() or fields[f].label
            if len(header) > 100:
                raise MappingError(f"Judul kolom terlalu panjang di {label}.")
            out_cols.append({"field": f, "header": header})
        if enabled:
            low = title.lower()
            if low in titles:
                raise MappingError(f"Nama worksheet “{title}” dipakai oleh {titles[low]} dan {label}.")
            titles[low] = label
        clean.append({"key": key, "enabled": enabled, "title": title, "columns": out_cols})
    for low, label in titles.items():
        if prefix and low.startswith(prefix.lower()):
            raise MappingError(f"Nama worksheet {label} bentrok dengan awalan worksheet rekening “{prefix}”.")
    if not any(s["enabled"] for s in clean):
        raise MappingError("Minimal satu worksheet harus aktif.")
    return {"sheets": clean}


# ------------------------------------------------------------------ simpan/muat

def load(session: Session) -> dict:
    from app.google_auth import get_setting

    raw = get_setting(session, SETTING)
    if not raw:
        return default_mapping()
    try:
        return validate(json.loads(raw))
    except (ValueError, MappingError):
        return default_mapping()


def save(session: Session, config: dict) -> dict:
    from app.google_auth import set_setting
    from app.services import audit

    clean = validate(copy.deepcopy(config))
    old = load(session)
    set_setting(session, SETTING, json.dumps(clean))
    audit(session, "setting", SETTING, "updated", old=old, new=clean)
    session.commit()
    return clean


def reset(session: Session) -> dict:
    from app.google_auth import set_setting
    from app.services import audit

    set_setting(session, SETTING, None)
    audit(session, "setting", SETTING, "reset")
    session.commit()
    return default_mapping()


def catalog() -> dict:
    def fl(fields):
        return [{"key": k, "label": f.label, "kind": f.kind} for k, f in fields.items()]
    return {
        "sheet_types": [{"key": k, "label": t.label, "source": t.source, "description": t.description}
                        for k, t in SHEET_TYPES.items()],
        "fields": {"transactions": fl(TX_FIELDS), "statements": fl(ST_FIELDS)},
    }
