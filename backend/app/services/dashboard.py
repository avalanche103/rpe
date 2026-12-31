from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.constants import BIND_LABELS, PAIN_CHOICE_LABELS, PAIN_MILD, PAIN_NONE, PAIN_POSITIVE_VALUES, SESSION_TYPES
from app.models import AthleteProfile, Invite, SessionParticipant, SurveyResponse, TrainingSession, User
from app.services.access import coach_team_ids, team_roster
from app.services.jobs import RPE_REQUEST_DELAY
from app.services.team_surveys import athlete_morning_enabled
from app.services.load import (
    athlete_load_metrics,
    athlete_loads,
    athlete_metric_history,
    athlete_week_load,
    load_flag,
    rpe_level,
    session_minutes,
)
from app.timeutil import utcnow, week_bounds

WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS_SHORT = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
SESSION_STATUS_LABELS = {
    "planned": "запланировано",
    "finished": "завершено",
    "cancelled": "отменено",
}
CALENDAR_WEEKS = (
    (-2, "Позапрошлая неделя"),
    (-1, "Прошлая неделя"),
    (0, "Текущая неделя"),
    (1, "Следующая неделя"),
)


def morning_answers_today(db: Session, athlete_ids: list[int], day: date) -> dict[int, dict]:
    if not athlete_ids:
        return {}
    rows = (
        db.query(SurveyResponse)
        .filter(
            SurveyResponse.athlete_id.in_(athlete_ids),
            SurveyResponse.response_date == day,
            SurveyResponse.session_id.is_(None),
        )
        .all()
    )
    result = {}
    for row in rows:
        result[row.athlete_id] = {answer.question.key: answer.value_text for answer in row.answers}
    return result


def missing_rpe_counts(db: Session, athlete_ids: list[int]) -> dict[int, int]:
    counts = {athlete_id: 0 for athlete_id in athlete_ids}
    if not athlete_ids:
        return counts
    rows = (
        db.query(SessionParticipant)
        .join(TrainingSession)
        .filter(
            SessionParticipant.athlete_id.in_(athlete_ids),
            SessionParticipant.status == "pending",
            TrainingSession.status == "finished",
            TrainingSession.rpe_requested_at.is_not(None),
        )
        .all()
    )
    for row in rows:
        if row.session.team is not None and row.session.team.rpe_enabled is False:
            continue
        counts[row.athlete_id] = counts.get(row.athlete_id, 0) + 1
    return counts


def scale5_level(value) -> str | None:
    try:
        score = int(value)
    except (TypeError, ValueError):
        return None
    if score <= 2:
        return "high"
    if score == 3:
        return "watch"
    if score >= 4:
        return "ok"
    return None


def pain_level(pain_key: str) -> str | None:
    if not pain_key:
        return None
    if pain_key in {PAIN_NONE, "no", "нет", "0"}:
        return "ok"
    if pain_key == PAIN_MILD:
        return "watch"
    if pain_key in PAIN_POSITIVE_VALUES:
        return "high"
    return None


def wellness_summary(answers: dict | None) -> dict:
    if not answers:
        return {
            "submitted": False,
            "sleep": None,
            "fatigue": None,
            "pain": None,
            "pain_label": None,
            "pain_note": None,
            "pain_alert": False,
            "sleep_level": None,
            "fatigue_level": None,
            "pain_level": None,
        }
    pain = answers.get("pain")
    pain_key = str(pain).lower() if pain is not None else ""
    sleep = answers.get("sleep")
    fatigue = answers.get("fatigue")
    return {
        "submitted": True,
        "sleep": sleep,
        "fatigue": fatigue,
        "pain": pain,
        "pain_label": PAIN_CHOICE_LABELS.get(pain_key, pain),
        "pain_note": answers.get("pain_note"),
        "pain_alert": pain_key in PAIN_POSITIVE_VALUES,
        "sleep_level": scale5_level(sleep),
        "fatigue_level": scale5_level(fatigue),
        "pain_level": pain_level(pain_key),
    }


