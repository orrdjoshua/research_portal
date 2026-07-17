import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from ..db import Base


class User(Base):
    __tablename__ = "user"

    id = sa.Column(UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"), nullable=False)
    email = sa.Column(sa.String(320), nullable=False, unique=True, index=True)
    password_hash = sa.Column(sa.String(256), nullable=False)
    role = sa.Column(sa.String(20), nullable=False, server_default=sa.text("'admin'"))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
