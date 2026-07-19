from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

# revision identifiers, used by Alembic.
revision = "0003_unified_document"
down_revision = "0002_add_document_meta"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add new columns to document
    op.add_column("document", sa.Column("content_md", sa.Text(), nullable=True))
    op.add_column("document", sa.Column("meta_json", sa.JSON(), nullable=True))

    # Drop FK/column to document_version if present
    op.execute("ALTER TABLE document DROP COLUMN IF EXISTS head_version_id")

    # Remove legacy tables if present
    op.execute('DROP TABLE IF EXISTS "document_version" CASCADE')
    op.execute('DROP TABLE IF EXISTS "file_asset" CASCADE')


def downgrade() -> None:
    # Best-effort partial downgrade
    op.drop_column("document", "meta_json")
    op.drop_column("document", "content_md")
    # Re-create head_version_id (without FK) to allow minimal compatibility
    op.add_column("document", sa.Column("head_version_id", UUID(as_uuid=True), nullable=True))
    # Note: We do not recreate legacy tables here.
