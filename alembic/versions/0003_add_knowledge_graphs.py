"""add knowledge_graphs table (Phase 10 intelligence integration)

Additive only: creates a new table to persist the serialized Knowledge Graph for a
document version. No existing table or column is modified.

Revision ID: 0003_add_knowledge_graphs
Revises: 0002_add_financial_fields
Create Date: 2026-06-29 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_add_knowledge_graphs"
down_revision = "0002_add_financial_fields"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "knowledge_graphs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("node_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("relationship_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("schema_version", sa.String(length=16), nullable=True),
        sa.Column("graph", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("document_version_id", name="uq_knowledge_graphs_version"),
    )
    op.create_index("ix_knowledge_graphs_document_version", "knowledge_graphs", ["document_version_id"])


def downgrade():
    op.drop_index("ix_knowledge_graphs_document_version", table_name="knowledge_graphs")
    op.drop_table("knowledge_graphs")
