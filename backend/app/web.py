from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import get_settings
from app.constants import BIND_LABELS, FOSTER_LABELS, PAIN_CHOICE_LABELS, ROLE_ADMIN, ROLE_COACH, ROLE_LABELS, SESSION_TYPE_TRAINING, SESSION_TYPES
from app.db import get_db
from app.models import AthleteProfile, Club, CoachTeam, Question, Questionnaire, Team, TrainingSession, User
from app.security import create_access_token, hash_password, verify_password
from app.services.access import (
    accessible_teams,
    assignable_roles,
    can_access_team,
    can_edit_questionnaire,
    can_manage_club,
    can_manage_staff,
    can_view_athlete,
    can_write_sport,
    club_coaches,
    coach_team_ids,
    resolve_staff_role,
    visible_athletes,
)
from app.services.dashboard import athlete_card_data, coach_dashboard_rows, group_rows_by_team, team_schedule_calendar
from app.services.questionnaires import can_delete_question, ensure_team_morning_questionnaire, serialize_questions
from app.services.backup import create_backup, list_backups, restore_database, safe_backup_path
from app.services.binding import create_invite, refresh_bind_status
from app.services.usernames import normalize_username
from app.timeutil import club_now, club_today, utcnow

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))
router = APIRouter()


def current_user_optional(request: Request, db: Session) -> User | None:
    token = request.cookies.get(get_settings().cookie_name)
    if not token:
        return None
    try:
        from app.security import decode_access_token

        payload = decode_access_token(token)
    except Exception:
        return None
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        return None
    return user


def render(request: Request, name: str, user: User | None = None, **context):
    context.update(
        {
            "request": request,
            "user": user,
            "app_name": get_settings().app_name,
            "can_write": bool(user and can_write_sport(user)),
            "can_manage_staff": bool(user and can_manage_staff(user)),
            "is_admin": bool(user and can_manage_club(user)),
            "role_labels": ROLE_LABELS,
        }
    )
    return TEMPLATES.TemplateResponse(request, name, context)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    user = current_user_optional(request, db)
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "login.html", registered=request.query_params.get("registered"))


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.email == email.lower().strip()).one_or_none()
    if user is None or not verify_password(password, user.password_hash):
        return render(request, "login.html", error="Неверный email или пароль")
    if not user.is_active:
        return render(request, "login.html", error="Доступ ещё не подтверждён")
    token = create_access_token(user.id, user.club_id, user.role)
    response = RedirectResponse("/", status_code=303)
    settings = get_settings()
    response.set_cookie(settings.cookie_name, token, httponly=True, samesite="lax")
    return response


@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request, db: Session = Depends(get_db)):
    user = current_user_optional(request, db)
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "register.html", error=request.query_params.get("error"))


@router.post("/register")
def register_submit(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = current_user_optional(request, db)
    if user:
        return RedirectResponse("/", status_code=303)
    name = full_name.strip()
    mail = email.lower().strip()
    if not name or not mail or not password:
        return RedirectResponse("/register?error=empty", status_code=303)
    clash = db.query(User).filter(User.email == mail).one_or_none()
    if clash:
        return RedirectResponse("/register?error=email_taken", status_code=303)
    club = db.query(Club).order_by(Club.id.asc()).first()
    if club is None:
        return RedirectResponse("/register?error=empty", status_code=303)
    db.add(
        User(
            club_id=club.id,
            email=mail,
            password_hash=hash_password(password),
            full_name=name,
            role="coach",
            is_active=False,
        )
    )
    db.commit()
    return RedirectResponse("/login?registered=1", status_code=303)


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(get_settings().cookie_name)
    return response


def require_web_user(request: Request, db: Session) -> User | RedirectResponse:
    user = current_user_optional(request, db)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    return user


def require_web_admin(request: Request, db: Session) -> User | RedirectResponse:
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if not can_manage_club(user):
        return RedirectResponse("/", status_code=303)
    return user


def require_web_staff(request: Request, db: Session) -> User | RedirectResponse:
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if not can_manage_staff(user):
        return RedirectResponse("/", status_code=303)
    return user


def require_web_writer(request: Request, db: Session) -> User | RedirectResponse:
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if not can_write_sport(user):
        return RedirectResponse("/", status_code=303)
    return user


def _selected_home_team(db: Session, user: User, team_id: int | None):
    teams = accessible_teams(db, user)
    selected = next((team for team in teams if team.id == team_id), None) if team_id else None
    if selected is None and teams:
        selected = teams[0]
    return teams, selected


@router.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    db: Session = Depends(get_db),
    team_id: int | None = None,
    tab: str | None = None,
):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    today = club_today(user.club.timezone)
    teams, selected_team = _selected_home_team(db, user, team_id)
    selected_id = selected_team.id if selected_team else None
    rows = coach_dashboard_rows(db, user, today, selected_id)
    return render(
        request,
        "dashboard.html",
        user,
        groups=group_rows_by_team(rows),
        today=today,
        roster_count=len(rows),
        missing_checkin=sum(
            1 for row in rows if row["checkin"].get("required", True) and not row["checkin"]["submitted"]
        ),
        show_checkin=any(row["checkin"].get("required", True) for row in rows),
        calendar=team_schedule_calendar(db, user, today, selected_id),
        teams=teams,
        selected_team=selected_team,
        home_tab="calendar" if tab == "calendar" else "players",
        can_create=can_write_sport(user) and bool(teams),
    )


