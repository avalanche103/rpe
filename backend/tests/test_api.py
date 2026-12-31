from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    COACH_EMAIL,
    COACH_PASSWORD,
    NEW_USER_PASSWORD,
    RESERVE_EMAIL,
    RESERVE_PASSWORD,
)


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def bot_headers() -> dict:
    return {"X-Bot-Token": "test-bot-token"}


def test_health(client: TestClient):
    assert client.get("/healthz").json()["ok"] is True


def test_login_and_teams(client: TestClient, admin_token: str):
    teams = client.get("/api/teams", headers=auth(admin_token)).json()
    names = {item["name"] for item in teams}
    assert {"Основа", "Дубль", "Лицензия"} <= names


def test_coach_cannot_create_team(client: TestClient, coach_token: str):
    response = client.post("/api/teams", json={"name": "Новая"}, headers=auth(coach_token))
    assert response.status_code == 403


def test_bind_username_case_insensitive(client: TestClient):
    response = client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "@Ivan_Osnova"},
        headers=bot_headers(),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "bound"
    again = client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    assert again.json()["status"] == "already_bound"


def test_bind_unknown_username(client: TestClient):
    response = client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 2002, "username": "nobody_here"},
        headers=bot_headers(),
    )
    assert response.json()["status"] == "not_in_roster"


def test_bind_without_username(client: TestClient):
    response = client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 2003, "username": None},
        headers=bot_headers(),
    )
    assert response.json()["status"] == "no_username"


def test_morning_once_and_required_scales(client: TestClient):
    from app.db import SessionLocal
    from app.models import Club

    db = SessionLocal()
    club = db.query(Club).first()
    club.wellness_edit_until_hour = 24
    db.commit()
    db.close()
    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    bad = client.post(
        "/internal/bot/answers/morning",
        json={"telegram_id": 1001, "answers": {"sleep": 1}},
        headers=bot_headers(),
    )
    assert bad.status_code == 400
    survey = client.get("/internal/bot/survey/morning/1001", headers=bot_headers())
    assert survey.status_code == 200
    keys = [item["key"] for item in survey.json()["questions"]]
    assert keys[:3] == ["sleep", "fatigue", "pain"]
    assert "soreness" not in keys
    missing_note = client.post(
        "/internal/bot/answers/morning",
        json={"telegram_id": 1001, "answers": {"sleep": 4, "fatigue": 3, "pain": "mild"}},
        headers=bot_headers(),
    )
    assert missing_note.status_code == 400
    ok = client.post(
        "/internal/bot/answers/morning",
        json={
            "telegram_id": 1001,
            "answers": {"sleep": 4, "fatigue": 3, "pain": "none"},
        },
        headers=bot_headers(),
    )
    assert ok.status_code == 200
    again = client.post(
        "/internal/bot/answers/morning",
        json={
            "telegram_id": 1001,
            "answers": {
                "sleep": 5,
                "fatigue": 3,
                "pain": "moderate",
                "pain_note": "левое колено, ноющая боль",
            },
        },
        headers=bot_headers(),
    )
    assert again.status_code == 200


def test_team_can_edit_own_morning_survey(client: TestClient, admin_token: str, coach_token: str):
    questionnaires = client.get("/api/questionnaires", headers=auth(coach_token)).json()
    morning = [item for item in questionnaires if item["kind"] == "morning"]
    assert morning
    assert all(item["team"] == "Основа" for item in morning)
    target = morning[0]
    sleep = next(item for item in target["questions"] if item["key"] == "sleep")
    updated = client.patch(
        f"/api/questionnaires/questions/{sleep['id']}",
        json={"prompt": "Как спала основа прошлой ночью?"},
        headers=auth(coach_token),
    )
    assert updated.status_code == 200
    added = client.post(
        f"/api/questionnaires/{target['id']}/questions",
        json={"prompt": "Готовность к тренировке", "qtype": "scale_1_5", "required": True},
        headers=auth(coach_token),
    )
    assert added.status_code == 200

    other = client.get("/api/questionnaires", headers=auth(admin_token)).json()
    dubl = next(item for item in other if item["kind"] == "morning" and item["team"] == "Дубль")
    forbidden = client.patch(
        f"/api/questionnaires/questions/{dubl['questions'][0]['id']}",
        json={"prompt": "Чужой вопрос"},
        headers=auth(coach_token),
    )
    assert forbidden.status_code == 403


def test_rpe_required_and_cross_team_day_load(client: TestClient, admin_token: str):
    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    dubl = next(item for item in athletes if item["full_name"] == "Пётр Дублёр")
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}

    client.post(
        "/internal/bot/bind-invite",
        json={"telegram_id": 3003, "username": "petr_dubl", "token": _invite(client, admin_token, dubl["id"])},
        headers=bot_headers(),
    )

    start = datetime(2026, 12, 30, 8, 0, 0)
    first = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Дубль"],
            "title": "Дубль утро",
            "session_type": "training",
            "starts_at": start.isoformat(),
            "duration_min": 60,
            "athlete_ids": [dubl["id"]],
        },
        headers=auth(admin_token),
    ).json()
    second = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Основа вечер",
            "session_type": "training",
            "starts_at": (start + timedelta(hours=8)).isoformat(),
            "duration_min": 40,
            "athlete_ids": [dubl["id"]],
        },
        headers=auth(admin_token),
    ).json()

    missing = client.post(
        "/internal/bot/answers/session",
        json={"telegram_id": 3003, "session_id": first["id"], "answers": {"pain": "no"}},
        headers=bot_headers(),
    )
    assert missing.status_code == 400

    assert (
        client.post(
            "/internal/bot/answers/session",
            json={"telegram_id": 3003, "session_id": first["id"], "answers": {"rpe": 6, "pain": "no"}},
            headers=bot_headers(),
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/internal/bot/answers/session",
            json={"telegram_id": 3003, "session_id": second["id"], "answers": {"rpe": 7, "pain": "no"}},
            headers=bot_headers(),
        ).status_code
        == 200
    )

    detail = client.get(f"/api/dashboard/athletes/{dubl['id']}", headers=auth(admin_token)).json()
    loads = [item["load"] for item in detail["sessions"] if item["session_id"] in {first["id"], second["id"]}]
    assert sorted(loads) == [280, 360]
    patched = client.patch(
        f"/api/sessions/{first['id']}/duration",
        json={"actual_duration_min": 50},
        headers=auth(admin_token),
    )
    assert patched.status_code == 200
    roster = {item["athlete_id"]: item for item in patched.json()["roster"]}
    assert roster[dubl["id"]]["rpe"] == 6
    assert roster[dubl["id"]]["duration_min"] == 50
    assert roster[dubl["id"]]["load"] == 300
    assert patched.json()["ends_at"] == first["ends_at"]
    assert detail["by_team"]["Дубль"] >= 360
    assert detail["by_team"]["Основа"] >= 280


