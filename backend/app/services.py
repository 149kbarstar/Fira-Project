"""Alur ingest statement dan aturan status."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import file_store
from app.config import get_settings
from app.models import AuditLog, Statement, StatementStatus, Transaction, ValidationResult
from app.parsers.bca_giro import StatementFormatError, parse_statement
from app.reconcile import ERROR, reconcile
from app.security import current_actor, record_error


class UploadError(Exception):
    status_code = 400


class DuplicateUpload(UploadError):
    status_code = 409

    def __init__(self, existing: Statement):
        super().__init__(f"File ini sudah pernah diunggah ({existing.file_name}).")
        self.existing = existing


class PeriodConflict(UploadError):
    status_code = 409

    def __init__(self, existing: Statement):
        super().__init__(
            f"Statement rekening {existing.account_number} periode "
            f"{existing.period_start:%m/%Y} sudah ada (file {existing.file_name}). "
            "Unggah ulang dengan opsi 'ganti' jika ingin menggantinya."
        )
        self.existing = existing


def audit(session: Session, entity_type: str, entity_id: str | int, action: str,
          old: dict | None = None, new: dict | None = None) -> None:
    session.add(AuditLog(
        entity_type=entity_type, entity_id=str(entity_id), action=action,
        old_value=json.dumps(old, default=str) if old is not None else None,
        new_value=json.dumps(new, default=str) if new is not None else None,
        actor=current_actor.get(),
    ))


def _str(value) -> str | None:
    return None if value is None else str(value)


def refresh_status(statement: Statement) -> None:
    """Reconciled hanya jika semua cek wajib lulus atau exception-nya diterima eksplisit."""
    if statement.status == StatementStatus.FAILED:
        return
    open_issues = [c for c in statement.checks if not c.passed and c.severity == ERROR and not c.accepted]
    if open_issues:
        statement.status = StatementStatus.REQUIRES_REVIEW
    elif statement.status != StatementStatus.EXPORTED:
        statement.status = StatementStatus.RECONCILED


def ingest_pdf(session: Session, file_name: str, data: bytes, replace: bool = False) -> Statement:
    settings = get_settings()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise UploadError(f"Ukuran file melebihi {settings.max_upload_mb} MB.")
    if not data.startswith(b"%PDF-"):
        raise UploadError("File bukan PDF.")

    file_hash = hashlib.sha256(data).hexdigest()
    existing = session.scalar(select(Statement).where(Statement.file_hash == file_hash))
    if existing is not None:
        if existing.status != StatementStatus.FAILED:
            raise DuplicateUpload(existing)
        session.delete(existing)  # percobaan ulang file yang sebelumnya gagal
        session.flush()

    path, encrypted = file_store.save(file_hash, data)

    statement = Statement(
        file_name=file_name, file_hash=file_hash, file_path=str(path), file_encrypted=encrypted,
        status=StatementStatus.PROCESSING,
    )

    try:
        parsed = parse_statement(io.BytesIO(data))
    except Exception as exc:
        # PDF rusak/terpotong bisa memicu error apa pun dari pdfplumber; jangan jadi 500.
        if isinstance(exc, StatementFormatError):
            message = str(exc)
        else:
            message = "PDF tidak dapat dibaca (rusak, terpotong, atau terenkripsi)."
            record_error("ingest", exc, entity=f"file:{file_hash[:12]}")
        statement.status = StatementStatus.FAILED
        statement.error_message = message
        session.add(statement)
        session.flush()
        audit(session, "statement", statement.id, "ingest_failed", new={"file": file_name, "error": message})
        session.commit()
        return statement

    key = f"{parsed.account_number}-{parsed.period_start:%Y%m}"
    conflict = session.scalar(select(Statement).where(Statement.statement_key == key))
    if conflict is not None:
        if not replace:
            file_store.delete(str(path))  # file baru tidak disimpan jika ditolak
            raise PeriodConflict(conflict)
        audit(session, "statement", conflict.id, "replaced",
              old={"key": key, "file": conflict.file_name, "file_hash": conflict.file_hash},
              new={"file": file_name, "file_hash": file_hash})
        file_store.delete(conflict.file_path)
        session.delete(conflict)
        session.flush()

    result = reconcile(parsed)

    statement.statement_key = key
    statement.bank = parsed.bank
    statement.product = parsed.product
    statement.account_number = parsed.account_number
    statement.account_name = parsed.account_name
    statement.branch = parsed.branch
    statement.currency = parsed.currency
    statement.period_start = parsed.period_start
    statement.period_end = parsed.period_end
    statement.page_count = parsed.page_count
    statement.opening_balance = result.opening
    statement.closing_balance = parsed.summary.closing
    statement.total_credit = parsed.summary.credit
    statement.total_debit = parsed.summary.debit
    statement.credit_count = parsed.summary.credit_count
    statement.debit_count = parsed.summary.debit_count
    statement.computed_closing = result.computed_closing
    statement.status = StatementStatus.EXTRACTION_COMPLETED

    for tx, balance in zip(parsed.transactions, result.running_balances, strict=True):
        statement.transactions.append(Transaction(
            id=f"{key}-{tx.seq:03d}",
            seq=tx.seq,
            tx_date=tx.tx_date,
            description=tx.description,
            cbg=tx.cbg or None,
            amount=tx.amount,
            flag=tx.flag,
            printed_balance=tx.printed_balance,
            running_balance=balance,
            source_page=tx.source_page,
        ))
    for c in result.checks:
        statement.checks.append(ValidationResult(
            code=c.code, label=c.label, severity=c.severity, passed=c.passed,
            expected=_str(c.expected), actual=_str(c.actual), detail=c.detail or None,
            transaction_seq=c.transaction_seq,
        ))

    refresh_status(statement)
    session.add(statement)
    session.flush()

    from app import categorize  # impor lokal: categorize tidak bergantung pada services
    category_counts = categorize.apply(session, statement.transactions)

    audit(session, "statement", statement.id, "ingested", new={
        "key": key, "file": file_name, "transactions": len(parsed.transactions), "status": statement.status,
        "notes": parsed.notes, "categorization": category_counts,
    })
    session.commit()
    return statement


def accept_exception(session: Session, statement: Statement, check_id: int, note: str) -> ValidationResult:
    check = next((c for c in statement.checks if c.id == check_id), None)
    if check is None:
        raise UploadError("Exception tidak ditemukan.")
    if check.passed:
        raise UploadError("Pemeriksaan ini lulus; tidak ada yang perlu diterima.")
    if not note.strip():
        raise UploadError("Alasan penerimaan wajib diisi.")
    check.accepted = True
    check.accepted_at = datetime.now(timezone.utc)
    check.accept_note = note.strip()
    old_status = statement.status
    refresh_status(statement)
    audit(session, "validation_result", check.id, "exception_accepted",
          old={"status": old_status}, new={"code": check.code, "note": check.accept_note, "status": statement.status})
    session.commit()
    return check


def delete_statement(session: Session, statement: Statement) -> None:
    file_store.delete(statement.file_path)
    audit(session, "statement", statement.id, "deleted",
          old={"key": statement.statement_key, "file": statement.file_name})
    session.delete(statement)
    session.commit()


def selisih(statement: Statement) -> Decimal | None:
    if statement.computed_closing is None or statement.closing_balance is None:
        return None
    return statement.computed_closing - statement.closing_balance
