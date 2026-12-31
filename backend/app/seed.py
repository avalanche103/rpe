import os
import secrets
from datetime import datetime, timedelta

from app.config import get_settings
from app.constants import ROLE_ADMIN, ROLE_COACH
from app.db import Base, SessionLocal, engine
from app.models import AthleteProfile, Club, CoachTeam, Team, TrainingSession, User
from app.security import hash_password
from app.services.questionnaires import ensure_system_questionnaires
from app.timeutil import utcnow


def _seed_account(email: str, password: str, default_email: str) -> tuple[str, str]:
    email = (email or default_email).strip() or default_email
    password = (password or "").strip() or os.environ.get("SEED_FALLBACK_PASSWORD", "").strip() or secrets.token_urlsafe(18)
    return email, password


def seed() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(Club).first():
            print("База уже заполнена")
            return
        club = Club(name="PFC Arsenal Dzerzhinsk", timezone="Europe/Minsk", morning_time="08:00")
        db.add(club)
        db.flush()

        teams = {}
        for name in ("Основа", "Дубль", "Лицензия"):
            team = Team(club_id=club.id, name=name)
            db.add(team)
            db.flush()
            teams[name] = team

        settings = get_settings()
        admin_email, admin_password = _seed_account(settings.seed_admin_email, settings.seed_admin_password, "admin@club.local")
        coach_email, coach_password = _seed_account(settings.seed_coach_email, settings.seed_coach_password, "osnova@club.local")
        reserve_email, reserve_password = _seed_account(settings.seed_reserve_email, settings.seed_reserve_password, "dubl@club.local")

        admin = User(
            club_id=club.id,
            email=admin_email,
            password_hash=hash_password(admin_password),
            full_name="Изотов Антон",
            role=ROLE_ADMIN,
        )
        coach_main = User(
            club_id=club.id,
            email=coach_email,
            password_hash=hash_password(coach_password),
            full_name="Тренер основы",
            role=ROLE_COACH,
        )
        coach_reserve = User(
            club_id=club.id,
            email=reserve_email,
            password_hash=hash_password(reserve_password),
            full_name="Тренер дубля",
            role=ROLE_COACH,
        )
        db.add_all([admin, coach_main, coach_reserve])
        db.flush()
        db.add(CoachTeam(user_id=coach_main.id, team_id=teams["Основа"].id))
        db.add(CoachTeam(user_id=coach_reserve.id, team_id=teams["Дубль"].id))
        db.add(CoachTeam(user_id=coach_reserve.id, team_id=teams["Лицензия"].id))

        athletes = [
            ("Иван Основной", "Основа", "ivan_osnova"),
            ("Пётр Дублёр", "Дубль", "petr_dubl"),
            ("Сергей Лицензия", "Лицензия", None),
        ]
        created = []
        for name, team_name, username in athletes:
            athlete = AthleteProfile(
                club_id=club.id,
                home_team_id=teams[team_name].id,
                full_name=name,
                telegram_username=username,
                bind_status="unbound" if username else "no_username",
            )
            db.add(athlete)
            created.append(athlete)
        db.flush()

        start = utcnow() - timedelta(hours=3)
        session = TrainingSession(
            club_id=club.id,
            team_id=teams["Основа"].id,
            title="Утренняя тренировка",
            session_type="training",
            starts_at=start,
            ends_at=start + timedelta(minutes=90),
            duration_min=90,
            status="planned",
        )
        db.add(session)
        db.flush()
        from app.models import SessionParticipant

        db.add(SessionParticipant(session_id=session.id, athlete_id=created[0].id))
        db.add(SessionParticipant(session_id=session.id, athlete_id=created[1].id))
        db.commit()
        ensure_system_questionnaires(db, club)
        print("Сид готов")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