def test_load_metrics_acwr_and_monotony():
    from datetime import date, timedelta

    from app.services.load import compute_load_metrics

    today = date(2026, 12, 30)
    even = {today - timedelta(days=offset): 400 for offset in range(28)}
    even_metrics = compute_load_metrics(even, today)
    assert even_metrics["acute"] == 2800
    assert even_metrics["chronic"] == 2800
    assert even_metrics["acwr"] == 1.0
    assert even_metrics["acwr_level"] == "ok"
    assert even_metrics["monotony_uniform"] is True

    varied = {today - timedelta(days=offset): 0 for offset in range(28)}
    week = [0, 300, 0, 450, 0, 600, 200]
    for offset, value in enumerate(reversed(week)):
        varied[today - timedelta(days=offset)] = value
    for offset in range(7, 28):
        varied[today - timedelta(days=offset)] = 350
    metrics = compute_load_metrics(varied, today)
    assert metrics["acute"] == 1550
    assert metrics["chronic"] == round((1550 + 350 * 21) / 4)
    assert metrics["acwr"] == round(1550 / ((1550 + 350 * 21) / 4), 2)
    assert metrics["monotony"] is not None
    assert metrics["strain"] == round(metrics["acute"] * metrics["monotony"])


def test_metrics_wait_until_history_accumulates(client: TestClient, admin_token: str):
    from datetime import datetime, timedelta

    from app.db import SessionLocal
    from app.models import AthleteProfile
    from app.services.load import athlete_load_metrics
    from app.timeutil import club_today

    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    ivan = next(item for item in athletes if item["full_name"] == "Иван Основной")
    day = club_today("Europe/Minsk")
    db = SessionLocal()
    original_created = None
    try:
        athlete = db.get(AthleteProfile, ivan["id"])
        original_created = athlete.created_at
        athlete.created_at = datetime.combine(day, datetime.min.time())
        db.commit()
        fresh = athlete_load_metrics(db, athlete.id, day)
        assert fresh["tracked_days"] == 1
        assert fresh["acwr_ready"] is False
        assert fresh["monotony_ready"] is False
        athlete.created_at = datetime.combine(day - timedelta(days=27), datetime.min.time())
        db.commit()
        ready = athlete_load_metrics(db, athlete.id, day)
        assert ready["tracked_days"] == 28
        assert ready["chronic_ready"] is True
        assert ready["acute_ready"] is True
        athlete.created_at = original_created
        db.commit()
    finally:
        db.close()
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get(f"/athletes/{ivan['id']}")
    assert page.status_code == 200
    assert "Статистика по дням" in page.text
    assert "Хрон. нед." in page.text
    assert "ACWR" in page.text


def test_coach_dashboard_team_wellness_and_missing_checkin(client: TestClient, admin_token: str, coach_token: str):
    coach_payload = client.get("/api/dashboard", headers=auth(coach_token)).json()
    names = {item["name"] for item in coach_payload["athletes"]}
    assert names == {"Иван Основной"}
    ivan = coach_payload["athletes"][0]
    assert "acwr" in ivan["metrics"]
    assert "monotony" in ivan["metrics"]
    assert "acute" in ivan["metrics"]
    admin_payload = client.get("/api/dashboard", headers=auth(admin_token)).json()
    missing = [item for item in admin_payload["athletes"] if not item["checkin"]["submitted"]]
    assert missing
    assert all(item["checkin"]["submitted"] is False for item in missing)


def test_home_has_create_player_and_training(client: TestClient):
    login = client.post("/login", data={"email": COACH_EMAIL, "password": COACH_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    home = client.get("/")
    assert home.status_code == 200
    assert "Создать игрока" in home.text
    assert "Создать тренировку" in home.text
    assert 'href="/athletes/new?team_id=' in home.text
    assert 'href="/sessions/new' in home.text
    assert "Таблица игроков" in home.text
    assert "Календарь" in home.text
    assert "Dashboard" in home.text
    assert "Иван Основной" in home.text
    assert "Пётр Дублёр" not in home.text
    assert 'class="cal-add"' in home.text
    assert 'class="cal-agenda mobile-only"' in home.text
    assert 'class="player-cards mobile-only"' in home.text
    assert 'id="home-team"' not in home.text
    assert "Кто не сдал RPE" not in home.text
    assert "Последние занятия" not in home.text
    assert "Состав команды тренера" not in home.text
    assert "Нагрузка = минуты" not in home.text
    create_page = client.get("/athletes/new")
    assert create_page.status_code == 200
    assert "Список игроков" in create_page.text
    assert "Позапрошлая неделя" in home.text
    assert "Прошлая неделя" in home.text
    assert "Текущая неделя" in home.text
    assert "Следующая неделя" in home.text
    assert "Пн" in home.text
    assert "Вс" in home.text


def test_home_filters_one_team_and_calendar_create_link(client: TestClient, admin_token: str):
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    home = client.get("/")
    assert home.status_code == 200
    assert 'id="home-team"' in home.text
    osnova = client.get(f"/?team_id={teams['Основа']}")
    assert osnova.status_code == 200
    assert "Иван Основной" in osnova.text
    assert "Пётр Дублёр" not in osnova.text
    dubl = client.get(f"/?team_id={teams['Дубль']}&tab=calendar")
    assert dubl.status_code == 200
    assert "Пётр Дублёр" in dubl.text
    assert "Иван Основной" not in dubl.text
    assert 'id="tab-calendar" checked' in dubl.text
    assert f"/sessions/new?date=" in dubl.text
    assert f"team_id={teams['Дубль']}" in dubl.text

    coach_login = client.post("/login", data={"email": RESERVE_EMAIL, "password": RESERVE_PASSWORD}, follow_redirects=False)
    assert coach_login.status_code == 303
    coach_home = client.get("/")
    assert coach_home.status_code == 200
    assert 'id="home-team"' in coach_home.text
    assert "Дубль" in coach_home.text
    assert "Лицензия" in coach_home.text
    assert "Основа" not in coach_home.text

    created_morning = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Утро основа",
            "session_type": "training",
            "starts_at": "2026-12-30T10:00:00",
            "duration_min": 90,
            "athlete_ids": [],
        },
        headers=auth(admin_token),
    )
    created_evening = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Вечер группа Б",
            "session_type": "training",
            "starts_at": "2026-12-30T18:00:00",
            "duration_min": 75,
            "athlete_ids": [],
        },
        headers=auth(admin_token),
    )
    assert created_morning.status_code == 200
    assert created_evening.status_code == 200
    client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    calendar = client.get(f"/?team_id={teams['Основа']}&tab=calendar")
    assert "Утро основа" in calendar.text
    assert "Вечер группа Б" in calendar.text
    assert calendar.text.index("Утро основа") < calendar.text.index("Вечер группа Б")

    create_page = client.get(f"/sessions/new?date=2026-12-30&team_id={teams['Основа']}")
    assert create_page.status_code == 200
    assert 'value="2026-12-30T10:00"' in create_page.text
    assert f'value="{teams["Основа"]}" selected' in create_page.text


