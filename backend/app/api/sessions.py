from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.constants import SESSION_TYPE_TRAINING, SESSION_TYPES
from app.db import get_db
from app.deps import get_current_user
from app.models import AthleteProfile, SessionParticipant, TrainingSession, User
from app.services.access import can_access_team, can_write_sport, coach_team_ids
from app.services.load import participant_minutes, session_load

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


class SessionIn(BaseModel):
    team_id: int
    title: str = ""
    session_type: str = "training"
    starts_at: datetime
    duration_min: int = Field(gt=0)
    athlete_ids: list[int] = Field(default_factory=list)


class ParticipantPatch(BaseModel):
    duration_min: int | None = None


class SessionDurationPatch(BaseModel):
    actual_duration_min: int = Field(gt=0, le=300)


@router.get("")
def list_sessions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    team_ids = coach_team_ids(db, user)
    sessions = (
        db.query(TrainingSession)
        .filter(TrainingSession.club_id == user.club_id, TrainingSession.team_id.in_(team_ids or [-1]))
        .order_by(TrainingSession.starts_at.desc())
        .all()
    )
    return [_session_out(s) for s in sessions]


@router.post("")
def create_session(payload: SessionIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not can_write_sport(user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    if not can_access_team(db, user, payload.team_id):
        raise HTTPException(status_code=403, detail="Нет доступа к команде")
    starts = payload.starts_at.replace(tzinfo=None)
    ends = starts
    from datetime import timedelta

    ends = starts + timedelta(minutes=payload.duration_min)
    session_type = payload.session_type if payload.session_type in SESSION_TYPES else SESSION_TYPE_TRAINING
    session = TrainingSession(
        club_id=user.club_id,
        team_id=payload.team_id,
        title=payload.title.strip() or "Занятие",
        session_type=session_type,
        starts_at=starts,
        ends_at=ends,
        duration_min=payload.duration_min,
        status="planned",
    )
    db.add(session)
    db.flush()
    _set_roster(db, user.club_id, session, payload.athlete_ids)
    db.commit()
    db.refresh(session)
    return _session_out(session)


@router.get("/{session_id}")
def get_session(session_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    session = _get_owned_session(db, user, session_id)
    return _session_detail(session)


@router.post("/{session_id}/roster")
def set_roster(
    session_id: int, athlete_ids: list[int], user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    session = _get_owned_session(db, user, session_id, write=True)
    _set_roster(db, user.club_id, session, athlete_ids)
    db.commit()
    db.refresh(session)
    return _session_detail(session)


@router.patch("/{session_id}/duration")
def patch_session_duration(
    session_id: int,
    payload: SessionDurationPatch,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = _get_owned_session(db, user, session_id, write=True)
    session.actual_duration_min = payload.actual_duration_min
    db.commit()
    db.refresh(session)
    return _session_detail(session)


@router.post("/{session_id}/request-rpe")
def request_rpe_now(session_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    session = _get_owned_session(db, user, session_id, write=True)
    from app.services.jobs import request_session_rpe, session_has_started

    if not session_has_started(db, session):
        raise HTTPException(status_code=400, detail="Нельзя запустить опрос до начала тренировки")
    if session.team is not None and session.team.rpe_enabled is False:
        raise HTTPException(status_code=400, detail="RPE для команды не используется")
    request_session_rpe(db, session)
    db.commit()
    db.refresh(session)
    return _session_detail(session)


@router.delete("/{session_id}")
def delete_session(session_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    session = _get_owned_session(db, user, session_id, write=True)
    from app.services.sessions import delete_training_session

    delete_training_session(db, session)
    db.commit()
    return {"ok": True}


@router.post("/{session_id}/finish")
def finish_session(session_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    session = _get_owned_session(db, user, session_id, write=True)
    session.status = "finished"
    db.commit()
    from app.services.jobs import enqueue_due_jobs

    enqueue_due_jobs(db)
    db.refresh(session)
    return _session_detail(session)


@router.patch("/{session_id}/participants/{athlete_id}")
def patch_participant(
    session_id: int,
    athlete_id: int,
    payload: ParticipantPatch,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = _get_owned_session(db, user, session_id, write=True)
    participant = next((p for p in session.participants if p.athlete_id == athlete_id), None)
    if participant is None:
        raise HTTPException(status_code=404, detail="Игрок не в составе")
    participant.duration_min = payload.duration_min
    db.commit()
    return {"ok": True, "load": session_load(participant, session)}


def _get_owned_session(db: Session, user: User, session_id: int, write: bool = False) -> TrainingSession:
    session = db.get(TrainingSession, session_id)
    if session is None or session.club_id != user.club_id or not can_access_team(db, user, session.team_id):
        raise HTTPException(status_code=404, detail="Занятие не найдено")
    if write and not can_write_sport(user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return session


def _set_roster(db: Session, club_id: int, session: TrainingSession, athlete_ids: list[int]) -> None:
    athletes = (
        db.query(AthleteProfile)
        .filter(AthleteProfile.club_id == club_id, AthleteProfile.id.in_(athlete_ids or [-1]), AthleteProfile.is_active.is_(True))
        .all()
    )
    wanted = {a.id for a in athletes}
    current = {p.athlete_id: p for p in session.participants}
    for athlete_id, participant in list(current.items()):
        if athlete_id not in wanted and participant.status != "submitted":
            db.delete(participant)
    for athlete in athletes:
        if athlete.id not in current:
            db.add(SessionParticipant(session_id=session.id, athlete_id=athlete.id))


def _session_out(session: TrainingSession) -> dict:
    submitted = sum(1 for p in session.participants if p.status == "submitted")
    return {
        "id": session.id,
        "team_id": session.team_id,
        "team": session.team.name if session.team else None,
        "title": session.title,
        "session_type": session.session_type,
        "starts_at": session.starts_at.isoformat(),
        "ends_at": session.ends_at.isoformat(),
        "duration_min": session.duration_min,
        "actual_duration_min": session.actual_duration_min,
        "status": session.status,
        "participants": len(session.participants),
        "submitted": submitted,
    }


def _session_detail(session: TrainingSession) -> dict:
    data = _session_out(session)
    data["roster"] = [
        {
            "athlete_id": p.athlete_id,
            "name": p.athlete.full_name,
            "home_team": p.athlete.home_team.name if p.athlete.home_team else None,
            "duration_min": participant_minutes(p, session),
            "rpe": p.rpe,
            "load": session_load(p, session),
            "pain_flag": p.pain_flag,
            "pain_note": p.pain_note,
            "status": p.status,
            "bind_status": p.athlete.bind_status,
        }
        for p in session.participants
    ]
    return data
