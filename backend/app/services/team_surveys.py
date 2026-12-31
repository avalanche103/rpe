from sqlalchemy.orm import Session

from app.models import AthleteProfile, Notification, Team, TrainingSession


def team_morning_enabled(team: Team | None) -> bool:
    if team is None:
        return True
    return team.morning_enabled is not False


def team_rpe_enabled(team: Team | None) -> bool:
    if team is None:
        return True
    return team.rpe_enabled is not False


def athlete_morning_enabled(athlete: AthleteProfile) -> bool:
    return team_morning_enabled(athlete.home_team)


def session_rpe_enabled(session: TrainingSession) -> bool:
    return team_rpe_enabled(session.team)


def apply_team_surveys(team: Team, morning_enabled: bool, rpe_enabled: bool) -> None:
    team.morning_enabled = bool(morning_enabled)
    team.rpe_enabled = bool(rpe_enabled)


def cancel_disabled_notifications(db: Session, team: Team) -> None:
    athlete_ids = [
        row[0]
        for row in db.query(AthleteProfile.id).filter(AthleteProfile.home_team_id == team.id).all()
    ]
    if not team_morning_enabled(team) and athlete_ids:
        pending = (
            db.query(Notification)
            .filter(
                Notification.athlete_id.in_(athlete_ids),
                Notification.kind == "morning",
                Notification.status == "pending",
            )
            .all()
        )
        for item in pending:
            item.status = "failed"
    if not team_rpe_enabled(team):
        session_ids = [
            row[0]
            for row in db.query(TrainingSession.id).filter(TrainingSession.team_id == team.id).all()
        ]
        if session_ids:
            pending = (
                db.query(Notification)
                .filter(
                    Notification.session_id.in_(session_ids),
                    Notification.kind.in_(("rpe", "reminder")),
                    Notification.status == "pending",
                )
                .all()
            )
            for item in pending:
                item.status = "failed"


def notification_allowed(item: Notification) -> bool:
    if item.kind == "morning":
        return athlete_morning_enabled(item.athlete)
    if item.kind in {"rpe", "reminder"}:
        if item.session is None:
            return True
        return session_rpe_enabled(item.session)
    return True
