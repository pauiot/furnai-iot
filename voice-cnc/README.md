# Voice-CNC: Türkçe Sesli CNC Kontrolü (Hetzner Server + Raspberry Pi CM5)

Dış API bağımlılığı olmadan **kendi Hetzner sunucusunda** (`faster-whisper` + `The0Sanity/sesmetin-v2-turbo-ct2`) Türkçe sesli komutları çözümleyen ve sonucu kalıcı WebSocket üzerinden **CNC'deki Raspberry Pi CM5 ajanına** ileten modül.

## Mimari

```text
[Telefon / Web Tarayıcısı]
     │  16 kHz mono WAV (HTTPS POST /api/voice-audio)
     ▼
[Hetzner Sunucusu — voice-cnc/server/]
  • Self-hosted faster-whisper (The0Sanity/sesmetin-v2-turbo-ct2)
  • Sessizlik kırpma, halüsinasyon filtresi, Türkçe NLU & "Ne kadar gideyim?" motoru
  • Timestamp'li JSONL kayıt (logs/commands.jsonl)
     │  Kalıcı WebSocket (WSS /ws/pi, DEVICE_TOKEN doğrulamalı)
     ▼
[Raspberry Pi CM5 Ajanı — voice-cnc/pi_agent/]
  • Mach3 sürücü adaptörü (şimdi: MockMach3Driver, sonra: gerçek Mach3)
  • Güvenlik kuralları (E-Stop, Feed Hold -> Stop, Safe Z, limit kontrolü)
     ▼
[Mach3 / CNC Makinesi]
```

## Klasör Yapısı

- `shared/protocol.py` — Sunucu ↔ Raspberry Pi ortak WebSocket mesaj ve `CNCAction` şeması.
- `server/` — Hetzner üzerinde çalışan FastAPI + `faster-whisper` + WebSocket hub + web arayüzü (`server/static/index.html`).
- `pi_agent/` — Raspberry Pi CM5 üzerinde çalışan ultra-hafif ajan (`websockets` dışında bağımlılığı yoktur) ve `cnc_drivers/` adaptörleri.
- `scripts/` — Windows bilgisayarda 2 ayrı süreç olarak lokal test scriptleri.
- `tests/` — Birim ve uçtan uca (WebSocket dahil) testler.

## 1. Hetzner Sunucusu Kurulumu (Docker)

```bash
git clone -b voice-cnc https://github.com/pauiot/furnai-iot.git
cd furnai-iot/voice-cnc
cp server/.env.example server/.env
nano server/.env   # Güçlü DEVICE_TOKEN girin ve WHISPER_PRELOAD=1 yapın
docker compose up -d --build
```

> **Telefon mikrofonu için HTTPS şarttır:** Tarayıcılar `http://` IP adresinde mikrofon iznini engeller. Alan adını (veya `<HETZNER_IP>.sslip.io`) sunucu IP'sine yönlendirip **Caddy** ile `localhost:8000`'e reverse proxy kurduğunuzda hem telefon mikrofonu (`https://`) hem de Pi bağlantısı (`wss://`) otomatik SSL ile çalışır.

## 2. Raspberry Pi CM5 Kurulumu

```bash
git clone -b voice-cnc https://github.com/pauiot/furnai-iot.git
cd furnai-iot/voice-cnc
python3 -m venv .venv
source .venv/bin/activate
pip install -r pi_agent/requirements.txt
cp pi_agent/.env.example pi_agent/.env
nano pi_agent/.env  # SERVER_WS_URL=wss://... ve server/.env ile aynı DEVICE_TOKEN
python -m pi_agent.agent
```

İleride gerçek Mach3 bağlantısı hazır olduğunda yalnızca `pi_agent/cnc_drivers/` altına yeni sürücü dosyasını ekleyip `pi_agent/agent.py` içindeki `create_driver()` fonksiyonuna bağlamanız yeterlidir.

## 3. Lokal Test ve Otomatik Testler

```powershell
# Otomatik testler (voice-cnc/ içinde)
python -m pytest -v

# 2 süreçli lokal deneme
scripts\start_local_server.bat
scripts\start_local_pi.bat
```
