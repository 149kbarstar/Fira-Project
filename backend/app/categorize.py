"""Kategorisasi hybrid (Fase 2).

Urutan keputusan untuk setiap transaksi yang belum disetujui pengguna:
1. Rule eksplisit (keyword/pola + arah DB/CR, urut prioritas)  -> otomatis
2. Histori persis (keterangan ternormalisasi + arah sama dengan
   transaksi yang disetujui pengguna)                          -> otomatis jika histori konsisten
3. Kemiripan dengan histori                                    -> saran untuk direview
   (otomatis hanya jika skor >= 0.95 dan didukung >= 2 persetujuan yang konsisten)
4. Saran AI (opsional, dipicu manual)                          -> selalu direview
5. Selain itu: Uncategorized.

Rule diperiksa sebelum histori: rule adalah keputusan eksplisit pengguna, jadi
rule baru harus menang atas persetujuan lama yang berbeda.
Skor hanya dipakai untuk metode berbasis kemiripan/AI dan bukan probabilitas akurasi.
Transaksi yang sudah disetujui pengguna (APPROVED) tidak pernah diubah otomatis.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppSetting, Category, ClassificationRule, ReviewStatus, Transaction

AUTO_THRESHOLD = 0.95
REVIEW_THRESHOLD = 0.80
MATCH_TYPES = ("contains", "starts_with", "exact", "regex")
DIRECTIONS = ("DB", "CR", "ANY")


class Method:
    RULE = "rule"
    HISTORICAL_EXACT = "historical_exact"
    HISTORICAL_SIMILAR = "historical_similar"
    AI = "ai"
    MANUAL = "manual"


# ---------------------------------------------------------------- normalisasi

_DIGITS = re.compile(r"\d")


def normalize(description: str) -> str:
    """Buang bagian yang berubah-ubah per transaksi (tanggal, nomor referensi,
    nominal, kode terminal) agar transaksi berulang punya kunci yang sama.

    'BYR VIA E-BANKING 02/09 95051 PENERIMAAN NEGARA 000000000000001'
      -> 'BYR VIA E-BANKING PENERIMAAN NEGARA'
    """
    kept = []
    for token in description.upper().split():
        digits = len(_DIGITS.findall(token))
        if digits and (digits / len(token) >= 0.4 or "/" in token):
            continue
        kept.append(token)
    return " ".join(kept)


def similarity(a: str, b: str) -> float:
    ta, tb = set(a.split()), set(b.split())
    if not ta or not tb:
        return 0.0
    jaccard = len(ta & tb) / len(ta | tb)
    ratio = SequenceMatcher(None, a, b).ratio()
    return round((jaccard + ratio) / 2, 3)


# ---------------------------------------------------------------- rules

class RuleError(ValueError):
    pass


def validate_rule(pattern: str, match_type: str, direction: str) -> None:
    if not pattern.strip():
        raise RuleError("Pola rule tidak boleh kosong.")
    if match_type not in MATCH_TYPES:
        raise RuleError(f"Jenis pencocokan harus salah satu dari: {', '.join(MATCH_TYPES)}.")
    if direction not in DIRECTIONS:
        raise RuleError("Arah harus DB, CR, atau ANY.")
    if match_type == "regex":
        try:
            re.compile(pattern)
        except re.error as exc:
            raise RuleError(f"Regex tidak valid: {exc}") from exc


def rule_matches(rule: ClassificationRule, description: str, flag: str) -> bool:
    """Cocokkan ke keterangan asli ATAU versi normalisasinya, supaya rule yang
    diusulkan dari Normalized Description juga mengenai transaksi aslinya."""
    if rule.direction != "ANY" and rule.direction != flag:
        return False
    texts = (" ".join(description.upper().split()), normalize(description))
    pattern = " ".join(rule.pattern.upper().split())
    if rule.match_type == "contains":
        return any(pattern in t for t in texts)
    if rule.match_type == "starts_with":
        return any(t.startswith(pattern) for t in texts)
    if rule.match_type == "exact":
        return pattern in texts
    if rule.match_type == "regex":
        return any(re.search(rule.pattern, t, re.IGNORECASE) for t in (description, texts[1]))
    return False


# ---------------------------------------------------------------- mesin

@dataclass
class Decision:
    category_id: int | None
    method: str | None
    score: float | None
    status: str
    rule_id: int | None = None
    note: str | None = None


class Categorizer:
    def __init__(self, session: Session):
        self.session = session
        self.categories = {c.id: c for c in session.scalars(select(Category))}
        self.rules = [
            r for r in session.scalars(
                select(ClassificationRule).where(ClassificationRule.active.is_(True))
                .order_by(ClassificationRule.priority, ClassificationRule.id))
            if self._usable(r.category_id)
        ]
        # Histori = hanya transaksi yang disetujui/dikoreksi pengguna. Hasil otomatis tidak ikut,
        # agar rule yang keliru tidak "membenarkan dirinya sendiri" setelah rule-nya dihapus.
        self.history: dict[tuple[str, str], Counter] = defaultdict(Counter)
        rows = session.execute(
            select(Transaction.normalized_description, Transaction.flag, Transaction.category_id)
            .where(Transaction.review_status == ReviewStatus.APPROVED, Transaction.category_id.is_not(None))
        )
        for norm, flag, cat in rows:
            if norm and self._usable(cat):
                self.history[(norm, flag)][cat] += 1

    def _usable(self, category_id: int | None) -> bool:
        cat = self.categories.get(category_id)
        return cat is not None and cat.active

    def label(self, category_id: int | None) -> str:
        cat = self.categories.get(category_id)
        return cat.label if cat else "?"

    def decide(self, description: str, flag: str) -> Decision:
        norm = normalize(description)

        for rule in self.rules:
            if rule_matches(rule, description, flag):
                return Decision(rule.category_id, Method.RULE, None, ReviewStatus.AUTO_APPROVED, rule.id,
                                f"Rule #{rule.id}: {rule.match_type} “{rule.pattern}”")

        exact = self.history.get((norm, flag))
        if exact:
            (top, n), *others = exact.most_common()
            total = sum(exact.values())
            if not others:
                return Decision(top, Method.HISTORICAL_EXACT, None, ReviewStatus.AUTO_APPROVED, None,
                                f"Sama dengan {total} transaksi yang sudah disetujui.")
            detail = ", ".join(f"{self.label(c)} ({k}×)" for c, k in exact.most_common())
            return Decision(top, Method.HISTORICAL_EXACT, round(n / total, 3), ReviewStatus.NEEDS_REVIEW, None,
                            f"Histori tidak konsisten: {detail}.")

        best: tuple[float, str, Counter] | None = None
        for (key, kflag), counter in self.history.items():
            if kflag != flag:
                continue
            score = similarity(norm, key)
            if best is None or score > best[0]:
                best = (score, key, counter)
        if best and best[0] >= REVIEW_THRESHOLD:
            score, key, counter = best
            (top, n), *others = counter.most_common()
            strong = score >= AUTO_THRESHOLD and not others and n >= 2
            return Decision(top, Method.HISTORICAL_SIMILAR, score,
                            ReviewStatus.AUTO_APPROVED if strong else ReviewStatus.NEEDS_REVIEW, None,
                            f"Mirip “{key}” ({n} transaksi disetujui).")

        return Decision(None, None, None, ReviewStatus.UNCATEGORIZED, None, None)


def set_category(session: Session, tx: Transaction, category_id: int | None) -> None:
    """Ubah kategori sekaligus relasinya. Sesi memakai expire_on_commit=False, jadi
    mengubah FK saja membuat `tx.category` yang sudah termuat menjadi basi."""
    tx.category_id = category_id
    tx.category = session.get(Category, category_id) if category_id is not None else None


def apply(session: Session, transactions: list[Transaction], *, keep_ai: bool = True) -> dict[str, int]:
    """Kategorikan ulang transaksi yang belum disetujui pengguna. Mengembalikan hitungan per status."""
    engine = Categorizer(session)
    counts: Counter = Counter()
    for tx in sorted(transactions, key=lambda t: (t.tx_date, t.id)):
        if tx.normalized_description is None:
            tx.normalized_description = normalize(tx.description)
        if tx.review_status == ReviewStatus.APPROVED:
            counts[tx.review_status] += 1
            continue
        d = engine.decide(tx.description, tx.flag)
        if d.status == ReviewStatus.UNCATEGORIZED and keep_ai and tx.classification_method == Method.AI:
            counts[tx.review_status] += 1  # saran AI sebelumnya tetap dipertahankan sampai direview
            continue
        set_category(session, tx, d.category_id)
        tx.classification_method, tx.confidence_score = d.method, d.score
        tx.review_status, tx.matched_rule_id, tx.classification_note = d.status, d.rule_id, d.note
        counts[d.status] += 1
    return dict(counts)


def rule_suggestion(tx: Transaction) -> dict:
    """Usulan rule dari koreksi pengguna: keyword = keterangan ternormalisasi."""
    norm = tx.normalized_description or normalize(tx.description)
    return {"pattern": norm, "match_type": "contains", "direction": tx.flag, "category_id": tx.category_id}


# ---------------------------------------------------------------- master default

DEFAULT_CATEGORIES: list[tuple[str, str, list[str]]] = [
    ("Pendapatan", "CR", ["Penjualan / Pendapatan Usaha", "Pendapatan Bunga", "Pendapatan Lain-lain"]),
    ("Beban", "DB", ["Pajak", "Pajak Bunga", "Biaya Bank", "Gaji & Tunjangan", "Pembayaran Supplier",
                     "Operasional", "Sewa", "Utilitas", "Beban Lain-lain"]),
    ("Transfer & Kas", "ANY", ["Transfer Antar Rekening", "Setoran Tunai", "Penarikan Tunai"]),
]

# Rule awal dari pola di statement BCA sample. Dapat diubah atau dinonaktifkan.
DEFAULT_RULES: list[tuple[str, str, str, str, str]] = [
    ("BIAYA ADM", "contains", "DB", "Beban", "Biaya Bank"),
    ("PAJAK BUNGA", "exact", "DB", "Beban", "Pajak Bunga"),
    ("BUNGA", "exact", "CR", "Pendapatan", "Pendapatan Bunga"),
    ("PENERIMAAN NEGARA", "contains", "DB", "Beban", "Pajak"),
]


def seed_defaults(session: Session) -> bool:
    """Isi master kategori dan rule awal sekali saja (tidak diulang jika pengguna menghapusnya)."""
    if session.get(AppSetting, "categories_seeded") is not None:
        return False
    by_name: dict[tuple[str, str], Category] = {}
    for parent_name, direction, children in DEFAULT_CATEGORIES:
        parent = Category(name=parent_name, direction=direction)
        session.add(parent)
        session.flush()
        for child in children:
            c = Category(name=child, parent_id=parent.id, direction=direction)
            session.add(c)
            by_name[(parent_name, child)] = c
    session.flush()
    for i, (pattern, match_type, direction, parent_name, child) in enumerate(DEFAULT_RULES):
        session.add(ClassificationRule(pattern=pattern, match_type=match_type, direction=direction,
                                       category_id=by_name[(parent_name, child)].id, priority=100 + i))
    session.add(AppSetting(key="categories_seeded", value="1"))
    session.commit()
    return True
