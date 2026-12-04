"""Ekspor ke Google Sheets dengan batch ID dan idempotency key."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.export.layout import SheetSpec, build_workbook
from app.export.sheets import SheetsBackend, ensure_spreadsheet, write_workbook
from app.google_auth import get_setting, set_setting
from app.models import ExportBatch, Statement, StatementStatus
from app.security import record_error, redact
from app.services import audit


def load_statements(session: Session) -> tuple[list[Statement], list[Statement]]:
    """(yang diekspor, yang ditahan). Hanya statement Reconciled yang diekspor."""
    rows = session.scalars(
        select(Statement)
        .where(Statement.statement_key.is_not(None))
        .options(selectinload(Statement.transactions), selectinload(Statement.checks))
        .order_by(Statement.account_number, Statement.period_start)
    ).all()
    included = [s for s in rows if s.status in StatementStatus.EXPORTABLE]
    held = [s for s in rows if s.status not in StatementStatus.EXPORTABLE]
    return included, held


def idempotency_key(spreadsheet_id: str | None, statements: list[Statement]) -> str:
    """Berubah hanya jika isi yang akan diekspor berubah (statement, exception, kategori)."""
    payload = [
        (s.statement_key, s.file_hash, sorted((c.id, c.accepted) for c in s.checks),
         [(t.id, t.category_id, t.review_status, t.classification_method, t.confidence_score)
          for t in s.transactions],
         )
        for s in sorted(statements, key=lambda s: s.statement_key)
    ]
    # Nama kategori ikut menentukan isi spreadsheet.
    names = sorted({(t.category.id, t.category.label) for s in statements for t in s.transactions if t.category})
    payload.append(names)
    raw = json.dumps([spreadsheet_id or "", payload], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def preview(session: Session, max_rows: int = 30) -> dict:
    included, held = load_statements(session)
    specs = build_workbook(included) if included else []
    return {
        "spreadsheet_url": get_setting(session, "spreadsheet_url"),
        "included": [s.statement_key for s in included],
        "held": [{"statement_key": s.statement_key, "status": s.status} for s in held],
        "sheets": [_sheet_preview(spec, max_rows) for spec in specs],
    }


def _sheet_preview(spec: SheetSpec, max_rows: int) -> dict:
    def cell(v):
        return "" if v is None else str(v)
    return {
        "title": spec.title,
        "row_count": len(spec.rows),
        "header_rows": [r for r in spec.header_rows if r < max_rows],
        "rows": [[cell(v) for v in row] for row in spec.rows[:max_rows]],
    }


class NothingToExport(Exception):
    pass


def run_export(session: Session, backend: SheetsBackend, force: bool = False) -> ExportBatch:
    included, _ = load_statements(session)
    if not included:
        raise NothingToExport("Belum ada statement berstatus Reconciled untuk diekspor.")

    spreadsheet_id = get_setting(session, "spreadsheet_id")
    key = idempotency_key(spreadsheet_id, included)
    if not force:
        done = session.scalar(select(ExportBatch).where(
            ExportBatch.idempotency_key == key, ExportBatch.status == "succeeded"))
        if done is not None:
            return done  # isi tidak berubah sejak ekspor terakhir yang berhasil

    specs = build_workbook(included)
    batch = ExportBatch(
        id=str(uuid.uuid4()), idempotency_key=key, spreadsheet_id=spreadsheet_id or "(baru)",
        statement_keys=json.dumps([s.statement_key for s in included]), status="running",
    )
    session.add(batch)
    session.commit()

    try:
        spreadsheet = ensure_spreadsheet(backend, spreadsheet_id, get_settings().spreadsheet_title,
                                         [s.title for s in specs])
        new_id = spreadsheet["spreadsheetId"]
        if new_id != spreadsheet_id:
            # Simpan segera: jika penulisan gagal, percobaan ulang memakai spreadsheet yang sama.
            set_setting(session, "spreadsheet_id", new_id)
            set_setting(session, "spreadsheet_url", spreadsheet.get("spreadsheetUrl")
                        or f"https://docs.google.com/spreadsheets/d/{new_id}/edit")
            batch.spreadsheet_id = new_id
            session.commit()
        spreadsheet, rows = write_workbook(backend, spreadsheet, specs)
    except Exception as exc:
        batch.status = "failed"
        batch.error = redact(f"{type(exc).__name__}: {exc}")[:2000]
        record_error("export", exc, entity=f"export_batch:{batch.id}")
        batch.finished_at = datetime.now(timezone.utc)
        audit(session, "export_batch", batch.id, "failed", new={"error": batch.error})
        session.commit()
        raise

    # Kunci dihitung dengan ID spreadsheet sebenarnya (berbeda jika spreadsheet baru dibuat).
    batch.idempotency_key = idempotency_key(new_id, included)
    batch.spreadsheet_id = new_id
    batch.status = "succeeded"
    batch.rows_written = rows
    batch.finished_at = datetime.now(timezone.utc)
    now = batch.finished_at
    for st in included:
        st.status = StatementStatus.EXPORTED
        st.last_exported_at = now
    audit(session, "export_batch", batch.id, "succeeded",
          new={"spreadsheet_id": new_id, "statements": [s.statement_key for s in included], "rows": rows})
    session.commit()
    return batch
