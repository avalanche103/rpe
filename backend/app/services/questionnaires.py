import json

from sqlalchemy.orm import Session

from app.constants import (
    CORE_MORNING_KEYS,
    PAIN_CHOICE_LABELS,
    PAIN_MILD,
    PAIN_MODERATE,
    PAIN_NONE,
    PAIN_POSITIVE_VALUES,
    PAIN_SEVERE,
    QUESTION_CHOICE,
    QUESTION_SCALE_5,
    QUESTION_SCALE_10,
    QUESTION_TEXT,
    QUESTION_YES_NO,
)
from app.models import Club, Question, Questionnaire, Team


def dump_options(data: dict | None) -> str | None:
    if not data:
        return None
    return json.dumps(data, ensure_ascii=False)


def parse_options(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


SYSTEM_MORNING = [
    {
        "key": "sleep",
        "prompt": "Как ты оцениваешь качество своего сна прошлой ночью?",
        "qtype": QUESTION_SCALE_5,
        "required": True,
        "options": {"min_label": "очень плохое", "max_label": "отличное"},
    },
    {
        "key": "fatigue",
        "prompt": "Насколько сильно ты чувствуешь общую усталость и мышечную утомлённость сегодня?",
        "qtype": QUESTION_SCALE_5,
        "required": True,
        "options": {
            "min_label": "очень сильная усталость",
            "max_label": "полностью восстановился, чувствую себя энергичным",
        },
    },
    {
        "key": "pain",
        "prompt": "Испытываешь ли ты сегодня боль или физический дискомфорт?",
        "qtype": QUESTION_CHOICE,
        "required": True,
        "options": {
            "choices": [
                {"value": PAIN_NONE, "label": PAIN_CHOICE_LABELS[PAIN_NONE]},
                {"value": PAIN_MILD, "label": PAIN_CHOICE_LABELS[PAIN_MILD]},
                {"value": PAIN_MODERATE, "label": PAIN_CHOICE_LABELS[PAIN_MODERATE]},
                {"value": PAIN_SEVERE, "label": PAIN_CHOICE_LABELS[PAIN_SEVERE]},
            ]
        },
    },
    {
        "key": "pain_note",
        "prompt": "Уточните локализацию и характер ощущений.",
        "qtype": QUESTION_TEXT,
        "required": True,
        "options": {"show_if": {"key": "pain", "values": sorted(PAIN_POSITIVE_VALUES)}},
    },
]

SYSTEM_POST = [
    {
        "key": "rpe",
        "prompt": "Оцените нагрузку занятия по шкале 0–10",
        "qtype": QUESTION_SCALE_10,
        "required": True,
        "options": None,
    },
    {
        "key": "pain",
        "prompt": "Есть боль, травма или болезнь после занятия?",
        "qtype": QUESTION_YES_NO,
        "required": False,
        "options": None,
    },
    {
        "key": "pain_note",
        "prompt": "Если да, коротко опишите",
        "qtype": QUESTION_TEXT,
        "required": False,
        "options": {"show_if": {"key": "pain", "values": ["yes", "да", "1"]}},
    },
]

OLD_MORNING_KEYS = {"soreness", "stress", "mood"}
MORNING_NAME = "Morning check-in"


def ensure_system_questionnaires(db: Session, club: Club) -> None:
    template = _ensure_kind(db, club, "morning", MORNING_NAME, SYSTEM_MORNING, team_id=None)
    _migrate_morning_questionnaire(db, template)
    post = _ensure_kind(db, club, "post_session", "После занятия", SYSTEM_POST, team_id=None)
    _migrate_post_session_questionnaire(db, post)
    teams = db.query(Team).filter(Team.club_id == club.id).all()
    for team in teams:
        ensure_team_morning_questionnaire(db, club, team, template)
    db.commit()


def ensure_team_morning_questionnaire(
    db: Session, club: Club, team: Team, template: Questionnaire | None = None
) -> Questionnaire:
    existing = (
        db.query(Questionnaire)
        .filter(
            Questionnaire.club_id == club.id,
            Questionnaire.team_id == team.id,
            Questionnaire.kind == "morning",
        )
        .one_or_none()
    )
    if existing is not None:
        _migrate_morning_questionnaire(db, existing)
        return existing
    if template is None:
        template = _ensure_kind(db, club, "morning", MORNING_NAME, SYSTEM_MORNING, team_id=None)
        _migrate_morning_questionnaire(db, template)
    questionnaire = Questionnaire(
        club_id=club.id,
        team_id=team.id,
        kind="morning",
        name=f"{MORNING_NAME} · {team.name}",
        is_system=True,
        is_active=True,
    )
    db.add(questionnaire)
    db.flush()
    for question in template.questions:
        if not question.is_active:
            continue
        db.add(
            Question(
                questionnaire_id=questionnaire.id,
                key=question.key,
                prompt=question.prompt,
                qtype=question.qtype,
                options_json=question.options_json,
                required=question.required,
                sort_order=question.sort_order,
                is_system=question.is_system,
                is_active=True,
            )
        )
    db.flush()
    return questionnaire


def _ensure_kind(
    db: Session,
    club: Club,
    kind: str,
    name: str,
    items: list[dict],
    team_id: int | None,
) -> Questionnaire:
    query = db.query(Questionnaire).filter(
        Questionnaire.club_id == club.id,
        Questionnaire.kind == kind,
        Questionnaire.is_system.is_(True),
    )
    if team_id is None:
        query = query.filter(Questionnaire.team_id.is_(None))
    else:
        query = query.filter(Questionnaire.team_id == team_id)
    questionnaire = query.one_or_none()
    if questionnaire is None:
        questionnaire = Questionnaire(
            club_id=club.id,
            team_id=team_id,
            kind=kind,
            name=name,
            is_system=True,
            is_active=True,
        )
        db.add(questionnaire)
        db.flush()
    existing = {q.key: q for q in questionnaire.questions}
    for index, item in enumerate(items):
        if item["key"] in existing:
            continue
        db.add(
            Question(
                questionnaire_id=questionnaire.id,
                key=item["key"],
                prompt=item["prompt"],
                qtype=item["qtype"],
                options_json=dump_options(item.get("options")),
                required=item["required"],
                sort_order=index,
                is_system=True,
                is_active=True,
            )
        )
    db.flush()
    db.refresh(questionnaire)
    return questionnaire


def _migrate_morning_questionnaire(db: Session, questionnaire: Questionnaire) -> None:
    if questionnaire.kind != "morning":
        return
    keys = {q.key for q in questionnaire.questions}
    needs_rebuild = bool(keys & OLD_MORNING_KEYS) or "sleep" not in keys
    existing = {q.key: q for q in questionnaire.questions}
    if needs_rebuild:
        questionnaire.name = (
            MORNING_NAME
            if questionnaire.team_id is None
            else f"{MORNING_NAME} · {questionnaire.team.name if questionnaire.team else ''}".strip(" ·")
        )
        for index, item in enumerate(SYSTEM_MORNING):
            question = existing.get(item["key"])
            if question is None:
                db.add(
                    Question(
                        questionnaire_id=questionnaire.id,
                        key=item["key"],
                        prompt=item["prompt"],
                        qtype=item["qtype"],
                        options_json=dump_options(item.get("options")),
                        required=item["required"],
                        sort_order=index,
                        is_system=True,
                        is_active=True,
                    )
                )
                continue
            question.prompt = item["prompt"]
            question.qtype = item["qtype"]
            question.options_json = dump_options(item.get("options"))
            question.required = item["required"]
            question.sort_order = index
            question.is_system = True
            question.is_active = True
        for question in questionnaire.questions:
            if question.key in OLD_MORNING_KEYS:
                question.is_active = False
        db.flush()
        db.refresh(questionnaire)


def _migrate_post_session_questionnaire(db: Session, questionnaire: Questionnaire) -> None:
    if questionnaire.kind != "post_session":
        return
    existing = {q.key: q for q in questionnaire.questions}
    for index, item in enumerate(SYSTEM_POST):
        question = existing.get(item["key"])
        if question is None or not question.is_system:
            continue
        question.prompt = item["prompt"]
        question.qtype = item["qtype"]
        question.options_json = dump_options(item.get("options"))
        question.required = item["required"]
        question.sort_order = index
        question.is_active = True
    db.flush()
    db.refresh(questionnaire)


def get_questionnaire(
    db: Session, club_id: int, kind: str, team_id: int | None = None
) -> Questionnaire | None:
    if kind == "morning" and team_id is not None:
        team_item = (
            db.query(Questionnaire)
            .filter(
                Questionnaire.club_id == club_id,
                Questionnaire.kind == kind,
                Questionnaire.team_id == team_id,
                Questionnaire.is_active.is_(True),
            )
            .order_by(Questionnaire.id.asc())
            .first()
        )
        if team_item is not None:
            return team_item
    return (
        db.query(Questionnaire)
        .filter(
            Questionnaire.club_id == club_id,
            Questionnaire.kind == kind,
            Questionnaire.team_id.is_(None),
            Questionnaire.is_active.is_(True),
        )
        .order_by(Questionnaire.is_system.desc(), Questionnaire.id.asc())
        .first()
    )


def question_is_visible(question: Question, answers: dict | None = None) -> bool:
    if not question.is_active:
        return False
    show_if = parse_options(question.options_json).get("show_if")
    if not show_if:
        return True
    if answers is None:
        return True
    current = str(answers.get(show_if.get("key")) or "").strip().lower()
    allowed = {str(value).strip().lower() for value in show_if.get("values") or []}
    return current in allowed


def serialize_questions(
    questionnaire: Questionnaire, pain_enabled: bool, answers: dict | None = None
) -> list[dict]:
    items = []
    for question in questionnaire.questions:
        if not question.is_active:
            continue
        if question.key in {"pain", "pain_note"} and not pain_enabled:
            continue
        if answers is not None and not question_is_visible(question, answers):
            continue
        options = parse_options(question.options_json)
        items.append(
            {
                "id": question.id,
                "key": question.key,
                "prompt": question.prompt,
                "qtype": question.qtype,
                "required": question.required,
                "options": question.options_json,
                "choices": options.get("choices") or [],
                "min_label": options.get("min_label"),
                "max_label": options.get("max_label"),
                "show_if": options.get("show_if"),
                "is_system": question.is_system,
                "is_core": question.key in CORE_MORNING_KEYS,
            }
        )
    return items


def can_delete_question(question: Question) -> bool:
    if question.questionnaire.kind == "morning" and question.key in CORE_MORNING_KEYS:
        return False
    return not question.is_system
