import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from ..db import Base


class Job(Base):
    __tablename__ = "job"

    id = sa.Column(UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"), nullable=False)
    type = sa.Column(sa.String(32), nullable=False)  # ingest|convert|chunk|embed|upsert|query|other
    status = sa.Column(sa.String(32), nullable=False, server_default=sa.text("'queued'"))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
    started_at = sa.Column(sa.TIMESTAMP(timezone=True))
    finished_at = sa.Column(sa.TIMESTAMP(timezone=True))
    owner_user_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey("user.id"))
    parent_job_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey("job.id"))
    input_json = sa.Column(sa.JSON)
    result_json = sa.Column(sa.JSON)
    error_json = sa.Column(sa.JSON)
