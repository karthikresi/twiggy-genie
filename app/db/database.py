from collections.abc import Iterator
import os

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
database_url = settings.database_url
if (
    os.getenv("VERCEL")
    and os.getenv("VERCEL_ENV") != "development"
    and database_url.startswith("sqlite")
):
    raise RuntimeError("Set DATABASE_URL to a persistent PostgreSQL database in Vercel.")
if database_url.startswith("sqlite:///") and not database_url.startswith("sqlite:////"):
    relative_name = database_url.removeprefix("sqlite:///")
    database_url = f"sqlite:///{(settings.project_root / relative_name).as_posix()}"
elif database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
engine = create_engine(database_url, connect_args=connect_args)

if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        # Some test clients and embedded servers do not enter FastAPI lifespan.
        # Ensure the seed data is present before the first application query.
        from app.models.commerce import Dish, Restaurant
        from app.services.dataset_importer import import_dataset

        if db.query(Restaurant).count() == 0 or db.query(Dish).count() == 0:
            import_dataset(db)
        yield db
    finally:
        db.close()
