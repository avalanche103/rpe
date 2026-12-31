from sqlalchemy.orm import Session

from app.constants import ROLE_ADMIN
from app.models import AthleteProfile, CoachTeam, Questionnaire, SessionParticipant, Team, TrainingSession, User


def coach_team_ids(db: Session, user: User) -> list[int]:
    if user.role == ROLE_ADMIN:
        return [team.id for team in db.query(Team).filter(Team.club_id == user.club_id).all()]
    return [link.team_id for link in db.query(CoachTeam).filter(CoachTeam.user_id == user.id).all()]


def accessible_teams(db: Session, user: User) -> list[Team]:
    team_ids = coach_team_ids(db, user)
    if not team_ids:
        return []
    return db.query(Team).filter(Team.id.in_(team_ids)).order_by(Team.name).all()


def can_access_team(db: Session, user: User, team_id: int) -> bool:
    return team_id in coach_team_ids(db, user)


def team_roster(db: Session, user: User) -> list[AthleteProfile]:
    team_ids = coach_team_ids(db, user)
    if not team_ids:
        return []
    return (
        db.query(AthleteProfile)
        .filter(
            AthleteProfile.club_id == user.club_id,
            AthleteProfile.is_active.is_(True),
            AthleteProfile.home_team_id.in_(team_ids),
        )
        .order_by(AthleteProfile.home_team_id, AthleteProfile.full_name)
        .all()
    )


def visible_athletes(db: Session, user: User) -> list[AthleteProfile]:
    query = db.query(AthleteProfile).filter(
        AthleteProfile.club_id == user.club_id, AthleteProfile.is_active.is_(True)
    )
    athletes = query.order_by(AthleteProfile.full_name).all()
    if user.role == ROLE_ADMIN:
        return athletes
    team_ids = set(coach_team_ids(db, user))
    if not team_ids:
        return []
    appeared = {
        row[0]
        for row in db.query(SessionParticipant.athlete_id)
        .join(TrainingSession, TrainingSession.id == SessionParticipant.session_id)
        .filter(TrainingSession.team_id.in_(team_ids))
        .all()
    }
    return [
        athlete
        for athlete in athletes
        if athlete.home_team_id in team_ids or athlete.id in appeared
    ]


def can_view_athlete(db: Session, user: User, athlete: AthleteProfile) -> bool:
    if athlete.club_id != user.club_id:
        return False
    if user.role == ROLE_ADMIN:
        return True
    return athlete.id in {item.id for item in visible_athletes(db, user)}


def can_edit_questionnaire(db: Session, user: User, questionnaire: Questionnaire) -> bool:
    if questionnaire.club_id != user.club_id:
        return False
    if user.role == ROLE_ADMIN:
        return True
    if questionnaire.team_id is None:
        return False
    return can_access_team(db, user, questionnaire.team_id)
