# SQLAlchemy engine + get_db dependency

# db/session.py
from app.core.config import settings
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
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

def reset_database(preserve: tuple[str, ...] = ()):
    # Dev-only: drop tables and recreate from the current models to pick up
    # schema changes (no migrations yet). With no args wipes EVERYTHING (used by
    # `make db-reset`). Pass table names in `preserve` to keep their rows — e.g.
    # the resource-binding tables, so live tests keep their seeded DB/cloud
    # connections across the `make venv-test` reset. (No FKs between tables, so a
    # partial drop needs no ordering care.)
    to_drop = [t for t in Base.metadata.sorted_tables if t.name not in preserve]
    Base.metadata.drop_all(bind=engine, tables=to_drop)
    Base.metadata.create_all(bind=engine)
