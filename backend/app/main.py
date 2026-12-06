"""API Fira – Personal Financial Reconciliation System.

Nominal uang dikirim sebagai string desimal ("1234567.89") agar tidak ada
pembulatan float di JSON.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import file_store, google_auth, retention
from app.auth import require_user
from app.config import get_settings
from app.db import get_session
from app.export import mapping as sheet_mapping
from app.export import service as export_service
from app.export.sheets import GoogleSheetsBackend, SheetsBackend
from app import ai_suggest, category_service
from app.category_service import CategoryError
from app.models import (
    AuditLog, Category, ClassificationRule, ErrorEvent, ExportBatch, ReviewStatus, Statement, StatementStatus,
    Transaction,
)
from app.security import configure_logging, install_middleware, record_error, redact
from app.services import UploadError, accept_exception, audit, delete_statement, ingest_pdf, selisih


class AcceptBody(BaseModel):
    note: str


class CategoryBody(BaseModel):
    name: str
    parent_id: int | None = None
    direction: str = "ANY"


class CategoryPatch(BaseModel):
    name: str | None = None
    direction: str | None = None
    active: bool | None = None


class RuleBody(BaseModel):
    pattern: str
    match_type: str = "contains"
    direction: str = "ANY"
    category_id: int
    priority: int = 100


class RulePatch(BaseModel):
    pattern: str | None = None
    match_type: str | None = None
    direction: str | None = None
    category_id: int | None = None
    priority: int | None = None
    active: bool | None = None


class RuleTestBody(BaseModel):
    pattern: str
    match_type: str = "contains"
    direction: str = "ANY"


class SetCategoryBody(BaseModel):
    category_id: int


class IdsBody(BaseModel):
    ids: list[str] = []


class RetentionBody(BaseModel):
    days: int | None = None


def tx_category(t: Transaction) -> dict:
    return {
        "normalized_description": t.normalized_description,
        "category_id": t.category_id,
        "category_label": t.category.label if t.category else None,
        "classification_method": t.classification_method,
        "confidence_score": t.confidence_score,
        "review_status": t.review_status,
        "classification_note": t.classification_note,
        "matched_rule_id": t.matched_rule_id,
    }


def category_json(c: Category, usage: int = 0) -> dict:
    return {"id": c.id, "name": c.name, "label": c.label, "parent_id": c.parent_id,
            "direction": c.direction, "active": c.active, "usage": usage}


def rule_json(r: ClassificationRule) -> dict:
    return {"id": r.id, "pattern": r.pattern, "match_type": r.match_type, "direction": r.direction,
            "category_id": r.category_id, "category_label": r.category.label if r.category else None,
            "priority": r.priority, "active": r.active, "created_at": r.created_at}


class ExportBody(BaseModel):
    force: bool = False
    confirm_overwrite: bool = False


class SpreadsheetBody(BaseModel):
    spreadsheet: str


def _m(v: Decimal | None) -> str | None:
    return None if v is None else f"{v:.2f}"


def statement_summary(st: Statement) -> dict:
    return {
        "id": st.id,
        "statement_key": st.statement_key,
        "bank": st.bank,
        "product": st.product,
        "account_number": st.account_number,
        "account_name": st.account_name,
        "branch": st.branch,
        "currency": st.currency,
        "period_start": st.period_start,
        "period_end": st.period_end,
        "file_name": st.file_name,
        "page_count": st.page_count,
        "uploaded_at": st.uploaded_at,
        "status": st.status,
        "error_message": st.error_message,
        "opening_balance": _m(st.opening_balance),
        "closing_balance": _m(st.closing_balance),
        "computed_closing": _m(st.computed_closing),
        "difference": _m(selisih(st)),
        "total_credit": _m(st.total_credit),
        "total_debit": _m(st.total_debit),
        "credit_count": st.credit_count,
        "debit_count": st.debit_count,
        "transaction_count": len(st.transactions),
        "open_exceptions": sum(1 for c in st.checks if not c.passed and c.severity == "error" and not c.accepted),
        "last_exported_at": st.last_exported_at,
        "file_available": bool(st.file_path),
        "file_encrypted": bool(st.file_encrypted),
        "file_deleted_at": st.file_deleted_at,
    }


def statement_detail(st: Statement) -> dict:
    data = statement_summary(st)
    data["transactions"] = [{
        "id": t.id, "seq": t.seq, "date": t.tx_date, "description": t.description, "cbg": t.cbg,
        "amount": _m(t.amount), "flag": t.flag, "debit": _m(t.debit), "credit": _m(t.credit),
        "balance": _m(t.running_balance), "printed_balance": _m(t.printed_balance),
        "balance_checked": t.printed_balance is not None,
        "balance_ok": None if t.printed_balance is None else t.printed_balance == t.running_balance,
        "source_page": t.source_page,
        **tx_category(t),
    } for t in st.transactions]
    data["checks"] = [{
        "id": c.id, "code": c.code, "label": c.label, "severity": c.severity, "passed": c.passed,
        "expected": c.expected, "actual": c.actual, "detail": c.detail, "transaction_seq": c.transaction_seq,
        "accepted": c.accepted, "accepted_at": c.accepted_at, "accept_note": c.accept_note,
    } for c in st.checks]
    return data


def get_sheets_backend(session: Session = Depends(get_session)) -> SheetsBackend:
    try:
        return GoogleSheetsBackend(google_auth.get_credentials(session))
    except (google_auth.GoogleNotConnected, google_auth.GoogleNotConfigured) as exc:
        raise HTTPException(409, str(exc)) from exc


def get_ai_client() -> ai_suggest.AIClient:
    try:
        return ai_suggest.default_client()
    except ai_suggest.AISuggestionError as exc:
        raise HTTPException(409, str(exc)) from exc


def create_app(sheets_backend_dep: Callable[..., SheetsBackend] = get_sheets_backend,
               ai_client_dep: Callable[..., ai_suggest.AIClient] = get_ai_client) -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        configure_logging()
        problems = get_settings().startup_problems()
        if problems:
            raise RuntimeError("Konfigurasi tidak aman: " + " ".join(problems))
        from app import db
        db.init_engine()
        with db._SessionLocal() as session:  # retensi dijalankan saat start; juga bisa manual
            try:
                retention.run(session)
            except Exception as exc:  # pragma: no cover
                record_error("retention", exc)
        yield

    app = FastAPI(title="Fira Reconciliation API", version="0.3.0", lifespan=lifespan,
                  docs_url="/api/docs" if settings.auth_mode == "none" else None, redoc_url=None,
                  openapi_url="/api/openapi.json" if settings.auth_mode == "none" else None)
    install_middleware(app)
    app.add_middleware(
        CORSMiddleware, allow_origins=[settings.frontend_url], allow_credentials=True,
        allow_methods=["*"], allow_headers=["*"],
    )
    auth = [Depends(require_user)]

    def load(session: Session, statement_id: int) -> Statement:
        st = session.scalar(
            select(Statement).where(Statement.id == statement_id)
            .options(selectinload(Statement.transactions), selectinload(Statement.checks))
        )
        if st is None:
            raise HTTPException(404, "Statement tidak ditemukan.")
        return st

    @app.get("/api/health")
    def health(session: Session = Depends(get_session)):
        # Publik untuk pemantauan uptime: tanpa detail konfigurasi.
        try:
            session.execute(select(1))
        except Exception as exc:
            record_error("api", exc, path="/api/health")
            return Response('{"ok": false}', status_code=503, media_type="application/json")
        return {"ok": True}

    def auto_ai_categorize(session: Session, st: Statement) -> None:
        """Saran AI untuk transaksi yang belum terpetakan oleh rule/histori. Hanya jika AI diaktifkan di .env.
        Gagalnya AI tidak menggagalkan upload; kategori dibiarkan kosong dan bisa diisi di spreadsheet."""
        if not get_settings().ai_suggestions_enabled:
            return
        ids = [t.id for t in st.transactions if t.review_status == ReviewStatus.UNCATEGORIZED]
        if not ids:
            return
        try:
            category_service.run_ai(session, ai_client_dep(), ids)
        except (ai_suggest.AISuggestionError, HTTPException) as exc:
            record_error("ai", exc)
        except Exception as exc:  # jangan sampai upload gagal karena layanan AI
            record_error("ai", exc)

    @app.post("/api/statements", dependencies=auth)
    async def upload(file: UploadFile = File(...), replace: bool = Form(False),
                     session: Session = Depends(get_session)):
        data = await file.read()
        try:
            st = ingest_pdf(session, file.filename or "statement.pdf", data, replace=replace)
        except UploadError as exc:
            detail = {"message": str(exc)}
            existing = getattr(exc, "existing", None)
            if existing is not None:
                detail["existing_id"] = existing.id
            raise HTTPException(exc.status_code, detail) from exc
        auto_ai_categorize(session, st)
        return statement_detail(load(session, st.id))

    @app.get("/api/statements", dependencies=auth)
    def list_statements(session: Session = Depends(get_session)):
        rows = session.scalars(
            select(Statement).options(selectinload(Statement.transactions), selectinload(Statement.checks))
            .order_by(Statement.uploaded_at.desc())
        ).all()
        return [statement_summary(s) for s in rows]

    @app.get("/api/statements/{statement_id}", dependencies=auth)
    def get_statement(statement_id: int, session: Session = Depends(get_session)):
        return statement_detail(load(session, statement_id))

    @app.post("/api/statements/{statement_id}/checks/{check_id}/accept", dependencies=auth)
    def accept(statement_id: int, check_id: int, body: AcceptBody, session: Session = Depends(get_session)):
        st = load(session, statement_id)
        try:
            accept_exception(session, st, check_id, body.note)
        except UploadError as exc:
            raise HTTPException(400, str(exc)) from exc
        return statement_detail(load(session, statement_id))

    @app.delete("/api/statements/{statement_id}", dependencies=auth)
    def remove(statement_id: int, session: Session = Depends(get_session)):
        delete_statement(session, load(session, statement_id))
        return {"deleted": statement_id}

    @app.get("/api/dashboard", dependencies=auth)
    def dashboard(session: Session = Depends(get_session)):
        by_status = dict(session.execute(select(Statement.status, func.count()).group_by(Statement.status)).all())
        latest = session.scalars(
            select(Statement).where(Statement.statement_key.is_not(None))
            .options(selectinload(Statement.transactions), selectinload(Statement.checks))
            .order_by(Statement.period_start.desc())
        ).all()
        accounts: dict[str, dict] = {}
        for st in latest:
            accounts.setdefault(st.account_number, statement_summary(st))  # statement terbaru per rekening
        attention = [statement_summary(s) for s in latest if s.status == StatementStatus.REQUIRES_REVIEW]
        return {
            "statements_total": sum(by_status.values()),
            "by_status": by_status,
            "transactions_total": session.scalar(select(func.count()).select_from(Transaction)),
            "categorization": dict(session.execute(
                select(Transaction.review_status, func.count()).group_by(Transaction.review_status)).all()),
            **_dashboard_totals(session, latest),
            "accounts": list(accounts.values()),
            "requires_review": attention,
            "google_connected": google_auth.is_connected(session),
            "spreadsheet_url": google_auth.get_setting(session, "spreadsheet_url"),
        }

    # ---------- Kategori & rule ----------
    def _cat(session: Session, cid: int) -> Category:
        c = session.get(Category, cid)
        if c is None:
            raise HTTPException(404, "Kategori tidak ditemukan.")
        return c

    def _rule(session: Session, rid: int) -> ClassificationRule:
        r = session.get(ClassificationRule, rid)
        if r is None:
            raise HTTPException(404, "Rule tidak ditemukan.")
        return r

    @app.get("/api/categories", dependencies=auth)
    def list_categories(session: Session = Depends(get_session)):
        usage = dict(session.execute(
            select(Transaction.category_id, func.count()).where(Transaction.category_id.is_not(None))
            .group_by(Transaction.category_id)).all())
        cats = session.scalars(select(Category)).all()
        ordered = sorted(cats, key=lambda c: (c.parent.name if c.parent else c.name, c.parent_id is not None, c.name))
        return [category_json(c, usage.get(c.id, 0)) for c in ordered]

    @app.post("/api/categories", dependencies=auth)
    def create_category(body: CategoryBody, session: Session = Depends(get_session)):
        try:
            return category_json(category_service.create_category(session, body.name, body.parent_id, body.direction))
        except CategoryError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.patch("/api/categories/{cid}", dependencies=auth)
    def patch_category(cid: int, body: CategoryPatch, session: Session = Depends(get_session)):
        try:
            return category_json(category_service.update_category(
                session, _cat(session, cid), name=body.name, direction=body.direction, active=body.active))
        except CategoryError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/rules", dependencies=auth)
    def list_rules(session: Session = Depends(get_session)):
        rows = session.scalars(select(ClassificationRule).order_by(ClassificationRule.priority, ClassificationRule.id))
        return [rule_json(r) for r in rows]

    @app.post("/api/rules", dependencies=auth)
    def create_rule(body: RuleBody, session: Session = Depends(get_session)):
        try:
            return rule_json(category_service.create_rule(session, **body.model_dump()))
        except CategoryError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.patch("/api/rules/{rid}", dependencies=auth)
    def patch_rule(rid: int, body: RulePatch, session: Session = Depends(get_session)):
        try:
            return rule_json(category_service.update_rule(session, _rule(session, rid), **body.model_dump()))
        except CategoryError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/rules/{rid}", dependencies=auth)
    def delete_rule(rid: int, session: Session = Depends(get_session)):
        category_service.delete_rule(session, _rule(session, rid))
        return {"deleted": rid}

    @app.post("/api/rules/test", dependencies=auth)
    def test_rule(body: RuleTestBody, session: Session = Depends(get_session)):
        try:
            return category_service.test_rule(session, body.pattern, body.match_type, body.direction)
        except CategoryError as exc:
            raise HTTPException(400, str(exc)) from exc

    # ---------- Review kategori transaksi ----------
    @app.get("/api/transactions", dependencies=auth)
    def list_transactions(review_status: str | None = None, statement_id: int | None = None,
                          session: Session = Depends(get_session)):
        q = select(Transaction, Statement.account_number).join(Statement)
        if review_status:
            q = q.where(Transaction.review_status.in_(review_status.split(",")))
        if statement_id:
            q = q.where(Transaction.statement_id == statement_id)
        rows = session.execute(q.order_by(Transaction.tx_date, Transaction.id).limit(1000)).all()
        return [{
            "id": t.id, "statement_id": t.statement_id, "account_number": acct, "date": t.tx_date,
            "description": t.description, "amount": _m(t.amount), "flag": t.flag, **tx_category(t),
        } for t, acct in rows]

    def _tx(session: Session, tx_id: str) -> Transaction:
        t = session.get(Transaction, tx_id)
        if t is None:
            raise HTTPException(404, "Transaksi tidak ditemukan.")
        return t

    @app.post("/api/transactions/{tx_id}/category", dependencies=auth)
    def set_category(tx_id: str, body: SetCategoryBody, session: Session = Depends(get_session)):
        tx = _tx(session, tx_id)
        try:
            result = category_service.approve(session, tx, body.category_id)
        except CategoryError as exc:
            raise HTTPException(400, str(exc)) from exc
        session.refresh(tx)
        return {"transaction": {"id": tx.id, **tx_category(tx)}, **result}

    @app.post("/api/transactions/approve-suggestions", dependencies=auth)
    def approve_suggestions(body: IdsBody, session: Session = Depends(get_session)):
        return {"approved": category_service.approve_suggestions(session, body.ids)}

    @app.post("/api/categorize/rerun", dependencies=auth)
    def rerun(session: Session = Depends(get_session)):
        return category_service.recategorize(session)

    @app.get("/api/ai/status", dependencies=auth)
    def ai_status():
        s = get_settings()
        return {"enabled": s.ai_suggestions_enabled, "model": s.ai_model,
                "sends": ["keterangan transaksi", "arah DB/CR", "daftar kategori"]}

    @app.post("/api/ai/suggest", dependencies=auth)
    def ai_suggest_endpoint(body: IdsBody, session: Session = Depends(get_session),
                            client: ai_suggest.AIClient = Depends(ai_client_dep)):
        try:
            return category_service.run_ai(session, client, body.ids or None)
        except ai_suggest.AISuggestionError as exc:
            record_error("ai", exc)
            raise HTTPException(502, redact(exc)) from exc

    # ---------- Google Sheets ----------
    @app.get("/api/google/status", dependencies=auth)
    def google_status(session: Session = Depends(get_session)):
        s = get_settings()
        return {
            "configured": bool(s.google_client_id and s.google_client_secret and s.app_secret_key),
            "connected": google_auth.is_connected(session),
            "spreadsheet_url": google_auth.get_setting(session, "spreadsheet_url"),
        }

    @app.post("/api/google/start", dependencies=auth)
    def google_start(session: Session = Depends(get_session)):
        try:
            return {"auth_url": google_auth.start_authorization(session)}
        except google_auth.GoogleNotConfigured as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/google/callback")
    def google_callback(state: str = "", code: str = "", error: str = "",
                        session: Session = Depends(get_session)):
        # Dipanggil oleh browser setelah persetujuan Google; dilindungi oleh parameter state.
        target = f"{get_settings().frontend_url}/settings"
        if error or not code:
            return RedirectResponse(f"{target}?google=denied")
        try:
            google_auth.finish_authorization(session, state, code)
        except Exception as exc:
            record_error("google", exc, path="/api/google/callback")
            return RedirectResponse(f"{target}?google=failed")
        return RedirectResponse(f"{target}?google=connected")

    @app.get("/api/google/spreadsheet", dependencies=auth)
    def google_spreadsheet(session: Session = Depends(get_session),
                           backend: SheetsBackend = Depends(sheets_backend_dep)):
        return export_service.target_info(session, backend)

    @app.post("/api/google/spreadsheet", dependencies=auth)
    def google_select_spreadsheet(body: SpreadsheetBody, session: Session = Depends(get_session),
                                  backend: SheetsBackend = Depends(sheets_backend_dep)):
        try:
            export_service.select_spreadsheet(session, backend, body.spreadsheet)
        except export_service.TargetError as exc:
            raise HTTPException(400, str(exc)) from exc
        return export_service.target_info(session, backend)

    @app.post("/api/google/spreadsheet/new", dependencies=auth)
    def google_new_spreadsheet(session: Session = Depends(get_session)):
        export_service.use_new_spreadsheet(session)
        return export_service.target_info(session, None)

    @app.get("/api/google/picker", dependencies=auth)
    def google_picker(session: Session = Depends(get_session)):
        """Konfigurasi Google Picker. Access token (scope drive.file, berlaku ±1 jam) diberikan ke browser
        hanya untuk membuka Picker; dengan memilih file di Picker, aplikasi mendapat izin ke file itu."""
        s = get_settings()
        if not (s.google_picker_api_key and s.google_project_number):
            return {"enabled": False}
        try:
            creds = google_auth.get_credentials(session)
        except (google_auth.GoogleNotConnected, google_auth.GoogleNotConfigured) as exc:
            raise HTTPException(409, str(exc)) from exc
        audit(session, "google", "picker", "token_issued")
        session.commit()
        return {"enabled": True, "api_key": s.google_picker_api_key, "app_id": s.google_project_number,
                "access_token": creds.token}

    @app.post("/api/google/disconnect", dependencies=auth)
    def google_disconnect(session: Session = Depends(get_session)):
        google_auth.disconnect(session)
        return {"connected": False}

    # ---------- Ekspor ----------
    @app.get("/api/export/preview", dependencies=auth)
    def export_preview(session: Session = Depends(get_session)):
        return export_service.preview(session)

    @app.post("/api/export", dependencies=auth)
    def export(body: ExportBody, session: Session = Depends(get_session),
               backend: SheetsBackend = Depends(sheets_backend_dep)):
        try:
            batch = export_service.run_export(session, backend, force=body.force,
                                              confirm_overwrite=body.confirm_overwrite)
        except export_service.NothingToExport as exc:
            raise HTTPException(409, str(exc)) from exc
        except export_service.OverwriteConflict as exc:
            raise HTTPException(409, {"code": "overwrite_conflict", "message": str(exc),
                                      "conflicts": exc.titles}) from exc
        except export_service.TargetError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, redact(f"Ekspor gagal dan dapat dicoba ulang: {exc}")) from exc
        return _batch(batch) | {"spreadsheet_url": google_auth.get_setting(session, "spreadsheet_url")}

    @app.get("/api/export/mapping", dependencies=auth)
    def get_mapping(session: Session = Depends(get_session)):
        return {"config": sheet_mapping.load(session), "default": sheet_mapping.default_mapping(),
                "catalog": sheet_mapping.catalog()}

    @app.put("/api/export/mapping", dependencies=auth)
    def put_mapping(body: dict, session: Session = Depends(get_session)):
        try:
            return {"config": sheet_mapping.save(session, body)}
        except sheet_mapping.MappingError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/export/mapping", dependencies=auth)
    def reset_mapping(session: Session = Depends(get_session)):
        return {"config": sheet_mapping.reset(session)}

    @app.get("/api/export/target", dependencies=auth)
    def export_target(session: Session = Depends(get_session)):
        # Tanpa memanggil Google: worksheet yang direncanakan dan spreadsheet tersimpan.
        return export_service.target_info(session, None)

    @app.get("/api/export/batches", dependencies=auth)
    def export_batches(session: Session = Depends(get_session)):
        rows = session.scalars(select(ExportBatch).order_by(ExportBatch.started_at.desc()).limit(50)).all()
        return [_batch(b) for b in rows]

    # ---------- File sumber ----------
    @app.get("/api/statements/{statement_id}/file", dependencies=auth)
    def statement_file(statement_id: int, session: Session = Depends(get_session)):
        st = session.get(Statement, statement_id)
        if st is None:
            raise HTTPException(404, "Statement tidak ditemukan.")
        try:
            data = file_store.load(st.file_path, st.file_encrypted)
        except file_store.FileUnavailable as exc:
            raise HTTPException(410, str(exc)) from exc
        audit(session, "statement", st.id, "file_downloaded")
        session.commit()
        safe = "".join(ch for ch in st.file_name if ch.isalnum() or ch in "._- ")[:120] or "statement.pdf"
        return Response(data, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{safe}"'})

    # ---------- Audit log ----------
    @app.get("/api/audit", dependencies=auth)
    def audit_log(entity_type: str | None = None, entity_id: str | None = None, action: str | None = None,
                  before_id: int | None = None, limit: int = 100, session: Session = Depends(get_session)):
        q = select(AuditLog)
        if entity_type:
            q = q.where(AuditLog.entity_type == entity_type)
        if entity_id:
            q = q.where(AuditLog.entity_id == entity_id)
        if action:
            q = q.where(AuditLog.action == action)
        if before_id:
            q = q.where(AuditLog.id < before_id)
        rows = session.scalars(q.order_by(AuditLog.id.desc()).limit(max(1, min(limit, 500)))).all()

        def val(v):
            if v is None:
                return None
            try:
                return json.loads(v)
            except ValueError:
                return v
        return {
            "entity_types": [r for (r,) in session.execute(select(AuditLog.entity_type).distinct())],
            "items": [{"id": r.id, "created_at": r.created_at, "actor": r.actor, "entity_type": r.entity_type,
                       "entity_id": r.entity_id, "action": r.action, "old": val(r.old_value),
                       "new": val(r.new_value)} for r in rows],
        }

    # ---------- Monitoring ----------
    @app.get("/api/monitoring", dependencies=auth)
    def monitoring(session: Session = Depends(get_session)):
        s = get_settings()
        now = datetime.now(timezone.utc)
        checks = []

        def check(key, label, ok, detail, level="error"):
            checks.append({"key": key, "label": label, "ok": bool(ok), "detail": detail, "level": level})

        try:
            session.execute(select(1))
            check("database", "Database", True, s.database_url.split("://", 1)[0])
        except Exception as exc:  # pragma: no cover
            check("database", "Database", False, redact(exc))
        try:
            from pathlib import Path
            d = Path(s.storage_dir)
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".write-test"
            probe.write_bytes(b"ok")
            probe.unlink()
            check("storage", "Penyimpanan file", True, "dapat ditulis")
        except Exception as exc:
            check("storage", "Penyimpanan file", False, redact(exc))
        check("encryption", "Enkripsi PDF tersimpan", file_store.encryption_enabled(),
              "aktif (Fernet)" if file_store.encryption_enabled() else "APP_SECRET_KEY kosong: PDF disimpan tanpa enkripsi",
              "warning")
        check("auth", "Login", s.auth_mode == "supabase",
              f"Supabase Auth{' + daftar email' if s.allowed_email_set else ' (semua akun proyek)'}"
              if s.auth_mode == "supabase" else "AUTH_MODE=none: hanya aman di komputer sendiri", "warning")
        check("https", "Frontend HTTPS", s.frontend_url.startswith("https://") or "localhost" in s.frontend_url
              or "127.0.0.1" in s.frontend_url, s.frontend_url, "warning")
        g_cfg = bool(s.google_client_id and s.google_client_secret and s.app_secret_key)
        g_con = google_auth.is_connected(session)
        check("google", "Google Sheets", g_cfg and g_con,
              "terhubung" if g_con else ("belum terhubung" if g_cfg else "belum dikonfigurasi"), "warning")
        days = retention.get_days(session)
        check("retention", "Kebijakan retensi PDF", days is not None,
              f"PDF dihapus {days} hari setelah ekspor" if days is not None else "PDF disimpan tanpa batas waktu",
              "warning")

        day_ago = now - timedelta(days=1)
        month_ago = now - timedelta(days=30)
        errors = session.scalars(select(ErrorEvent).order_by(ErrorEvent.id.desc()).limit(50)).all()
        return {
            "checks": checks,
            "counts": {
                "errors_24h": session.scalar(select(func.count()).select_from(ErrorEvent)
                                             .where(ErrorEvent.created_at >= day_ago)),
                "errors_30d": session.scalar(select(func.count()).select_from(ErrorEvent)
                                             .where(ErrorEvent.created_at >= month_ago)),
                "failed_statements": session.scalar(select(func.count()).select_from(Statement)
                                                    .where(Statement.status == StatementStatus.FAILED)),
                "failed_exports_30d": session.scalar(select(func.count()).select_from(ExportBatch).where(
                    ExportBatch.status == "failed", ExportBatch.started_at >= month_ago)),
                "running_exports": session.scalar(select(func.count()).select_from(ExportBatch)
                                                  .where(ExportBatch.status == "running")),
            },
            "failed_statements": [statement_summary(st) for st in session.scalars(
                select(Statement).where(Statement.status == StatementStatus.FAILED)
                .order_by(Statement.uploaded_at.desc()).limit(20))],
            "errors": [{"id": e.id, "created_at": e.created_at, "source": e.source, "request_id": e.request_id,
                        "method": e.method, "path": e.path, "error_type": e.error_type, "message": e.message,
                        "entity": e.entity} for e in errors],
        }

    # ---------- Retensi ----------
    @app.get("/api/retention", dependencies=auth)
    def retention_status(session: Session = Depends(get_session)):
        return retention.run(session, dry_run=True)

    @app.put("/api/retention", dependencies=auth)
    def retention_set(body: RetentionBody, session: Session = Depends(get_session)):
        try:
            retention.set_days(session, body.days)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return retention.run(session, dry_run=True)

    @app.post("/api/retention/run", dependencies=auth)
    def retention_run(session: Session = Depends(get_session)):
        return retention.run(session)

    return app


def _dashboard_totals(session: Session, statements: list[Statement]) -> dict:
    """Total mutasi dan ringkasan per kategori (hanya kategori final) dari statement yang terbaca."""
    total_db = total_cr = Decimal("0")
    by_cat: dict[str, dict] = {}
    for st in statements:
        for t in st.transactions:
            if t.flag == "DB":
                total_db += t.amount
            else:
                total_cr += t.amount
            final = t.category is not None and t.review_status in ReviewStatus.FINAL
            label = t.category.label if final else "Uncategorized"
            row = by_cat.setdefault(label, {"label": label, "debit": Decimal("0"), "credit": Decimal("0"), "count": 0})
            row["debit" if t.flag == "DB" else "credit"] += t.amount
            row["count"] += 1
    rows = sorted(by_cat.values(), key=lambda r: (r["label"] == "Uncategorized", -(r["debit"] + r["credit"])))
    return {
        "total_debit": _m(total_db), "total_credit": _m(total_cr),
        "by_category": [{**r, "debit": _m(r["debit"]), "credit": _m(r["credit"])} for r in rows],
    }


def _batch(b: ExportBatch) -> dict:
    return {
        "id": b.id, "status": b.status, "spreadsheet_id": b.spreadsheet_id, "rows_written": b.rows_written,
        "error": b.error, "started_at": b.started_at, "finished_at": b.finished_at,
        "idempotency_key": b.idempotency_key,
    }


app = create_app()
