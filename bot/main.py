import asyncio
import logging
from typing import Any

import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.config import get_settings
from app.constants import FOSTER_LABELS, WELLNESS_LABELS
from bot.api import BotApi

logging.basicConfig(level=logging.INFO)
api = BotApi()
dp = Dispatcher(storage=MemoryStorage())


class SurveyFSM(StatesGroup):
    answering = State()


def scale_keyboard(question: dict) -> InlineKeyboardMarkup:
    qtype = question["qtype"]
    question_key = question["key"]
    if qtype == "scale_0_10":
        rows = []
        row = []
        for value in range(0, 11):
            row.append(InlineKeyboardButton(text=str(value), callback_data=f"ans:{question_key}:{value}"))
            if len(row) == 4:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        return InlineKeyboardMarkup(inline_keyboard=rows)
    if qtype == "scale_1_5":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text=f"{value}", callback_data=f"ans:{question_key}:{value}")
                    for value in range(1, 6)
                ]
            ]
        )
    if qtype == "yes_no":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="Нет", callback_data=f"ans:{question_key}:no"),
                    InlineKeyboardButton(text="Да", callback_data=f"ans:{question_key}:yes"),
                ]
            ]
        )
    if qtype == "choice":
        rows = []
        for item in question.get("choices") or []:
            value = str(item.get("value"))
            label = str(item.get("label") or value)
            rows.append([InlineKeyboardButton(text=label, callback_data=f"ans:{question_key}:{value}")])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    return InlineKeyboardMarkup(inline_keyboard=[])


def question_text(question: dict, index: int, total: int) -> str:
    extra = ""
    if question["qtype"] == "scale_0_10":
        extra = "\n" + "\n".join(f"{k} — {v}" for k, v in FOSTER_LABELS.items())
    if question["qtype"] == "scale_1_5":
        min_label = question.get("min_label")
        max_label = question.get("max_label")
        if min_label or max_label:
            extra = f"\n1 — {min_label or 'минимум'} · 5 — {max_label or 'максимум'}"
        else:
            extra = "\n" + "\n".join(f"{k} — {v}" for k, v in WELLNESS_LABELS.items())
    if question["qtype"] in {"text", "number"}:
        extra = "\nНапишите ответ сообщением."
    return f"{index}/{total}. {question['prompt']}{extra}"


def question_visible(question: dict, answers: dict) -> bool:
    if question.get("key") == "pain_note":
        pain = str(answers.get("pain") or "").strip().lower()
        if pain in {"", "no", "нет", "none", "0"}:
            return False
    show_if = question.get("show_if")
    if not show_if:
        return True
    current = str(answers.get(show_if.get("key")) or "").strip().lower()
    allowed = {str(value).strip().lower() for value in show_if.get("values") or []}
    return current in allowed


def visible_questions(questions: list[dict], answers: dict) -> list[dict]:
    return [question for question in questions if question_visible(question, answers)]


async def start_survey(message: Message, state: FSMContext, payload: dict, kind: str, session_id: int | None = None):
    questions = payload["questions"]
    await state.set_state(SurveyFSM.answering)
    await state.update_data(kind=kind, session_id=session_id, questions=questions, index=0, answers={})
    intro = payload.get("intro")
    if intro:
        await message.answer(intro)
    await ask_current(message, state)


