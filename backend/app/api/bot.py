from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_bot
from app.models import AthleteProfile, Notification, TrainingSession
from app.services.binding import bind_by_invite, bind_by_username
from app.services.jobs import enqueue_missing_rpe, mark_notification, pending_notifications
from app.services.surveys import athlete_questionnaire, save_answers, survey_payload

router = APIRouter(prefix="/internal/bot", tags=["bot"], dependencies=[Depends(require_bot)])


class BindUsernameIn(BaseModel):
    telegram_id: int
    username: str | None = None


class BindInviteIn(BaseModel):
    telegram_id: int
    username: str | None = None
    token: str


class AnswersIn(BaseModel):
    telegram_id: int
    answers: dict[str, str | int | float | None] = Field(default_factory=dict)
    session_id: int | None = None


@router.post("/bind-username")
def api_bind_username(payload: BindUsernameIn, db: Session = Depends(get_db)):
    athlete, status = bind_by_username(db, payload.username, payload.telegram_id)
    if athlete is not None and status in {"bound", "already_bound"}:
        enqueue_missing_rpe(db, athlete_id=athlete.id)
        db.commit()
    return {"status": status, "athlete": _athlete(athlete)}


@router.post("/bind-invite")
def api_bind_invite(payload: BindInviteIn, db: Session = Depends(get_db)):
    athlete, status = bind_by_invite(db, payload.token, payload.telegram_id, payload.username)
    if athlete is not None and status in {"bound", "already_bound"}:
        enqueue_missing_rpe(db, athlete_id=athlete.id)
        db.commit()
    return {"status": status, "athlete": _athlete(athlete)}


@router.get("/athlete/{telegram_id}")
def api_athlete(telegram_id: int, db: Session = Depends(get_db)):
    athlete = db.query(AthleteProfile).filter(AthleteProfile.telegram_id == telegram_id).one_or_none()
    if athlete is None:
        raise HTTPException(status_code=404, detail="not_bound")
    return _athlete(athlete)


@router.get("/survey/morning/{telegram_id}")
def api_morning_survey(telegram_id: int, db: Session = Depends(get_db)):
    athlete = _require_athlete(db, telegram_id)
    try:
        return survey_payload(db, athlete, "morning")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/survey/session/{telegram_id}/{session_id}")
def api_session_survey(telegram_id: int, session_id: int, db: Session = Depends(get_db)):
    athlete = _require_athlete(db, telegram_id)
    session = db.get(TrainingSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session_missing")
    try:
        return survey_payload(db, athlete, "post_session", session)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/answers/morning")
def api_morning_answers(payload: AnswersIn, db: Session = Depends(get_db)):
    athlete = _require_athlete(db, payload.telegram_id)
    try:
        questionnaire = athlete_questionnaire(db, athlete, "morning")
        save_answers(db, athlete, questionnaire, payload.answers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.post("/answers/session")
def api_session_answers(payload: AnswersIn, db: Session = Depends(get_db)):
    athlete = _require_athlete(db, payload.telegram_id)
    if not payload.session_id:
        raise HTTPException(status_code=400, detail="session_id required")
    session = db.get(TrainingSession, payload.session_id)
    try:
        questionnaire = athlete_questionnaire(db, athlete, "post_session")
        save_answers(db, athlete, questionnaire, payload.answers, session=session)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/notifications")
def api_notifications(db: Session = Depends(get_db)):
    items = pending_notifications(db)
    result = []
    for item in items:
        result.append(
            {
                "id": item.id,
                "kind": item.kind,
                "session_id": item.session_id,
                "telegram_id": item.athlete.telegram_id,
                "athlete_name": item.athlete.full_name,
                "session_title": item.session.title if item.session else None,
                "team": item.session.team.name if item.session and item.session.team else None,
            }
        )
    return result


@router.post("/notifications/{notification_id}/sent")
def api_notification_sent(notification_id: int, db: Session = Depends(get_db)):
    mark_notification(db, notification_id, "sent")
    return {"ok": True}


@router.post("/notifications/{notification_id}/failed")
def api_notification_failed(notification_id: int, db: Session = Depends(get_db)):
    mark_notification(db, notification_id, "failed")
    return {"ok": True}


def _require_athlete(db: Session, telegram_id: int) -> AthleteProfile:
    athlete = db.query(AthleteProfile).filter(AthleteProfile.telegram_id == telegram_id).one_or_none()
    if athlete is None:
        raise HTTPException(status_code=404, detail="not_bound")
    return athlete


def _athlete(athlete: AthleteProfile | None) -> dict | None:
    if athlete is None:
        return None
    return {
        "id": athlete.id,
        "full_name": athlete.full_name,
        "home_team": athlete.home_team.name if athlete.home_team else None,
        "bind_status": athlete.bind_status,
    }
