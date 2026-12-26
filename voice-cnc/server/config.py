"""Hetzner sunucu yapılandırması (server/.env yükleyici)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent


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


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in {"0", "false", "no", "hayir"}


@dataclass(frozen=True)
class ServerSettings:
    base_dir: Path = BASE_DIR
    project_root: Path = PROJECT_ROOT
    log_file_path: Path = PROJECT_ROOT / "logs" / "commands.jsonl"

    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = _get_int("PORT", 8000)

    device_token: str = os.getenv("DEVICE_TOKEN", "degistir-guclu-bir-sifre")
    operator_pin: str = os.getenv("OPERATOR_PIN", "")
    pi_command_timeout_sec: float = _get_float("PI_COMMAND_TIMEOUT_SEC", 10.0)

    whisper_model_size: str = os.getenv("WHISPER_MODEL_SIZE", "The0Sanity/sesmetin-v2-turbo-ct2")
    whisper_device: str = os.getenv("WHISPER_DEVICE", "cpu")
    whisper_compute_type: str = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
    whisper_beam_size: int = _get_int("WHISPER_BEAM_SIZE", 5)
    whisper_vad_filter: bool = _get_bool("WHISPER_VAD_FILTER", False)
    whisper_cpu_threads: int = _get_int("WHISPER_CPU_THREADS", 0)
    whisper_preload: bool = _get_bool("WHISPER_PRELOAD", False)
    whisper_initial_prompt: str = os.getenv("WHISPER_INITIAL_PROMPT", "")

    pending_question_timeout_sec: float = _get_float("PENDING_QUESTION_TIMEOUT_SEC", 25.0)
    confidence_execute_threshold: float = _get_float("CONFIDENCE_EXECUTE_THRESHOLD", 0.75)
    confidence_stop_threshold: float = _get_float("CONFIDENCE_STOP_THRESHOLD", 0.65)
    min_stt_confidence: float = _get_float("MIN_STT_CONFIDENCE", 0.45)
    min_intent_confidence: float = _get_float("MIN_INTENT_CONFIDENCE", 0.70)


settings = ServerSettings()
