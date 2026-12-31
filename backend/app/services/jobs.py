import json
from datetime import datetime, time, timedelta

from sqlalchemy.orm import Session

from app.constants import INDIVIDUAL_RPE_TIME, SESSION_TYPE_INDIVIDUAL
from app.models import (
    AthleteProfile,
    Club,
    MorningDispatch,
    Notification,
    SessionParticipant,
    TrainingSession,
)
from app.services.team_surveys import athlete_morning_enabled, notification_allowed, session_rpe_enabled
from app.timeutil import club_now, club_today, combine_local, utcnow

RPE_REQUEST_DELAY = timedelta(minutes=30)


def club_naive_now(club: Club):
    return club_now(club.timezone).replace(tzinfo=None)


def rpe_request_due_at(session: TrainingSession) -> datetime:
    if session.session_type == SESSION_TYPE_INDIVIDUAL:
        hour, minute = (int(part) for part in INDIVIDUAL_RPE_TIME.split(":"))
        return datetime.combine(session.starts_at.date(), time(hour, minute))
    return session.ends_at + RPE_REQUEST_DELAY


def enqueue_due_jobs(db: Session) -> int:
    created = 0
    clubs = db.query(Club).all()
    for club in clubs:
        created += _enqueue_morning(db, club)
        created += _finish_due_sessions(db, club)
        created += _request_rpe(db, club)
        created += enqueue_missing_rpe(db, club)
        created += _enqueue_reminders(db, club)
    db.commit()
    return created


def _enqueue_morning(db: Session, club: Club) -> int:
    now_local = club_now(club.timezone)
    morning_at = combine_local(now_local.date(), club.morning_time, club.timezone)
    if utcnow() < morning_at:
        return 0
    created = 0
    athletes = (
        db.query(AthleteProfile)
        .filter(
            AthleteProfile.club_id == club.id,
            AthleteProfile.is_active.is_(True),
            AthleteProfile.telegram_id.is_not(None),
        )
        .all()
    )
    today = club_today(club.timezone)
    for athlete in athletes:
        if not athlete_morning_enabled(athlete):
            continue
        exists = (
            db.query(MorningDispatch)
            .filter(MorningDispatch.athlete_id == athlete.id, MorningDispatch.dispatch_date == today)
            .one_or_none()
        )
        if exists:
            continue
        db.add(MorningDispatch(athlete_id=athlete.id, dispatch_date=today))
        db.add(
            Notification(
                club_id=club.id,
                athlete_id=athlete.id,
                kind="morning",
                payload_json=json.dumps({"date": today.isoformat()}),
            )
        )
        created += 1
    return created


def _finish_due_sessions(db: Session, club: Club) -> int:
    now = club_naive_now(club)
    sessions = (
        db.query(TrainingSession)
        .filter(
            TrainingSession.club_id == club.id,
            TrainingSession.status == "planned",
            TrainingSession.ends_at <= now,
        )
        .all()
    )
    for session in sessions:
        session.status = "finished"
    return 0


def _has_rpe_notification(db: Session, session_id: int, athlete_id: int) -> bool:
    return (
        db.query(Notification.id)
        .filter(
            Notification.session_id == session_id,
            Notification.athlete_id == athlete_id,
            Notification.kind == "rpe",
        )
        .first()
        is not None
    )


def enqueue_rpe_for_participant(db: Session, session: TrainingSession, participant: SessionParticipant) -> int:
    if not session_rpe_enabled(session):
        return 0
    athlete = participant.athlete
    if athlete.telegram_id is None or participant.status == "submitted":
        return 0
    if _has_rpe_notification(db, session.id, athlete.id):
        return 0
    db.add(
        Notification(
            club_id=session.club_id,
            athlete_id=athlete.id,
            kind="rpe",
            session_id=session.id,
            payload_json=json.dumps({"session_id": session.id}),
        )
    )
    return 1


def enqueue_missing_rpe(db: Session, club: Club | None = None, athlete_id: int | None = None) -> int:
    created = 0
    query = db.query(TrainingSession).filter(
        TrainingSession.status != "cancelled",
        TrainingSession.rpe_requested_at.is_not(None),
    )
    if club is not None:
        query = query.filter(TrainingSession.club_id == club.id)
    for session in query.all():
        if not session_rpe_enabled(session):
            continue
        for participant in session.participants:
            if athlete_id is not None and participant.athlete_id != athlete_id:
                continue
            created += enqueue_rpe_for_participant(db, session, participant)
    return created


def session_has_started(db: Session, session: TrainingSession) -> bool:
    club = db.get(Club, session.club_id)
    if club is None:
        return False
    return session.starts_at <= club_naive_now(club)


def request_session_rpe(db: Session, session: TrainingSession) -> int:
    if session.status == "cancelled" or session.rpe_requested_at is not None:
        return 0
    created = 0
    session.status = "finished"
    if not session_rpe_enabled(session):
        return 0
    session.rpe_requested_at = utcnow()
    for participant in session.participants:
        created += enqueue_rpe_for_participant(db, session, participant)
    return created


def _request_rpe(db: Session, club: Club) -> int:
    created = 0
    now = club_naive_now(club)
    sessions = (
        db.query(TrainingSession)
        .filter(
            TrainingSession.club_id == club.id,
            TrainingSession.status != "cancelled",
            TrainingSession.rpe_requested_at.is_(None),
        )
        .all()
    )
    for session in sessions:
        if not session_rpe_enabled(session):
            continue
        if rpe_request_due_at(session) > now:
            continue
        created += request_session_rpe(db, session)
    return created


def _enqueue_reminders(db: Session, club: Club) -> int:
    created = 0
    sessions = (
        db.query(TrainingSession)
        .filter(
            TrainingSession.club_id == club.id,
            TrainingSession.status == "finished",
            TrainingSession.rpe_requested_at.is_not(None),
            TrainingSession.reminder_sent_at.is_(None),
        )
        .all()
    )
    for session in sessions:
        if not session_rpe_enabled(session):
            continue
        due = session.rpe_requested_at + timedelta(hours=club.reminder_hours)
        if utcnow() < due:
            continue
        session.reminder_sent_at = utcnow()
        pending = [p for p in session.participants if p.status != "submitted"]
        for participant in pending:
            athlete = participant.athlete
            if athlete.telegram_id is None:
                participant.status = "missed"
                continue
            db.add(
                Notification(
                    club_id=club.id,
                    athlete_id=athlete.id,
                    kind="reminder",
                    session_id=session.id,
                    payload_json=json.dumps({"session_id": session.id}),
                )
            )
            created += 1
    return created


def pending_notifications(db: Session, limit: int = 50) -> list[Notification]:
    items = (
        db.query(Notification)
        .filter(Notification.status == "pending")
        .order_by(Notification.id.asc())
        .limit(limit * 3)
        .all()
    )
    allowed = []
    changed = False
    for item in items:
        if notification_allowed(item):
            allowed.append(item)
            if len(allowed) >= limit:
                break
            continue
        item.status = "failed"
        changed = True
    if changed:
        db.commit()
    return allowed


def mark_notification(db: Session, notification_id: int, status: str) -> None:
    item = db.get(Notification, notification_id)
    if item is None:
        return
    item.status = status
    if status == "sent":
        item.sent_at = utcnow()
    db.commit()
