from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.sql import func

Base = declarative_base()


class TimestampMixin:
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Institution(TimestampMixin, Base):
    __tablename__ = "institutions"
    __table_args__ = (
        Index("ix_institutions_category", "category"),
        Index("ix_institutions_active_priority", "active", "crawl_priority"),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, index=True)
    category = Column(String(100), nullable=False)
    institution_type = Column(String(100), nullable=False, index=True)
    domain = Column(String(512), nullable=False, unique=True, index=True)
    homepage_url = Column(Text, nullable=False)
    country = Column(String(8), nullable=False, default="IN", index=True)
    active = Column(Boolean, nullable=False, default=True, index=True)
    crawl_priority = Column(Integer, nullable=False, default=100)
    config = Column(JSON, nullable=True)

    documents = relationship("Document", back_populates="institution")
    crawl_jobs = relationship("CrawlJob", back_populates="institution")


class Document(TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_institution_type", "institution_id", "document_type"),
        Index("ix_documents_product_type", "product_type"),
        Index("ix_documents_status", "status"),
        UniqueConstraint("normalized_url", name="uq_documents_normalized_url"),
    )

    id = Column(Integer, primary_key=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    url = Column(Text, nullable=False, unique=True)
    normalized_url = Column(Text, nullable=False)
    source_url = Column(Text, nullable=True)
    source_page_url = Column(Text, nullable=True)
    document_type = Column(String(100), nullable=True, index=True)
    document_type_confidence = Column(Float, nullable=True)
    product_type = Column(String(100), nullable=True)
    product_confidence = Column(Float, nullable=True)
    discovery_score = Column(Float, nullable=True)
    status = Column(String(32), nullable=False, default="discovered")
    downloaded = Column(Boolean, nullable=False, default=False)
    current_version_id = Column(
        Integer,
        ForeignKey(
            "document_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_documents_current_version_id",
        ),
        nullable=True,
    )

    institution = relationship("Institution", back_populates="documents")
    versions = relationship(
        "DocumentVersion",
        foreign_keys="DocumentVersion.document_id",
        back_populates="document",
        cascade="all, delete-orphan",
    )
    current_version = relationship("DocumentVersion", foreign_keys=[current_version_id], post_update=True)


class DocumentVersion(TimestampMixin, Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "sha256", name="uq_document_versions_document_sha256"),
        Index("ix_document_versions_sha256", "sha256"),
        Index("ix_document_versions_fingerprint", "fingerprint"),
        Index("ix_document_versions_duplicate_of", "duplicate_of_version_id"),
    )

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    sha256 = Column(String(128), nullable=False)
    fingerprint = Column(String(128), nullable=True)
    duplicate_of_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True)
    version_number = Column(Integer, nullable=False, default=1)
    source_file_name = Column(String(255), nullable=True)
    file_path = Column(Text, nullable=False)
    file_size = Column(Integer, nullable=True)
    page_count = Column(Integer, nullable=True)
    mime_type = Column(String(255), nullable=True)
    is_current = Column(Boolean, nullable=False, default=True, index=True)
    extracted = Column(Boolean, nullable=False, default=False)
    ocr_performed = Column(Boolean, nullable=False, default=False)

    document = relationship("Document", foreign_keys=[document_id], back_populates="versions")
    duplicate_of = relationship("DocumentVersion", remote_side=[id])
    extracted_texts = relationship("ExtractedText", back_populates="version", cascade="all, delete-orphan")
    clauses = relationship("Clause", back_populates="version", cascade="all, delete-orphan")
    risk_assessments = relationship("RiskAssessment", back_populates="version", cascade="all, delete-orphan")
    financial_fields = relationship("FinancialField", back_populates="version", cascade="all, delete-orphan")
    knowledge_graphs = relationship("KnowledgeGraph", back_populates="version", cascade="all, delete-orphan")


