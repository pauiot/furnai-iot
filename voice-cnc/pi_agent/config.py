"""Raspberry Pi ajanı yapılandırması (pi_agent/.env yükleyici)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(BASE_DIR / ".env")


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class PiSettings:
    server_ws_url: str = os.getenv("SERVER_WS_URL", "ws://127.0.0.1:8000/ws/pi")
    device_id: str = os.getenv("DEVICE_ID", "pi-cnc-01")
    device_token: str = os.getenv("DEVICE_TOKEN", "degistir-guclu-bir-sifre")
    cnc_driver: str = os.getenv("CNC_DRIVER", "mock_mach3")

    safe_z_mm: float = _get_float("SAFE_Z_MM", 50.0)
    max_single_move_mm: float = _get_float("MAX_SINGLE_MOVE_MM", 100.0)
    min_single_move_mm: float = _get_float("MIN_SINGLE_MOVE_MM", 0.1)

    heartbeat_interval_sec: float = _get_float("HEARTBEAT_INTERVAL_SEC", 10.0)
    reconnect_max_delay_sec: float = _get_float("RECONNECT_MAX_DELAY_SEC", 5.0)


pi_settings = PiSettings()
