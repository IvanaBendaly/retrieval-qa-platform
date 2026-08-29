"""add content blobs

Revision ID: a218ea8de874
Revises: d67e504094b0
"""
from alembic import op
import sqlalchemy as sa


revision = "a218ea8de874"
down_revision = "d67e504094b0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "content_blobs",
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=1024), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_content_blob_sha256_length"),
        sa.CheckConstraint("size_bytes > 0", name="ck_content_blob_positive_size"),
        sa.PrimaryKeyConstraint("content_hash"),
        sa.UniqueConstraint("storage_key"),
    )
    with op.batch_alter_table("source_versions") as batch_op:
        batch_op.add_column(sa.Column("content_blob_hash", sa.String(length=64), nullable=True))
        batch_op.create_foreign_key(
            "fk_source_version_content_blob",
            "content_blobs",
            ["content_blob_hash"],
            ["content_hash"],
            ondelete="RESTRICT",
        )


def downgrade():
    with op.batch_alter_table("source_versions") as batch_op:
        batch_op.drop_constraint("fk_source_version_content_blob", type_="foreignkey")
        batch_op.drop_column("content_blob_hash")
    op.drop_table("content_blobs")
