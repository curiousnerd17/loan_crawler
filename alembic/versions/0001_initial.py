"""initial production schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-06 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "institutions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("institution_type", sa.String(length=100), nullable=False),
        sa.Column("domain", sa.String(length=512), nullable=False),
        sa.Column("homepage_url", sa.Text(), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False, server_default="IN"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("crawl_priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("domain", name="uq_institutions_domain"),
    )
    op.create_index("ix_institutions_name", "institutions", ["name"])
    op.create_index("ix_institutions_domain", "institutions", ["domain"])
    op.create_index("ix_institutions_category", "institutions", ["category"])
    op.create_index("ix_institutions_active_priority", "institutions", ["active", "crawl_priority"])

    op.create_table(
        "documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("institution_id", sa.Integer(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("normalized_url", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("source_page_url", sa.Text(), nullable=True),
        sa.Column("document_type", sa.String(length=100), nullable=True),
        sa.Column("document_type_confidence", sa.Float(), nullable=True),
        sa.Column("product_type", sa.String(length=100), nullable=True),
        sa.Column("product_confidence", sa.Float(), nullable=True),
        sa.Column("discovery_score", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="discovered"),
        sa.Column("downloaded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("current_version_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("url", name="uq_documents_url"),
        sa.UniqueConstraint("normalized_url", name="uq_documents_normalized_url"),
    )
    op.create_index("ix_documents_institution_id", "documents", ["institution_id"])
    op.create_index("ix_documents_document_type", "documents", ["document_type"])
    op.create_index("ix_documents_institution_type", "documents", ["institution_id", "document_type"])
    op.create_index("ix_documents_product_type", "documents", ["product_type"])
    op.create_index("ix_documents_status", "documents", ["status"])

    op.create_table(
        "document_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=128), nullable=False),
        sa.Column("fingerprint", sa.String(length=128), nullable=True),
        sa.Column("duplicate_of_version_id", sa.Integer(), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_file_name", sa.String(length=255), nullable=True),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("mime_type", sa.String(length=255), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("extracted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ocr_performed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["duplicate_of_version_id"], ["document_versions.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("document_id", "sha256", name="uq_document_versions_document_sha256"),
    )
    op.create_foreign_key(
        "fk_documents_current_version_id",
        "documents",
        "document_versions",
        ["current_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])
    op.create_index("ix_document_versions_sha256", "document_versions", ["sha256"])
    op.create_index("ix_document_versions_fingerprint", "document_versions", ["fingerprint"])
    op.create_index("ix_document_versions_duplicate_of", "document_versions", ["duplicate_of_version_id"])
    op.create_index("ix_document_versions_is_current", "document_versions", ["is_current"])

    op.create_table(
        "extracted_text",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("text_fingerprint", sa.String(length=128), nullable=True),
        sa.Column("extraction_method", sa.String(length=64), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("document_version_id", name="uq_extracted_text_document_version"),
    )
    op.create_index("ix_extracted_text_document_version_id", "extracted_text", ["document_version_id"])
    op.create_index("ix_extracted_text_fingerprint", "extracted_text", ["text_fingerprint"])

    op.create_table(
        "clauses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("clause_type", sa.String(length=128), nullable=False),
        sa.Column("matched_text", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("extras", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_clauses_document_version_id", "clauses", ["document_version_id"])
    op.create_index("ix_clauses_clause_type", "clauses", ["clause_type"])
    op.create_index("ix_clauses_type_confidence", "clauses", ["clause_type", "confidence"])
    op.create_index("ix_clauses_document_version_type", "clauses", ["document_version_id", "clause_type"])

    op.create_table(
        "risk_assessments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("risk_level", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_risk_assessments_document_version_id", "risk_assessments", ["document_version_id"])
    op.create_index("ix_risk_assessments_risk_level", "risk_assessments", ["risk_level"])
    op.create_index("ix_risk_assessments_level_score", "risk_assessments", ["risk_level", "score"])

    op.create_table(
        "crawl_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("institution_id", sa.Integer(), nullable=True),
        sa.Column("start_url", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("pages_crawled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("documents_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("request", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_crawl_jobs_institution_id", "crawl_jobs", ["institution_id"])
    op.create_index("ix_crawl_jobs_status", "crawl_jobs", ["status"])
    op.create_index("ix_crawl_jobs_status_started", "crawl_jobs", ["status", "started_at"])
    op.create_index("ix_crawl_jobs_institution_status", "crawl_jobs", ["institution_id", "status"])

    op.create_table(
        "crawl_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("crawl_job_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="INFO"),
        sa.Column("component", sa.String(length=64), nullable=False, server_default="crawler"),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["crawl_job_id"], ["crawl_jobs.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_crawl_logs_crawl_job_id", "crawl_logs", ["crawl_job_id"])
    op.create_index("ix_crawl_logs_event_type", "crawl_logs", ["event_type"])
    op.create_index("ix_crawl_logs_severity", "crawl_logs", ["severity"])
    op.create_index("ix_crawl_logs_component", "crawl_logs", ["component"])
    op.create_index("ix_crawl_logs_job_event", "crawl_logs", ["crawl_job_id", "event_type"])
    op.create_index("ix_crawl_logs_created", "crawl_logs", ["created_at"])


def downgrade():
    op.drop_index("ix_crawl_logs_created", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_job_event", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_component", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_severity", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_event_type", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_crawl_job_id", table_name="crawl_logs")
    op.drop_table("crawl_logs")

    op.drop_index("ix_crawl_jobs_institution_status", table_name="crawl_jobs")
    op.drop_index("ix_crawl_jobs_status_started", table_name="crawl_jobs")
    op.drop_index("ix_crawl_jobs_status", table_name="crawl_jobs")
    op.drop_index("ix_crawl_jobs_institution_id", table_name="crawl_jobs")
    op.drop_table("crawl_jobs")

    op.drop_index("ix_risk_assessments_level_score", table_name="risk_assessments")
    op.drop_index("ix_risk_assessments_risk_level", table_name="risk_assessments")
    op.drop_index("ix_risk_assessments_document_version_id", table_name="risk_assessments")
    op.drop_table("risk_assessments")

    op.drop_index("ix_clauses_document_version_type", table_name="clauses")
    op.drop_index("ix_clauses_type_confidence", table_name="clauses")
    op.drop_index("ix_clauses_clause_type", table_name="clauses")
    op.drop_index("ix_clauses_document_version_id", table_name="clauses")
    op.drop_table("clauses")

    op.drop_index("ix_extracted_text_fingerprint", table_name="extracted_text")
    op.drop_index("ix_extracted_text_document_version_id", table_name="extracted_text")
    op.drop_table("extracted_text")

    op.drop_constraint("fk_documents_current_version_id", "documents", type_="foreignkey")
    op.drop_index("ix_document_versions_is_current", table_name="document_versions")
    op.drop_index("ix_document_versions_duplicate_of", table_name="document_versions")
    op.drop_index("ix_document_versions_fingerprint", table_name="document_versions")
    op.drop_index("ix_document_versions_sha256", table_name="document_versions")
    op.drop_index("ix_document_versions_document_id", table_name="document_versions")
    op.drop_table("document_versions")

    op.drop_index("ix_documents_status", table_name="documents")
    op.drop_index("ix_documents_product_type", table_name="documents")
    op.drop_index("ix_documents_institution_type", table_name="documents")
    op.drop_index("ix_documents_document_type", table_name="documents")
    op.drop_index("ix_documents_institution_id", table_name="documents")
    op.drop_table("documents")

    op.drop_index("ix_institutions_active_priority", table_name="institutions")
    op.drop_index("ix_institutions_category", table_name="institutions")
    op.drop_index("ix_institutions_domain", table_name="institutions")
    op.drop_index("ix_institutions_name", table_name="institutions")
    op.drop_table("institutions")