def coach_dashboard_rows(db: Session, user: User, day: date, team_id: int | None = None) -> list[dict]:
    athletes = team_roster(db, user)
    if team_id is not None:
        athletes = [athlete for athlete in athletes if athlete.home_team_id == team_id]
    ids = [athlete.id for athlete in athletes]
    wellness = morning_answers_today(db, ids, day)
    missing_rpe = missing_rpe_counts(db, ids)
    rows = []
    for athlete in athletes:
        answers = wellness.get(athlete.id)
        checkin = wellness_summary(answers)
        checkin["required"] = athlete_morning_enabled(athlete)
        metrics = athlete_load_metrics(db, athlete.id, day)
        marks = []
        if missing_rpe.get(athlete.id):
            marks.append({"level": "watch", "text": f"Нет RPE: {missing_rpe[athlete.id]}"})
        if checkin["required"] and checkin["pain_alert"]:
            marks.append({"level": "high", "text": "Боль / дискомфорт"})
        if metrics["acwr_ready"] and metrics["acwr_level"] == "high":
            marks.append({"level": "high", "text": "ACWR высокий"})
        elif metrics["acwr_ready"] and metrics["acwr_level"] == "watch":
            marks.append({"level": "watch", "text": "ACWR вне зоны"})
        if metrics["monotony_ready"] and metrics["monotony_level"] == "high":
            marks.append({"level": "high", "text": "Высокая монотония"})
        rows.append(
            {
                "obj": athlete,
                "team": athlete.home_team.name if athlete.home_team else "—",
                "checkin": checkin,
                "metrics": metrics,
                "marks": marks,
                "flag": load_flag(db, athlete, day),
                "missing_rpe": missing_rpe.get(athlete.id, 0),
            }
        )
    return rows


def athlete_card_data(db: Session, athlete: AthleteProfile, day: date) -> dict:
    start = day - timedelta(days=27)
    loads = athlete_loads(db, athlete.id, start, day)
    for item in loads:
        item["session_type_label"] = SESSION_TYPES.get(item["session_type"], item["session_type"])
        item["status_label"] = "сдал" if item["status"] == "submitted" else "нет ответа"
        item["rpe_level"] = rpe_level(item["rpe"])
    daily_rows = athlete_metric_history(db, athlete, day, 28)
    wellness_rows = (
        db.query(SurveyResponse)
        .filter(SurveyResponse.athlete_id == athlete.id, SurveyResponse.session_id.is_(None))
        .order_by(SurveyResponse.response_date.desc())
        .limit(28)
        .all()
    )
    wellness = []
    today_answers = None
    for row in wellness_rows:
        answers = {answer.question.key: answer.value_text for answer in row.answers}
        extras = {
            key: value
            for key, value in answers.items()
            if key not in {"sleep", "fatigue", "pain", "pain_note"}
        }
        pain_key = str(answers.get("pain") or "").lower()
        item = {
            "date": row.response_date.isoformat(),
            "answers": answers,
            "extras": extras,
            "pain_label": PAIN_CHOICE_LABELS.get(pain_key, answers.get("pain")),
            "sleep_level": scale5_level(answers.get("sleep")),
            "fatigue_level": scale5_level(answers.get("fatigue")),
            "pain_level": pain_level(pain_key),
        }
        wellness.append(item)
        if row.response_date == day:
            today_answers = answers
    today_checkin = wellness_summary(today_answers)
    today_checkin["required"] = athlete_morning_enabled(athlete)
    missing_rpe = missing_rpe_counts(db, [athlete.id]).get(athlete.id, 0)
    invite = (
        db.query(Invite)
        .filter(
            Invite.athlete_id == athlete.id,
            Invite.used_at.is_(None),
            Invite.expires_at >= utcnow(),
        )
        .order_by(Invite.created_at.desc())
        .first()
    )
    by_team: dict[str, int] = {}
    for item in loads:
        by_team[item["team"]] = by_team.get(item["team"], 0) + (item["load"] or 0)
    marks = []
    if today_checkin["required"] and not today_checkin["submitted"]:
        marks.append({"level": "watch", "text": "Сегодня не отметился"})
    if missing_rpe:
        marks.append({"level": "watch", "text": f"Нет RPE: {missing_rpe}"})
    if today_checkin["required"] and today_checkin["pain_alert"]:
        marks.append({"level": "high", "text": "Боль / дискомфорт"})
    metrics = athlete_load_metrics(db, athlete.id, day)
    if metrics["acwr_ready"] and metrics["acwr_level"] == "high":
        marks.append({"level": "high", "text": "ACWR высокий"})
    elif metrics["acwr_ready"] and metrics["acwr_level"] == "watch":
        marks.append({"level": "watch", "text": "ACWR вне зоны"})
    if metrics["monotony_ready"] and metrics["monotony_level"] == "high":
        marks.append({"level": "high", "text": "Высокая монотония"})
    return {
        "loads": loads,
        "daily_rows": daily_rows,
        "wellness": wellness,
        "today_checkin": today_checkin,
        "morning_required": today_checkin["required"],
        "missing_rpe": missing_rpe,
        "metrics": metrics,
        "week_load": athlete_week_load(db, athlete.id, day),
        "period_load": sum(item["load"] or 0 for item in loads),
        "by_team": by_team,
        "flag": load_flag(db, athlete, day),
        "marks": marks,
        "bind_label": BIND_LABELS.get(athlete.bind_status, athlete.bind_status),
        "invite": invite,
    }


