#!/usr/bin/env bash
# Creates an e2-micro VM in us-central1 with a static IP for the RPE panel.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
ZONE="${ZONE:-us-central1-a}"
REGION="${REGION:-us-central1}"
VM_NAME="${VM_NAME:-rpe-club}"
MACHINE_TYPE="${MACHINE_TYPE:-e2-micro}"
DISK_SIZE_GB="${DISK_SIZE_GB:-20}"
ADDRESS_NAME="${ADDRESS_NAME:-rpe-club-ip}"

if [[ -z "$PROJECT_ID" || "$PROJECT_ID" == "(unset)" ]]; then
  echo "Set PROJECT_ID or: gcloud config set project YOUR_PROJECT_ID"
  exit 1
fi

echo "Project: $PROJECT_ID  Zone: $ZONE  VM: $VM_NAME ($MACHINE_TYPE)"
gcloud services enable compute.googleapis.com --project="$PROJECT_ID"

gcloud compute firewall-rules describe allow-http-rpe --project="$PROJECT_ID" >/dev/null 2>&1 \
  || gcloud compute firewall-rules create allow-http-rpe \
       --project="$PROJECT_ID" --allow=tcp:80 --target-tags=http-server --description="RPE HTTP"

gcloud compute firewall-rules describe allow-https-rpe --project="$PROJECT_ID" >/dev/null 2>&1 \
  || gcloud compute firewall-rules create allow-https-rpe \
       --project="$PROJECT_ID" --allow=tcp:443 --target-tags=https-server --description="RPE HTTPS"

gcloud compute addresses describe "$ADDRESS_NAME" --region="$REGION" --project="$PROJECT_ID" >/dev/null 2>&1 \
  || gcloud compute addresses create "$ADDRESS_NAME" --region="$REGION" --project="$PROJECT_ID"

STATIC_IP="$(gcloud compute addresses describe "$ADDRESS_NAME" --region="$REGION" --project="$PROJECT_ID" --format='get(address)')"
STARTUP_SCRIPT="$(cd "$(dirname "$0")" && pwd)/startup.sh"

gcloud compute instances describe "$VM_NAME" --zone="$ZONE" --project="$PROJECT_ID" >/dev/null 2>&1 \
  && echo "VM already exists: $VM_NAME" \
  || gcloud compute instances create "$VM_NAME" \
       --project="$PROJECT_ID" \
       --zone="$ZONE" \
       --machine-type="$MACHINE_TYPE" \
       --image-family=debian-12 \
       --image-project=debian-cloud \
       --boot-disk-size="${DISK_SIZE_GB}GB" \
       --boot-disk-type=pd-standard \
       --address="$STATIC_IP" \
       --tags=http-server,https-server \
       --metadata-from-file=startup-script="$STARTUP_SCRIPT"

echo
echo "Static IP: $STATIC_IP"
echo "Panel:     https://$STATIC_IP/"
echo "SSH:       gcloud compute ssh $VM_NAME --zone=$ZONE --project=$PROJECT_ID"
