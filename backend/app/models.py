from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean, Date, DateTime, Float, ForeignKey, Integer, Numeric, String, Text, TypeDecorator, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Money(TypeDecorator):
    """NUMERIC(18,2) di Postgres; teks desimal di SQLite agar tidak ada pembulatan float."""

    impl = String(32)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Numeric(18, 2))
        return dialect.type_descriptor(String(32))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        value = Decimal(value).quantize(Decimal("0.01"))
        return value if dialect.name == "postgresql" else str(value)

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value).quantize(Decimal("0.01"))


class Base(DeclarativeBase):
    pass


class StatementStatus:
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    EXTRACTION_COMPLETED = "extraction_completed"
    REQUIRES_REVIEW = "requires_review"
    RECONCILED = "reconciled"
    EXPORTED = "exported"
    FAILED = "failed"

    EXPORTABLE = (RECONCILED, EXPORTED)


class ReviewStatus:
    AUTO_APPROVED = "auto_approved"  # aturan eksplisit / histori yang kuat
    APPROVED = "approved"            # dikonfirmasi atau dikoreksi pengguna
    NEEDS_REVIEW = "needs_review"    # ada saran, perlu konfirmasi
    UNCATEGORIZED = "uncategorized"  # tidak ada kecocokan memadai

    FINAL = (AUTO_APPROVED, APPROVED)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("parent_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"))
    # Arah yang wajar untuk kategori ini: DB / CR / ANY. Dipakai untuk menyaring saran.
    direction: Mapped[str] = mapped_column(String(3), default="ANY")
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    parent: Mapped[Category | None] = relationship(remote_side="Category.id", lazy="joined")

    @property
    def label(self) -> str:
        return f"{self.parent.name} › {self.name}" if self.parent else self.name


class ClassificationRule(Base):
    __tablename__ = "classification_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pattern: Mapped[str] = mapped_column(String(255))
    match_type: Mapped[str] = mapped_column(String(16))  # contains / starts_with / exact / regex
    direction: Mapped[str] = mapped_column(String(3), default="ANY")  # DB / CR / ANY
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    priority: Mapped[int] = mapped_column(Integer, default=100)  # kecil = diperiksa lebih dulu
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    category: Mapped[Category] = relationship(lazy="joined")


