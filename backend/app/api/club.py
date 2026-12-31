from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.constants import BIND_NO_USERNAME, BIND_UNBOUND, ROLE_COACH
from app.db import get_db
from app.deps import get_current_user
from app.models import AthleteProfile, CoachTeam, Team, User
from app.services.access import (
    can_access_team,
    can_manage_club,
    can_manage_staff,
    can_view_athlete,
    can_write_sport,
    resolve_staff_role,
    visible_athletes,
)
from app.services.binding import create_invite, refresh_bind_status
from app.services.usernames import normalize_username
from app.config import get_settings

router = APIRouter(prefix="/api", tags=["club"])


class TeamIn(BaseModel):
    name: str
    morning_enabled: bool = True
    rpe_enabled: bool = True


class TeamSurveysIn(BaseModel):
    morning_enabled: bool
    rpe_enabled: bool


class AthleteIn(BaseModel):
    full_name: str
    home_team_id: int
    telegram_username: str | None = None


class CoachIn(BaseModel):
    email: str
    password: str
    full_name: str
    team_ids: list[int] = Field(default_factory=list)
    role: str = ROLE_COACH


def _require_admin(user: User) -> None:
    if not can_manage_club(user):
        raise HTTPException(status_code=403, detail="Только администратор клуба")


def _require_staff(user: User) -> None:
    if not can_manage_staff(user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")


def _require_writer(user: User) -> None:
    if not can_write_sport(user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")


@router.get("/teams")
def list_teams(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services.access import coach_team_ids

    ids = coach_team_ids(db, user)
    teams = db.query(Team).filter(Team.id.in_(ids)).order_by(Team.name).all() if ids else []
    return [
        {
            "id": t.id,
            "name": t.name,
            "morning_enabled": t.morning_enabled is not False,
            "rpe_enabled": t.rpe_enabled is not False,
        }
        for t in teams
    ]


@router.post("/teams")
def create_team(payload: TeamIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_staff(user)
    team = Team(
        club_id=user.club_id,
        name=payload.name.strip(),
        morning_enabled=payload.morning_enabled,
        rpe_enabled=payload.rpe_enabled,
    )
    db.add(team)
    db.flush()
    from app.models import Club
    from app.services.questionnaires import ensure_team_morning_questionnaire

    club = db.get(Club, user.club_id)
    if club is not None:
        ensure_team_morning_questionnaire(db, club, team)
    db.commit()
    db.refresh(team)
    return {
        "id": team.id,
        "name": team.name,
        "morning_enabled": team.morning_enabled is not False,
        "rpe_enabled": team.rpe_enabled is not False,
    }


@router.patch("/teams/{team_id}")
def update_team_surveys(
    team_id: int,
    payload: TeamSurveysIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    team = db.get(Team, team_id)
    if team is None or team.club_id != user.club_id:
        raise HTTPException(status_code=404, detail="Команда не найдена")
    from app.services.team_surveys import apply_team_surveys, cancel_disabled_notifications

    apply_team_surveys(team, payload.morning_enabled, payload.rpe_enabled)
    cancel_disabled_notifications(db, team)
    db.commit()
    db.refresh(team)
    return {
        "id": team.id,
        "name": team.name,
        "morning_enabled": team.morning_enabled is not False,
        "rpe_enabled": team.rpe_enabled is not False,
    }


@router.get("/athletes")
def list_athletes(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    athletes = visible_athletes(db, user)
    return [_athlete_out(a) for a in athletes]


@router.post("/athletes")
def create_athlete(payload: AthleteIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_writer(user)
    if not can_access_team(db, user, payload.home_team_id):
        raise HTTPException(status_code=403, detail="Нет доступа к команде")
    username = normalize_username(payload.telegram_username)
    if username:
        clash = (
            db.query(AthleteProfile)
            .filter(AthleteProfile.club_id == user.club_id, AthleteProfile.telegram_username == username)
            .one_or_none()
        )
        if clash:
            raise HTTPException(status_code=400, detail="Такой Telegram-логин уже есть в клубе")
    athlete = AthleteProfile(
        club_id=user.club_id,
        home_team_id=payload.home_team_id,
        full_name=payload.full_name.strip(),
        telegram_username=username,
        bind_status=BIND_UNBOUND if username else BIND_NO_USERNAME,
    )
    db.add(athlete)
    db.commit()
    db.refresh(athlete)
    return _athlete_out(athlete)


@router.patch("/athletes/{athlete_id}")
def update_athlete(
    athlete_id: int, payload: AthleteIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    _require_writer(user)
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        raise HTTPException(status_code=404, detail="Игрок не найден")
    if not can_access_team(db, user, payload.home_team_id):
        raise HTTPException(status_code=403, detail="Нет доступа к команде")
    athlete.full_name = payload.full_name.strip()
    athlete.home_team_id = payload.home_team_id
    if athlete.telegram_id is None:
        username = normalize_username(payload.telegram_username)
        athlete.telegram_username = username
        refresh_bind_status(athlete)
    db.commit()
    db.refresh(athlete)
    return _athlete_out(athlete)


@router.post("/athletes/{athlete_id}/invite")
def invite_athlete(athlete_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_writer(user)
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        raise HTTPException(status_code=404, detail="Игрок не найден")
    invite = create_invite(db, athlete)
    username = get_settings().bot_username
    link = f"https://t.me/{username}?start={invite.token}" if username else invite.token
    return {"token": invite.token, "link": link, "expires_at": invite.expires_at.isoformat()}


@router.post("/coaches")
def create_coach(payload: CoachIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_staff(user)
    from app.security import hash_password

    staff_role = resolve_staff_role(user, payload.role)
    coach = User(
        club_id=user.club_id,
        email=payload.email.lower().strip(),
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        role=staff_role,
    )
    db.add(coach)
    db.flush()
    if staff_role == ROLE_COACH:
        for team_id in payload.team_ids:
            db.add(CoachTeam(user_id=coach.id, team_id=team_id))
    db.commit()
    return {"id": coach.id, "email": coach.email, "role": coach.role}


def _athlete_out(athlete: AthleteProfile) -> dict:
    return {
        "id": athlete.id,
        "full_name": athlete.full_name,
        "home_team_id": athlete.home_team_id,
        "home_team": athlete.home_team.name if athlete.home_team else None,
        "telegram_username": athlete.telegram_username,
        "telegram_id": athlete.telegram_id,
        "bind_status": athlete.bind_status,
    }
