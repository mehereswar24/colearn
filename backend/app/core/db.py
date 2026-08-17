from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_SessionLocal = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(
            get_settings().database_url,
            connect_args={"check_same_thread": False},
        )
        if _engine.dialect.name == "sqlite":
            from sqlalchemy import event

            @event.listens_for(_engine, "connect")
            def _sqlite_pragmas(dbapi_conn, _record):
                # WAL lets readers and one writer coexist; busy_timeout makes
                # concurrent writers wait instead of dying "database is locked".
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=15000")
                cur.close()
    return _engine


def get_sessionmaker() -> sessionmaker:
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), expire_on_commit=False)
    return _SessionLocal


def db_session() -> Session:
    return get_sessionmaker()()


def create_all() -> None:
    from app import models  # noqa: F401  (register tables)

    engine = get_engine()
    Base.metadata.create_all(engine)
    _apply_additive_columns(engine)


# Columns added to a model after a database already exists. create_all() only
# creates missing *tables*, so without this an existing dev DB keeps the old
# shape and every query against that table fails ("no such column") — the
# model selects the column whether or not the row needs it.
# Append-only: (table, column, DDL). Anything beyond adding a nullable/defaulted
# column needs a real migration, not this.
_ADDITIVE_COLUMNS: list[tuple[str, str, str]] = [
    ("verification_codes", "attempts", "INTEGER NOT NULL DEFAULT 0"),
]


def _apply_additive_columns(engine) -> None:
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        for table, column, ddl in _ADDITIVE_COLUMNS:
            cols = {r[1] for r in conn.exec_driver_sql(
                f"PRAGMA table_info({table})")}
            if not cols or column in cols:
                continue
            conn.exec_driver_sql(
                f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
