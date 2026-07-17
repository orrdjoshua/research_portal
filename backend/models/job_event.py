import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from ..db import Base


class JobEvent(Base):
    __tablename__ = "job_event"

    id = sa.Column(sa.BigInteger, primary_key=True, autoincrement=True)
    job_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey("job.id", ondelete="CASCADE"), nullable=False)
    ts = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
    level = sa.Column(sa.String(16), nullable=False)  # info|warn|error|debug
    code = sa.Column(sa.Text)
    message = sa.Column(sa.Text)
    data_json = sa.Column(sa.JSON)
