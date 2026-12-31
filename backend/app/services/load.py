import statistics
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.models import AthleteProfile, SessionParticipant, TrainingSession
from app.timeutil import week_bounds

ACWR_LOW = 0.8
ACWR_SWEET_HIGH = 1.3
ACWR_HIGH = 1.5
MONOTONY_HIGH = 2.0
ACWR_MIN_DAYS = 28
MONOTONY_MIN_DAYS = 7


def session_minutes(session: TrainingSession) -> int:
    return session.actual_duration_min if session.actual_duration_min is not None else session.duration_min


def participant_minutes(participant: SessionParticipant, session: TrainingSession) -> int:
    if participant.duration_min is not None:
        return participant.duration_min
    return session_minutes(session)


def session_load(participant: SessionParticipant, session: TrainingSession) -> int | None:
    if participant.rpe is None:
        return None
    return participant_minutes(participant, session) * participant.rpe


def athlete_loads(db: Session, athlete_id: int, start: date, end: date) -> list[dict]:
    rows = (
        db.query(SessionParticipant, TrainingSession)
        .join(TrainingSession, TrainingSession.id == SessionParticipant.session_id)
        .filter(
            SessionParticipant.athlete_id == athlete_id,
            TrainingSession.status != "cancelled",
        )
        .all()
    )
    result = []
    for participant, session in rows:
        day = session.starts_at.date()
        if day < start or day > end:
            continue
        result.append(
            {
                "session_id": session.id,
                "team_id": session.team_id,
                "team": session.team.name if session.team else "—",
                "date": day.isoformat(),
                "title": session.title,
                "session_type": session.session_type,
                "session_status": session.status,
                "minutes": participant_minutes(participant, session),
                "rpe": participant.rpe,
                "load": session_load(participant, session),
                "pain_flag": participant.pain_flag,
                "pain_note": participant.pain_note,
                "status": participant.status,
            }
        )
    result.sort(key=lambda item: item["date"])
    return result


def sum_load(items: list[dict]) -> int:
    return sum(item["load"] or 0 for item in items)


def athlete_day_load(db: Session, athlete_id: int, day: date) -> int:
    return sum_load(athlete_loads(db, athlete_id, day, day))


def athlete_week_load(db: Session, athlete_id: int, day: date) -> int:
    start, end = week_bounds(day)
    return sum_load(athlete_loads(db, athlete_id, start, end))


def athlete_daily_loads(db: Session, athlete_id: int, start: date, end: date) -> dict[date, int]:
    days: dict[date, int] = {}
    cursor = start
    while cursor <= end:
        days[cursor] = 0
        cursor += timedelta(days=1)
    for item in athlete_loads(db, athlete_id, start, end):
        day = date.fromisoformat(item["date"])
        days[day] = days.get(day, 0) + (item["load"] or 0)
    return days


def _window_values(daily: dict[date, int], end: date, length: int) -> list[int]:
    return [daily.get(end - timedelta(days=offset), 0) for offset in range(length - 1, -1, -1)]


def compute_load_metrics(daily: dict[date, int], day: date) -> dict:
    acute_days = _window_values(daily, day, 7)
    chronic_days = _window_values(daily, day, 28)
    today_load = daily.get(day, 0)
    acute = sum(acute_days)
    chronic_total = sum(chronic_days)
    chronic = chronic_total / 4 if chronic_total else 0.0
    acwr = round(acute / chronic, 2) if chronic > 0 else None
    mean = statistics.mean(acute_days) if acute_days else 0.0
    monotony = None
    monotony_uniform = False
    if any(acute_days):
        sd = statistics.pstdev(acute_days)
        if sd == 0:
            monotony_uniform = True
        else:
            monotony = round(mean / sd, 2)
    strain = round(acute * monotony) if monotony is not None else None
    return {
        "today_load": today_load,
        "acute": acute,
        "chronic": round(chronic),
        "chronic_total": chronic_total,
        "acwr": acwr,
        "acwr_level": acwr_level(acwr),
        "monotony": monotony,
        "monotony_uniform": monotony_uniform,
        "monotony_level": monotony_level(monotony, monotony_uniform),
        "strain": strain,
        "strain_level": monotony_level(monotony, monotony_uniform) if strain is not None else None,
        "week_mean": round(mean, 1),
    }


def rpe_level(rpe: int | None) -> str | None:
    if rpe is None:
        return None
    if rpe >= 7:
        return "high"
    if rpe >= 4:
        return "watch"
    return "ok"


