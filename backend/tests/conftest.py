import os
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

fd, db_path = tempfile.mkstemp(suffix=".db")
os.close(fd)
os.environ["DATABASE_URL"] = "sqlite:///" + Path(db_path).as_posix()
os.environ["BACKUP_DIR"] = tempfile.mkdtemp(prefix="rpe-backups-")
os.environ["BACKUP_KEEP_DAYS"] = "14"
os.environ["SECRET_KEY"] = "test-secret-key-with-32-bytes-min"
os.environ["BOT_INTERNAL_TOKEN"] = "test-bot-token"
os.environ["BOT_TOKEN"] = ""

ADMIN_EMAIL = "admin@club.local"
COACH_EMAIL = "osnova@club.local"
RESERVE_EMAIL = "dubl@club.local"
ADMIN_PASSWORD = secrets.token_urlsafe(18)
COACH_PASSWORD = secrets.token_urlsafe(18)
RESERVE_PASSWORD = secrets.token_urlsafe(18)
NEW_USER_PASSWORD = secrets.token_urlsafe(18)
os.environ["SEED_ADMIN_EMAIL"] = ADMIN_EMAIL
os.environ["SEED_ADMIN_PASSWORD"] = ADMIN_PASSWORD
os.environ["SEED_COACH_EMAIL"] = COACH_EMAIL
os.environ["SEED_COACH_PASSWORD"] = COACH_PASSWORD
os.environ["SEED_RESERVE_EMAIL"] = RESERVE_EMAIL
os.environ["SEED_RESERVE_PASSWORD"] = RESERVE_PASSWORD

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal, engine, ensure_schema
from app.main import app
from app.models import Club
from app.seed import seed
from app.services.questionnaires import ensure_system_questionnaires


@pytest.fixture(scope="session", autouse=True)
def prepare_db():
    ensure_schema()
    seed()
    db = SessionLocal()
    try:
        for club in db.query(Club).all():
            ensure_system_questionnaires(db, club)
    finally:
        db.close()
    yield


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin_token(client: TestClient) -> str:
    response = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert response.status_code == 200
    return response.json()["token"]


@pytest.fixture()
def coach_token(client: TestClient) -> str:
    response = client.post("/api/auth/login", json={"email": COACH_EMAIL, "password": COACH_PASSWORD})
    assert response.status_code == 200
    return response.json()["token"]
