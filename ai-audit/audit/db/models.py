"""Database schema.

Rules shared by the whole system:
* a missing value is NULL (unknown), never 0;
* money and quantities are stored as scaled integers, so sums are exact;
* every record points to its document, page and row;
* originals are referenced by SHA-256 and never changed.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTC(TypeDecorator):
    """Timezone-aware datetimes on every database."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(timezone.utc) if value is not None else None

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Scaled(TypeDecorator):
    """Decimal stored as an integer number of 10^-places units."""

    impl = BigInteger
    cache_ok = True

    def __init__(self, places: int = 2):
        super().__init__()
        self.places = places

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        q = Decimal(1).scaleb(-self.places)
        return int(Decimal(str(value)).quantize(q, ROUND_HALF_UP).scaleb(self.places))

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value).scaleb(-self.places)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTC, dict[str, Any]: JSON, list[Any]: JSON}


# ---------- access ----------
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    login: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="viewer")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime]


class Membership(Base):
    """Which businesses a non-admin user can open."""
    __tablename__ = "memberships"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)


class Secret(Base):
    __tablename__ = "secrets"
    name: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)


# ---------- business ----------
class Business(Base):
    __tablename__ = "businesses"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(40), default="other")
    currency: Mapped[str] = mapped_column(String(8), default="₸")
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    # thresholds, fixed/variable categories, source priority
    profile: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # {"data": bool, "images": bool, "by": login, "at": iso, "text_version": n}
    consent: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Connection(Base):
    """External system. Only read access exists: see connectors/transport.py."""
    __tablename__ = "connections"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    system: Mapped[str] = mapped_column(String(20))  # 1c | iiko | folder
    name: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str] = mapped_column(String(500))  # a folder: its path
    login: Mapped[str] = mapped_column(String(200), default="")
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="new")  # new | ok | error
    status_text: Mapped[str] = mapped_column(Text, default="")
    checked_at: Mapped[datetime | None]
    synced_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def secret_name(self) -> str:
        return f"connection:{self.id}"


class Plan(Base):
    """Automatic work of a connection: when to load, what came of it, what can be read, what was compared."""
    __tablename__ = "connection_plans"
    connection_id: Mapped[int] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True)
    every: Mapped[str] = mapped_column(String(8), default="")  # empty: off | hour | day | week
    at: Mapped[str] = mapped_column(String(5), default="04:00")  # by the clock of this computer
    months: Mapped[int] = mapped_column(default=3)  # this month and the ones before it: read again and audited each time
    audit: Mapped[bool] = mapped_column(Boolean, default=True)
    use_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    next_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(default=0)  # failed in a row
    run: Mapped[dict[str, Any]] = mapped_column(default=dict)  # documents of the last load that are still being processed
    last: Mapped[dict[str, Any]] = mapped_column(default=dict)  # the result shown to the owner
    access: Mapped[dict[str, Any]] = mapped_column(default=dict)  # last check of every section
    control: Mapped[dict[str, Any]] = mapped_column(default=dict)  # totals typed in from the reports of the client's system
    seen: Mapped[dict[str, Any]] = mapped_column(default=dict)  # files of a folder: time and size


