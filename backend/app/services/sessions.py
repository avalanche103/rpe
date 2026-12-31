from sqlalchemy.orm import Session

from app.models import Notification, SurveyResponse, TrainingSession


def delete_training_session(db: Session, session: TrainingSession) -> None:
    responses = db.query(SurveyResponse).filter(SurveyResponse.session_id == session.id).all()
    for response in responses:
        db.delete(response)
    db.query(Notification).filter(Notification.session_id == session.id).delete(synchronize_session=False)
    db.delete(session)
