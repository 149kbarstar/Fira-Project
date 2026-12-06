"""Ekspor ke Google Sheets dengan batch ID dan idempotency key.

Spreadsheet tujuan bisa dibuat aplikasi ("created") atau dipilih pengguna
("selected"). Untuk setiap spreadsheet dicatat worksheet mana yang ditulis Fira
(app_settings["managed_sheets:<id>"]); hanya worksheet itu yang dikosongkan dan
ditimpa. Jika nama worksheet di pemetaan sama dengan worksheet milik pengguna,
ekspor berhenti dan meminta konfirmasi (OverwriteConflict).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.export import mapping
from app.export.layout import SheetSpec, build_workbook
from app.export import ledger
from app.export.ledger import LedgerError
from app.export.sheets import (
    SheetsBackend, ensure_spreadsheet, legacy_managed, overwrite_conflicts, sheet_titles, write_workbook,
)
from app.google_auth import get_setting, set_setting
from app.models import Category, ExportBatch, Statement, StatementStatus
from app.security import record_error, redact
from app.services import audit


class NothingToExport(Exception):
    pass


class TargetError(Exception):
    pass


class OverwriteConflict(Exception):
    def __init__(self, titles: list[str]):
        super().__init__("Spreadsheet tujuan sudah punya worksheet dengan nama yang sama: " + ", ".join(titles)
                         + ". Isinya akan diganti oleh ekspor. Konfirmasi untuk melanjutkan, atau ganti nama "
                           "worksheet di Pemetaan Sheet.")
        self.titles = titles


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


def ledger_dropdowns(session: Session) -> list[tuple]:
    """Dropdown K/M buku kas dari master kategori (induk -> K, anak -> M); kosong -> daftar bawaan."""
    cats = session.scalars(select(Category).where(Category.active.is_(True)).order_by(Category.name)).all()
    top = [c.name for c in cats if c.parent_id is None]
    sub = sorted({c.name for c in cats if c.parent_id is not None})
    return ledger.dropdown_lists(top, sub)


def build_specs(session: Session, statements: list[Statement], config: dict | None = None) -> list[SheetSpec]:
    return build_workbook(statements, config or mapping.load(session), ledger_dropdowns(session))


def idempotency_key(spreadsheet_id: str | None, statements: list[Statement], config: dict | None = None) -> str:
    """Berubah hanya jika isi yang akan diekspor berubah (statement, exception, kategori, pemetaan)."""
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
    payload.append(config or mapping.default_mapping())
    raw = json.dumps([spreadsheet_id or "", payload], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


# ------------------------------------------------------------------ spreadsheet tujuan

def _managed_key(spreadsheet_id: str) -> str:
    return f"managed_sheets:{spreadsheet_id}"


def get_managed(session: Session, spreadsheet: dict) -> set[str]:
    raw = get_setting(session, _managed_key(spreadsheet["spreadsheetId"]))
    if raw is not None:
        return set(json.loads(raw))
    if get_setting(session, "spreadsheet_source") == "selected":
        return set()
    return legacy_managed(sheet_titles(spreadsheet))  # spreadsheet lama buatan aplikasi


def set_managed(session: Session, spreadsheet_id: str, titles: set[str]) -> None:
    set_setting(session, _managed_key(spreadsheet_id), json.dumps(sorted(titles)))


SPREADSHEET_ID_RE = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]{20,})|^([A-Za-z0-9_-]{20,})$")


def parse_spreadsheet_id(text: str) -> str:
    m = SPREADSHEET_ID_RE.search(text.strip())
    if not m:
        raise TargetError("Tempel URL Google Sheets (https://docs.google.com/spreadsheets/d/…) atau ID-nya.")
    return m[1] or m[2]


def select_spreadsheet(session: Session, backend: SheetsBackend, text: str) -> dict:
    sid = parse_spreadsheet_id(text)
    try:
        sheet = backend.get_spreadsheet(sid)
    except Exception as exc:
        status = getattr(getattr(exc, "resp", None), "status", None)
        if status in (403, 404):
            raise TargetError(
                "Fira tidak punya akses ke spreadsheet ini. Aplikasi hanya meminta izin ke file yang dibuatnya "
                "sendiri atau yang Anda pilih lewat tombol “Pilih dari Google Drive”. Pilih spreadsheet lewat "
                "tombol itu.") from exc
        raise
    old = get_setting(session, "spreadsheet_id")
    set_setting(session, "spreadsheet_id", sid)
    set_setting(session, "spreadsheet_url", sheet.get("spreadsheetUrl")
                or f"https://docs.google.com/spreadsheets/d/{sid}/edit")
    set_setting(session, "spreadsheet_source", "selected")
    if get_setting(session, _managed_key(sid)) is None:
        set_managed(session, sid, set())  # belum ada worksheet milik Fira di sini
    audit(session, "setting", "spreadsheet", "selected", old={"spreadsheet_id": old},
          new={"spreadsheet_id": sid, "title": sheet.get("properties", {}).get("title")})
    session.commit()
    return sheet


def use_new_spreadsheet(session: Session) -> None:
    old = get_setting(session, "spreadsheet_id")
    set_setting(session, "spreadsheet_id", None)
    set_setting(session, "spreadsheet_url", None)
    set_setting(session, "spreadsheet_source", "created")
    audit(session, "setting", "spreadsheet", "new_on_next_export", old={"spreadsheet_id": old})
    session.commit()


def target_info(session: Session, backend: SheetsBackend | None) -> dict:
    """Spreadsheet tujuan dan worksheet yang akan ditulis/ditimpa/dibiarkan."""
    sid = get_setting(session, "spreadsheet_id")
    info = {"spreadsheet_id": sid, "spreadsheet_url": get_setting(session, "spreadsheet_url"),
            "source": get_setting(session, "spreadsheet_source") or ("created" if sid else None),
            "title": None, "accessible": None, "worksheets": [], "conflicts": []}
    included, _ = load_statements(session)
    specs = build_specs(session, included) if included else []
    planned = [s.title for s in specs]
    append_only = {s.title for s in specs if s.append_only}
    if not sid or backend is None:
        info["worksheets"] = [{"title": t, "state": "new"} for t in planned]
        return info
    try:
        sheet = backend.get_spreadsheet(sid)
    except Exception as exc:
        info["accessible"] = False
        info["error"] = redact(exc)[:300]
        return info
    info["accessible"] = True
    info["title"] = sheet.get("properties", {}).get("title")
    managed = get_managed(session, sheet)
    existing = sheet_titles(sheet)
    rows = []
    for t in existing:
        if t in append_only:
            rows.append({"title": t, "state": "append"})
        elif t in planned:
            rows.append({"title": t, "state": "overwrite" if t in managed else "conflict"})
        elif t in managed:
            rows.append({"title": t, "state": "stale"})
        else:
            rows.append({"title": t, "state": "untouched"})
    rows += [{"title": t, "state": "new"} for t in planned if t not in existing]
    info["worksheets"] = rows
    info["conflicts"] = [r["title"] for r in rows if r["state"] == "conflict"]
    return info


# ------------------------------------------------------------------ preview & ekspor

def preview(session: Session, max_rows: int = 30) -> dict:
    included, held = load_statements(session)
    specs = build_specs(session, included) if included else []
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


def run_export(session: Session, backend: SheetsBackend, force: bool = False,
               confirm_overwrite: bool = False) -> ExportBatch:
    included, _ = load_statements(session)
    if not included:
        raise NothingToExport("Belum ada statement berstatus Reconciled untuk diekspor.")

    config = mapping.load(session)
    spreadsheet_id = get_setting(session, "spreadsheet_id")
    source = get_setting(session, "spreadsheet_source")
    key = idempotency_key(spreadsheet_id, included, config)
    if not force:
        done = session.scalar(select(ExportBatch).where(
            ExportBatch.idempotency_key == key, ExportBatch.status == "succeeded"))
        if done is not None:
            return done  # isi tidak berubah sejak ekspor terakhir yang berhasil

    specs = build_specs(session, included, config)
    batch = ExportBatch(
        id=str(uuid.uuid4()), idempotency_key=key, spreadsheet_id=spreadsheet_id or "(baru)",
        statement_keys=json.dumps([s.statement_key for s in included]), status="running",
    )
    session.add(batch)
    session.commit()

    try:
        if spreadsheet_id and source == "selected":
            try:
                spreadsheet = backend.get_spreadsheet(spreadsheet_id)
            except Exception as exc:
                raise TargetError("Spreadsheet yang dipilih tidak dapat diakses lagi. Pilih ulang spreadsheet "
                                  "tujuan, atau buat spreadsheet baru.") from exc
        else:
            spreadsheet = ensure_spreadsheet(backend, spreadsheet_id, get_settings().spreadsheet_title,
                                             [s.title for s in specs])
        new_id = spreadsheet["spreadsheetId"]
        created_now = new_id != spreadsheet_id
        if created_now:
            # Simpan segera: jika penulisan gagal, percobaan ulang memakai spreadsheet yang sama.
            set_setting(session, "spreadsheet_id", new_id)
            set_setting(session, "spreadsheet_url", spreadsheet.get("spreadsheetUrl")
                        or f"https://docs.google.com/spreadsheets/d/{new_id}/edit")
            set_setting(session, "spreadsheet_source", "created")
            set_managed(session, new_id, set(sheet_titles(spreadsheet)) - {s.title for s in specs if s.append_only})
            batch.spreadsheet_id = new_id
            session.commit()

        managed = get_managed(session, spreadsheet)
        conflicts = overwrite_conflicts(spreadsheet, specs, managed)
        if conflicts and not confirm_overwrite:
            session.delete(batch)  # bukan percobaan ekspor; tidak ada yang ditulis
            session.commit()
            raise OverwriteConflict(conflicts)
        if conflicts:
            audit(session, "export_batch", batch.id, "overwrite_confirmed", new={"worksheets": conflicts})
        # Sejak titik ini worksheet di spec dianggap milik Fira, juga jika penulisan gagal di tengah jalan.
        owned = {s.title for s in specs if not s.append_only}  # tab buku kas milik pengguna, bukan Fira
        set_managed(session, new_id, managed | owned)
        session.commit()
        spreadsheet, rows = write_workbook(backend, spreadsheet, specs, managed | set(conflicts))
        set_managed(session, new_id, owned)
    except OverwriteConflict:
        raise
    except Exception as exc:
        batch.status = "failed"
        batch.error = redact(f"{type(exc).__name__}: {exc}")[:2000]
        record_error("export", exc, entity=f"export_batch:{batch.id}")
        batch.finished_at = datetime.now(timezone.utc)
        audit(session, "export_batch", batch.id, "failed", new={"error": batch.error})
        session.commit()
        if isinstance(exc, LedgerError):
            raise TargetError(str(exc)) from exc
        raise

    # Kunci dihitung dengan ID spreadsheet sebenarnya (berbeda jika spreadsheet baru dibuat).
    batch.idempotency_key = idempotency_key(new_id, included, config)
    batch.spreadsheet_id = new_id
    batch.status = "succeeded"
    batch.rows_written = rows
    batch.finished_at = datetime.now(timezone.utc)
    now = batch.finished_at
    for st in included:
        st.status = StatementStatus.EXPORTED
        st.last_exported_at = now
    audit(session, "export_batch", batch.id, "succeeded",
          new={"spreadsheet_id": new_id, "statements": [s.statement_key for s in included], "rows": rows,
               "worksheets": [s.title for s in specs]})
    session.commit()
    return batch