# ---------- documents ----------
class Journal(Base):
    """Several photographed pages of one paper journal."""
    __tablename__ = "journals"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30), default="mixed")
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    year_hint: Mapped[int | None]
    hint: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("business_id", "sha256", name="uq_document_hash"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    journal_id: Mapped[int | None] = mapped_column(ForeignKey("journals.id", ondelete="SET NULL"))
    connection_id: Mapped[int | None] = mapped_column(ForeignKey("connections.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(300))
    fmt: Mapped[str] = mapped_column(String(10))  # jpg png pdf xlsx xls csv docx json xml
    doc_type: Mapped[str] = mapped_column(String(30), default="unknown")
    source: Mapped[str] = mapped_column(String(20), default="file")  # paper iiko 1c bank pos file
    branch: Mapped[str | None] = mapped_column(String(120))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int]
    stored_as: Mapped[str] = mapped_column(String(100))
    # uploaded queued processing done review waiting_ai error rejected
    status: Mapped[str] = mapped_column(String(20), default="uploaded", index=True)
    stage: Mapped[str] = mapped_column(String(40), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    problems: Mapped[list[Any]] = mapped_column(default=list)  # recognition problems and warnings
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)  # sheets, column mapping, similar pages
    rotation: Mapped[int] = mapped_column(default=0)
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    record_count: Mapped[int] = mapped_column(default=0)
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    uploaded_by: Mapped[str] = mapped_column(String(120), default="")
    uploaded_at: Mapped[datetime] = mapped_column(default=utcnow)
    processed_at: Mapped[datetime | None]
    pages: Mapped[list[Page]] = relationship(back_populates="document", cascade="all, delete-orphan",
                                             order_by="Page.number")


class Page(Base):
    __tablename__ = "pages"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    number: Mapped[int]
    label: Mapped[str] = mapped_column(String(200), default="")  # sheet name or page number on paper
    image: Mapped[str | None] = mapped_column(String(120))  # rendered copy in derived/
    transcription: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="new")  # new done review error
    document: Mapped[Document] = relationship(back_populates="pages")


class Record(Base):
    __tablename__ = "records"
    __table_args__ = (Index("ix_records_biz_kind_date", "business_id", "kind", "date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_id: Mapped[int | None] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    row: Mapped[int] = mapped_column(default=0)  # row in the sheet / line on the page
    source: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))
    date: Mapped[date | None] = mapped_column(Date)
    date_raw: Mapped[str] = mapped_column(String(80), default="")
    time: Mapped[str | None] = mapped_column(String(8))
    amount: Mapped[Decimal | None] = mapped_column(Scaled(2))
    amount_raw: Mapped[str] = mapped_column(String(80), default="")
    qty: Mapped[Decimal | None] = mapped_column(Scaled(4))
    unit: Mapped[str | None] = mapped_column(String(20))
    price: Mapped[Decimal | None] = mapped_column(Scaled(4))
    cost: Mapped[Decimal | None] = mapped_column(Scaled(2))  # cost of goods sold for a sale row
    item: Mapped[str | None] = mapped_column(String(300))
    parent_item: Mapped[str | None] = mapped_column(String(300))  # dish of a recipe line
    category: Mapped[str | None] = mapped_column(String(60))
    counterparty: Mapped[str | None] = mapped_column(String(300))
    employee: Mapped[str | None] = mapped_column(String(200))
    branch: Mapped[str | None] = mapped_column(String(120))
    doc_number: Mapped[str | None] = mapped_column(String(80))
    payment: Mapped[str | None] = mapped_column(String(20))  # cash card transfer
    guests: Mapped[int | None]
    due_date: Mapped[date | None] = mapped_column(Date)
    total_scope: Mapped[str | None] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text, default="")
    uncertain: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float | None] = mapped_column(Float)
    flags: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(12), default="confirmed", index=True)  # recognized review confirmed rejected
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class RecordChange(Base):
    __tablename__ = "record_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("records.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(40))
    old: Mapped[str | None] = mapped_column(Text)
    new: Mapped[str | None] = mapped_column(Text)
    user: Mapped[str] = mapped_column(String(120))
    at: Mapped[datetime] = mapped_column(default=utcnow)


# ---------- audit ----------
class Audit(Base):
    __tablename__ = "audits"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    branches: Mapped[list[Any]] = mapped_column(default=list)
    sources: Mapped[list[Any]] = mapped_column(default=list)
    include_unconfirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    use_ai: Mapped[bool] = mapped_column(Boolean, default=True)
    # pending running paused done stopped error
    status: Mapped[str] = mapped_column(String(20), default="pending")
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    active_ms: Mapped[int] = mapped_column(default=0)  # running time without pauses
    resumed_at: Mapped[datetime | None]


