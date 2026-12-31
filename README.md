# RPE Club — Telegram-бот и панель контроля нагрузки

Клуб ведёт основу, дубль и лицензию. Игрок принадлежит клубу и в разные дни может быть заявлен в другую команду. После занятия атлет в Telegram ставит session RPE по шкале Foster 0–10. Нагрузка = минуты × RPE и всегда суммируется у игрока. Утром — Morning check-in из трёх вопросов: сон, усталость и боль/дискомфорт. У каждой команды своя копия анкеты, тренер может править формулировки и добавлять вопросы.

## Локальный запуск

Нужен Python 3.12+. Docker на машине разработки не обязателен.

```powershell
cd h:\RPE
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

В `.env` можно оставить `BOT_TOKEN` пустым: панель и API заработают без Telegram.

```powershell
$env:PYTHONPATH = "h:\RPE\backend;h:\RPE"
.\.venv\Scripts\python.exe -m app.seed
.\.venv\Scripts\python.exe backend\run.py
```

Панель: http://127.0.0.1:8000

Первый вход задаётся локально в `.env` через `SEED_ADMIN_EMAIL` и `SEED_ADMIN_PASSWORD`. Эти значения в репозиторий не кладутся.

Бот:

```powershell
$env:PYTHONPATH = "h:\RPE\backend;h:\RPE"
.\.venv\Scripts\python.exe -m bot.main
```

Игрок открывает бота и жмёт Start. Бот ищет его `@username` в списке клуба. Если логина нет — тренер выдаёт ссылку-приглашение в карточке игрока.

## Тесты

```powershell
$env:PYTHONPATH = "h:\RPE\backend;h:\RPE"
.\.venv\Scripts\python.exe -m pytest
```

## Бэкап

Копии базы хранятся 14 дней. Админ открывает `/backups`. Прод-копии на этот ПК каждый день в 11:00: `scripts/pull-prod-backups.ps1`. Подробнее в [`deploy/gcp/README.md`](deploy/gcp/README.md).

## Прод

Google Cloud `e2-micro`, static IP, HTTPS по IP без домена. См. [`deploy/gcp/README.md`](deploy/gcp/README.md).
