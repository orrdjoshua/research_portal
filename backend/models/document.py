import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from ..db import Base
class Document(Base):
    __tablename__ = "document"

    id = sa.Column(UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"), nullable=False)
    title = sa.Column(sa.Text, nullable=False)
    source_type = sa.Column(sa.String(32), nullable=False)  # web|upload|other|scratch
    source_url = sa.Column(sa.Text)
    mime_type = sa.Column(sa.String(128))
    size_bytes = sa.Column(sa.BigInteger)
    checksum_sha256 = sa.Column(sa.String(64))

    # Persisted metadata from Scratch Pad
    author = sa.Column(sa.Text)           # freeform
    category = sa.Column(sa.Text)         # freeform; tags later
    pub_date = sa.Column(sa.String(32))   # "YYYY" or "YYYY-MM-DD" (string to keep early-stage flexibility)

    status = sa.Column(sa.String(32), nullable=False, server_default=sa.text("'ingested'"))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
    head_version_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey("document_version.id"), nullable=True)
