"""add ingestion runs and items

Revision ID: c31e9b731a20
Revises: a218ea8de874
"""
from alembic import op
import sqlalchemy as sa


revision = "c31e9b731a20"
down_revision = "a218ea8de874"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=True),
        sa.Column("mode", sa.Enum("SINGLE", "BATCH", name="ingestionmode", native_enum=False), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PROCESSING", "COMPLETED", "PARTIAL", "FAILED", name="ingestionrunstatus", native_enum=False),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_items", sa.Integer(), nullable=False),
        sa.Column("succeeded_items", sa.Integer(), nullable=False),
        sa.Column("duplicate_items", sa.Integer(), nullable=False),
        sa.Column("failed_items", sa.Integer(), nullable=False),
        sa.CheckConstraint("total_items >= 0", name="ck_ingestion_run_total_nonnegative"),
        sa.CheckConstraint("succeeded_items >= 0", name="ck_ingestion_run_succeeded_nonnegative"),
        sa.CheckConstraint("duplicate_items >= 0", name="ck_ingestion_run_duplicate_nonnegative"),
        sa.CheckConstraint("failed_items >= 0", name="ck_ingestion_run_failed_nonnegative"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["repository_id", "workspace_id"], ["repositories.id", "repositories.workspace_id"],
            name="fk_ingestion_run_repository_workspace", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ingestion_runs_workspace_id", "ingestion_runs", ["workspace_id"])
    op.create_index("ix_ingestion_runs_repository_id", "ingestion_runs", ["repository_id"])
    op.create_table(
        "ingestion_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_locator", sa.String(length=2048), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("source_version_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("PENDING", "SUCCEEDED", "DUPLICATE", "FAILED", name="ingestionitemstatus", native_enum=False),
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("failure_reason", sa.String(length=2000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("attempt_count >= 1", name="ck_ingestion_item_attempt_positive"),
        sa.ForeignKeyConstraint(["run_id"], ["ingestion_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_version_id"], ["source_versions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ingestion_items_run_id", "ingestion_items", ["run_id"])
    op.create_index("ix_ingestion_items_source_version_id", "ingestion_items", ["source_version_id"])


def downgrade():
    op.drop_index("ix_ingestion_items_source_version_id", table_name="ingestion_items")
    op.drop_index("ix_ingestion_items_run_id", table_name="ingestion_items")
    op.drop_table("ingestion_items")
    op.drop_index("ix_ingestion_runs_repository_id", table_name="ingestion_runs")
    op.drop_index("ix_ingestion_runs_workspace_id", table_name="ingestion_runs")
    op.drop_table("ingestion_runs")
