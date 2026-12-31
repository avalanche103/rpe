from contextlib import asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import auth, bot, club, dashboard, questionnaires, sessions
from app.config import get_settings
from app.db import SessionLocal, ensure_schema
from app.models import Club
from app.seed import seed
from app.services.backup import run_scheduled_backup
from app.services.jobs import enqueue_due_jobs
from app.services.questionnaires import ensure_system_questionnaires
from app.web import router as web_router

scheduler = BackgroundScheduler()


def _tick() -> None:
    db = SessionLocal()
    try:
        enqueue_due_jobs(db)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Path(get_settings().database_url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
    ensure_schema()
    seed()
    db = SessionLocal()
    try:
        club_name = get_settings().app_name
        for club in db.query(Club).all():
            if club.name != club_name:
                club.name = club_name
            ensure_system_questionnaires(db, club)
        db.commit()
    finally:
        db.close()
    scheduler.add_job(_tick, "interval", seconds=30, id="rpe-jobs", replace_existing=True)
    scheduler.add_job(
        run_scheduled_backup,
        CronTrigger(hour=2, minute=15, timezone=get_settings().default_timezone),
        id="rpe-backup",
        replace_existing=True,
    )
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    app.include_router(auth.router)
    app.include_router(club.router)
    app.include_router(sessions.router)
    app.include_router(dashboard.router)
    app.include_router(questionnaires.router)
    app.include_router(bot.router)
    app.include_router(web_router)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app


app = create_app()