def group_rows_by_team(rows: list[dict]) -> list[dict]:
    groups: list[dict] = []
    current = None
    for row in rows:
        if current is None or current["team"] != row["team"]:
            current = {"team": row["team"], "rows": []}
            groups.append(current)
        current["rows"].append(row)
    return groups


def team_schedule_calendar(db: Session, user: User, today: date, team_id: int | None = None) -> dict:
    team_ids = coach_team_ids(db, user)
    if team_id is not None:
        team_ids = [team_id] if team_id in team_ids else []
    current_week_start, _ = week_bounds(today)
    week_start = current_week_start + timedelta(days=CALENDAR_WEEKS[0][0] * 7)
    week_end = current_week_start + timedelta(days=CALENDAR_WEEKS[-1][0] * 7 + 6)
    start_dt = datetime.combine(week_start, time.min)
    end_dt = datetime.combine(week_end + timedelta(days=1), time.min)
    sessions = (
        db.query(TrainingSession)
        .filter(
            TrainingSession.club_id == user.club_id,
            TrainingSession.team_id.in_(team_ids or [-1]),
            TrainingSession.starts_at >= start_dt,
            TrainingSession.starts_at < end_dt,
        )
        .order_by(TrainingSession.starts_at, TrainingSession.id)
        .all()
    )
    by_day: dict[date, list[dict]] = {}
    for session in sessions:
        day = session.starts_at.date()
        submitted = sum(1 for participant in session.participants if participant.status == "submitted")
        players = len(session.participants)
        rpe_values = [participant.rpe for participant in session.participants if participant.rpe is not None]
        avg_rpe = round(sum(rpe_values) / len(rpe_values), 1) if rpe_values else None
        by_day.setdefault(day, []).append(
            {
                "id": session.id,
                "title": session.title,
                "team": session.team.name if session.team else "—",
                "time": session.starts_at.strftime("%H:%M"),
                "duration_min": session_minutes(session),
                "session_type": session.session_type,
                "type_label": SESSION_TYPES.get(session.session_type, session.session_type),
                "status": session.status,
                "status_label": SESSION_STATUS_LABELS.get(session.status, session.status),
                "players": players,
                "submitted": submitted,
                "avg_rpe": avg_rpe,
                "avg_rpe_level": rpe_level(round(avg_rpe)) if avg_rpe is not None else None,
                "pending_rpe": session.rpe_requested_at is not None and submitted < players,
                "rpe_requested": session.rpe_requested_at is not None,
                "rpe_at": (session.ends_at + RPE_REQUEST_DELAY).strftime("%H:%M"),
            }
        )
    weeks = []
    for week_offset, title in CALENDAR_WEEKS:
        days = []
        week_monday = current_week_start + timedelta(days=week_offset * 7)
        for offset in range(7):
            day = week_monday + timedelta(days=offset)
            days.append(
                {
                    "date": day,
                    "date_iso": day.isoformat(),
                    "weekday": WEEKDAYS[day.weekday()],
                    "day_num": day.day,
                    "month": MONTHS_SHORT[day.month - 1],
                    "is_today": day == today,
                    "is_weekend": day.weekday() >= 5,
                    "sessions": by_day.get(day, []),
                }
            )
        weeks.append(
            {
                "title": title,
                "range": f"{days[0]['date'].strftime('%d.%m')} – {days[-1]['date'].strftime('%d.%m')}",
                "days": days,
            }
        )
    return {
        "start": week_start,
        "end": week_end,
        "weeks": weeks,
        "show_team": team_id is None and len(team_ids) > 1,
    }
