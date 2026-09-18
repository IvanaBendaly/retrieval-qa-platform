"""Complete source lifecycle, import summaries, retries and invalidation outbox."""
from alembic import op
import sqlalchemy as sa

revision = "e41a72d09001"
down_revision = "c31e9b731a20"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("workspaces", sa.Column("description", sa.String(255)))
    op.add_column("repositories", sa.Column("import_started_at", sa.DateTime(timezone=True)))
    op.add_column("sources", sa.Column("generation", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("ingestion_runs", sa.Column("summary", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("ingestion_runs", sa.Column("failure_reason", sa.String(2000)))
    op.add_column("ingestion_items", sa.Column("outcome", sa.String(20)))
    op.add_column("ingestion_items", sa.Column("processing_started_at", sa.DateTime(timezone=True)))
    op.add_column("ingestion_items", sa.Column("candidate_data", sa.JSON(), nullable=False, server_default="{}"))
    with op.batch_alter_table("ingestion_items") as batch:
        batch.alter_column("status", existing_type=sa.String(9), type_=sa.String(10), existing_nullable=False)
    op.create_table("source_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("source_id", sa.Uuid(), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("version_id", sa.Uuid()),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("source_events")
    for table, column in (("ingestion_items", "processing_started_at"), ("ingestion_items", "candidate_data"), ("ingestion_items", "outcome"),
                          ("ingestion_runs", "failure_reason"), ("ingestion_runs", "summary"),
                          ("sources", "generation"), ("repositories", "import_started_at"),
                          ("workspaces", "description")):
        op.drop_column(table, column)
