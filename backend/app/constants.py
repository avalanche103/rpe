FOSTER_LABELS = {
    0: "Отдых",
    1: "Очень легко",
    2: "Легко",
    3: "Средне",
    4: "Немного тяжело",
    5: "Тяжело",
    6: "Тяжело+",
    7: "Очень тяжело",
    8: "Очень тяжело+",
    9: "Очень-очень тяжело",
    10: "Запредельно",
}

WELLNESS_LABELS = {
    1: "Очень плохо",
    2: "Плохо",
    3: "Нормально",
    4: "Хорошо",
    5: "Отлично",
}

MORNING_INTRO = (
    "MORNING CHECK-IN\n"
    "3 вопроса\n\n"
    "Заполняется каждое утро перед тренировкой."
)

PAIN_NONE = "none"
PAIN_MILD = "mild"
PAIN_MODERATE = "moderate"
PAIN_SEVERE = "severe"
PAIN_POSITIVE_VALUES = {PAIN_MILD, PAIN_MODERATE, PAIN_SEVERE, "yes", "да", "1"}
PAIN_CHOICE_LABELS = {
    PAIN_NONE: "Нет.",
    PAIN_MILD: "Незначительный дискомфорт.",
    PAIN_MODERATE: "Умеренная боль или дискомфорт.",
    PAIN_SEVERE: "Сильная боль или дискомфорт.",
    "no": "Нет",
    "yes": "Да",
}

CORE_MORNING_KEYS = {"sleep", "fatigue", "pain", "pain_note"}

ROLE_ADMIN = "club_admin"
ROLE_DIRECTOR = "director"
ROLE_COACH = "coach"
ROLE_LABELS = {
    ROLE_ADMIN: "админ",
    ROLE_DIRECTOR: "директор",
    ROLE_COACH: "тренер",
}

SESSION_TYPE_TRAINING = "training"
SESSION_TYPE_MATCH = "match"
SESSION_TYPE_RECOVERY = "recovery"
SESSION_TYPE_INDIVIDUAL = "individual"
SESSION_TYPES = {
    SESSION_TYPE_TRAINING: "Тренировка",
    SESSION_TYPE_MATCH: "Игра",
    SESSION_TYPE_RECOVERY: "Восстановление",
    SESSION_TYPE_INDIVIDUAL: "Самостоятельная работа",
}
INDIVIDUAL_RPE_TIME = "18:00"

BIND_UNBOUND = "unbound"
BIND_BOUND = "bound"
BIND_NO_USERNAME = "no_username"
BIND_LABELS = {
    BIND_UNBOUND: "не привязан",
    BIND_BOUND: "привязан",
    BIND_NO_USERNAME: "нет логина Telegram",
}

QUESTION_SCALE_10 = "scale_0_10"
QUESTION_SCALE_5 = "scale_1_5"
QUESTION_YES_NO = "yes_no"
QUESTION_NUMBER = "number"
QUESTION_TEXT = "text"
QUESTION_CHOICE = "choice"
