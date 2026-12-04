"""Operasi kategorisasi: master kategori, rule, persetujuan, dan saran AI."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import ai_suggest, categorize
from app.categorize import DIRECTIONS, Method, RuleError, normalize, rule_matches, set_category, validate_rule
from app.models import Category, ClassificationRule, ReviewStatus, Transaction
from app.services import audit


class CategoryError(ValueError):
    pass


# ---------------------------------------------------------------- kategori

def create_category(session: Session, name: str, parent_id: int | None, direction: str) -> Category:
    name = " ".join(name.split())
    if not name:
        raise CategoryError("Nama kategori wajib diisi.")
    if direction not in DIRECTIONS:
        raise CategoryError("Arah harus DB, CR, atau ANY.")
    if parent_id is not None:
        parent = session.get(Category, parent_id)
        if parent is None:
            raise CategoryError("Kategori induk tidak ditemukan.")
        if parent.parent_id is not None:
            raise CategoryError("Subkategori hanya satu tingkat (induk harus kategori utama).")
    dup = session.scalar(select(Category).where(
        func.lower(Category.name) == name.lower(),
        Category.parent_id.is_(None) if parent_id is None else Category.parent_id == parent_id))
    if dup is not None:
        raise CategoryError("Kategori dengan nama itu sudah ada.")
    cat = Category(name=name, parent_id=parent_id, direction=direction)
    session.add(cat)
    session.flush()
    audit(session, "category", cat.id, "created", new={"name": name, "parent_id": parent_id, "direction": direction})
    session.commit()
    return cat


def update_category(session: Session, cat: Category, *, name: str | None = None,
                    direction: str | None = None, active: bool | None = None) -> Category:
    old = {"name": cat.name, "direction": cat.direction, "active": cat.active}
    if name is not None:
        name = " ".join(name.split())
        if not name:
            raise CategoryError("Nama kategori wajib diisi.")
        cat.name = name
    if direction is not None:
        if direction not in DIRECTIONS:
            raise CategoryError("Arah harus DB, CR, atau ANY.")
        cat.direction = direction
    if active is not None:
        cat.active = active
    audit(session, "category", cat.id, "updated", old=old,
          new={"name": cat.name, "direction": cat.direction, "active": cat.active})
    session.commit()
    return cat


# ---------------------------------------------------------------- rule

def _check_category(session: Session, category_id: int) -> Category:
    cat = session.get(Category, category_id)
    if cat is None or not cat.active:
        raise CategoryError("Kategori tidak ditemukan atau nonaktif.")
    return cat


def create_rule(session: Session, *, pattern: str, match_type: str, direction: str, category_id: int,
                priority: int = 100, apply_now: bool = True) -> ClassificationRule:
    try:
        validate_rule(pattern, match_type, direction)
    except RuleError as exc:
        raise CategoryError(str(exc)) from exc
    _check_category(session, category_id)
    rule = ClassificationRule(pattern=pattern.strip(), match_type=match_type, direction=direction,
                              category_id=category_id, priority=priority)
    session.add(rule)
    session.flush()
    audit(session, "rule", rule.id, "created", new={
        "pattern": rule.pattern, "match_type": match_type, "direction": direction,
        "category_id": category_id, "priority": priority})
    session.commit()
    if apply_now:
        recategorize(session)
    return rule


def update_rule(session: Session, rule: ClassificationRule, **changes) -> ClassificationRule:
    old = {k: getattr(rule, k) for k in ("pattern", "match_type", "direction", "category_id", "priority", "active")}
    new = {**old, **{k: v for k, v in changes.items() if v is not None}}
    try:
        validate_rule(new["pattern"], new["match_type"], new["direction"])
    except RuleError as exc:
        raise CategoryError(str(exc)) from exc
    if new["category_id"] != old["category_id"]:
        _check_category(session, new["category_id"])
    for k, v in new.items():
        setattr(rule, k, v)
    audit(session, "rule", rule.id, "updated", old=old, new=new)
    session.commit()
    recategorize(session)
    return rule


def delete_rule(session: Session, rule: ClassificationRule) -> None:
    audit(session, "rule", rule.id, "deleted", old={"pattern": rule.pattern, "category_id": rule.category_id})
    session.delete(rule)
    session.commit()
    recategorize(session)


def test_rule(session: Session, pattern: str, match_type: str, direction: str, limit: int = 20) -> dict:
    try:
        validate_rule(pattern, match_type, direction)
    except RuleError as exc:
        raise CategoryError(str(exc)) from exc
    probe = ClassificationRule(pattern=pattern, match_type=match_type, direction=direction)
    matched = [t for t in session.scalars(select(Transaction).order_by(Transaction.tx_date.desc()))
               if rule_matches(probe, t.description, t.flag)]
    return {"count": len(matched), "approved_conflicts": sum(1 for t in matched if t.review_status == ReviewStatus.APPROVED),
            "samples": [{"id": t.id, "description": t.description, "flag": t.flag} for t in matched[:limit]]}


# ---------------------------------------------------------------- transaksi

def recategorize(session: Session, transactions: list[Transaction] | None = None) -> dict[str, int]:
    if transactions is None:
        transactions = list(session.scalars(
            select(Transaction).where(Transaction.review_status != ReviewStatus.APPROVED)))
    counts = categorize.apply(session, transactions)
    session.commit()
    return counts


def approve(session: Session, tx: Transaction, category_id: int) -> dict:
    """Setujui atau koreksi kategori satu transaksi. Mengembalikan usulan rule jika ini koreksi."""
    _check_category(session, category_id)
    old = {"category_id": tx.category_id, "method": tx.classification_method, "status": tx.review_status}
    corrected = category_id != tx.category_id
    set_category(session, tx, category_id)
    tx.review_status = ReviewStatus.APPROVED
    if corrected or tx.classification_method is None:
        tx.classification_method = Method.MANUAL
        tx.confidence_score = None
        tx.matched_rule_id = None
        tx.classification_note = "Ditetapkan pengguna."
    if tx.normalized_description is None:
        tx.normalized_description = normalize(tx.description)
    audit(session, "transaction", tx.id, "category_corrected" if corrected else "category_approved",
          old=old, new={"category_id": category_id})
    session.commit()
    # Persetujuan baru menjadi histori: terapkan ke transaksi lain yang belum final.
    recategorize(session)
    return {"corrected": corrected, "rule_suggestion": categorize.rule_suggestion(tx) if corrected else None}


def approve_suggestions(session: Session, ids: list[str]) -> int:
    n = 0
    for tx in session.scalars(select(Transaction).where(Transaction.id.in_(ids))):
        if tx.category_id is None or tx.review_status == ReviewStatus.APPROVED:
            continue
        audit(session, "transaction", tx.id, "category_approved",
              old={"status": tx.review_status}, new={"category_id": tx.category_id})
        tx.review_status = ReviewStatus.APPROVED
        n += 1
    session.commit()
    recategorize(session)
    return n


def run_ai(session: Session, client: ai_suggest.AIClient, ids: list[str] | None = None, limit: int = 200) -> dict:
    q = select(Transaction).where(Transaction.review_status == ReviewStatus.UNCATEGORIZED)
    if ids:
        q = q.where(Transaction.id.in_(ids))
    txs = list(session.scalars(q.order_by(Transaction.tx_date).limit(limit)))
    if not txs:
        return {"requested": 0, "suggested": 0, "below_threshold": 0}
    categories = list(session.scalars(select(Category)))
    suggestions = ai_suggest.suggest(
        client, # Hanya keterangan ternormalisasi: keterangan BCA ikut memuat nominal dan nomor referensi.
        [ai_suggest.AIInput(t.id, t.normalized_description or normalize(t.description), t.flag) for t in txs], categories)
    by_id = {t.id: t for t in txs}
    suggested = below = 0
    for s in suggestions:
        tx = by_id[s.key]
        tx.classification_method = Method.AI
        tx.confidence_score = s.confidence
        tx.matched_rule_id = None
        if ai_suggest.passes_threshold(s):
            set_category(session, tx, s.category_id)
            tx.review_status = ReviewStatus.NEEDS_REVIEW
            tx.classification_note = f"Saran AI: {s.reason}"
            suggested += 1
        else:
            set_category(session, tx, None)
            tx.review_status = ReviewStatus.UNCATEGORIZED
            tx.classification_note = f"Saran AI di bawah ambang ({s.confidence:.2f}): {s.reason}"
            below += 1
    audit(session, "ai_suggestion", "batch", "completed",
          new={"requested": len(txs), "suggested": suggested, "below_threshold": below})
    session.commit()
    return {"requested": len(txs), "suggested": suggested, "below_threshold": below}
