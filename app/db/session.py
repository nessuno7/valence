# SQLAlchemy engine + get_db dependency

# db/session.py
from app.core.config import settings
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from app.db.models import Base

engine = create_engine(
    settings.database_url,
    pool_size=10,           # ignored by SQLite, it is the max number of live connections at any moment
    max_overflow=20,        # ignored by SQLite
    pool_pre_ping=True,     # drops stale connections, important for production
    # only needed for SQLite, ignored by Postgres
    connect_args={"check_same_thread": False} if "sqlite" in settings.database_url else {}
)

SessionLocal = sessionmaker(bind=engine)

def get_db():
    db = SessionLocal()  # this runs per request — creates a SESSION not an engine
    try:
        yield db
    finally:
        db.close()       # returns connection to pool

def create_tables():
    Base.metadata.create_all(bind=engine) #TODO: in production switch to alembic w postgres and start using upgrade and downgrade

def reset_database():
    # Dev-only: drop every table and recreate from the current models. Used by
    # `make db-reset` to pick up schema changes (no migrations yet). Destroys
    # ALL data — graphs and runs alike.
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
