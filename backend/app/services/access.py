from sqlalchemy.orm import Session

from app.constants import ROLE_ADMIN, ROLE_COACH, ROLE_DIRECTOR
from app.models import AthleteProfile, CoachTeam, Questionnaire, SessionParticipant, Team, TrainingSession, User


def can_manage_club(user: User) -> bool:
    return user.role == ROLE_ADMIN


def can_view_all(user: User) -> bool:
    return user.role in {ROLE_ADMIN, ROLE_DIRECTOR}


def can_manage_staff(user: User) -> bool:
    return user.role in {ROLE_ADMIN, ROLE_DIRECTOR}


def can_write_sport(user: User) -> bool:
    return user.role in {ROLE_ADMIN, ROLE_COACH}


def assignable_roles(user: User) -> list[str]:
    if can_manage_club(user):
        return [ROLE_COACH, ROLE_DIRECTOR, ROLE_ADMIN]
    if can_manage_staff(user):
        return [ROLE_COACH, ROLE_DIRECTOR]
    return []


def resolve_staff_role(actor: User, role: str | None) -> str:
    requested = (role or ROLE_COACH).strip()
    if requested in assignable_roles(actor):
        return requested
    return ROLE_COACH


def coach_team_ids(db: Session, user: User) -> list[int]:
    if can_view_all(user):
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
    if can_view_all(user):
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
    if can_view_all(user):
        return True
    return athlete.id in {item.id for item in visible_athletes(db, user)}


def can_edit_questionnaire(db: Session, user: User, questionnaire: Questionnaire) -> bool:
    if questionnaire.club_id != user.club_id:
        return False
    if not can_write_sport(user):
        return False
    if can_manage_club(user):
        return True
    if questionnaire.team_id is None:
        return False
    return can_access_team(db, user, questionnaire.team_id)


def club_coaches(db: Session, club_id: int, active_only: bool = True) -> list[User]:
    query = db.query(User).filter(User.club_id == club_id, User.role == ROLE_COACH)
    if active_only:
        query = query.filter(User.is_active.is_(True))
    return query.order_by(User.full_name).all()