class AgentTask(Base):
    __tablename__ = "agent_tasks"
    __table_args__ = (UniqueConstraint("audit_id", "key", name="uq_task_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(40))
    agent: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(300))
    phase: Mapped[int] = mapped_column(default=1)  # 1..5: stages of the 60-minute scenario
    depends_on: Mapped[list[Any]] = mapped_column(default=list)
    # pending running done error review paused stopped
    status: Mapped[str] = mapped_column(String(20), default="pending")
    step: Mapped[str] = mapped_column(String(300), default="")
    attempts: Mapped[int] = mapped_column(default=0)
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    records_done: Mapped[int] = mapped_column(default=0)
    documents: Mapped[list[Any]] = mapped_column(default=list)
    findings_count: Mapped[int] = mapped_column(default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class Finding(Base):
    __tablename__ = "findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), index=True)
    task_key: Mapped[str] = mapped_column(String(40))
    agent: Mapped[str] = mapped_column(String(30))
    number: Mapped[str] = mapped_column(String(30))
    rule: Mapped[str] = mapped_column(String(20))
    origin: Mapped[str] = mapped_column(String(10), default="engine")  # engine | claude
    category: Mapped[str] = mapped_column(String(20))  # confirmed_loss deviation suspicious
    title: Mapped[str] = mapped_column(String(400))
    problem: Mapped[str] = mapped_column(Text)
    date: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(Scaled(2))
    formula: Mapped[str] = mapped_column(Text, default="")
    calc: Mapped[dict[str, Any]] = mapped_column(default=dict)
    records: Mapped[list[Any]] = mapped_column(default=list)  # record ids: the evidence
    documents: Mapped[list[Any]] = mapped_column(default=list)
    risk: Mapped[str] = mapped_column(String(10), default="mid")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    alternatives: Mapped[list[Any]] = mapped_column(default=list)
    checks: Mapped[list[Any]] = mapped_column(default=list)  # what a person has to verify
    ai_comment: Mapped[str] = mapped_column(Text, default="")
    qc: Mapped[str] = mapped_column(String(20), default="pending")  # pending passed failed needs_human
    qc_note: Mapped[str] = mapped_column(Text, default="")
    decision: Mapped[str] = mapped_column(String(20), default="open")  # open confirmed dismissed
    decision_note: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Recommendation(Base):
    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), index=True)
    rule: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    problem: Mapped[str] = mapped_column(Text)
    cause: Mapped[str] = mapped_column(Text, default="")
    solution: Mapped[str] = mapped_column(Text)
    saving_kind: Mapped[str] = mapped_column(String(12), default="forecast")  # confirmed | forecast
    saving_month: Mapped[Decimal | None] = mapped_column(Scaled(2))
    profit_month: Mapped[Decimal | None] = mapped_column(Scaled(2))
    once: Mapped[Decimal | None] = mapped_column(Scaled(2))  # one-off effect: money returned or released
    formula: Mapped[str] = mapped_column(Text, default="")
    days: Mapped[int | None]
    cost: Mapped[Decimal | None] = mapped_column(Scaled(2))  # NULL: must be estimated by the owner
    priority: Mapped[int] = mapped_column(default=2)
    records: Mapped[list[Any]] = mapped_column(default=list)
    documents: Mapped[list[Any]] = mapped_column(default=list)
    finding_ids: Mapped[list[Any]] = mapped_column(default=list)
    details: Mapped[list[Any]] = mapped_column(default=list)
    ai_comment: Mapped[str] = mapped_column(Text, default="")


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# ---------- operations ----------
class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int | None] = mapped_column(index=True)
    audit_id: Mapped[int | None] = mapped_column(index=True)
    document_id: Mapped[int | None]
    agent: Mapped[str | None] = mapped_column(String(30))
    type: Mapped[str] = mapped_column(String(40))
    level: Mapped[str] = mapped_column(String(10), default="info")
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    at: Mapped[datetime] = mapped_column(default=utcnow)


class Job(Base):
    """Persistent queue: survives a restart."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    ref: Mapped[int]
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued running done error
    attempts: Mapped[int] = mapped_column(default=0)
    not_before: Mapped[datetime] = mapped_column(default=utcnow)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]


class ApiCall(Base):
    __tablename__ = "api_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    purpose: Mapped[str] = mapped_column(String(60))
    agent: Mapped[str | None] = mapped_column(String(30))
    business_id: Mapped[int | None]
    audit_id: Mapped[int | None] = mapped_column(index=True)
    document_id: Mapped[int | None]
    model: Mapped[str] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cache_read_tokens: Mapped[int] = mapped_column(default=0)
    cache_write_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Scaled(6), default=Decimal(0))
    ms: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20))  # ok | error | blocked | cached
    stop_reason: Mapped[str | None] = mapped_column(String(40))
    request_id: Mapped[str | None] = mapped_column(String(80))
    error: Mapped[str] = mapped_column(Text, default="")


class AiCache(Base):
    """Answers for identical inputs: repeating a check does not pay twice."""
    __tablename__ = "ai_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ActionLog(Base):
    """Who did what: uploads, edits, settings, exports."""
    __tablename__ = "action_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    user: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(60))
    business_id: Mapped[int | None]
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
