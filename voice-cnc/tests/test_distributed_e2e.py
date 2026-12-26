"""Hetzner sunucu <-> Raspberry Pi WebSocket uçtan uca entegrasyon testleri."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
import uvicorn

import server.main as srv
from pi_agent.agent import PiAgent
from pi_agent.cnc_drivers.mock_mach3 import MockMach3Driver
from server.intent_engine import IntentEngine
from server.logger_json import CommandLogger
from server.pi_hub import PiHub
from server.stt_whisper import STTResult
from shared.protocol import (
    MSG_ERROR,
    WS_CLOSE_UNAUTHORIZED,
    build_hello_frame,
)


def _reset_server_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srv, "intent_engine", IntentEngine())
    monkeypatch.setattr(srv, "pi_hub", PiHub())
    monkeypatch.setattr(srv, "command_logger", CommandLogger(tmp_path / "commands.jsonl"))


def test_ws_pi_rejects_invalid_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _reset_server_state(tmp_path, monkeypatch)
    client = TestClient(srv.app)

    with client.websocket_connect("/ws/pi") as ws:
        ws.send_json(build_hello_frame("pi-bad", "yanlis-token", {"durum": "IDLE"}))
        err = ws.receive_json()
        assert err["type"] == MSG_ERROR
        with pytest.raises(Exception) as exc_info:
            ws.receive_json()
        assert getattr(exc_info.value, "code", None) == WS_CLOSE_UNAUTHORIZED


def test_command_when_pi_offline_logs_pi_cevrimdisi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _reset_server_state(tmp_path, monkeypatch)
    client = TestClient(srv.app)

    resp = client.post("/api/command", json={"text": "frezeyi kaldır"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["record"]["durum"] == "PI_CEVRIMDISI"
    assert body["pi"]["bagli"] is False


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_full_bidirectional_server_and_pi_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _reset_server_state(tmp_path, monkeypatch)

    class FakeWhisper:
        @staticmethod
        def is_available() -> bool:
            return True

        def get_info(self) -> dict:
            return {
                "hazir": True,
                "yuklu": True,
                "model": "large-v3-turbo",
                "device": "cpu",
                "compute_type": "int8",
                "vad_filter": False,
            }

        def transcribe(self, wav_bytes: bytes) -> STTResult:
            assert len(wav_bytes) > 64
            return STTResult(
                text="frezeyi kaldır",
                confidence=0.95,
                backend="faster-whisper (large-v3-turbo)",
                duration_ms=120,
            )

    monkeypatch.setattr(srv, "whisper_stt", FakeWhisper())

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    ws_url = f"ws://127.0.0.1:{port}/ws/pi"

    config = uvicorn.Config(srv.app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started

    pi_driver = MockMach3Driver(safe_z_mm=50.0, max_single_move_mm=100.0, min_single_move_mm=0.1)
    agent = PiAgent(
        ws_url=ws_url,
        device_id="pi-cnc-01",
        device_token=srv.settings.device_token,
        driver=pi_driver,
        heartbeat_interval_sec=30.0,
    )
    pi_thread = threading.Thread(target=lambda: asyncio.run(agent.run_forever()), daemon=True)
    pi_thread.start()

    try:
        with httpx.Client(base_url=base_url, timeout=5.0) as client:
            # Pi bağlantısının kurulmasını bekle
            connected = False
            for _ in range(50):
                st = client.get("/api/status").json()
                if st["pi"]["bagli"] is True:
                    connected = True
                    break
                time.sleep(0.05)
            assert connected is True
            assert st["pi"]["device_id"] == "pi-cnc-01"

            # 1) Sesli komut -> FakeWhisper -> IntentEngine -> WebSocket -> Pi -> JSONL
            dummy_wav = b"RIFF" + b"\x00" * 120
            r_audio = client.post("/api/voice-audio", files={"file": ("cmd.wav", dummy_wav, "audio/wav")})
            assert r_audio.status_code == 200
            assert r_audio.json()["record"]["anlasilan_komut"] == "SPINDLE_KALDIR"
            assert r_audio.json()["record"]["durum"] == "UYGULANDI"
            assert r_audio.json()["machine"]["konum"]["Z"] == 50.0
            assert r_audio.json()["stt_duration_ms"] == 120

            # 2) İki adımlı "Ne kadar gideyim?" akışı
            r_q = client.post("/api/command", json={"text": "X ekseninde sağa git"})
            assert r_q.status_code == 200
            assert r_q.json()["record"]["durum"] == "MESAFE_BEKLENIYOR"
            assert r_q.json()["pending"] is not None

            r_a = client.post("/api/command", json={"text": "yirmi beş milimetre"})
            assert r_a.status_code == 200
            assert r_a.json()["record"]["durum"] == "UYGULANDI"
            assert r_a.json()["machine"]["konum"]["X"] == 25.0

            # 3) Başlat -> Durdur
            assert client.post("/api/command", json={"text": "başlat"}).json()["machine"]["durum"] == "RUN"
            assert client.post("/api/command", json={"text": "durdur"}).json()["machine"]["durum"] == "IDLE"

            # 4) Acil durdur -> Reset
            assert client.post("/api/emergency-stop").json()["machine"]["durum"] == "ESTOP"
            assert client.post("/api/reset-estop").json()["machine"]["durum"] == "IDLE"

            # 5) HTML ve health kontrolü
            assert client.get("/").status_code == 200
            assert client.get("/api/health").status_code == 200

            # 6) JSONL log kontrolü
            log_file = tmp_path / "commands.jsonl"
            lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            assert len(lines) == 7
            assert lines[0]["pi_device_id"] == "pi-cnc-01"
            assert "timestamp" in lines[0]
            assert "anlama_orani" in lines[0]
    finally:
        agent.stop()
        server.should_exit = True
        pi_thread.join(timeout=2.0)
        srv_thread.join(timeout=2.0)
