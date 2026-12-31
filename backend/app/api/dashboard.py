import csv
import io
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.models import AthleteProfile, SessionParticipant, SurveyResponse, TrainingSession, User
from app.services.access import can_view_athlete, coach_team_ids, visible_athletes
from app.services.dashboard import coach_dashboard_rows
from app.services.load import athlete_load_metrics, athlete_loads, athlete_week_load, load_flag, participant_minutes, session_load, sum_load
from app.timeutil import club_today

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    today = club_today(user.club.timezone)
    team_ids = coach_team_ids(db, user)
    sessions = (
        db.query(TrainingSession)
        .filter(TrainingSession.club_id == user.club_id, TrainingSession.team_id.in_(team_ids or [-1]))
        .order_by(TrainingSession.starts_at.desc())
        .limit(12)
        .all()
    )
    missing = []
    for session in sessions:
        for participant in session.participants:
            if participant.status != "submitted" and session.status == "finished" and session.rpe_requested_at is not None:
                missing.append(
                    {
                        "session_id": session.id,
                        "session": session.title,
                        "team": session.team.name,
                        "athlete": participant.athlete.full_name,
                        "athlete_id": participant.athlete_id,
                    }
                )
    athletes = []
    for row in coach_dashboard_rows(db, user, today):
        athlete = row["obj"]
        athletes.append(
            {
                "id": athlete.id,
                "name": athlete.full_name,
                "home_team": athlete.home_team.name,
                "week_load": row["metrics"]["week_load"],
                "metrics": row["metrics"],
                "checkin": row["checkin"],
                "marks": row["marks"],
                "flag": row["flag"],
                "bind_status": athlete.bind_status,
            }
        )
    return {"today": today.isoformat(), "missing": missing, "athletes": athletes, "sessions": [
        {
            "id": s.id,
            "title": s.title,
            "team": s.team.name,
            "status": s.status,
            "submitted": sum(1 for p in s.participants if p.status == "submitted"),
            "total": len(s.participants),
        }
        for s in sessions
    ]}


@router.get("/athletes/{athlete_id}")
def athlete_dashboard(athlete_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        raise HTTPException(status_code=404, detail="Игрок не найден")
    today = club_today(user.club.timezone)
    start = today - timedelta(days=27)
    loads = athlete_loads(db, athlete.id, start, today)
    morning = (
        db.query(SurveyResponse)
        .filter(SurveyResponse.athlete_id == athlete.id, SurveyResponse.session_id.is_(None))
        .order_by(SurveyResponse.response_date.desc())
        .limit(14)
        .all()
    )
    wellness = []
    for response in morning:
        answers = {a.question.key: a.value_text for a in response.answers}
        wellness.append({"date": response.response_date.isoformat(), "answers": answers})
    by_team: dict[str, int] = {}
    for item in loads:
        session = db.get(TrainingSession, item["session_id"])
        team_name = session.team.name if session and session.team else "—"
        by_team[team_name] = by_team.get(team_name, 0) + (item["load"] or 0)
    return {
        "athlete": {
            "id": athlete.id,
            "name": athlete.full_name,
            "home_team": athlete.home_team.name,
            "bind_status": athlete.bind_status,
            "telegram_username": athlete.telegram_username,
        },
        "week_load": athlete_week_load(db, athlete.id, today),
        "metrics": athlete_load_metrics(db, athlete.id, today),
        "period_load": sum_load(loads),
        "by_team": by_team,
        "sessions": loads,
        "wellness": wellness,
        "flag": load_flag(db, athlete, today),
    }


@router.get("/export.csv")
def export_csv(
    start: date | None = None,
    end: date | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    today = club_today(user.club.timezone)
    start = start or (today - timedelta(days=30))
    end = end or today
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["date", "athlete", "home_team", "session_team", "session", "minutes", "rpe", "load", "pain", "status"]
    )
    athletes = visible_athletes(db, user)
    for athlete in athletes:
        rows = (
            db.query(SessionParticipant, TrainingSession)
            .join(TrainingSession)
            .filter(SessionParticipant.athlete_id == athlete.id)
            .all()
        )
        for participant, session in rows:
            day = session.starts_at.date()
            if day < start or day > end:
                continue
            writer.writerow(
                [
                    day.isoformat(),
                    athlete.full_name,
                    athlete.home_team.name,
                    session.team.name,
                    session.title,
                    participant_minutes(participant, session),
                    participant.rpe if participant.rpe is not None else "",
                    session_load(participant, session) or "",
                    "yes" if participant.pain_flag else "no",
                    participant.status,
                ]
            )
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=rpe-export.csv"},
    )
