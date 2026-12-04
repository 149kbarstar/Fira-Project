"""Kebijakan retensi PDF asli.

PDF asli dihapus N hari setelah statement berhasil diekspor. Data hasil
ekstraksi, rekonsiliasi, kategori, dan audit log tetap disimpan, termasuk
file_hash sebagai bukti file mana yang pernah diproses. Statement yang belum
diekspor (masih perlu review) tidak pernah dihapus otomatis.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import file_store
from app.google_auth import get_setting, set_setting
from app.models import Statement, StatementStatus
from app.services import audit

SETTING = "file_retention_days"


def get_days(session: Session) -> int | None:
    v = get_setting(session, SETTING)
    return int(v) if v not in (None, "") else None


def set_days(session: Session, days: int | None) -> None:
    if days is not None and not 0 <= days <= 3650:
        raise ValueError("Masa retensi harus 0–3650 hari, atau kosong untuk menyimpan selamanya.")
    old = get_days(session)
    set_setting(session, SETTING, None if days is None else str(days))
    audit(session, "setting", SETTING, "updated", old={"days": old}, new={"days": days})
    session.commit()


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def due(session: Session, now: datetime | None = None) -> list[Statement]:
    days = get_days(session)
    if days is None:
        return []
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    rows = session.scalars(select(Statement).where(
        Statement.status == StatementStatus.EXPORTED,
        Statement.file_path.is_not(None),
        Statement.last_exported_at.is_not(None),
    )).all()
    return [s for s in rows if _as_utc(s.last_exported_at) <= cutoff]


def run(session: Session, *, dry_run: bool = False, now: datetime | None = None) -> dict:
    targets = due(session, now)
    result = {"retention_days": get_days(session), "dry_run": dry_run,
              "statements": [{"id": s.id, "statement_key": s.statement_key, "file_name": s.file_name,
                              "last_exported_at": s.last_exported_at} for s in targets]}
    if dry_run:
        return result
    now = now or datetime.now(timezone.utc)
    for st in targets:
        file_store.delete(st.file_path)
        audit(session, "statement", st.id, "file_deleted_retention",
              old={"file": st.file_name}, new={"retention_days": result["retention_days"]})
        st.file_path = None
        st.file_deleted_at = now
    session.commit()
    return result
