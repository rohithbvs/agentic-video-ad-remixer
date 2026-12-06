import uuid
from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker
from app.config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Asset(Base):
    __tablename__ = "assets"

    asset_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False)
    visual_tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)
    dominant_tone: Mapped[str] = mapped_column(String(32), nullable=False)  # 'bright' or 'dark'
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(Base):
    __tablename__ = "jobs"

    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    request_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    selected_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    quality_warning: Mapped[bool] = mapped_column(Boolean, default=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    variants: Mapped[list["Variant"]] = relationship(
        "Variant", back_populates="job", order_by="Variant.version"
    )


class Variant(Base):
    __tablename__ = "variants"
    __table_args__ = (UniqueConstraint("job_id", "version", name="uq_job_version"),)

    variant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jobs.job_id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    edl_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    llm_model: Mapped[str] = mapped_column(String(64), nullable=False)
    render_object_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    keyframe_keys: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    critic_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    critic_passed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    critic_feedback: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped["Job"] = relationship("Job", back_populates="variants")


engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    # Additive column for existing DBs (create_all does not alter tables).
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE assets ADD COLUMN IF NOT EXISTS description TEXT"))


def claim_job_transition(
    db: Session, job_id: uuid.UUID, allowed_from: list[str], target_status: str
) -> bool:
    """Atomic Compare-And-Swap state guard for at-least-once Kafka consumers."""
    stmt = (
        update(Job)
        .where(Job.job_id == job_id, Job.status.in_(allowed_from))
        .values(status=target_status, updated_at=utcnow())
    )
    res = db.execute(stmt)
    db.commit()
    return res.rowcount == 1
