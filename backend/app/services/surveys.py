from datetime import date

from sqlalchemy.orm import Session

from app.constants import QUESTION_CHOICE, QUESTION_SCALE_5, QUESTION_SCALE_10, QUESTION_YES_NO
from app.models import (
    Answer,
    AthleteProfile,
    Club,
    Question,
    Questionnaire,
    SessionParticipant,
    SurveyResponse,
    TrainingSession,
)
from app.services.questionnaires import (
    get_questionnaire,
    parse_options,
    question_is_visible,
    serialize_questions,
)
from app.services.team_surveys import athlete_morning_enabled, session_rpe_enabled
from app.timeutil import club_now, club_today, utcnow


def morning_editable(club: Club) -> bool:
    return club_now(club.timezone).hour < club.wellness_edit_until_hour


def get_morning_response(db: Session, athlete: AthleteProfile, questionnaire: Questionnaire, day: date):
    return (
        db.query(SurveyResponse)
        .filter(
            SurveyResponse.athlete_id == athlete.id,
            SurveyResponse.questionnaire_id == questionnaire.id,
            SurveyResponse.response_date == day,
            SurveyResponse.session_id.is_(None),
        )
        .one_or_none()
    )


def athlete_questionnaire(db: Session, athlete: AthleteProfile, kind: str) -> Questionnaire:
    if kind == "morning" and not athlete_morning_enabled(athlete):
        raise ValueError("Wellness для команды не используется")
    team_id = athlete.home_team_id if kind == "morning" else None
    questionnaire = get_questionnaire(db, athlete.club_id, kind, team_id=team_id)
    if questionnaire is None:
        raise ValueError("Анкета не найдена")
    return questionnaire


def save_answers(
    db: Session,
    athlete: AthleteProfile,
    questionnaire: Questionnaire,
    answers: dict[str, str | int | float | None],
    session: TrainingSession | None = None,
) -> SurveyResponse:
    club = db.get(Club, athlete.club_id)
    day = club_today(club.timezone) if session is None else session.starts_at.date()
    if session is None:
        if not athlete_morning_enabled(athlete):
            raise ValueError("Wellness для команды не используется")
        existing = get_morning_response(db, athlete, questionnaire, day)
        if existing and not morning_editable(club):
            raise ValueError("Утренний опрос уже закрыт для правок")
    elif not session_rpe_enabled(session):
        raise ValueError("RPE для команды не используется")
    else:
        existing = (
            db.query(SurveyResponse)
            .filter(
                SurveyResponse.athlete_id == athlete.id,
                SurveyResponse.questionnaire_id == questionnaire.id,
                SurveyResponse.session_id == session.id,
            )
            .one_or_none()
        )

    questions = {q.key: q for q in questionnaire.questions if q.is_active}
    _validate_answers(questions, answers, club.pain_enabled)

    if existing is None:
        existing = SurveyResponse(
            club_id=athlete.club_id,
            athlete_id=athlete.id,
            questionnaire_id=questionnaire.id,
            session_id=session.id if session else None,
            response_date=day,
        )
        db.add(existing)
        db.flush()
    else:
        existing.answers.clear()
        db.flush()
        existing.updated_at = utcnow()

    for key, value in answers.items():
        question = questions.get(key)
        if question is None or value is None or value == "":
            continue
        if not question_is_visible(question, answers):
            continue
        number = None
        text = str(value)
        if question.qtype in {QUESTION_SCALE_5, QUESTION_SCALE_10, "number"}:
            number = float(value)
        db.add(
            Answer(
                response_id=existing.id,
                question_id=question.id,
                value_text=text,
                value_number=number,
            )
        )

    if session is not None:
        _apply_session_answers(db, athlete, session, answers)

    db.commit()
    db.refresh(existing)
    return existing


def _validate_answers(questions: dict[str, Question], answers: dict, pain_enabled: bool) -> None:
    rpe = answers.get("rpe")
    if "rpe" in questions:
        if rpe is None or rpe == "":
            raise ValueError("Нужна оценка RPE")
        rpe_value = int(rpe)
        if rpe_value < 0 or rpe_value > 10:
            raise ValueError("RPE должен быть от 0 до 10")
    for key, question in questions.items():
        if key in {"pain", "pain_note"} and not pain_enabled:
            continue
        if not question_is_visible(question, answers):
            continue
        if question.required and (key not in answers or answers[key] in {None, ""}):
            raise ValueError(f"Не заполнен вопрос: {question.prompt}")
        if question.qtype == QUESTION_SCALE_5 and key in answers and answers[key] not in {None, ""}:
            value = int(answers[key])
            if value < 1 or value > 5:
                raise ValueError("Оценка должна быть от 1 до 5")
        if question.qtype == QUESTION_YES_NO and key in answers and answers[key] not in {None, ""}:
            if str(answers[key]).lower() not in {"yes", "no", "да", "нет", "1", "0"}:
                raise ValueError("Ответ да/нет указан неверно")
        if question.qtype == QUESTION_CHOICE and key in answers and answers[key] not in {None, ""}:
            choices = parse_options(question.options_json).get("choices") or []
            allowed = {str(item.get("value")).lower() for item in choices}
            if allowed and str(answers[key]).lower() not in allowed:
                raise ValueError(f"Некорректный ответ: {question.prompt}")


def _apply_session_answers(db: Session, athlete: AthleteProfile, session: TrainingSession, answers: dict) -> None:
    participant = (
        db.query(SessionParticipant)
        .filter(SessionParticipant.session_id == session.id, SessionParticipant.athlete_id == athlete.id)
        .one_or_none()
    )
    if participant is None:
        raise ValueError("Игрок не заявлен на это занятие")
    participant.rpe = int(answers["rpe"])
    participant.rpe_submitted_at = utcnow()
    pain_raw = str(answers.get("pain") or "").lower()
    participant.pain_flag = pain_raw in {"yes", "да", "1"}
    participant.pain_note = str(answers.get("pain_note") or "") or None
    participant.status = "submitted"


def survey_payload(db: Session, athlete: AthleteProfile, kind: str, session: TrainingSession | None = None) -> dict:
    from app.constants import MORNING_INTRO

    club = db.get(Club, athlete.club_id)
    if kind == "post_session" and session is not None and not session_rpe_enabled(session):
        raise ValueError("RPE для команды не используется")
    questionnaire = athlete_questionnaire(db, athlete, kind)
    return {
        "questionnaire_id": questionnaire.id,
        "kind": kind,
        "name": questionnaire.name,
        "intro": MORNING_INTRO if kind == "morning" else None,
        "session_id": session.id if session else None,
        "questions": serialize_questions(questionnaire, club.pain_enabled),
        "editable": True if session else morning_editable(club),
        "team_id": questionnaire.team_id,
    }
