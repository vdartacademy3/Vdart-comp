import time
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
from .config import settings
from .services.api_metrics_service import api_metrics_service

# SQLite connection args for multi-threaded async/sync compatibility
is_sqlite = settings.DATABASE_URL.startswith("sqlite")
if is_sqlite:
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_size=20,
        max_overflow=40,
        pool_timeout=60,
        pool_pre_ping=True,
        echo=False,
    )
else:
    # Production PostgreSQL engine with managed connection pooling tuned for 600+ concurrent employees
    engine = create_engine(
        settings.DATABASE_URL,
        pool_size=40,
        max_overflow=80,
        pool_timeout=60,
        pool_recycle=1800,
        pool_pre_ping=True,
        echo=False,
    )

if is_sqlite:
    @event.listens_for(engine, "connect")
    def _configure_sqlite_pragmas(dbapi_conn, _connection_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA cache_size=-32000")
        cursor.execute("PRAGMA mmap_size=268435456")
        cursor.execute("PRAGMA temp_store=MEMORY")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


@event.listens_for(engine, "before_cursor_execute")
def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    conn.info.setdefault("_vcamp_q_start", []).append(time.monotonic())


@event.listens_for(engine, "after_cursor_execute")
def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    starts = conn.info.get("_vcamp_q_start")
    if starts:
        elapsed_ms = (time.monotonic() - starts.pop()) * 1000.0
        api_metrics_service.record_db_query(elapsed_ms, statement)


def get_db_pool_stats() -> dict:
    pool = engine.pool
    stats = {"dialect": "sqlite" if is_sqlite else "postgresql", "pool_class": type(pool).__name__}
    for attr, key in (
        ("size", "pool_size"),
        ("checkedin", "checked_in"),
        ("checkedout", "checked_out"),
        ("overflow", "overflow"),
    ):
        fn = getattr(pool, attr, None)
        if callable(fn):
            try:
                stats[key] = fn()
            except Exception:
                pass
    return stats

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
