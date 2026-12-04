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
from app import ai_suggest, category_service
from app.category_service import CategoryError
from app.models import (
    Category, ClassificationRule, ExportBatch, ReviewStatus, Statement, StatementStatus, Transaction,
)
from app.services import UploadError, accept_exception, delete_statement, ingest_pdf, selisih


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
            "categorization": dict(session.execute(
                select(Transaction.review_status, func.count()).group_by(Transaction.review_status)).all()),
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
            raise HTTPException(502, str(exc)) from exc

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
