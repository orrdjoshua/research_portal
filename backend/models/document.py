import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from ..db import Base


class Document(Base):
    __tablename__ = "document"

    id = sa.Column(UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"), nullable=False)
    title = sa.Column(sa.Text, nullable=False)

    # Origin and acquisition
    source_type = sa.Column(sa.String(32), nullable=False)  # local|url
    source_url = sa.Column(sa.Text)

    # Summary of normalized content
    mime_type = sa.Column(sa.String(128))     # normalized content mime (e.g., text/markdown)
    size_bytes = sa.Column(sa.BigInteger)     # normalized content size in bytes
    checksum_sha256 = sa.Column(sa.String(64))  # checksum of normalized content

    # User-entered metadata
    author = sa.Column(sa.Text)
    category = sa.Column(sa.Text)
    pub_date = sa.Column(sa.String(32))

    # Lifecycle
    status = sa.Column(sa.String(32), nullable=False, server_default=sa.text("'ingested'"))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))

    # Unified normalized content and conversion metadata
    content_md = sa.Column(sa.Text)     # full normalized markdown
    meta_json = sa.Column(sa.JSON)      # structured conversion/origin info (strategy, page_count, etc.)