class ExtractedText(TimestampMixin, Base):
    __tablename__ = "extracted_text"
    __table_args__ = (
        UniqueConstraint("document_version_id", name="uq_extracted_text_document_version"),
        Index("ix_extracted_text_fingerprint", "text_fingerprint"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    raw_text = Column(Text, nullable=True)
    ocr_text = Column(Text, nullable=True)
    text_fingerprint = Column(String(128), nullable=True)
    extraction_method = Column(String(64), nullable=True)
    page_metadata = Column("metadata", JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="extracted_texts")


class Clause(TimestampMixin, Base):
    __tablename__ = "clauses"
    __table_args__ = (
        Index("ix_clauses_type_confidence", "clause_type", "confidence"),
        Index("ix_clauses_document_version_type", "document_version_id", "clause_type"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    clause_type = Column(String(128), nullable=False, index=True)
    matched_text = Column(Text, nullable=False)
    confidence = Column(Float, nullable=True)
    page_number = Column(Integer, nullable=True)
    extras = Column(JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="clauses")


class FinancialField(TimestampMixin, Base):
    __tablename__ = "financial_fields"
    __table_args__ = (
        Index("ix_financial_fields_document_version", "document_version_id"),
        Index("ix_financial_fields_name", "field_name"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    field_name = Column(String(128), nullable=False, index=True)
    value = Column(Float, nullable=True)
    unit = Column(String(32), nullable=True)
    confidence = Column(Float, nullable=True)
    matched_text = Column(Text, nullable=True)
    page_number = Column(Integer, nullable=True)
    extras = Column(JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="financial_fields")


class RiskAssessment(TimestampMixin, Base):
    __tablename__ = "risk_assessments"
    __table_args__ = (
        Index("ix_risk_assessments_level_score", "risk_level", "score"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    risk_level = Column(String(32), nullable=False, index=True)
    score = Column(Float, nullable=True)
    rationale = Column(Text, nullable=True)
    details = Column(JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="risk_assessments")


class KnowledgeGraph(TimestampMixin, Base):
    """Serialized Knowledge Graph for one document version (Phase 10 integration).

    Additive table — the existing tables have no home for the graph's nodes/edges,
    so the full ``GraphDocument.to_dict()`` is stored as JSON alongside summary
    counts. One graph per version (each version is processed once)."""

    __tablename__ = "knowledge_graphs"
    __table_args__ = (
        UniqueConstraint("document_version_id", name="uq_knowledge_graphs_version"),
        Index("ix_knowledge_graphs_document_version", "document_version_id"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    node_count = Column(Integer, nullable=False, default=0)
    relationship_count = Column(Integer, nullable=False, default=0)
    schema_version = Column(String(16), nullable=True)
    graph = Column(JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="knowledge_graphs")


class CrawlJob(TimestampMixin, Base):
    __tablename__ = "crawl_jobs"
    __table_args__ = (
        Index("ix_crawl_jobs_status_started", "status", "started_at"),
        Index("ix_crawl_jobs_institution_status", "institution_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    start_url = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="pending", index=True)
    pages_crawled = Column(Integer, nullable=False, default=0)
    documents_found = Column(Integer, nullable=False, default=0)
    request = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    institution = relationship("Institution", back_populates="crawl_jobs")
    logs = relationship("CrawlLog", back_populates="crawl_job", cascade="all, delete-orphan")


class CrawlLog(Base):
    __tablename__ = "crawl_logs"
    __table_args__ = (
        Index("ix_crawl_logs_job_event", "crawl_job_id", "event_type"),
        Index("ix_crawl_logs_created", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    crawl_job_id = Column(Integer, ForeignKey("crawl_jobs.id", ondelete="CASCADE"), nullable=True, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    severity = Column(String(16), nullable=False, default="INFO", index=True)
    component = Column(String(64), nullable=False, default="crawler", index=True)
    message = Column(Text, nullable=True)
    details = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    crawl_job = relationship("CrawlJob", back_populates="logs")
