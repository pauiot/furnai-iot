"""Hetzner sunucusu ile Raspberry Pi ajanı arasındaki ortak WebSocket protokolü."""

from shared.protocol import (
    CNCAction,
    MSG_CNC_COMMAND,
    MSG_COMMAND_RESULT,
    MSG_ERROR,
    MSG_HEARTBEAT,
    MSG_HELLO,
    MSG_WELCOME,
    WS_CLOSE_UNAUTHORIZED,
    now_iso,
)

__all__ = [
    "CNCAction",
    "MSG_CNC_COMMAND",
    "MSG_COMMAND_RESULT",
    "MSG_ERROR",
    "MSG_HEARTBEAT",
    "MSG_HELLO",
    "MSG_WELCOME",
    "WS_CLOSE_UNAUTHORIZED",
    "now_iso",
]
