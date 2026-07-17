import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from ..db import Base


class DocumentVersion(Base):
    __tablename__ = "document_version"

    id = sa.Column(UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"), nullable=False)
    document_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey("document.id", ondelete="CASCADE"), nullable=False)
    version_number = sa.Column(sa.Integer, nullable=False)
    notes = sa.Column(sa.Text)
    normalized_path = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