async def ask_current(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    questions = data["questions"]
    answers = data.get("answers", {})
    index = data["index"]
    while index < len(questions) and not question_visible(questions[index], answers):
        index += 1
    await state.update_data(index=index)
    if index >= len(questions):
        await finish_survey(message, state)
        return
    visible = visible_questions(questions, answers)
    current = questions[index]
    position = visible.index(current) + 1 if current in visible else index + 1
    markup = scale_keyboard(current)
    await message.answer(question_text(current, position, len(visible)), reply_markup=markup or None)


async def finish_survey(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    telegram_id = message.chat.id if message.chat else message.from_user.id
    try:
        if data["kind"] == "morning":
            await api.post("/internal/bot/answers/morning", {"telegram_id": telegram_id, "answers": data["answers"]})
            await message.answer("Утренний опрос сохранён.")
        else:
            await api.post(
                "/internal/bot/answers/session",
                {"telegram_id": telegram_id, "session_id": data["session_id"], "answers": data["answers"]},
            )
            await message.answer("Оценка занятия сохранена.")
    except Exception as exc:
        await message.answer(f"Не удалось сохранить ответ: {exc}")
    await state.clear()


@dp.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    username = message.from_user.username if message.from_user else None
    telegram_id = message.from_user.id
    token = (command.args or "").strip()
    if token:
        result = await api.post(
            "/internal/bot/bind-invite",
            {"telegram_id": telegram_id, "username": username, "token": token},
        )
    else:
        result = await api.post("/internal/bot/bind-username", {"telegram_id": telegram_id, "username": username})
    status = result["status"]
    athlete = result.get("athlete")
    messages = {
        "bound": f"Готово, {athlete['full_name']}. Вы в клубе, команда: {athlete['home_team']}.",
        "already_bound": f"С возвращением, {athlete['full_name']}.",
        "no_username": "У вашего Telegram нет логина. Попросите тренера выдать ссылку-приглашение.",
        "not_in_roster": "Вашего логина нет в списке клуба. Обратитесь к тренеру.",
        "username_taken": "Этот логин уже привязан к другому игроку. Обратитесь к тренеру.",
        "invite_invalid": "Ссылка-приглашение недействительна.",
        "invite_used": "Эта ссылка уже использована.",
        "invite_expired": "Срок ссылки истёк. Попросите новую у тренера.",
        "telegram_taken": "Этот Telegram уже привязан к другому игроку.",
    }
    await message.answer(messages.get(status, "Не удалось привязать профиль. Обратитесь к тренеру."))


@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer("Если команда использует Wellness, утром придёт check-in. После занятия — запрос RPE. Можно ответить кнопками.")


async def load_morning_survey(telegram_id: int) -> tuple[dict | None, str | None]:
    try:
        payload = await api.get(f"/internal/bot/survey/morning/{telegram_id}")
    except httpx.HTTPStatusError as exc:
        detail = None
        try:
            detail = exc.response.json().get("detail")
        except Exception:
            detail = None
        if exc.response.status_code == 400 and detail:
            return None, str(detail)
        return None, "Сначала нажмите /start и дождитесь привязки к клубу."
    except Exception:
        return None, "Сначала нажмите /start и дождитесь привязки к клубу."
    return payload, None


@dp.message(Command("morning"))
async def cmd_morning(message: Message, state: FSMContext):
    payload, error = await load_morning_survey(message.from_user.id)
    if error:
        await message.answer(error)
        return
    await start_survey(message, state, payload, "morning")


@dp.callback_query(SurveyFSM.answering, F.data.startswith("ans:"))
async def on_answer(callback: CallbackQuery, state: FSMContext):
    _prefix, key, value = callback.data.split(":", 2)
    data = await state.get_data()
    answers = data.get("answers", {})
    answers[key] = value
    await state.update_data(answers=answers, index=data["index"] + 1)
    await callback.answer()
    await ask_current(callback.message, state)


@dp.message(SurveyFSM.answering)
async def on_text_answer(message: Message, state: FSMContext):
    data = await state.get_data()
    questions = data["questions"]
    index = data["index"]
    if index >= len(questions):
        return
    question = questions[index]
    if question["qtype"] not in {"text", "number"}:
        await message.answer("Выберите ответ кнопкой.")
        return
    answers = data.get("answers", {})
    answers[question["key"]] = message.text
    await state.update_data(answers=answers, index=index + 1)
    await ask_current(message, state)


async def dispatch_notifications(bot: Bot) -> None:
    while True:
        try:
            items = await api.get("/internal/bot/notifications")
            for item in items:
                telegram_id = item.get("telegram_id")
                if not telegram_id:
                    await api.post(f"/internal/bot/notifications/{item['id']}/failed")
                    continue
                try:
                    if item["kind"] == "morning":
                        markup = InlineKeyboardMarkup(
                            inline_keyboard=[[InlineKeyboardButton(text="Заполнить check-in", callback_data="start_morning")]]
                        )
                        await bot.send_message(
                            telegram_id,
                            "Доброе утро. Заполните Morning check-in перед тренировкой.",
                            reply_markup=markup,
                        )
                    elif item["kind"] in {"rpe", "reminder"}:
                        title = item.get("session_title") or "занятие"
                        team = item.get("team") or ""
                        prefix = "Напоминание: " if item["kind"] == "reminder" else ""
                        markup = InlineKeyboardMarkup(
                            inline_keyboard=[
                                [InlineKeyboardButton(text="Поставить RPE", callback_data=f"start_rpe:{item['session_id']}")]
                            ]
                        )
                        await bot.send_message(
                            telegram_id,
                            f"{prefix}Оцените нагрузку: {title} ({team}).",
                            reply_markup=markup,
                        )
                    await api.post(f"/internal/bot/notifications/{item['id']}/sent")
                except Exception:
                    await api.post(f"/internal/bot/notifications/{item['id']}/failed")
        except Exception:
            logging.exception("notification loop")
        await asyncio.sleep(5)


@dp.callback_query(F.data == "start_morning")
async def cb_morning(callback: CallbackQuery, state: FSMContext):
    payload, error = await load_morning_survey(callback.from_user.id)
    await callback.answer()
    if error:
        await callback.message.answer(error)
        return
    await start_survey(callback.message, state, payload, "morning")


@dp.callback_query(F.data.startswith("start_rpe:"))
async def cb_rpe(callback: CallbackQuery, state: FSMContext):
    session_id = int(callback.data.split(":")[1])
    try:
        payload = await api.get(f"/internal/bot/survey/session/{callback.from_user.id}/{session_id}")
    except httpx.HTTPStatusError as exc:
        await callback.answer()
        detail = None
        try:
            detail = exc.response.json().get("detail")
        except Exception:
            detail = None
        await callback.message.answer(str(detail) if detail else "Не удалось открыть опрос RPE.")
        return
    await callback.answer()
    await start_survey(callback.message, state, payload, "post_session", session_id)


async def main() -> None:
    settings = get_settings()
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN не задан")
    bot = Bot(settings.bot_token)
    asyncio.create_task(dispatch_notifications(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