def test_calendar_shows_average_session_rpe(client: TestClient, admin_token: str):
    from app.timeutil import club_now

    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    ivan = next(item for item in athletes if item["full_name"] == "Иван Основной")
    petr = next(item for item in athletes if item["full_name"] == "Пётр Дублёр")
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    now = club_now("Europe/Minsk").replace(tzinfo=None)
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Средняя оценка",
            "session_type": "training",
            "starts_at": now.isoformat(),
            "duration_min": 90,
            "athlete_ids": [ivan["id"], petr["id"]],
        },
        headers=auth(admin_token),
    ).json()
    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 3003, "username": "petr_dubl"},
        headers=bot_headers(),
    )
    first = client.post(
        "/internal/bot/answers/session",
        json={"telegram_id": 1001, "session_id": created["id"], "answers": {"rpe": 4, "pain": "no"}},
        headers=bot_headers(),
    )
    second = client.post(
        "/internal/bot/answers/session",
        json={"telegram_id": 3003, "session_id": created["id"], "answers": {"rpe": 8, "pain": "no"}},
        headers=bot_headers(),
    )
    assert first.status_code == 200
    assert second.status_code == 200
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    home = client.get(f"/?team_id={teams['Основа']}")
    assert home.status_code == 200
    assert "Средняя оценка" in home.text
    assert 'class="cal-rpe watch"' in home.text
    assert ">6.0</span>" in home.text
    assert "ср. RPE" not in home.text
    assert 'id="home-team"' in home.text
    teams = client.get("/api/teams", headers=auth(client.post("/api/auth/login", json={"email": COACH_EMAIL, "password": COACH_PASSWORD}).json()["token"])).json()
    osnova = next(item for item in teams if item["name"] == "Основа")
    created = client.post(
        "/athletes",
        data={"full_name": "Новый Игрок", "home_team_id": str(osnova["id"]), "telegram_username": "", "next": "/"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    assert created.headers["location"].startswith("/athletes/")
    athlete_page = client.get(created.headers["location"])
    assert athlete_page.status_code == 200
    assert "Новый Игрок" in athlete_page.text
    session = client.post(
        "/sessions",
        data={
            "team_id": str(osnova["id"]),
            "title": "Утренняя тренировка",
            "session_type": "training",
            "starts_at": "2026-12-30T10:00",
            "duration_min": "90",
        },
        follow_redirects=False,
    )
    assert session.status_code == 303
    assert session.headers["location"].startswith("/sessions/")
    session_page = client.get(session.headers["location"])
    assert session_page.status_code == 200
    assert "Утренняя тренировка" in session_page.text


def test_admin_home_has_create_coach_and_team(client: TestClient):
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    home = client.get("/")
    assert home.status_code == 200
    assert 'href="/coaches/new"' in home.text
    assert 'href="/teams/new"' in home.text
    created_team = client.post("/teams", data={"name": "Арсенал-2011"}, follow_redirects=False)
    assert created_team.status_code == 303
    teams_page = client.get("/teams")
    assert teams_page.status_code == 200
    assert "Арсенал-2011" in teams_page.text
    created_coach = client.post(
        "/coaches",
        data={"full_name": "Новый Тренер", "email": "newcoach@club.local", "password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert created_coach.status_code == 303
    coaches_page = client.get("/coaches")
    assert coaches_page.status_code == 200
    assert "Новый Тренер" in coaches_page.text
    token = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).json()["token"]
    teams = client.get("/api/teams", headers=auth(token)).json()
    arsenal = next(item for item in teams if item["name"] == "Арсенал-2011")
    bulk = client.post(
        "/athletes/bulk",
        data={"home_team_id": str(arsenal["id"]), "players_text": "Игрок Один\nИгрок Два @two"},
        follow_redirects=False,
    )
    assert bulk.status_code == 303
    assert bulk.headers["location"] == f"/athletes?created=2&team_id={arsenal['id']}"
    athletes_page = client.get("/athletes")
    assert athletes_page.status_code == 200
    assert "Игрок Один" in athletes_page.text
    assert "Игрок Два" in athletes_page.text
    assert "two" in athletes_page.text


def test_athlete_card_and_profile_edit(client: TestClient, admin_token: str):
    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    ivan = next(item for item in athletes if item["full_name"] == "Иван Основной")
    detail = client.get(f"/api/dashboard/athletes/{ivan['id']}", headers=auth(admin_token)).json()
    assert detail["athlete"]["name"] == "Иван Основной"
    assert "metrics" in detail
    page = client.post(
        "/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    assert page.status_code == 200
    html = client.get(f"/athletes/{ivan['id']}")
    assert html.status_code == 200
    assert "Показатели нагрузки" in html.text
    assert "Сохранить профиль" in html.text
    saved = client.post(
        f"/athletes/{ivan['id']}",
        data={
            "full_name": "Иван Основной",
            "home_team_id": str(ivan["home_team_id"]),
            "telegram_username": ivan["telegram_username"] or "",
            "is_active": "on",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    assert "saved=1" in saved.headers["location"]


def test_rpe_requests_30_minutes_after_planned_end(client: TestClient, admin_token: str):
    from app.db import SessionLocal
    from app.models import AthleteProfile, Notification, TrainingSession
    from app.services.jobs import enqueue_due_jobs
    from app.timeutil import club_now

    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    ivan = next(item for item in athletes if item["full_name"] == "Иван Основной")
    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    now = club_now("Europe/Minsk").replace(tzinfo=None)
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Вечерняя работа",
            "session_type": "training",
            "starts_at": (now - timedelta(minutes=100)).isoformat(),
            "duration_min": 80,
            "athlete_ids": [ivan["id"]],
        },
        headers=auth(admin_token),
    ).json()
    db = SessionLocal()
    try:
        session = db.get(TrainingSession, created["id"])
        session.ends_at = now - timedelta(minutes=10)
        session.status = "planned"
        session.rpe_requested_at = None
        db.commit()
        enqueue_due_jobs(db)
        db.refresh(session)
        assert session.status == "finished"
        assert session.rpe_requested_at is None
        pending = (
            db.query(Notification)
            .filter(Notification.session_id == session.id, Notification.kind == "rpe")
            .count()
        )
        assert pending == 0

        session.ends_at = now - timedelta(minutes=31)
        db.commit()
        enqueue_due_jobs(db)
        db.refresh(session)
        assert session.rpe_requested_at is not None
        athlete = db.get(AthleteProfile, ivan["id"])
        assert athlete.telegram_id == 1001
        sent = (
            db.query(Notification)
            .filter(Notification.session_id == session.id, Notification.kind == "rpe", Notification.athlete_id == ivan["id"])
            .count()
        )
        assert sent == 1
    finally:
        db.close()


def test_individual_work_requests_rpe_at_18(client: TestClient, admin_token: str, monkeypatch):
    from app.db import SessionLocal
    from app.models import Notification, TrainingSession
    from app.services.jobs import enqueue_due_jobs, rpe_request_due_at

    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    ivan = next(item for item in athletes if item["full_name"] == "Иван Основной")
    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Самостоятельная работа",
            "session_type": "individual",
            "starts_at": "2026-12-30T10:00:00",
            "duration_min": 60,
            "athlete_ids": [ivan["id"]],
        },
        headers=auth(admin_token),
    )
    assert created.status_code == 200
    assert created.json()["session_type"] == "individual"

    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    create_page = client.get("/sessions/new")
    assert "Самостоятельная работа" in create_page.text

    db = SessionLocal()
    try:
        session = db.get(TrainingSession, created.json()["id"])
        assert rpe_request_due_at(session) == datetime(2026, 12, 30, 18, 0)
        session.status = "planned"
        session.rpe_requested_at = None
        db.commit()

        monkeypatch.setattr("app.services.jobs.club_naive_now", lambda club: datetime(2026, 12, 30, 17, 59))
        enqueue_due_jobs(db)
        db.refresh(session)
        assert session.rpe_requested_at is None
        pending = (
            db.query(Notification)
            .filter(Notification.session_id == session.id, Notification.kind == "rpe")
            .count()
        )
        assert pending == 0

        monkeypatch.setattr("app.services.jobs.club_naive_now", lambda club: datetime(2026, 12, 30, 18, 0))
        enqueue_due_jobs(db)
        db.refresh(session)
        assert session.rpe_requested_at is not None
        sent = (
            db.query(Notification)
            .filter(Notification.session_id == session.id, Notification.kind == "rpe", Notification.athlete_id == ivan["id"])
            .count()
        )
        assert sent == 1
    finally:
        db.close()


def test_future_session_cannot_start_rpe_early(client: TestClient, admin_token: str):
    from datetime import timedelta

    from app.timeutil import club_now

    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    now = club_now("Europe/Minsk").replace(tzinfo=None)
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Будущая тренировка",
            "session_type": "training",
            "starts_at": (now + timedelta(days=2)).isoformat(),
            "duration_min": 90,
            "athlete_ids": [],
        },
        headers=auth(admin_token),
    ).json()
    blocked = client.post(f"/api/sessions/{created['id']}/request-rpe", headers=auth(admin_token))
    assert blocked.status_code == 400
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get(f"/sessions/{created['id']}")
    assert page.status_code == 200
    assert "Запустить опрос раньше" not in page.text
    assert "Удалить тренировку" in page.text
    deleted = client.delete(f"/api/sessions/{created['id']}", headers=auth(admin_token))
    assert deleted.status_code == 200
    missing = client.get(f"/api/sessions/{created['id']}", headers=auth(admin_token))
    assert missing.status_code == 404