@router.get("/athletes/new", response_class=HTMLResponse)
def athletes_new_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    teams = db.query(Team).filter(Team.id.in_(coach_team_ids(db, user) or [-1])).order_by(Team.name).all()
    default_team_id = teams[0].id if teams else None
    raw_team_id = request.query_params.get("team_id")
    if raw_team_id:
        try:
            requested_team_id = int(raw_team_id)
        except ValueError:
            requested_team_id = None
        if requested_team_id and any(team.id == requested_team_id for team in teams):
            default_team_id = requested_team_id
    return render(
        request,
        "athlete_new.html",
        user,
        teams=teams,
        default_team_id=default_team_id,
        error=request.query_params.get("error"),
    )


@router.post("/athletes/bulk")
def athletes_bulk_create(
    request: Request,
    home_team_id: int = Form(...),
    players_text: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if not can_access_team(db, user, home_team_id):
        return RedirectResponse("/athletes/new", status_code=303)
    created = 0
    for raw_line in players_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        username = None
        name = line
        if "@" in line:
            name_part, _, user_part = line.rpartition("@")
            if name_part.strip():
                name = name_part.strip(" ,;\t")
                username = normalize_username(user_part)
        name = name.strip(" ,;")
        if not name:
            continue
        if username:
            clash = (
                db.query(AthleteProfile)
                .filter(AthleteProfile.club_id == user.club_id, AthleteProfile.telegram_username == username)
                .one_or_none()
            )
            if clash:
                username = None
        athlete = AthleteProfile(
            club_id=user.club_id,
            home_team_id=home_team_id,
            full_name=name,
            telegram_username=username,
        )
        refresh_bind_status(athlete)
        db.add(athlete)
        created += 1
    db.commit()
    return RedirectResponse(f"/athletes?created={created}&team_id={home_team_id}", status_code=303)


@router.get("/athletes", response_class=HTMLResponse)
def athletes_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    athletes = visible_athletes(db, user)
    teams = accessible_teams(db, user)
    team_map = {team.id: team for team in teams}
    for athlete in athletes:
        if athlete.home_team_id not in team_map and athlete.home_team is not None:
            team_map[athlete.home_team_id] = athlete.home_team
    grouped_teams = sorted(team_map.values(), key=lambda team: team.name)
    groups = [
        {
            "team": team,
            "athletes": [athlete for athlete in athletes if athlete.home_team_id == team.id],
        }
        for team in grouped_teams
    ]
    selected_team_id = groups[0]["team"].id if groups else None
    raw_team_id = request.query_params.get("team_id")
    if raw_team_id:
        try:
            requested_team_id = int(raw_team_id)
        except ValueError:
            requested_team_id = None
        if requested_team_id and any(group["team"].id == requested_team_id for group in groups):
            selected_team_id = requested_team_id
    return render(
        request,
        "athletes.html",
        user,
        athletes=athletes,
        groups=groups,
        selected_team_id=selected_team_id,
        bot_username=get_settings().bot_username,
        bind_labels=BIND_LABELS,
        can_create=can_write_sport(user) and bool(coach_team_ids(db, user)),
    )


@router.post("/athletes")
def athletes_create(
    request: Request,
    full_name: str = Form(...),
    home_team_id: int = Form(...),
    telegram_username: str = Form(""),
    next: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    fallback = "/athletes/new"
    if not can_access_team(db, user, home_team_id):
        return RedirectResponse(fallback, status_code=303)
    name = full_name.strip()
    if not name:
        return RedirectResponse(f"{fallback}?error=empty_name", status_code=303)
    username = normalize_username(telegram_username)
    if username:
        clash = (
            db.query(AthleteProfile)
            .filter(AthleteProfile.club_id == user.club_id, AthleteProfile.telegram_username == username)
            .one_or_none()
        )
        if clash:
            return RedirectResponse(f"{fallback}?error=username_taken", status_code=303)
    athlete = AthleteProfile(
        club_id=user.club_id,
        home_team_id=home_team_id,
        full_name=name,
        telegram_username=username,
    )
    refresh_bind_status(athlete)
    db.add(athlete)
    db.commit()
    db.refresh(athlete)
    return RedirectResponse(f"/athletes/{athlete.id}?saved=1", status_code=303)


@router.post("/athletes/{athlete_id}/invite")
def athletes_invite(athlete_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        return RedirectResponse("/athletes", status_code=303)
    invite = create_invite(db, athlete)
    return RedirectResponse(f"/athletes/{athlete.id}?invite={invite.token}", status_code=303)


@router.get("/athletes/{athlete_id}", response_class=HTMLResponse)
def athlete_detail(athlete_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        return RedirectResponse("/athletes", status_code=303)
    today = club_today(user.club.timezone)
    teams = db.query(Team).filter(Team.id.in_(coach_team_ids(db, user) or [-1])).order_by(Team.name).all()
    if athlete.home_team and athlete.home_team not in teams:
        teams = [athlete.home_team] + teams
    card = athlete_card_data(db, athlete, today)
    invite_token = request.query_params.get("invite")
    bot_username = get_settings().bot_username
    invite_link = None
    if invite_token:
        invite_link = f"https://t.me/{bot_username}?start={invite_token}" if bot_username else invite_token
    elif card["invite"] is not None:
        invite_token = card["invite"].token
        invite_link = f"https://t.me/{bot_username}?start={invite_token}" if bot_username else invite_token
    return render(
        request,
        "athlete_detail.html",
        user,
        athlete=athlete,
        teams=teams,
        today=today,
        pain_labels=PAIN_CHOICE_LABELS,
        bind_labels=BIND_LABELS,
        foster=FOSTER_LABELS,
        invite_token=invite_token,
        invite_link=invite_link,
        saved=request.query_params.get("saved"),
        error=request.query_params.get("error"),
        **card,
    )


@router.post("/athletes/{athlete_id}")
def athlete_update(
    athlete_id: int,
    request: Request,
    full_name: str = Form(...),
    home_team_id: int = Form(...),
    telegram_username: str = Form(""),
    is_active: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        return RedirectResponse("/athletes", status_code=303)
    name = full_name.strip()
    if not name:
        return RedirectResponse(f"/athletes/{athlete_id}?error=empty_name", status_code=303)
    athlete.full_name = name
    if can_access_team(db, user, home_team_id):
        athlete.home_team_id = home_team_id
    if athlete.telegram_id is None:
        username = normalize_username(telegram_username)
        if username:
            clash = (
                db.query(AthleteProfile)
                .filter(
                    AthleteProfile.club_id == user.club_id,
                    AthleteProfile.telegram_username == username,
                    AthleteProfile.id != athlete.id,
                )
                .one_or_none()
            )
            if clash:
                return RedirectResponse(f"/athletes/{athlete_id}?error=username_taken", status_code=303)
        athlete.telegram_username = username
        refresh_bind_status(athlete)
    athlete.is_active = is_active == "on"
    db.commit()
    if not athlete.is_active:
        return RedirectResponse("/athletes?saved=deactivated", status_code=303)
    return RedirectResponse(f"/athletes/{athlete_id}?saved=1", status_code=303)


@router.post("/athletes/{athlete_id}/unbind")
def athlete_unbind(athlete_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        return RedirectResponse("/athletes", status_code=303)
    athlete.telegram_id = None
    refresh_bind_status(athlete)
    db.commit()
    return RedirectResponse(f"/athletes/{athlete_id}?saved=unbound", status_code=303)


@router.post("/athletes/{athlete_id}/sessions/{session_id}")
def athlete_session_update(
    athlete_id: int,
    session_id: int,
    request: Request,
    duration_min: str = Form(""),
    rpe: str = Form(""),
    pain_flag: str | None = Form(None),
    pain_note: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    athlete = db.get(AthleteProfile, athlete_id)
    if athlete is None or not can_view_athlete(db, user, athlete):
        return RedirectResponse("/athletes", status_code=303)
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse(f"/athletes/{athlete_id}?error=session", status_code=303)
    from app.models import SessionParticipant

    participant = (
        db.query(SessionParticipant)
        .filter(SessionParticipant.session_id == session.id, SessionParticipant.athlete_id == athlete.id)
        .one_or_none()
    )
    if participant is None:
        return RedirectResponse(f"/athletes/{athlete_id}?error=session", status_code=303)
    if duration_min.strip():
        minutes = int(duration_min)
        if minutes < 1 or minutes > 300:
            return RedirectResponse(f"/athletes/{athlete_id}?error=minutes", status_code=303)
        participant.duration_min = minutes
    if rpe.strip():
        value = int(rpe)
        if value < 0 or value > 10:
            return RedirectResponse(f"/athletes/{athlete_id}?error=rpe", status_code=303)
        participant.rpe = value
        participant.rpe_submitted_at = utcnow()
        participant.status = "submitted"
    participant.pain_flag = pain_flag == "on"
    participant.pain_note = pain_note.strip() or None
    db.commit()
    return RedirectResponse(f"/athletes/{athlete_id}?saved=session", status_code=303)


@router.get("/sessions/new", response_class=HTMLResponse)
def sessions_new_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    team_ids = coach_team_ids(db, user)
    teams = db.query(Team).filter(Team.id.in_(team_ids or [-1])).order_by(Team.name).all()
    club_athletes = (
        db.query(AthleteProfile)
        .filter(AthleteProfile.club_id == user.club_id, AthleteProfile.is_active.is_(True))
        .order_by(AthleteProfile.full_name)
        .all()
    )
    now = club_now(user.club.timezone)
    default_start = now.strftime("%Y-%m-%dT%H:%M")
    default_team_id = teams[0].id if teams else None
    raw_team_id = request.query_params.get("team_id")
    if raw_team_id:
        try:
            requested_team_id = int(raw_team_id)
        except ValueError:
            requested_team_id = None
        if requested_team_id and can_access_team(db, user, requested_team_id):
            default_team_id = requested_team_id
    raw_date = request.query_params.get("date")
    if raw_date:
        try:
            chosen = datetime.fromisoformat(raw_date).date()
        except ValueError:
            chosen = None
        if chosen:
            if chosen == now.date():
                default_start = now.strftime("%Y-%m-%dT%H:%M")
            else:
                default_start = f"{chosen.isoformat()}T10:00"
    return render(
        request,
        "session_new.html",
        user,
        teams=teams,
        club_athletes=club_athletes,
        session_types=SESSION_TYPES,
        default_start=default_start,
        default_team_id=default_team_id,
    )


@router.get("/sessions", response_class=HTMLResponse)
def sessions_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    team_ids = coach_team_ids(db, user)
    sessions = (
        db.query(TrainingSession)
        .filter(TrainingSession.club_id == user.club_id, TrainingSession.team_id.in_(team_ids or [-1]))
        .order_by(TrainingSession.starts_at.desc())
        .all()
    )
    return render(
        request,
        "sessions.html",
        user,
        sessions=sessions,
        deleted=request.query_params.get("deleted"),
        status_labels={"planned": "запланировано", "finished": "завершено", "cancelled": "отменено"},
        can_create=can_write_sport(user) and bool(team_ids),
    )


@router.post("/sessions")
async def sessions_create(
    request: Request,
    team_id: int = Form(...),
    title: str = Form("Занятие"),
    session_type: str = Form("training"),
    starts_at: str = Form(...),
    duration_min: int = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if not can_access_team(db, user, team_id):
        return RedirectResponse("/sessions", status_code=303)
    if session_type not in SESSION_TYPES:
        session_type = SESSION_TYPE_TRAINING
    form = await request.form()
    athlete_ids = [int(v) for v in form.getlist("athlete_ids")]
    start = datetime.fromisoformat(starts_at)
    session = TrainingSession(
        club_id=user.club_id,
        team_id=team_id,
        title=title.strip() or "Занятие",
        session_type=session_type,
        starts_at=start,
        ends_at=start + timedelta(minutes=duration_min),
        duration_min=duration_min,
    )
    db.add(session)
    db.flush()
    from app.models import SessionParticipant

    club_athlete_ids = {
        a.id
        for a in db.query(AthleteProfile).filter(AthleteProfile.club_id == user.club_id, AthleteProfile.id.in_(athlete_ids or [-1]))
    }
    for athlete_id in club_athlete_ids:
        db.add(SessionParticipant(session_id=session.id, athlete_id=athlete_id))
    db.commit()
    return RedirectResponse(f"/sessions/{session.id}", status_code=303)


@router.get("/sessions/{session_id}", response_class=HTMLResponse)
def session_detail(session_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    club_athletes = (
        db.query(AthleteProfile)
        .filter(AthleteProfile.club_id == user.club_id, AthleteProfile.is_active.is_(True))
        .order_by(AthleteProfile.full_name)
        .all()
    )
    selected = {p.athlete_id for p in session.participants}
    unbound_rpe = [
        p.athlete.full_name
        for p in session.participants
        if p.rpe is None and p.athlete.telegram_id is None
    ]
    from app.services.jobs import session_has_started

    return render(
        request,
        "session_detail.html",
        user,
        session=session,
        club_athletes=club_athletes,
        selected=selected,
        unbound_rpe=unbound_rpe,
        foster=FOSTER_LABELS,
        session_types=SESSION_TYPES,
        start_value=session.starts_at.strftime("%Y-%m-%dT%H:%M"),
        can_start_rpe_early=(
            can_write_sport(user)
            and session.rpe_requested_at is None
            and session_has_started(db, session)
            and session.team is not None
            and session.team.rpe_enabled is not False
        ),
        rpe_enabled=session.team is None or session.team.rpe_enabled is not False,
        saved=request.query_params.get("saved"),
        error=request.query_params.get("error"),
    )


@router.post("/sessions/{session_id}/roster")
async def session_roster(session_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    form = await request.form()
    athlete_ids = [int(v) for v in form.getlist("athlete_ids")]
    from app.api.sessions import _set_roster

    _set_roster(db, user.club_id, session, athlete_ids)
    db.commit()
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


@router.post("/sessions/{session_id}/title")
def session_update_title(
    session_id: int,
    request: Request,
    title: str = Form(...),
    session_type: str = Form("training"),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    name = title.strip()
    if not name:
        return RedirectResponse(f"/sessions/{session_id}?error=title", status_code=303)
    session.title = name
    if session_type in SESSION_TYPES:
        session.session_type = session_type
    db.commit()
    return RedirectResponse(f"/sessions/{session_id}?saved=title", status_code=303)


@router.post("/sessions/{session_id}/start")
def session_update_start(
    session_id: int,
    request: Request,
    starts_at: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    try:
        start = datetime.fromisoformat(starts_at)
    except ValueError:
        return RedirectResponse(f"/sessions/{session_id}?error=start", status_code=303)
    session.starts_at = start
    session.ends_at = start + timedelta(minutes=session.duration_min)
    db.commit()
    return RedirectResponse(f"/sessions/{session_id}?saved=start", status_code=303)


@router.post("/sessions/{session_id}/duration")
def session_actual_duration(
    session_id: int,
    request: Request,
    actual_duration_min: int = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    if actual_duration_min < 1 or actual_duration_min > 300:
        return RedirectResponse(f"/sessions/{session_id}?error=minutes", status_code=303)
    session.actual_duration_min = actual_duration_min
    db.commit()
    return RedirectResponse(f"/sessions/{session_id}?saved=duration", status_code=303)


@router.post("/sessions/{session_id}/participants/{athlete_id}/minutes")
def session_participant_minutes(
    session_id: int,
    athlete_id: int,
    request: Request,
    duration_min: int = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    from app.models import SessionParticipant

    participant = (
        db.query(SessionParticipant)
        .filter(SessionParticipant.session_id == session.id, SessionParticipant.athlete_id == athlete_id)
        .one_or_none()
    )
    if participant is None:
        return RedirectResponse(f"/sessions/{session_id}", status_code=303)
    if duration_min < 1 or duration_min > 300:
        return RedirectResponse(f"/sessions/{session_id}?error=minutes", status_code=303)
    participant.duration_min = duration_min
    db.commit()
    return RedirectResponse(f"/sessions/{session_id}?saved=duration", status_code=303)


@router.post("/sessions/{session_id}/request-rpe")
def session_request_rpe(session_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    from app.services.jobs import request_session_rpe, session_has_started

    if not session_has_started(db, session):
        return RedirectResponse(f"/sessions/{session_id}?error=future", status_code=303)
    if session.team is not None and session.team.rpe_enabled is False:
        return RedirectResponse(f"/sessions/{session_id}?error=rpe_off", status_code=303)
    request_session_rpe(db, session)
    db.commit()
    return RedirectResponse(f"/sessions/{session_id}?saved=rpe", status_code=303)


@router.post("/sessions/{session_id}/delete")
def session_delete(session_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    from app.services.sessions import delete_training_session

    delete_training_session(db, session)
    db.commit()
    return RedirectResponse("/sessions?deleted=1", status_code=303)


@router.post("/sessions/{session_id}/finish")
def session_finish(session_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_writer(request, db)
    if isinstance(user, RedirectResponse):
        return user
    session = db.get(TrainingSession, session_id)
    if session is None or not can_access_team(db, user, session.team_id):
        return RedirectResponse("/sessions", status_code=303)
    session.status = "finished"
    db.commit()
    from app.services.jobs import enqueue_due_jobs

    enqueue_due_jobs(db)
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


@router.get("/questionnaires", response_class=HTMLResponse)
def questionnaires_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    team_ids = set(coach_team_ids(db, user))
    items = (
        db.query(Questionnaire)
        .filter(Questionnaire.club_id == user.club_id, Questionnaire.is_active.is_(True))
        .order_by(Questionnaire.kind.asc(), Questionnaire.team_id.asc(), Questionnaire.id.asc())
        .all()
    )
    questionnaires = []
    for item in items:
        if item.kind == "morning" and item.team_id is None:
            continue
        if item.team_id is not None and item.team_id not in team_ids:
            continue
        questionnaires.append(
            {
                "obj": item,
                "questions": serialize_questions(item, True),
                "can_edit": can_edit_questionnaire(db, user, item),
            }
        )
    return render(
        request,
        "questionnaires.html",
        user,
        questionnaires=questionnaires,
        is_admin=user.role == ROLE_ADMIN,
        saved=request.query_params.get("saved"),
        error=request.query_params.get("error"),
    )


@router.post("/questionnaires/{questionnaire_id}/name")
def questionnaires_rename(
    questionnaire_id: int,
    request: Request,
    name: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    questionnaire = db.get(Questionnaire, questionnaire_id)
    if questionnaire is None or not can_edit_questionnaire(db, user, questionnaire):
        return RedirectResponse("/questionnaires", status_code=303)
    title = name.strip()
    if not title:
        return RedirectResponse("/questionnaires?error=empty_name", status_code=303)
    questionnaire.name = title
    db.commit()
    return RedirectResponse("/questionnaires?saved=name", status_code=303)


@router.post("/questionnaires/{questionnaire_id}/questions")
def questionnaires_add(
    questionnaire_id: int,
    request: Request,
    prompt: str = Form(...),
    qtype: str = Form(...),
    required: str | None = Form(None),
    db: Session = Depends(get_db),
):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    questionnaire = db.get(Questionnaire, questionnaire_id)
    if questionnaire is None or questionnaire.club_id != user.club_id:
        return RedirectResponse("/questionnaires", status_code=303)
    if not can_edit_questionnaire(db, user, questionnaire):
        return RedirectResponse("/questionnaires", status_code=303)
    db.add(
        Question(
            questionnaire_id=questionnaire.id,
            key=f"custom_{len([q for q in questionnaire.questions if q.is_active]) + 1}",
            prompt=prompt.strip()[:300],
            qtype=qtype,
            required=required == "on",
            sort_order=len(questionnaire.questions) + 10,
            is_system=False,
            is_active=True,
        )
    )
    db.commit()
    return RedirectResponse("/questionnaires", status_code=303)


@router.post("/questionnaires/questions/{question_id}")
def questionnaires_update(
    question_id: int,
    request: Request,
    prompt: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    question = db.get(Question, question_id)
    if question is None or question.questionnaire.club_id != user.club_id:
        return RedirectResponse("/questionnaires", status_code=303)
    if not can_edit_questionnaire(db, user, question.questionnaire):
        return RedirectResponse("/questionnaires", status_code=303)
    text = prompt.strip()
    if text:
        question.prompt = text[:300]
        db.commit()
    return RedirectResponse("/questionnaires", status_code=303)


@router.post("/questionnaires/questions/{question_id}/delete")
def questionnaires_delete(question_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    question = db.get(Question, question_id)
    if question is None or question.questionnaire.club_id != user.club_id:
        return RedirectResponse("/questionnaires", status_code=303)
    if not can_edit_questionnaire(db, user, question.questionnaire):
        return RedirectResponse("/questionnaires", status_code=303)
    if can_delete_question(question):
        db.delete(question)
        db.commit()
    return RedirectResponse("/questionnaires", status_code=303)


@router.get("/export.csv")
def export_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    from app.api.dashboard import export_csv

    return export_csv(user=user, db=db)


@router.get("/teams", response_class=HTMLResponse)
def teams_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    teams = db.query(Team).filter(Team.club_id == user.club_id).order_by(Team.name).all()
    rows = []
    for team in teams:
        coaches = (
            db.query(User)
            .join(CoachTeam, CoachTeam.user_id == User.id)
            .filter(CoachTeam.team_id == team.id, User.role == ROLE_COACH)
            .order_by(User.full_name)
            .all()
        )
        players = (
            db.query(AthleteProfile)
            .filter(AthleteProfile.home_team_id == team.id, AthleteProfile.is_active.is_(True))
            .count()
        )
        rows.append(
            {
                "team": team,
                "coaches": coaches,
                "coach_ids": {coach.id for coach in coaches},
                "players": players,
                "morning_enabled": team.morning_enabled is not False,
                "rpe_enabled": team.rpe_enabled is not False,
            }
        )
    return render(
        request,
        "teams.html",
        user,
        rows=rows,
        coaches=club_coaches(db, user.club_id),
        error=request.query_params.get("error"),
        saved=request.query_params.get("saved"),
    )


@router.get("/teams/new", response_class=HTMLResponse)
def teams_new_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coaches = club_coaches(db, user.club_id)
    return render(request, "team_new.html", user, coaches=coaches, error=request.query_params.get("error"))


@router.post("/teams")
async def teams_create(
    request: Request,
    name: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    team_name = name.strip()
    if not team_name:
        return RedirectResponse("/teams/new?error=empty_name", status_code=303)
    clash = db.query(Team).filter(Team.club_id == user.club_id, Team.name == team_name).one_or_none()
    if clash:
        return RedirectResponse("/teams/new?error=name_taken", status_code=303)
    form = await request.form()
    team = Team(
        club_id=user.club_id,
        name=team_name,
        morning_enabled=form.get("morning_enabled") == "1",
        rpe_enabled=form.get("rpe_enabled") == "1",
    )
    db.add(team)
    db.flush()
    club = db.get(Club, user.club_id)
    if club is not None:
        ensure_team_morning_questionnaire(db, club, team)
    coach_ids = [int(v) for v in form.getlist("coach_ids")]
    for coach_id in coach_ids:
        coach = db.get(User, coach_id)
        if coach is None or coach.club_id != user.club_id or coach.role != ROLE_COACH:
            continue
        db.add(CoachTeam(user_id=coach.id, team_id=team.id))
    db.commit()
    return RedirectResponse("/teams", status_code=303)


@router.post("/teams/{team_id}/name")
def teams_rename(team_id: int, request: Request, name: str = Form(...), db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    team = db.get(Team, team_id)
    if team is None or team.club_id != user.club_id:
        return RedirectResponse("/teams", status_code=303)
    team_name = name.strip()
    if not team_name:
        return RedirectResponse("/teams?error=empty_name", status_code=303)
    clash = (
        db.query(Team)
        .filter(Team.club_id == user.club_id, Team.name == team_name, Team.id != team.id)
        .one_or_none()
    )
    if clash:
        return RedirectResponse("/teams?error=name_taken", status_code=303)
    team.name = team_name
    db.commit()
    return RedirectResponse("/teams?saved=name", status_code=303)


@router.post("/teams/{team_id}/surveys")
async def teams_update_surveys(team_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_admin(request, db)
    if isinstance(user, RedirectResponse):
        return user
    team = db.get(Team, team_id)
    if team is None or team.club_id != user.club_id:
        return RedirectResponse("/teams", status_code=303)
    form = await request.form()
    from app.services.team_surveys import apply_team_surveys, cancel_disabled_notifications

    apply_team_surveys(team, form.get("morning_enabled") == "1", form.get("rpe_enabled") == "1")
    cancel_disabled_notifications(db, team)
    db.commit()
    return RedirectResponse("/teams?saved=1", status_code=303)


@router.post("/teams/{team_id}/coaches")
async def teams_update_coaches(team_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    team = db.get(Team, team_id)
    if team is None or team.club_id != user.club_id:
        return RedirectResponse("/teams", status_code=303)
    form = await request.form()
    coach_ids = {int(v) for v in form.getlist("coach_ids")}
    valid_ids = {coach.id for coach in club_coaches(db, user.club_id)}
    coach_ids &= valid_ids
    links = (
        db.query(CoachTeam)
        .join(User, User.id == CoachTeam.user_id)
        .filter(CoachTeam.team_id == team.id, User.role == ROLE_COACH)
        .all()
    )
    for link in links:
        db.delete(link)
    db.flush()
    for coach_id in coach_ids:
        db.add(CoachTeam(user_id=coach_id, team_id=team.id))
    db.commit()
    return RedirectResponse("/teams?saved=coaches", status_code=303)


@router.get("/coaches", response_class=HTMLResponse)
def coaches_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coaches = db.query(User).filter(User.club_id == user.club_id).order_by(User.full_name).all()
    rows = []
    for coach in coaches:
        rows.append(
            {
                "coach": coach,
                "teams": [link.team.name for link in coach.team_links],
            }
        )
    return render(request, "coaches.html", user, rows=rows, saved=request.query_params.get("saved"))


@router.get("/coaches/new", response_class=HTMLResponse)
def coaches_new_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    teams = db.query(Team).filter(Team.club_id == user.club_id).order_by(Team.name).all()
    return render(
        request,
        "coach_new.html",
        user,
        teams=teams,
        assignable_roles=assignable_roles(user),
        error=request.query_params.get("error"),
    )


@router.get("/coaches/{coach_id}", response_class=HTMLResponse)
def coach_detail(coach_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coach = db.get(User, coach_id)
    if coach is None or coach.club_id != user.club_id:
        return RedirectResponse("/coaches", status_code=303)
    teams = db.query(Team).filter(Team.club_id == user.club_id).order_by(Team.name).all()
    return render(
        request,
        "coach_detail.html",
        user,
        coach=coach,
        teams=teams,
        team_ids={link.team_id for link in coach.team_links},
        assignable_roles=assignable_roles(user),
        can_edit_role=_can_edit_staff_role(user, coach),
        can_delete_staff=_can_delete_staff(db, user, coach),
        saved=request.query_params.get("saved"),
        error=request.query_params.get("error"),
    )


@router.post("/coaches")
async def coaches_create(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form(ROLE_COACH),
    db: Session = Depends(get_db),
):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    name = full_name.strip()
    mail = email.lower().strip()
    if not name or not mail or not password:
        return RedirectResponse("/coaches/new?error=empty", status_code=303)
    clash = db.query(User).filter(User.email == mail).one_or_none()
    if clash:
        return RedirectResponse("/coaches/new?error=email_taken", status_code=303)
    staff_role = resolve_staff_role(user, role)
    coach = User(
        club_id=user.club_id,
        email=mail,
        password_hash=hash_password(password),
        full_name=name,
        role=staff_role,
    )
    db.add(coach)
    db.flush()
    if staff_role == ROLE_COACH:
        form = await request.form()
        team_ids = [int(v) for v in form.getlist("team_ids")]
        for team_id in team_ids:
            if can_access_team(db, user, team_id):
                db.add(CoachTeam(user_id=coach.id, team_id=team_id))
    db.commit()
    return RedirectResponse(f"/coaches/{coach.id}", status_code=303)


def _set_coach_teams(db: Session, coach: User, team_ids: list[int], club_id: int) -> None:
    for link in list(coach.team_links):
        db.delete(link)
    db.flush()
    valid_ids = {
        team.id
        for team in db.query(Team).filter(Team.club_id == club_id, Team.id.in_(team_ids or [-1])).all()
    }
    for team_id in valid_ids:
        db.add(CoachTeam(user_id=coach.id, team_id=team_id))


def _active_admin_count(db: Session, club_id: int) -> int:
    return (
        db.query(User)
        .filter(User.club_id == club_id, User.role == ROLE_ADMIN, User.is_active.is_(True))
        .count()
    )


def _can_edit_staff_role(actor: User, coach: User) -> bool:
    if actor.id == coach.id:
        return False
    if coach.role == ROLE_ADMIN and not can_manage_club(actor):
        return False
    return bool(assignable_roles(actor))


def _can_delete_staff(db: Session, actor: User, coach: User) -> bool:
    if actor.id == coach.id:
        return False
    if coach.role == ROLE_ADMIN and not can_manage_club(actor):
        return False
    if coach.role == ROLE_ADMIN and coach.is_active and _active_admin_count(db, actor.club_id) <= 1:
        return False
    return True


def _apply_staff_role(db: Session, coach: User, role: str, team_ids: list[int], club_id: int) -> None:
    coach.role = role
    if role == ROLE_COACH:
        _set_coach_teams(db, coach, team_ids, club_id)
        return
    for link in list(coach.team_links):
        db.delete(link)


@router.post("/coaches/{coach_id}/name")
def coaches_rename(coach_id: int, request: Request, full_name: str = Form(...), db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coach = db.get(User, coach_id)
    if coach is None or coach.club_id != user.club_id:
        return RedirectResponse("/coaches", status_code=303)
    name = full_name.strip()
    if not name:
        return RedirectResponse(f"/coaches/{coach.id}?error=empty_name", status_code=303)
    coach.full_name = name
    db.commit()
    return RedirectResponse(f"/coaches/{coach.id}?saved=name", status_code=303)


@router.post("/coaches/{coach_id}/approve")
async def coaches_approve(coach_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coach = db.get(User, coach_id)
    if coach is None or coach.club_id != user.club_id or coach.is_active:
        return RedirectResponse("/coaches", status_code=303)
    form = await request.form()
    requested = str(form.get("role") or ROLE_COACH)
    if requested not in assignable_roles(user):
        return RedirectResponse(f"/coaches/{coach.id}?error=role", status_code=303)
    team_ids = [int(v) for v in form.getlist("team_ids")]
    coach.is_active = True
    _apply_staff_role(db, coach, requested, team_ids, user.club_id)
    db.commit()
    return RedirectResponse(f"/coaches/{coach.id}?saved=approved", status_code=303)


@router.post("/coaches/{coach_id}/role")
async def coaches_update_role(coach_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coach = db.get(User, coach_id)
    if coach is None or coach.club_id != user.club_id or not _can_edit_staff_role(user, coach):
        return RedirectResponse("/coaches", status_code=303)
    form = await request.form()
    requested = str(form.get("role") or coach.role)
    if requested not in assignable_roles(user):
        return RedirectResponse(f"/coaches/{coach.id}?error=role", status_code=303)
    if (
        coach.role == ROLE_ADMIN
        and requested != ROLE_ADMIN
        and coach.is_active
        and _active_admin_count(db, user.club_id) <= 1
    ):
        return RedirectResponse(f"/coaches/{coach.id}?error=last_admin", status_code=303)
    team_ids = [link.team_id for link in coach.team_links]
    _apply_staff_role(db, coach, requested, team_ids, user.club_id)
    db.commit()
    return RedirectResponse(f"/coaches/{coach.id}?saved=role", status_code=303)


@router.post("/coaches/{coach_id}/delete")
def coaches_delete(coach_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coach = db.get(User, coach_id)
    if coach is None or coach.club_id != user.club_id:
        return RedirectResponse("/coaches", status_code=303)
    if not _can_delete_staff(db, user, coach):
        return RedirectResponse(f"/coaches/{coach.id}?error=delete", status_code=303)
    db.delete(coach)
    db.commit()
    return RedirectResponse("/coaches?saved=deleted", status_code=303)


@router.post("/coaches/{coach_id}/teams")
async def coaches_update_teams(coach_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_web_staff(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coach = db.get(User, coach_id)
    if coach is None or coach.club_id != user.club_id or coach.role != ROLE_COACH or not coach.is_active:
        return RedirectResponse("/coaches", status_code=303)
    form = await request.form()
    team_ids = [int(v) for v in form.getlist("team_ids")]
    _set_coach_teams(db, coach, team_ids, user.club_id)
    db.commit()
    return RedirectResponse(f"/coaches/{coach.id}?saved=teams", status_code=303)


@router.post("/coaches/{coach_id}/password")
def coaches_update_password(
    coach_id: int,
    request: Request,
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_web_admin(request, db)
    if isinstance(user, RedirectResponse):
        return user
    coach = db.get(User, coach_id)
    if coach is None or coach.club_id != user.club_id:
        return RedirectResponse("/coaches", status_code=303)
    new_password = password.strip()
    if not new_password:
        return RedirectResponse(f"/coaches/{coach.id}?error=password", status_code=303)
    coach.password_hash = hash_password(new_password)
    db.commit()
    return RedirectResponse(f"/coaches/{coach.id}?saved=password", status_code=303)


def _backup_rows():
    rows = []
    for item in list_backups():
        size = item.size
        if size >= 1024 * 1024:
            size_label = f"{size / (1024 * 1024):.1f} МБ"
        elif size >= 1024:
            size_label = f"{size / 1024:.0f} КБ"
        else:
            size_label = f"{size} Б"
        rows.append(
            {
                "name": item.name,
                "created_label": item.created_at.strftime("%d.%m.%Y %H:%M"),
                "size_label": size_label,
            }
        )
    return rows


@router.get("/backups", response_class=HTMLResponse)
def backups_page(request: Request, db: Session = Depends(get_db)):
    user = require_web_admin(request, db)
    if isinstance(user, RedirectResponse):
        return user
    return render(
        request,
        "backups.html",
        user,
        backups=_backup_rows(),
        saved=request.query_params.get("saved"),
        error=request.query_params.get("error"),
    )


@router.post("/backups/create")
def backups_create(request: Request, db: Session = Depends(get_db)):
    user = require_web_admin(request, db)
    if isinstance(user, RedirectResponse):
        return user
    create_backup()
    return RedirectResponse("/backups?saved=created", status_code=303)


@router.get("/backups/{name}/download")
def backups_download(name: str, request: Request, db: Session = Depends(get_db)):
    user = require_web_admin(request, db)
    if isinstance(user, RedirectResponse):
        return user
    try:
        path = safe_backup_path(name)
    except ValueError:
        return RedirectResponse("/backups?error=missing", status_code=303)
    if not path.is_file():
        return RedirectResponse("/backups?error=missing", status_code=303)
    return FileResponse(path, filename=path.name, media_type="application/octet-stream")


def _restore_from_path(db: Session, source: Path) -> RedirectResponse:
    db.close()
    try:
        restore_database(source)
    except (ValueError, FileNotFoundError):
        return RedirectResponse("/backups?error=invalid", status_code=303)
    except Exception:
        return RedirectResponse("/backups?error=restore", status_code=303)
    return RedirectResponse("/backups?saved=restored", status_code=303)


@router.post("/backups/{name}/restore")
def backups_restore(name: str, request: Request, db: Session = Depends(get_db)):
    user = require_web_admin(request, db)
    if isinstance(user, RedirectResponse):
        return user
    try:
        path = safe_backup_path(name)
    except ValueError:
        return RedirectResponse("/backups?error=missing", status_code=303)
    if not path.is_file():
        return RedirectResponse("/backups?error=missing", status_code=303)
    return _restore_from_path(db, path)


@router.post("/backups/upload")
async def backups_upload(request: Request, db: Session = Depends(get_db), file: UploadFile = File(...)):
    user = require_web_admin(request, db)
    if isinstance(user, RedirectResponse):
        return user
    from app.services.backup import backup_dir, is_sqlite_file

    suffix = Path(file.filename or "upload.db").name
    if not suffix.endswith(".db"):
        return RedirectResponse("/backups?error=invalid", status_code=303)
    target = backup_dir() / f"rpe-upload-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    content = await file.read()
    target.write_bytes(content)
    if not is_sqlite_file(target):
        target.unlink(missing_ok=True)
        return RedirectResponse("/backups?error=invalid", status_code=303)
    return _restore_from_path(db, target)
