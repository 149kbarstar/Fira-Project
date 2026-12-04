"""API Fira – Personal Financial Reconciliation System (Fase 1).

Nominal uang dikirim sebagai string desimal ("1234567.89") agar tidak ada
pembulatan float di JSON.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import google_auth
from app.auth import require_user
from app.config import get_settings
from app.db import get_session
from app.export import service as export_service
from app.export.sheets import GoogleSheetsBackend, SheetsBackend
from app.models import ExportBatch, Statement, StatementStatus, Transaction
from app.services import UploadError, accept_exception, delete_statement, ingest_pdf, selisih


class AcceptBody(BaseModel):
    note: str


class ExportBody(BaseModel):
    force: bool = False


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


def create_app(sheets_backend_dep: Callable[..., SheetsBackend] = get_sheets_backend) -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Fira Reconciliation API", version="0.1.0")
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
    def health():
        return {"ok": True}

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
            "accounts": list(accounts.values()),
            "requires_review": attention,
            "google_connected": google_auth.is_connected(session),
            "spreadsheet_url": google_auth.get_setting(session, "spreadsheet_url"),
        }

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
        except Exception:
            return RedirectResponse(f"{target}?google=failed")
        return RedirectResponse(f"{target}?google=connected")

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
            batch = export_service.run_export(session, backend, force=body.force)
        except export_service.NothingToExport as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"Ekspor gagal dan dapat dicoba ulang: {exc}") from exc
        return _batch(batch) | {"spreadsheet_url": google_auth.get_setting(session, "spreadsheet_url")}

    @app.get("/api/export/batches", dependencies=auth)
    def export_batches(session: Session = Depends(get_session)):
        rows = session.scalars(select(ExportBatch).order_by(ExportBatch.started_at.desc()).limit(50)).all()
        return [_batch(b) for b in rows]

    return app


def _batch(b: ExportBatch) -> dict:
    return {
        "id": b.id, "status": b.status, "spreadsheet_id": b.spreadsheet_id, "rows_written": b.rows_written,
        "error": b.error, "started_at": b.started_at, "finished_at": b.finished_at,
        "idempotency_key": b.idempotency_key,
    }


app = create_app()
