import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from ..db import Base


class FileAsset(Base):
    __tablename__ = "file_asset"

    id = sa.Column(UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"), nullable=False)
    document_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey("document.id", ondelete="CASCADE"), nullable=False)
    version_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey("document_version.id"), nullable=True)
    kind = sa.Column(sa.String(32), nullable=False)  # raw|normalized|chunks_manifest|embedding_cache|other
    path = sa.Column(sa.Text, nullable=False)
    mime_type = sa.Column(sa.String(128))
    size_bytes = sa.Column(sa.BigInteger)
    checksum_sha256 = sa.Column(sa.String(64))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
