from contextlib import contextmanager
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from .settings import settings

# Declarative base for models
Base = declarative_base()

# Engine and session
engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)


def get_session():
    """
    FastAPI dependency: provides a short-lived SQLAlchemy session per-request.
    Usage: Depends(get_session)
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
