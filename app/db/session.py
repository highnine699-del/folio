"""Database engine, session factory and migration runner."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.resources import alembic_ini_path, migrations_dir

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# Wait at least 5 seconds when another connection holds a write lock.
SQLITE_BUSY_TIMEOUT_MS = 10000
SQLITE_BUSY_TIMEOUT_SECONDS = SQLITE_BUSY_TIMEOUT_MS / 1000.0


def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    """Set foreign keys, WAL and the busy timeout on every new connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
    finally:
        cursor.close()


def configure_sqlite_engine(engine: Engine) -> Engine:
    """Attach the SQLite pragma hook to any engine (app or migrations)."""
    event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


def make_engine(db_path: Path | str) -> Engine:
    """Create a SQLite engine with foreign keys on, WAL and a busy timeout."""
    engine = create_engine(
        f"sqlite:///{Path(db_path)}",
        connect_args={
            "check_same_thread": False,
            "timeout": SQLITE_BUSY_TIMEOUT_SECONDS,
        },
        future=True,
    )
    configure_sqlite_engine(engine)
    return engine


def run_migrations(db_path: Path | str) -> None:
    """Apply every Alembic migration up to head.

    The config and migration files are resolved through app.resources so this
    works from source and from a PyInstaller bundle (sys._MEIPASS).
    """
    ini = alembic_ini_path()
    cfg = Config(str(ini)) if ini.is_file() else Config()
    cfg.set_main_option("script_location", str(migrations_dir()))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{Path(db_path)}")
    command.upgrade(cfg, "head")


@dataclass
class Database:
    """Small holder for the engine and its session factory."""

    engine: Engine
    session_factory: sessionmaker[Session]

    def session(self) -> Session:
        return self.session_factory()

    def close(self) -> None:
        self.engine.dispose()


def open_database(db_path: Path | str, migrate: bool = True) -> Database:
    """Open (and by default migrate) the SQLite database."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if migrate:
        run_migrations(path)
    engine = make_engine(path)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    return Database(engine=engine, session_factory=factory)


def pragma_value(engine: Engine, name: str) -> str | None:
    """Read a SQLite pragma (used by tests and diagnostics)."""
    with engine.connect() as conn:
        return conn.execute(text(f"PRAGMA {name}")).scalar_one_or_none()
