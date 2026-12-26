"""Hetzner sunucusu <-> Raspberry Pi CM5 ortak mesaj ve komut şeması."""

from __future__ import annotations

from datetime import datetime
from enum import Enum


# WebSocket mesaj tipleri
MSG_HELLO = "hello"
MSG_WELCOME = "welcome"
MSG_HEARTBEAT = "heartbeat"
MSG_CNC_COMMAND = "cnc_command"
MSG_COMMAND_RESULT = "command_result"
MSG_ERROR = "error"

# Kimlik doğrulama hatasında kullanılan WebSocket kapanış kodu
WS_CLOSE_UNAUTHORIZED = 4001


class CNCAction(str, Enum):
    """Raspberry Pi ajanının Mach3 üzerinde yürütebileceği standart aksiyonlar."""

    START = "START"
    STOP = "STOP"
    FEED_HOLD = "FEED_HOLD"
    RESUME = "RESUME"
    RAISE_SAFE_Z = "RAISE_SAFE_Z"
    SPINDLE_ON = "SPINDLE_ON"
    SPINDLE_OFF = "SPINDLE_OFF"
    GO_TO_ZERO = "GO_TO_ZERO"
    MOVE_AXIS = "MOVE_AXIS"
    GET_STATUS = "GET_STATUS"
    EMERGENCY_STOP = "EMERGENCY_STOP"
    RESET_ESTOP = "RESET_ESTOP"
    RESET_SIMULATOR = "RESET_SIMULATOR"


def now_iso() -> str:
    """Milisaniyeli ve yerel saat dilimli ISO-8601 zaman damgası üretir."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def build_hello_frame(device_id: str, token: str, machine: dict) -> dict:
    return {
        "type": MSG_HELLO,
        "device_id": device_id,
        "token": token,
        "timestamp": now_iso(),
        "machine": machine,
    }


def build_welcome_frame(device_id: str) -> dict:
    return {
        "type": MSG_WELCOME,
        "device_id": device_id,
        "server_time": now_iso(),
    }


def build_heartbeat_frame(device_id: str, machine: dict) -> dict:
    return {
        "type": MSG_HEARTBEAT,
        "device_id": device_id,
        "timestamp": now_iso(),
        "machine": machine,
    }


def build_command_frame(
    *,
    command_id: str,
    action: CNCAction,
    anlasilan_komut: str,
    niyet: str,
    parametreler: dict,
    verilen_komut: str,
    anlama_orani: dict,
    timestamp: str | None = None,
) -> dict:
    return {
        "type": MSG_CNC_COMMAND,
        "command_id": command_id,
        "timestamp": timestamp or now_iso(),
        "action": action.value if isinstance(action, CNCAction) else str(action),
        "anlasilan_komut": anlasilan_komut,
        "niyet": niyet,
        "parametreler": parametreler,
        "verilen_komut": verilen_komut,
        "anlama_orani": anlama_orani,
    }


def build_result_frame(
    *,
    command_id: str,
    success: bool,
    durum: str,
    mach3_komutlari: list[str],
    cnc_yaniti: str,
    onceki_durum: str,
    sonraki_durum: str,
    machine: dict,
    timestamp: str | None = None,
) -> dict:
    return {
        "type": MSG_COMMAND_RESULT,
        "command_id": command_id,
        "timestamp": timestamp or now_iso(),
        "success": success,
        "durum": durum,
        "mach3_komutlari": mach3_komutlari,
        "cnc_yaniti": cnc_yaniti,
        "onceki_durum": onceki_durum,
        "sonraki_durum": sonraki_durum,
        "machine": machine,
    }
