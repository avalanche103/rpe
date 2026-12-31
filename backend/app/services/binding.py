from datetime import timedelta

from sqlalchemy.orm import Session

from app.constants import BIND_BOUND, BIND_NO_USERNAME, BIND_UNBOUND
from app.models import AthleteProfile, Invite
from app.security import new_invite_token
from app.services.usernames import normalize_username
from app.timeutil import utcnow


def bind_by_username(db: Session, username: str | None, telegram_id: int) -> tuple[AthleteProfile | None, str]:
    existing = db.query(AthleteProfile).filter(AthleteProfile.telegram_id == telegram_id).one_or_none()
    if existing:
        return existing, "already_bound"

    normalized = normalize_username(username)
    if not normalized:
        return None, "no_username"

    athlete = (
        db.query(AthleteProfile)
        .filter(
            AthleteProfile.telegram_username == normalized,
            AthleteProfile.is_active.is_(True),
        )
        .one_or_none()
    )
    if athlete is None:
        return None, "not_in_roster"
    if athlete.telegram_id and athlete.telegram_id != telegram_id:
        return None, "username_taken"

    athlete.telegram_id = telegram_id
    athlete.bind_status = BIND_BOUND
    db.commit()
    db.refresh(athlete)
    return athlete, "bound"


def create_invite(db: Session, athlete: AthleteProfile, hours: int = 72) -> Invite:
    invite = Invite(
        club_id=athlete.club_id,
        athlete_id=athlete.id,
        token=new_invite_token(),
        expires_at=utcnow() + timedelta(hours=hours),
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)
    return invite


def bind_by_invite(
    db: Session, token: str, telegram_id: int, username: str | None
) -> tuple[AthleteProfile | None, str]:
    invite = db.query(Invite).filter(Invite.token == token).one_or_none()
    if invite is None:
        return None, "invite_invalid"
    if invite.used_at is not None:
        return None, "invite_used"
    if invite.expires_at < utcnow():
        return None, "invite_expired"

    existing = db.query(AthleteProfile).filter(AthleteProfile.telegram_id == telegram_id).one_or_none()
    if existing and existing.id != invite.athlete_id:
        return None, "telegram_taken"

    athlete = db.get(AthleteProfile, invite.athlete_id)
    if athlete is None or not athlete.is_active:
        return None, "athlete_missing"

    athlete.telegram_id = telegram_id
    normalized = normalize_username(username)
    if normalized:
        clash = (
            db.query(AthleteProfile)
            .filter(
                AthleteProfile.club_id == athlete.club_id,
                AthleteProfile.telegram_username == normalized,
                AthleteProfile.id != athlete.id,
            )
            .one_or_none()
        )
        if clash is None:
            athlete.telegram_username = normalized
    athlete.bind_status = BIND_BOUND if athlete.telegram_username else BIND_NO_USERNAME
    if athlete.telegram_id:
        athlete.bind_status = BIND_BOUND
    invite.used_at = utcnow()
    db.commit()
    db.refresh(athlete)
    return athlete, "bound"


def refresh_bind_status(athlete: AthleteProfile) -> None:
    if athlete.telegram_id:
        athlete.bind_status = BIND_BOUND
    elif not athlete.telegram_username:
        athlete.bind_status = BIND_NO_USERNAME
    else:
        athlete.bind_status = BIND_UNBOUND