def acwr_level(acwr: float | None) -> str | None:
    if acwr is None:
        return None
    if acwr > ACWR_HIGH:
        return "high"
    if acwr > ACWR_SWEET_HIGH or acwr < ACWR_LOW:
        return "watch"
    return "ok"


def monotony_level(monotony: float | None, uniform: bool = False) -> str | None:
    if uniform:
        return "high"
    if monotony is None:
        return None
    if monotony >= MONOTONY_HIGH:
        return "high"
    if monotony >= 1.5:
        return "watch"
    return "ok"


def tracking_days(athlete: AthleteProfile, day: date) -> int:
    start = athlete.created_at.date() if athlete.created_at else day
    return max(1, (day - start).days + 1)


def apply_metric_readiness(metrics: dict, tracked_days: int) -> dict:
    metrics["tracked_days"] = tracked_days
    metrics["acute_ready"] = tracked_days >= MONOTONY_MIN_DAYS
    metrics["chronic_ready"] = tracked_days >= ACWR_MIN_DAYS
    metrics["acwr_ready"] = metrics["chronic_ready"] and metrics["acwr"] is not None
    metrics["monotony_ready"] = metrics["acute_ready"] and (
        metrics["monotony"] is not None or metrics["monotony_uniform"]
    )
    metrics["strain_ready"] = metrics["monotony_ready"] and metrics["strain"] is not None
    if not metrics["acwr_ready"]:
        metrics["acwr_level"] = None
    if not metrics["monotony_ready"]:
        metrics["monotony_level"] = None
        metrics["strain_level"] = None
    return metrics


def athlete_load_metrics(db: Session, athlete_id: int, day: date) -> dict:
    start = day - timedelta(days=27)
    daily = athlete_daily_loads(db, athlete_id, start, day)
    metrics = compute_load_metrics(daily, day)
    metrics["week_load"] = athlete_week_load(db, athlete_id, day)
    athlete = db.get(AthleteProfile, athlete_id)
    tracked = tracking_days(athlete, day) if athlete is not None else 1
    return apply_metric_readiness(metrics, tracked)


def athlete_metric_history(db: Session, athlete: AthleteProfile, day: date, length: int = 28) -> list[dict]:
    history_start = day - timedelta(days=length - 1)
    load_start = history_start - timedelta(days=27)
    daily = athlete_daily_loads(db, athlete.id, load_start, day)
    rows = []
    cursor = history_start
    while cursor <= day:
        metrics = apply_metric_readiness(compute_load_metrics(daily, cursor), tracking_days(athlete, cursor))
        rows.append(
            {
                "date": cursor.isoformat(),
                "load": metrics["today_load"],
                "acute": metrics["acute"],
                "chronic": metrics["chronic"],
                "acwr": metrics["acwr"] if metrics["acwr_ready"] else None,
                "acwr_level": metrics["acwr_level"],
                "monotony": metrics["monotony"] if metrics["monotony_ready"] and not metrics["monotony_uniform"] else None,
                "monotony_uniform": metrics["monotony_uniform"] if metrics["monotony_ready"] else False,
                "monotony_level": metrics["monotony_level"],
                "strain": metrics["strain"] if metrics["strain_ready"] else None,
                "strain_level": metrics["strain_level"],
            }
        )
        cursor += timedelta(days=1)
    return rows


def load_flag(db: Session, athlete: AthleteProfile, day: date) -> dict | None:
    this_week = athlete_week_load(db, athlete.id, day)
    prev_day = day - timedelta(days=7)
    prev_week = athlete_week_load(db, athlete.id, prev_day)
    if prev_week > 0 and this_week > prev_week * 1.5:
        return {
            "level": "high",
            "text": "Недельная нагрузка заметно выше прошлой недели.",
            "this_week": this_week,
            "prev_week": prev_week,
        }
    missing = (
        db.query(SessionParticipant)
        .join(TrainingSession)
        .filter(
            SessionParticipant.athlete_id == athlete.id,
            SessionParticipant.status == "pending",
            TrainingSession.status == "finished",
            TrainingSession.rpe_requested_at.is_not(None),
        )
        .count()
    )
    if missing:
        return {
            "level": "watch",
            "text": f"Нет ответа RPE по занятиям: {missing}.",
            "this_week": this_week,
            "prev_week": prev_week,
        }
    return None