def test_coach_can_start_rpe_survey_early(client: TestClient, admin_token: str):
    from app.db import SessionLocal
    from app.models import Notification, TrainingSession
    from app.timeutil import club_now

    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    ivan = next(item for item in athletes if item["full_name"] == "Иван Основной")
    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    now = club_now("Europe/Minsk").replace(tzinfo=None)
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Ранний опрос",
            "session_type": "training",
            "starts_at": now.isoformat(),
            "duration_min": 90,
            "athlete_ids": [ivan["id"]],
        },
        headers=auth(admin_token),
    ).json()
    started = client.post(f"/api/sessions/{created['id']}/request-rpe", headers=auth(admin_token))
    assert started.status_code == 200
    db = SessionLocal()
    try:
        session = db.get(TrainingSession, created["id"])
        assert session.rpe_requested_at is not None
        assert session.status == "finished"
        sent = (
            db.query(Notification)
            .filter(Notification.session_id == session.id, Notification.kind == "rpe", Notification.athlete_id == ivan["id"])
            .count()
        )
        assert sent == 1
    finally:
        db.close()
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get(f"/sessions/{created['id']}")
    assert page.status_code == 200
    assert "Запустить опрос раньше" not in page.text
    assert "Запросы RPE отправлены." not in page.text


def test_post_session_pain_note_hidden_without_pain(client: TestClient, admin_token: str):
    from app.db import SessionLocal
    from app.models import Club, Question, Questionnaire
    from app.services.questionnaires import ensure_system_questionnaires

    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    db = SessionLocal()
    try:
        note = (
            db.query(Question)
            .join(Questionnaire)
            .filter(Questionnaire.kind == "post_session", Question.key == "pain_note")
            .one()
        )
        note.options_json = None
        db.commit()
        club = db.query(Club).first()
        ensure_system_questionnaires(db, club)
    finally:
        db.close()
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Боль нет",
            "session_type": "training",
            "starts_at": "2026-12-30T16:00:00",
            "duration_min": 90,
            "athlete_ids": [
                next(item["id"] for item in client.get("/api/athletes", headers=auth(admin_token)).json() if item["full_name"] == "Иван Основной")
            ],
        },
        headers=auth(admin_token),
    ).json()
    survey = client.get(f"/internal/bot/survey/session/1001/{created['id']}", headers=bot_headers())
    assert survey.status_code == 200
    questions = {item["key"]: item for item in survey.json()["questions"]}
    assert questions["pain_note"]["show_if"]["key"] == "pain"
    assert "yes" in questions["pain_note"]["show_if"]["values"]
    saved = client.post(
        "/internal/bot/answers/session",
        json={"telegram_id": 1001, "session_id": created["id"], "answers": {"rpe": 5, "pain": "no"}},
        headers=bot_headers(),
    )
    assert saved.status_code == 200


def test_rpe_waits_until_telegram_is_bound(client: TestClient, admin_token: str):
    from app.db import SessionLocal
    from app.models import AthleteProfile, Notification, TrainingSession
    from app.timeutil import club_now

    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    ivan = next(item for item in athletes if item["full_name"] == "Иван Основной")
    db = SessionLocal()
    try:
        athlete = db.get(AthleteProfile, ivan["id"])
        athlete.telegram_id = None
        athlete.bind_status = "unbound"
        db.commit()
    finally:
        db.close()
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    now = club_now("Europe/Minsk").replace(tzinfo=None)
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Без привязки",
            "session_type": "training",
            "starts_at": now.isoformat(),
            "duration_min": 90,
            "athlete_ids": [ivan["id"]],
        },
        headers=auth(admin_token),
    ).json()
    started = client.post(f"/api/sessions/{created['id']}/request-rpe", headers=auth(admin_token))
    assert started.status_code == 200
    db = SessionLocal()
    try:
        session = db.get(TrainingSession, created["id"])
        assert session.rpe_requested_at is not None
        pending = (
            db.query(Notification)
            .filter(Notification.session_id == session.id, Notification.kind == "rpe")
            .count()
        )
        assert pending == 0
    finally:
        db.close()
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get(f"/sessions/{created['id']}")
    assert "не ушёл игрокам без привязки Telegram" not in page.text
    bound = client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )
    assert bound.json()["status"] == "bound"
    db = SessionLocal()
    try:
        sent = (
            db.query(Notification)
            .filter(
                Notification.session_id == created["id"],
                Notification.kind == "rpe",
                Notification.athlete_id == ivan["id"],
            )
            .count()
        )
        assert sent == 1
    finally:
        db.close()
    client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 1001, "username": "ivan_osnova"},
        headers=bot_headers(),
    )


