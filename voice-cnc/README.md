# Voice-CNC: Türkçe Sesli CNC Kontrolü (Hetzner Server + Raspberry Pi CM5)

Dış API bağımlılığı olmadan **kendi Hetzner sunucusunda** (`faster-whisper` + `The0Sanity/sesmetin-v2-turbo-ct2`) Türkçe sesli komutları çözümleyen ve sonucu kalıcı WebSocket üzerinden **CNC'deki Raspberry Pi CM5 ajanına** ileten modül.

> **Önemli Mimari Not:** Ana `furnai-edge` servisi salt-okunurdur ve makineye komut göndermez (ADR-429). `voice-cnc` aktif kontrol komutu gönderdiği için **ayrı bir konteyner ve ayrı alt alan adı (`ses.iot.baylivo.com`)** olarak izole çalışır; fiziksel acil stop (E-Stop) devresine asla müdahale edilmez.

## Mimari

```text
[Telefon / Web Tarayıcısı]
     │  16 kHz mono WAV (HTTPS POST /api/voice-audio, X-Operator-Pin)
     ▼
[Hetzner Sunucusu — voice-cnc/server/]
  • Self-hosted faster-whisper (The0Sanity/sesmetin-v2-turbo-ct2)
  • Sessizlik kırpma, halüsinasyon filtresi, Türkçe NLU & "Ne kadar gideyim?" motoru
  • OPERATOR_PIN koruması & timestamp'li JSONL kayıt (logs/commands.jsonl)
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
- `deploy/` — Mevcut FurnAI-IoT Docker ağı (`docker-compose.furnai.yml`) ve Caddy bloğu (`Caddyfile.snippet`).
- `scripts/` — Windows bilgisayarda 2 ayrı süreç olarak lokal test scriptleri.
- `tests/` — Birim ve uçtan uca (WebSocket + auth dahil) testler.

## 1. Hetzner Sunucusu Kurulumu (FurnAI-IoT Uyumlu)

```bash
git clone -b voice-cnc https://github.com/pauiot/furnai-iot.git
cd furnai-iot/voice-cnc
cp server/.env.example server/.env
nano server/.env
```

`server/.env` içinde şu ayarları doldurun:
- `DEVICE_TOKEN=` — Raspberry Pi ile sunucu arasındaki güçlü güvenlik şifresi.
- `OPERATOR_PIN=` — Telefon/web arayüzü giriş şifresi (canlıda **zorunlu** önerilir; lokalde boş kalabilir).
- `WHISPER_PRELOAD=1` — Modeli sunucu açılışında RAM'e yükler.
- `WHISPER_CPU_THREADS=4` — CPX42 (8 vCPU) üzerinde TimescaleDB/MQTT ile dengeli çalışır.

Ardından mevcut `furnai-iot` Docker ağına bağlayarak başlatın (`mem_limit: 4g`, `no-new-privileges:true`, port dışarı kapalı `127.0.0.1:8010:8000`):

```bash
docker compose -f docker-compose.yml -f deploy/docker-compose.furnai.yml up -d --build
```

> **Caddy + Cloudflare:** `deploy/Caddyfile.snippet` içindeki `ses.iot.baylivo.com` bloğunu sunucudaki Caddyfile'a ekleyin ve Cloudflare'de `ses.iot` A kaydını **gri bulut (Proxy KAPALI)** olarak açın.

## 2. Raspberry Pi CM5 Kurulumu

```bash
git clone -b voice-cnc https://github.com/pauiot/furnai-iot.git
cd furnai-iot/voice-cnc
python3 -m venv .venv
source .venv/bin/activate
pip install -r pi_agent/requirements.txt
cp pi_agent/.env.example pi_agent/.env
nano pi_agent/.env  # SERVER_WS_URL=wss://ses.iot.baylivo.com/ws/pi ve aynı DEVICE_TOKEN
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
