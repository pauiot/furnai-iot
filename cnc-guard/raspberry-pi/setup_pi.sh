#!/usr/bin/env bash
# CNC-Guard - Raspberry Pi 5 kurulumu (Raspberry Pi OS 64-bit, Bookworm/Trixie)
set -euo pipefail
cd "$(dirname "$0")"

echo "==> Sistem paketleri (mosquitto, sqlite3, python venv)"
sudo apt-get update
sudo apt-get install -y mosquitto mosquitto-clients sqlite3 python3-venv python3-pip

echo "==> Mosquitto: yalnizca bu cihazdan baglanti (localhost:1883)"
sudo tee /etc/mosquitto/conf.d/cnc-guard.conf >/dev/null <<'CONF'
listener 1883 127.0.0.1
allow_anonymous true
CONF
sudo systemctl enable --now mosquitto
sudo systemctl restart mosquitto

echo "==> Python sanal ortami (.venv)"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "==> Veri seti kontrolu"
if [ -f data/cnc_digital_twin.sqlite ]; then
  sqlite3 data/cnc_digital_twin.sqlite "SELECT 'satir: ' || COUNT(*) FROM controller_telemetry;"
else
  echo "UYARI: data/cnc_digital_twin.sqlite bulunamadi. Dosyayi data/ klasorune kopyalayin."
fi
echo "Kurulum tamam."
