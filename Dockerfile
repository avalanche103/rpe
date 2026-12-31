FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY bot ./bot
COPY .env.example ./.env.example

ENV PYTHONPATH=/app/backend:/app
ENV DATABASE_URL=sqlite:////var/lib/rpe/rpe.db

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port 8000 & if [ -n \"$BOT_TOKEN\" ]; then python -m bot.main; else wait; fi"]
