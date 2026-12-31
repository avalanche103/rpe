$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Dest = Join-Path $Root "data\backups\prod"
$Gcloud = Join-Path $env:LOCALAPPDATA "Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"
if (-not (Test-Path $Gcloud)) {
  $cmd = Get-Command gcloud.cmd -ErrorAction SilentlyContinue
  if ($cmd) { $Gcloud = $cmd.Source } else { throw "gcloud не найден" }
}

New-Item -ItemType Directory -Force -Path $Dest | Out-Null

$remoteTmp = "/tmp/rpe-backups-pull"
& $Gcloud compute ssh rpe-club --zone=us-central1-a --project=pfc-arsenal-rpe --quiet --tunnel-through-iap --command="sudo mkdir -p /var/lib/rpe/backups; sudo rm -rf $remoteTmp; sudo mkdir -p $remoteTmp; sudo cp -a /var/lib/rpe/backups/. $remoteTmp/; sudo chown -R `$USER:`$USER $remoteTmp; sudo chmod -R a+rX $remoteTmp"
if ($LASTEXITCODE -ne 0) { throw "Не удалось подготовить копии на VM" }

& $Gcloud compute scp --recurse --zone=us-central1-a --project=pfc-arsenal-rpe --quiet --tunnel-through-iap "rpe-club:$remoteTmp/*" $Dest
if ($LASTEXITCODE -ne 0) { throw "Не удалось скачать бэкапы с VM" }

& $Gcloud compute ssh rpe-club --zone=us-central1-a --project=pfc-arsenal-rpe --quiet --tunnel-through-iap --command="rm -rf $remoteTmp"
Write-Host "Prod backups saved to $Dest"
