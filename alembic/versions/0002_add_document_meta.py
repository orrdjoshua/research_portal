from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0002_add_document_meta"
down_revision = "2ca62d1e5a1a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("author", sa.Text(), nullable=True))
    op.add_column("document", sa.Column("category", sa.Text(), nullable=True))
    op.add_column("document", sa.Column("pub_date", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("document", "pub_date")
    op.drop_column("document", "category")
    op.drop_column("document", "author")
