from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import ROOT_DIR, get_settings


class Base(DeclarativeBase):
    pass


def _ensure_sqlite_dir(url: str) -> None:
    if url.startswith("sqlite:///"):
        db_path = Path(url.replace("sqlite:///", "", 1))
        if not db_path.is_absolute():
            db_path = ROOT_DIR / db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)


settings = get_settings()
_ensure_sqlite_dir(settings.database_url)

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


@event.listens_for(engine, "connect")
def _sqlite_pragma(dbapi_connection, _connection_record) -> None:
    if settings.database_url.startswith("sqlite"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema() -> None:
    Base.metadata.create_all(bind=engine)
    if not settings.database_url.startswith("sqlite"):
        return
    with engine.begin() as conn:
        questionnaire_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(questionnaires)")}
        if questionnaire_cols and "team_id" not in questionnaire_cols:
            conn.exec_driver_sql("ALTER TABLE questionnaires ADD COLUMN team_id INTEGER")
        question_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(questions)")}
        if question_cols and "is_active" not in question_cols:
            conn.exec_driver_sql("ALTER TABLE questions ADD COLUMN is_active BOOLEAN DEFAULT 1")
        session_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(training_sessions)")}
        if session_cols and "actual_duration_min" not in session_cols:
            conn.exec_driver_sql("ALTER TABLE training_sessions ADD COLUMN actual_duration_min INTEGER")
        team_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(teams)")}
        if team_cols and "morning_enabled" not in team_cols:
            conn.exec_driver_sql("ALTER TABLE teams ADD COLUMN morning_enabled BOOLEAN DEFAULT 1")
        if team_cols and "rpe_enabled" not in team_cols:
            conn.exec_driver_sql("ALTER TABLE teams ADD COLUMN rpe_enabled BOOLEAN DEFAULT 1")
