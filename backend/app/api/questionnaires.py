from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.models import Question, Questionnaire, User
from app.services.access import can_edit_questionnaire, coach_team_ids
from app.services.questionnaires import can_delete_question, serialize_questions

router = APIRouter(prefix="/api/questionnaires", tags=["questionnaires"])


class QuestionIn(BaseModel):
    prompt: str
    qtype: str
    required: bool = False
    options_json: str | None = None


class QuestionUpdateIn(BaseModel):
    prompt: str
    required: bool | None = None


@router.get("")
def list_questionnaires(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    team_ids = set(coach_team_ids(db, user))
    items = db.query(Questionnaire).filter(Questionnaire.club_id == user.club_id).all()
    result = []
    for questionnaire in items:
        if questionnaire.kind == "morning" and questionnaire.team_id is None:
            continue
        if questionnaire.team_id is not None and questionnaire.team_id not in team_ids:
            continue
        result.append(
            {
                "id": questionnaire.id,
                "kind": questionnaire.kind,
                "name": questionnaire.name,
                "team_id": questionnaire.team_id,
                "team": questionnaire.team.name if questionnaire.team else None,
                "is_system": questionnaire.is_system,
                "can_edit": can_edit_questionnaire(db, user, questionnaire),
                "questions": serialize_questions(questionnaire, True),
            }
        )
    return result


@router.post("/{questionnaire_id}/questions")
def add_question(
    questionnaire_id: int,
    payload: QuestionIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    questionnaire = db.get(Questionnaire, questionnaire_id)
    if questionnaire is None or questionnaire.club_id != user.club_id:
        raise HTTPException(status_code=404, detail="Анкета не найдена")
    if not can_edit_questionnaire(db, user, questionnaire):
        raise HTTPException(status_code=403, detail="Нет прав на правку этой анкеты")
    key = f"custom_{len(questionnaire.questions) + 1}"
    question = Question(
        questionnaire_id=questionnaire.id,
        key=key,
        prompt=payload.prompt.strip(),
        qtype=payload.qtype,
        required=payload.required,
        options_json=payload.options_json,
        sort_order=len(questionnaire.questions) + 10,
        is_system=False,
        is_active=True,
    )
    db.add(question)
    db.commit()
    return {"id": question.id, "key": question.key}


@router.patch("/questions/{question_id}")
def update_question(
    question_id: int,
    payload: QuestionUpdateIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    question = db.get(Question, question_id)
    if question is None or question.questionnaire.club_id != user.club_id:
        raise HTTPException(status_code=404, detail="Вопрос не найден")
    if not can_edit_questionnaire(db, user, question.questionnaire):
        raise HTTPException(status_code=403, detail="Нет прав на правку этой анкеты")
    prompt = payload.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Текст вопроса пустой")
    question.prompt = prompt[:300]
    if payload.required is not None and not (
        question.questionnaire.kind == "morning" and question.key in {"sleep", "fatigue", "pain"}
    ):
        question.required = payload.required
    db.commit()
    return {"id": question.id, "prompt": question.prompt}


@router.delete("/questions/{question_id}")
def delete_question(question_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    question = db.get(Question, question_id)
    if question is None or question.questionnaire.club_id != user.club_id:
        raise HTTPException(status_code=404, detail="Вопрос не найден")
    if not can_edit_questionnaire(db, user, question.questionnaire):
        raise HTTPException(status_code=403, detail="Нет прав на правку этой анкеты")
    if not can_delete_question(question):
        raise HTTPException(status_code=400, detail="Этот вопрос нельзя удалить")
    db.delete(question)
    db.commit()
    return {"ok": True}
