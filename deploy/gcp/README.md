# GCP: e2-micro без домена

Схема как у Фортуны: `e2-micro`, `us-central1`, диск `pd-standard` 20 ГБ.

Отличие: панель открывается по постоянному IP, `https://ВНЕШНИЙ_IP/`.

## Создать VM

```bash
gcloud auth login
gcloud config set project YOUR_PROJECT_ID
bash deploy/gcp/create-vm.sh
```

Скрипт резервирует static IP, открывает 80/443 и запускает startup-script.

## После первого входа на VM

1. Положите код в `/opt/rpe` (git clone или scp).
2. Заполните `/opt/rpe/.env`: `SECRET_KEY`, `BOT_INTERNAL_TOKEN`, `BOT_TOKEN`, `BOT_USERNAME`.
3. `cd /opt/rpe && sudo docker compose up -d --build`
4. Проверьте `http://IP/healthz`.
5. Выпустите сертификат на IP:

```bash
sudo /opt/certbot/bin/certbot certonly --preferred-profile shortlived --webroot \
  --webroot-path /var/www/letsencrypt --ip-address ВАШ_IP
```

Сертификат Let's Encrypt на IP живёт около 6 дней, cron обновляет его дважды в сутки.

## Бэкап

На VM копии лежат в `/var/lib/rpe/backups/`, хранятся 14 дней. Приложение делает копию в 02:15, cron подстраховывает в 02:15 тем же скриптом `deploy/gcp/backup.sh`.

На ПК прод-копии забираются в `data/backups/prod/` ежедневно в 11:00:

```powershell
powershell -File scripts/pull-prod-backups.ps1
powershell -File scripts/install-backup-task.ps1
```

Локально и на проде админ может скачать и восстановить базу на странице `/backups`. CLI:

```powershell
$env:PYTHONPATH = "backend;."
.\.venv\Scripts\python.exe -m app.backup create
.\.venv\Scripts\python.exe -m app.backup list
.\.venv\Scripts\python.exe -m app.backup restore rpe-YYYYMMDD-HHMMSS.db
```
