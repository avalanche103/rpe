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

На VM: `/var/lib/rpe/backups/`. Копию забирайте на ПК:

```bash
gcloud compute scp --zone=us-central1-a rpe-club:/var/lib/rpe/rpe.db ./rpe-backup.db
```