def test_create_session_form_checks_team_roster(client: TestClient, admin_token: str):
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get("/sessions/new")
    assert page.status_code == 200
    athletes = client.get("/api/athletes", headers=auth(admin_token)).json()
    teams = sorted(client.get("/api/teams", headers=auth(admin_token)).json(), key=lambda item: item["name"])
    first_team_id = teams[0]["id"]
    assert 'id="session-team"' in page.text
    for athlete in athletes:
        marker = f'name="athlete_ids" value="{athlete["id"]}" data-home-team="{athlete["home_team_id"]}"'
        assert marker in page.text
        checked = f"{marker} checked"
        if athlete["home_team_id"] == first_team_id:
            assert checked in page.text
        else:
            assert checked not in page.text
    osnova_ids = [str(item["id"]) for item in athletes if item["home_team_id"] == first_team_id]
    created = client.post(
        "/sessions",
        data={
            "team_id": str(first_team_id),
            "title": "Полный состав",
            "session_type": "training",
            "starts_at": "2026-12-30T18:00",
            "duration_min": "90",
            "athlete_ids": osnova_ids,
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    session_id = int(created.headers["location"].rsplit("/", 1)[-1])
    detail = client.get(f"/api/sessions/{session_id}", headers=auth(admin_token)).json()
    assert {item["athlete_id"] for item in detail["roster"]} == {int(item) for item in osnova_ids}
    reduced = osnova_ids[1:]
    updated = client.post(
        f"/sessions/{session_id}/roster",
        data={"athlete_ids": reduced},
        follow_redirects=False,
    )
    assert updated.status_code == 303
    detail = client.get(f"/api/sessions/{session_id}", headers=auth(admin_token)).json()
    assert {item["athlete_id"] for item in detail["roster"]} == {int(item) for item in reduced}


def test_session_card_can_change_start(client: TestClient):
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    token = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).json()["token"]
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(token)).json()}
    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Сдвиг начала",
            "session_type": "training",
            "starts_at": "2026-12-30T16:00:00",
            "duration_min": 90,
            "athlete_ids": [],
        },
        headers=auth(token),
    ).json()
    page = client.get(f"/sessions/{created['id']}")
    assert page.status_code == 200
    assert 'type="datetime-local"' in page.text
    assert 'name="starts_at"' in page.text
    assert "/static/datetime-picker.js" in page.text
    saved = client.post(
        f"/sessions/{created['id']}/start",
        data={"starts_at": "2026-12-31T18:30"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    detail = client.get(f"/api/sessions/{created['id']}", headers=auth(token)).json()
    assert detail["starts_at"].startswith("2026-12-31T18:30")
    assert detail["ends_at"].startswith("2026-12-31T20:00")


def test_team_can_choose_surveys(client: TestClient, admin_token: str):
    created = client.post(
        "/api/teams",
        json={"name": "Юноши RPE", "morning_enabled": False, "rpe_enabled": True},
        headers=auth(admin_token),
    )
    assert created.status_code == 200
    team = created.json()
    assert team["morning_enabled"] is False
    assert team["rpe_enabled"] is True

    athlete = client.post(
        "/api/athletes",
        json={"full_name": "Игрок без wellness", "home_team_id": team["id"], "telegram_username": "rpe_only_player"},
        headers=auth(admin_token),
    ).json()
    bind = client.post(
        "/internal/bot/bind-username",
        json={"telegram_id": 4111, "username": "rpe_only_player"},
        headers=bot_headers(),
    )
    assert bind.json()["status"] == "bound"

    survey = client.get("/internal/bot/survey/morning/4111", headers=bot_headers())
    assert survey.status_code == 400
    answers = client.post(
        "/internal/bot/answers/morning",
        json={"telegram_id": 4111, "answers": {"sleep": 4, "fatigue": 3, "pain": "none"}},
        headers=bot_headers(),
    )
    assert answers.status_code == 400

    from app.db import SessionLocal
    from app.models import AthleteProfile, Club, MorningDispatch, Notification
    from app.services.jobs import enqueue_due_jobs
    from app.timeutil import club_today

    db = SessionLocal()
    original_morning_time = None
    try:
        club = db.query(Club).first()
        original_morning_time = club.morning_time
        club.morning_time = "00:00"
        db.commit()
        enqueue_due_jobs(db)
        today = club_today(club.timezone)
        dispatch = (
            db.query(MorningDispatch)
            .filter(MorningDispatch.athlete_id == athlete["id"], MorningDispatch.dispatch_date == today)
            .one_or_none()
        )
        assert dispatch is None
        morning_notes = (
            db.query(Notification)
            .filter(Notification.athlete_id == athlete["id"], Notification.kind == "morning")
            .count()
        )
        assert morning_notes == 0
        stored = db.get(AthleteProfile, athlete["id"])
        assert stored.home_team.morning_enabled is False
    finally:
        if original_morning_time is not None:
            club = db.query(Club).first()
            club.morning_time = original_morning_time
            db.commit()
        db.close()

    dashboard = client.get("/api/dashboard", headers=auth(admin_token)).json()
    row = next(item for item in dashboard["athletes"] if item["id"] == athlete["id"])
    assert row["checkin"]["required"] is False

    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    teams_page = client.get("/teams")
    assert teams_page.status_code == 200
    assert "Wellness" in teams_page.text
    assert "RPE" in teams_page.text
    home = client.get(f"/?team_id={team['id']}")
    assert home.status_code == 200
    assert "Игрок без wellness" in home.text
    assert "Check-in сегодня" not in home.text
    card = client.get(f"/athletes/{athlete['id']}")
    assert card.status_code == 200
    assert "Для команды не используется." in card.text
    assert "Не отметился" not in card.text

    updated = client.patch(
        f"/api/teams/{team['id']}",
        json={"morning_enabled": True, "rpe_enabled": True},
        headers=auth(admin_token),
    )
    assert updated.status_code == 200
    assert updated.json()["morning_enabled"] is True
    restored = client.get("/internal/bot/survey/morning/4111", headers=bot_headers())
    assert restored.status_code == 200


def test_coach_registration_requires_admin_approval(client: TestClient, admin_token: str):
    client.post("/logout", follow_redirects=False)
    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert "PFC Arsenal Dzerzhinsk" in login_page.text
    assert "Регистрация тренера" in login_page.text

    registered = client.post(
        "/register",
        data={"full_name": "Новый Тренер", "email": "new.coach@club.local", "password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert registered.status_code == 303
    assert registered.headers["location"] == "/login?registered=1"

    pending_login = client.post(
        "/login",
        data={"email": "new.coach@club.local", "password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert pending_login.status_code == 200
    assert "Доступ ещё не подтверждён" in pending_login.text

    api_pending = client.post("/api/auth/login", json={"email": "new.coach@club.local", "password": NEW_USER_PASSWORD})
    assert api_pending.status_code == 403

    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    coaches_page = client.get("/coaches")
    assert coaches_page.status_code == 200
    assert "Новый Тренер" in coaches_page.text
    assert "ожидает" in coaches_page.text

    from app.db import SessionLocal
    from app.models import Team, User

    db = SessionLocal()
    try:
        coach = db.query(User).filter(User.email == "new.coach@club.local").one()
        team = db.query(Team).filter(Team.name == "Основа").one()
        coach_id = coach.id
        team_id = team.id
        assert coach.is_active is False
    finally:
        db.close()

    approved = client.post(
        f"/coaches/{coach_id}/approve",
        data={"role": "coach", "team_ids": str(team_id)},
        follow_redirects=False,
    )
    assert approved.status_code == 303

    client.post("/logout", follow_redirects=False)
    coach_login = client.post(
        "/login",
        data={"email": "new.coach@club.local", "password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert coach_login.status_code == 303
    home = client.get("/")
    assert home.status_code == 200
    assert "PFC Arsenal" in home.text

    db = SessionLocal()
    try:
        coach = db.get(User, coach_id)
        assert coach.is_active is True
        assert {link.team_id for link in coach.team_links} == {team_id}
    finally:
        db.close()


def test_admin_can_change_coach_password(client: TestClient):
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get("/coaches")
    assert page.status_code == 200
    assert "Сменить" not in page.text
    assert "админ" in page.text

    from app.db import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.email == ADMIN_EMAIL).one()
        admin_id = admin.id
    finally:
        db.close()

    card = client.get(f"/coaches/{admin_id}")
    assert card.status_code == 200
    assert "Сменить пароль" in card.text

    changed = client.post(
        f"/coaches/{admin_id}/password",
        data={"password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert changed.status_code == 303
    assert changed.headers["location"].startswith(f"/coaches/{admin_id}")
    client.post("/logout", follow_redirects=False)
    old = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert old.status_code == 200
    fresh = client.post(
        "/login",
        data={"email": ADMIN_EMAIL, "password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert fresh.status_code == 303

    db = SessionLocal()
    try:
        admin = db.get(User, admin_id)
        from app.security import hash_password

        admin.password_hash = hash_password(ADMIN_PASSWORD)
        db.commit()
    finally:
        db.close()


def _invite(client: TestClient, token: str, athlete_id: int) -> str:
    response = client.post(f"/api/athletes/{athlete_id}/invite", headers=auth(token))
    assert response.status_code == 200
    return response.json()["token"]


def _web_login(client: TestClient, email: str, password: str) -> None:
    response = client.post("/login", data={"email": email, "password": password}, follow_redirects=False)
    assert response.status_code == 303


def test_coach_creates_player_and_session_only_in_own_team(client: TestClient, admin_token: str, coach_token: str):
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    created = client.post(
        "/api/athletes",
        json={"full_name": "Игрок Основы", "home_team_id": teams["Основа"]},
        headers=auth(coach_token),
    )
    assert created.status_code == 200
    assert created.json()["home_team_id"] == teams["Основа"]

    forbidden_player = client.post(
        "/api/athletes",
        json={"full_name": "Чужой Игрок", "home_team_id": teams["Дубль"]},
        headers=auth(coach_token),
    )
    assert forbidden_player.status_code == 403

    starts = (datetime.now() + timedelta(days=2)).replace(microsecond=0).isoformat()
    own_session = client.post(
        "/api/sessions",
        json={"team_id": teams["Основа"], "starts_at": starts, "duration_min": 80, "athlete_ids": [created.json()["id"]]},
        headers=auth(coach_token),
    )
    assert own_session.status_code == 200
    forbidden_session = client.post(
        "/api/sessions",
        json={"team_id": teams["Дубль"], "starts_at": starts, "duration_min": 80, "athlete_ids": []},
        headers=auth(coach_token),
    )
    assert forbidden_session.status_code == 403

    _web_login(client, COACH_EMAIL, COACH_PASSWORD)
    teams_page = client.get("/teams", follow_redirects=False)
    coaches_page = client.get("/coaches", follow_redirects=False)
    assert teams_page.status_code == 303
    assert coaches_page.status_code == 303
    home = client.get("/")
    assert "Создать игрока" in home.text
    assert "Создать тренировку" in home.text
    assert 'href="/teams"' not in home.text
    assert 'href="/coaches"' not in home.text


def test_two_coaches_share_one_team(client: TestClient, admin_token: str):
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    first = client.post(
        "/api/coaches",
        json={
            "email": "coach.one@club.local",
            "password": NEW_USER_PASSWORD,
            "full_name": "Тренер Один",
            "team_ids": [teams["Основа"]],
        },
        headers=auth(admin_token),
    )
    second = client.post(
        "/api/coaches",
        json={
            "email": "coach.two@club.local",
            "password": NEW_USER_PASSWORD,
            "full_name": "Тренер Два",
            "team_ids": [teams["Основа"]],
        },
        headers=auth(admin_token),
    )
    assert first.status_code == 200
    assert second.status_code == 200

    _web_login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    teams_page = client.get("/teams")
    assert teams_page.status_code == 200
    assert "Тренер Один" in teams_page.text
    assert "Тренер Два" in teams_page.text
    from app.db import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        admin_id = db.query(User).filter(User.email == ADMIN_EMAIL).one().id
        osnova_coach_id = db.query(User).filter(User.email == COACH_EMAIL).one().id
    finally:
        db.close()
    assert f'name="coach_ids" value="{admin_id}"' not in teams_page.text
    assigned = client.post(
        f"/teams/{teams['Основа']}/coaches",
        data={"coach_ids": [str(osnova_coach_id), str(first.json()["id"]), str(second.json()["id"])]},
        follow_redirects=False,
    )
    assert assigned.status_code == 303
    assert assigned.headers["location"] == "/teams?saved=coaches"

    for email in ("coach.one@club.local", "coach.two@club.local"):
        _web_login(client, email, NEW_USER_PASSWORD)
        home = client.get("/")
        assert home.status_code == 200
        assert "Иван Основной" in home.text
        assert "Пётр Дублёр" not in home.text
        sessions = client.get("/sessions")
        assert sessions.status_code == 200
        assert "Утренняя тренировка" in sessions.text
        athletes = client.get("/athletes")
        assert "Иван Основной" in athletes.text


def test_coach_without_team_sees_empty_state(client: TestClient, admin_token: str):
    created = client.post(
        "/api/coaches",
        json={
            "email": "coach.none@club.local",
            "password": NEW_USER_PASSWORD,
            "full_name": "Тренер Без Команды",
            "team_ids": [],
        },
        headers=auth(admin_token),
    )
    assert created.status_code == 200
    _web_login(client, "coach.none@club.local", NEW_USER_PASSWORD)
    home = client.get("/")
    assert home.status_code == 200
    assert "Администратор ещё не привязал вас к команде." in home.text
    assert "Создать игрока" not in home.text
    assert "Создать тренировку" not in home.text
    create_player = client.get("/athletes/new")
    assert "Администратор ещё не привязал вас к команде." in create_player.text
    create_session = client.get("/sessions/new")
    assert "Администратор ещё не привязал вас к команде." in create_session.text


def test_director_sees_all_and_only_manages_staff(client: TestClient, admin_token: str):
    created = client.post(
        "/api/coaches",
        json={
            "email": "director@club.local",
            "password": NEW_USER_PASSWORD,
            "full_name": "Директор Клуба",
            "role": "director",
        },
        headers=auth(admin_token),
    )
    assert created.status_code == 200
    assert created.json()["role"] == "director"
    login = client.post("/api/auth/login", json={"email": "director@club.local", "password": NEW_USER_PASSWORD})
    assert login.status_code == 200
    token = login.json()["token"]

    teams = client.get("/api/teams", headers=auth(token)).json()
    names = {item["name"] for item in teams}
    assert {"Основа", "Дубль", "Лицензия"} <= names
    athletes = client.get("/api/athletes", headers=auth(token)).json()
    athlete_names = {item["full_name"] for item in athletes}
    assert "Иван Основной" in athlete_names
    assert "Пётр Дублёр" in athlete_names

    team = client.post("/api/teams", json={"name": "Директорская"}, headers=auth(token))
    assert team.status_code == 200
    coach = client.post(
        "/api/coaches",
        json={
            "email": "director.coach@club.local",
            "password": NEW_USER_PASSWORD,
            "full_name": "Тренер От Директора",
            "team_ids": [team.json()["id"]],
        },
        headers=auth(token),
    )
    assert coach.status_code == 200
    forbidden_player = client.post(
        "/api/athletes",
        json={"full_name": "Нельзя", "home_team_id": team.json()["id"]},
        headers=auth(token),
    )
    assert forbidden_player.status_code == 403
    starts = (datetime.now() + timedelta(days=3)).replace(microsecond=0).isoformat()
    forbidden_session = client.post(
        "/api/sessions",
        json={"team_id": team.json()["id"], "starts_at": starts, "duration_min": 60, "athlete_ids": []},
        headers=auth(token),
    )
    assert forbidden_session.status_code == 403
    surveys = client.patch(
        f"/api/teams/{team.json()['id']}",
        json={"morning_enabled": False, "rpe_enabled": True},
        headers=auth(token),
    )
    assert surveys.status_code == 403

    _web_login(client, "director@club.local", NEW_USER_PASSWORD)
    home = client.get("/")
    assert home.status_code == 200
    assert "Создать команду" in home.text
    assert "Создать тренера" in home.text
    assert "Создать игрока" not in home.text
    assert "Создать тренировку" not in home.text
    assert 'href="/teams"' in home.text
    teams_page = client.get("/teams")
    assert teams_page.status_code == 200
    assert "Сохранить тренеров" in teams_page.text or "Сохранить" in teams_page.text
    coaches_page = client.get("/coaches")
    assert "директор" in coaches_page.text
    assigned = client.post(
        f"/teams/{team.json()['id']}/coaches",
        data={"coach_ids": [str(coach.json()["id"])]},
        follow_redirects=False,
    )
    assert assigned.status_code == 303
    athlete_page = client.get("/athletes")
    assert "Приглашение" not in athlete_page.text
    questionnaires = client.get("/api/questionnaires", headers=auth(token)).json()
    assert questionnaires
    assert all(item["can_edit"] is False for item in questionnaires)


def test_registered_staff_can_be_assigned_role(client: TestClient):
    client.post("/logout", follow_redirects=False)
    registered = client.post(
        "/register",
        data={"full_name": "Новый Директор", "email": "new.director@club.local", "password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert registered.status_code == 303

    from app.db import SessionLocal
    from app.models import Team, TrainingSession, User

    db = SessionLocal()
    try:
        pending = db.query(User).filter(User.email == "new.director@club.local").one()
        pending_id = pending.id
        team = db.query(Team).filter(Team.name == "Основа").one()
        team_id = team.id
        session_count = db.query(TrainingSession).count()
        team_count = db.query(Team).count()
    finally:
        db.close()

    _web_login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    card = client.get(f"/coaches/{pending_id}")
    assert card.status_code == 200
    assert 'name="role"' in card.text
    assert "директор" in card.text
    assert "админ" in card.text

    approved = client.post(
        f"/coaches/{pending_id}/approve",
        data={"role": "director"},
        follow_redirects=False,
    )
    assert approved.status_code == 303

    db = SessionLocal()
    try:
        director = db.get(User, pending_id)
        assert director.is_active is True
        assert director.role == "director"
        assert director.team_links == []
    finally:
        db.close()

    client.post("/logout", follow_redirects=False)
    _web_login(client, "new.director@club.local", NEW_USER_PASSWORD)
    home = client.get("/")
    assert home.status_code == 200
    assert "Создать команду" in home.text
    assert "Создать игрока" not in home.text

    client.post("/logout", follow_redirects=False)
    _web_login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    promoted = client.post(
        f"/coaches/{pending_id}/role",
        data={"role": "club_admin"},
        follow_redirects=False,
    )
    assert promoted.status_code == 303
    db = SessionLocal()
    try:
        admin = db.get(User, pending_id)
        assert admin.role == "club_admin"
    finally:
        db.close()

    deleted = client.post(f"/coaches/{pending_id}/delete", follow_redirects=False)
    assert deleted.status_code == 303
    assert deleted.headers["location"] == "/coaches?saved=deleted"

    db = SessionLocal()
    try:
        assert db.get(User, pending_id) is None
        assert db.query(Team).count() == team_count
        assert db.query(TrainingSession).count() == session_count
        assert db.get(Team, team_id) is not None
    finally:
        db.close()


def test_delete_coach_keeps_team_and_sessions(client: TestClient, admin_token: str):
    created = client.post(
        "/api/coaches",
        json={
            "email": "temp.coach@club.local",
            "password": NEW_USER_PASSWORD,
            "full_name": "Временный Тренер",
        },
        headers=auth(admin_token),
    )
    assert created.status_code == 200
    coach_id = created.json()["id"]

    from app.db import SessionLocal
    from app.models import CoachTeam, Team, TrainingSession, User

    db = SessionLocal()
    try:
        team = db.query(Team).filter(Team.name == "Основа").one()
        team_id = team.id
        db.add(CoachTeam(user_id=coach_id, team_id=team_id))
        db.commit()
        session_ids = [row.id for row in db.query(TrainingSession).filter(TrainingSession.team_id == team_id).all()]
        athlete_ids = [athlete.id for athlete in team.athletes]
    finally:
        db.close()

    _web_login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    card = client.get(f"/coaches/{coach_id}")
    assert "Удалить сотрудника" in card.text
    deleted = client.post(f"/coaches/{coach_id}/delete", follow_redirects=False)
    assert deleted.status_code == 303

    db = SessionLocal()
    try:
        assert db.get(User, coach_id) is None
        assert db.get(Team, team_id) is not None
        assert db.query(CoachTeam).filter(CoachTeam.user_id == coach_id).count() == 0
        remaining = [row.id for row in db.query(TrainingSession).filter(TrainingSession.team_id == team_id).all()]
        assert remaining == session_ids
        team = db.get(Team, team_id)
        assert [athlete.id for athlete in team.athletes] == athlete_ids
    finally:
        db.close()


def test_cannot_delete_last_admin_or_self(client: TestClient):
    _web_login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    from app.db import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.email == ADMIN_EMAIL).one()
        admin_id = admin.id
    finally:
        db.close()

    card = client.get(f"/coaches/{admin_id}")
    assert "Удалить сотрудника" not in card.text
    blocked = client.post(f"/coaches/{admin_id}/delete", follow_redirects=False)
    assert blocked.status_code == 303
    assert blocked.headers["location"] == f"/coaches/{admin_id}?error=delete"

    db = SessionLocal()
    try:
        assert db.get(User, admin_id) is not None
        assert db.get(User, admin_id).role == "club_admin"
    finally:
        db.close()


def test_director_cannot_assign_admin_role(client: TestClient, admin_token: str):
    created = client.post(
        "/api/coaches",
        json={
            "email": "role.director@club.local",
            "password": NEW_USER_PASSWORD,
            "full_name": "Директор Ролей",
            "role": "director",
        },
        headers=auth(admin_token),
    )
    assert created.status_code == 200
    client.post("/logout", follow_redirects=False)
    registered = client.post(
        "/register",
        data={"full_name": "Заявка На Админа", "email": "want.admin@club.local", "password": NEW_USER_PASSWORD},
        follow_redirects=False,
    )
    assert registered.status_code == 303

    from app.db import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        pending = db.query(User).filter(User.email == "want.admin@club.local").one()
        pending_id = pending.id
    finally:
        db.close()

    _web_login(client, "role.director@club.local", NEW_USER_PASSWORD)
    card = client.get(f"/coaches/{pending_id}")
    assert card.status_code == 200
    assert 'value="club_admin"' not in card.text
    blocked = client.post(
        f"/coaches/{pending_id}/approve",
        data={"role": "club_admin"},
        follow_redirects=False,
    )
    assert blocked.status_code == 303
    assert blocked.headers["location"] == f"/coaches/{pending_id}?error=role"

    db = SessionLocal()
    try:
        pending = db.get(User, pending_id)
        assert pending.is_active is False
        assert pending.role == "coach"
    finally:
        db.close()


def test_admin_backup_create_download_and_restore(client: TestClient):
    from app.db import SessionLocal
    from app.models import Team
    from app.services.backup import backup_dir, list_backups

    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    home = client.get("/")
    assert 'href="/backups"' in home.text

    created = client.post("/backups/create", follow_redirects=False)
    assert created.status_code == 303
    assert created.headers["location"] == "/backups?saved=created"
    page = client.get("/backups")
    assert page.status_code == 200
    backups = list_backups()
    assert backups
    name = backups[0].name
    assert name in page.text

    download = client.get(f"/backups/{name}/download")
    assert download.status_code == 200
    assert download.content.startswith(b"SQLite format 3")

    db = SessionLocal()
    try:
        db.add(Team(club_id=1, name="БэкапТест"))
        db.commit()
        assert db.query(Team).filter(Team.name == "БэкапТест").one_or_none() is not None
    finally:
        db.close()

    restored = client.post(f"/backups/{name}/restore", follow_redirects=False)
    assert restored.status_code == 303
    assert restored.headers["location"] == "/backups?saved=restored"

    db = SessionLocal()
    try:
        assert db.query(Team).filter(Team.name == "БэкапТест").one_or_none() is None
    finally:
        db.close()
    assert any(item.name.startswith("rpe-before-restore-") for item in list_backups())
    assert backup_dir().exists()


def test_backup_page_is_admin_only(client: TestClient, coach_token: str):
    client.post("/logout", follow_redirects=False)
    coach_login = client.post("/login", data={"email": COACH_EMAIL, "password": COACH_PASSWORD}, follow_redirects=False)
    assert coach_login.status_code == 303
    home = client.get("/")
    assert 'href="/backups"' not in home.text
    page = client.get("/backups", follow_redirects=False)
    assert page.status_code == 303
    denied = client.post("/backups/create", follow_redirects=False)
    assert denied.status_code == 303


def test_backup_prune_keeps_recent_and_newest(client: TestClient):
    import os
    import time
    from datetime import datetime, timedelta

    from app.services.backup import backup_dir, create_backup, prune_backups

    newest = create_backup()
    old = backup_dir() / "rpe-old-keepcheck.db"
    old.write_bytes(newest.read_bytes())
    old_stamp = (datetime.now() - timedelta(days=20)).timestamp()
    os.utime(old, (old_stamp, old_stamp))
    prune_backups(keep_days=14)
    assert newest.exists()
    assert not old.exists()
    time.sleep(0)


def test_sessions_list_uses_compact_layout(client: TestClient):
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get("/sessions")
    assert page.status_code == 200
    assert 'class="sessions-table list-table"' in page.text
    assert "button class=\"secondary compact\"" in page.text or "Занятий пока нет." in page.text


def test_athletes_page_groups_by_team_tabs(client: TestClient):
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    page = client.get("/athletes")
    assert page.status_code == 200
    assert 'class="home-tabs entity-tabs"' in page.text
    assert "Основа" in page.text
    assert "Дубль" in page.text
    assert 'id="tab-team-' in page.text
    token = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).json()["token"]
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(token)).json()}
    create = client.get(f"/athletes/new?team_id={teams['Дубль']}")
    assert create.status_code == 200
    assert f'value="{teams["Дубль"]}" selected' in create.text or f'value="{teams["Дубль"]}"  selected' in create.text


def test_entities_can_be_renamed(client: TestClient, admin_token: str):
    login = client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, follow_redirects=False)
    assert login.status_code == 303
    teams = {item["name"]: item["id"] for item in client.get("/api/teams", headers=auth(admin_token)).json()}
    team_id = teams["Лицензия"]
    renamed = client.post(f"/teams/{team_id}/name", data={"name": "Лицензия-2"}, follow_redirects=False)
    assert renamed.status_code == 303
    assert renamed.headers["location"] == "/teams?saved=name"
    teams_page = client.get("/teams")
    assert "Лицензия-2" in teams_page.text
    restored = client.post(f"/teams/{team_id}/name", data={"name": "Лицензия"}, follow_redirects=False)
    assert restored.status_code == 303

    created = client.post(
        "/api/sessions",
        json={
            "team_id": teams["Основа"],
            "title": "Старое имя",
            "session_type": "training",
            "starts_at": "2026-12-29T16:00:00",
            "duration_min": 80,
            "athlete_ids": [],
        },
        headers=auth(admin_token),
    ).json()
    title_saved = client.post(
        f"/sessions/{created['id']}/title",
        data={"title": "Новое имя", "session_type": "match"},
        follow_redirects=False,
    )
    assert title_saved.status_code == 303
    detail = client.get(f"/api/sessions/{created['id']}", headers=auth(admin_token)).json()
    assert detail["title"] == "Новое имя"
    assert detail["session_type"] == "match"
    session_page = client.get(f"/sessions/{created['id']}")
    assert "Новое имя" in session_page.text
    assert 'select name="session_type"' in session_page.text
    assert 'value="match" selected' in session_page.text or 'value="match"  selected' in session_page.text

    coaches_page = client.get("/coaches")
    assert coaches_page.status_code == 200
    assert "Тренер основы" in coaches_page.text
    from app.db import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        coach = db.query(User).filter(User.email == COACH_EMAIL).one()
        coach_id = coach.id
        original = coach.full_name
    finally:
        db.close()
    name_saved = client.post(
        f"/coaches/{coach_id}/name",
        data={"full_name": "Тренер основы 2"},
        follow_redirects=False,
    )
    assert name_saved.status_code == 303
    card = client.get(f"/coaches/{coach_id}")
    assert "Тренер основы 2" in card.text
    client.post(f"/coaches/{coach_id}/name", data={"full_name": original}, follow_redirects=False)

    questionnaires = client.get("/questionnaires")
    assert questionnaires.status_code == 200
    assert 'action="/questionnaires/' in questionnaires.text
    assert "/name" in questionnaires.text