class Statement(Base):
    __tablename__ = "statements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Kunci bisnis: <no rekening>-<yyyymm>. Satu statement per rekening per periode.
    statement_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    bank: Mapped[str | None] = mapped_column(String(16))
    product: Mapped[str | None] = mapped_column(String(64))
    account_number: Mapped[str | None] = mapped_column(String(32), index=True)
    account_name: Mapped[str | None] = mapped_column(String(255))
    branch: Mapped[str | None] = mapped_column(String(64))
    currency: Mapped[str | None] = mapped_column(String(8))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)

    file_name: Mapped[str] = mapped_column(String(255))
    file_hash: Mapped[str] = mapped_column(String(64), unique=True)
    file_path: Mapped[str | None] = mapped_column(String(512))
    page_count: Mapped[int | None] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    opening_balance: Mapped[Decimal | None] = mapped_column(Money)
    closing_balance: Mapped[Decimal | None] = mapped_column(Money)
    total_credit: Mapped[Decimal | None] = mapped_column(Money)  # sesuai ringkasan bank
    total_debit: Mapped[Decimal | None] = mapped_column(Money)
    credit_count: Mapped[int | None] = mapped_column(Integer)
    debit_count: Mapped[int | None] = mapped_column(Integer)
    computed_closing: Mapped[Decimal | None] = mapped_column(Money)

    status: Mapped[str] = mapped_column(String(32), default=StatementStatus.UPLOADED)
    error_message: Mapped[str | None] = mapped_column(Text)
    last_exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Kebijakan retensi: PDF asli dihapus, data hasil ekstraksi tetap ada.
    file_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_encrypted: Mapped[bool | None] = mapped_column(Boolean)

    transactions: Mapped[list[Transaction]] = relationship(
        back_populates="statement", cascade="all, delete-orphan", order_by="Transaction.seq"
    )
    checks: Mapped[list[ValidationResult]] = relationship(
        back_populates="statement", cascade="all, delete-orphan", order_by="ValidationResult.id"
    )


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("statement_id", "seq"),)

    # Deterministik: <statement_key>-<urutan 3 digit>, mis. 1234567890-202509-001
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    statement_id: Mapped[int] = mapped_column(ForeignKey("statements.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    tx_date: Mapped[date] = mapped_column(Date)
    # Teks asli dari statement. Tidak pernah diubah setelah ekstraksi.
    description: Mapped[str] = mapped_column(Text)
    description_corrected: Mapped[str | None] = mapped_column(Text)
    cbg: Mapped[str | None] = mapped_column(String(16))
    amount: Mapped[Decimal] = mapped_column(Money)
    flag: Mapped[str] = mapped_column(String(2))  # "DB" / "CR"
    printed_balance: Mapped[Decimal | None] = mapped_column(Money)  # saldo yang dicetak bank, jika ada
    running_balance: Mapped[Decimal] = mapped_column(Money)  # saldo hasil hitung, selalu ada
    source_page: Mapped[int] = mapped_column(Integer)
    # ---- Kategorisasi (Fase 2) ----
    normalized_description: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    # rule / historical_exact / historical_similar / ai / manual
    classification_method: Mapped[str | None] = mapped_column(String(32))
    # Hanya untuk metode berbasis skor (historical_similar, ai). Bukan probabilitas akurasi.
    confidence_score: Mapped[float | None] = mapped_column(Float)
    matched_rule_id: Mapped[int | None] = mapped_column(Integer)
    classification_note: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(String(32), default=ReviewStatus.UNCATEGORIZED)

    category: Mapped[Category | None] = relationship(lazy="joined")

    statement: Mapped[Statement] = relationship(back_populates="transactions")

    @property
    def debit(self) -> Decimal | None:
        return self.amount if self.flag == "DB" else None

    @property
    def credit(self) -> Decimal | None:
        return self.amount if self.flag == "CR" else None


class ValidationResult(Base):
    __tablename__ = "validation_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    statement_id: Mapped[int] = mapped_column(ForeignKey("statements.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(255))
    severity: Mapped[str] = mapped_column(String(16))
    passed: Mapped[bool] = mapped_column(Boolean)
    expected: Mapped[str | None] = mapped_column(String(64))
    actual: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[str | None] = mapped_column(Text)
    transaction_seq: Mapped[int | None] = mapped_column(Integer)
    accepted: Mapped[bool] = mapped_column(Boolean, default=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accept_note: Mapped[str | None] = mapped_column(Text)

    statement: Mapped[Statement] = relationship(back_populates="checks")


class ExportBatch(Base):
    __tablename__ = "export_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128))
    statement_keys: Mapped[str] = mapped_column(Text)  # JSON list
    status: Mapped[str] = mapped_column(String(16))  # running / succeeded / failed
    rows_written: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(64))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(String(255))  # email/ID pengguna, "system", atau "local"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ErrorEvent(Base):
    """Kesalahan yang perlu dipantau. Pesan sudah disensor dari token/kredensial."""

    __tablename__ = "error_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    source: Mapped[str] = mapped_column(String(32))  # api / ingest / export / ai / retention
    request_id: Mapped[str | None] = mapped_column(String(64))
    method: Mapped[str | None] = mapped_column(String(8))
    path: Mapped[str | None] = mapped_column(String(255))
    error_type: Mapped[str] = mapped_column(String(128))
    message: Mapped[str] = mapped_column(Text)
    entity: Mapped[str | None] = mapped_column(String(80))


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    encrypted_token: Mapped[str] = mapped_column(Text)  # terenkripsi Fernet; tidak pernah di-log
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
