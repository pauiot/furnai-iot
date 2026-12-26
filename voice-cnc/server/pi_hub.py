"""Bağlı Raspberry Pi CNC ajanını yöneten WebSocket hub modülü."""

from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket

from shared.protocol import now_iso


logger = logging.getLogger("cnc_server.pi_hub")


class PiOfflineError(Exception):
    """Raspberry Pi ajanı bağlı değil."""


class PiTimeoutError(Exception):
    """Raspberry Pi ajanından zamanında yanıt alınamadı."""


class PiHub:
    """Aktif Raspberry Pi WebSocket bağlantısını ve komut/yanıt eşleştirmesini yönetir."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._ws: WebSocket | None = None
        self._device_id: str | None = None
        self._connected_at: str | None = None
        self._last_seen: str | None = None
        self._machine: dict | None = None
        self._pending_results: dict[str, asyncio.Future] = {}

    async def register(self, device_id: str, websocket: WebSocket, initial_machine: dict | None) -> None:
        old_ws: WebSocket | None = None
        async with self._lock:
            if self._ws is not None and self._ws is not websocket:
                old_ws = self._ws
            self._ws = websocket
            self._device_id = device_id
            now = now_iso()
            self._connected_at = now
            self._last_seen = now
            if initial_machine is not None:
                self._machine = dict(initial_machine)
        if old_ws is not None:
            try:
                await old_ws.close(code=4000, reason="Yeni ajan bağlantısı kuruldu")
            except Exception:
                pass
        logger.info("Raspberry Pi bağlandı: device_id=%s", device_id)

    async def unregister(self, websocket: WebSocket) -> None:
        async with self._lock:
            if self._ws is not websocket:
                return
            device_id = self._device_id
            self._ws = None
            self._device_id = None
            self._connected_at = None
            for cmd_id, fut in list(self._pending_results.items()):
                if not fut.done():
                    fut.set_exception(PiOfflineError("Komut yürütülürken Raspberry Pi bağlantısı koptu."))
                self._pending_results.pop(cmd_id, None)
        logger.warning("Raspberry Pi bağlantısı kapandı: device_id=%s", device_id)

    async def update_machine_status(self, machine: dict | None) -> None:
        async with self._lock:
            self._last_seen = now_iso()
            if machine is not None:
                self._machine = dict(machine)

    async def handle_command_result(self, msg: dict) -> None:
        cmd_id = str(msg.get("command_id") or "")
        async with self._lock:
            self._last_seen = now_iso()
            machine = msg.get("machine")
            if machine is not None:
                self._machine = dict(machine)
            fut = self._pending_results.pop(cmd_id, None)
        if fut is not None and not fut.done():
            fut.set_result(msg)

    async def dispatch_command(self, packet: dict, timeout_sec: float = 10.0) -> dict:
        cmd_id = str(packet["command_id"])
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()

        async with self._lock:
            if self._ws is None:
                raise PiOfflineError(
                    "Raspberry Pi CNC ajanı bağlı değil. Pi üzerinde 'pi_agent' servisinin çalıştığını kontrol edin."
                )
            ws = self._ws
            self._pending_results[cmd_id] = fut

        try:
            await ws.send_json(packet)
            result = await asyncio.wait_for(fut, timeout=timeout_sec)
            return result
        except asyncio.TimeoutError as exc:
            async with self._lock:
                self._pending_results.pop(cmd_id, None)
            raise PiTimeoutError(
                f"Raspberry Pi {timeout_sec:.0f} sn içinde yanıt vermedi (command_id={cmd_id})."
            ) from exc
        except PiOfflineError:
            raise
        except Exception as exc:
            async with self._lock:
                self._pending_results.pop(cmd_id, None)
            raise PiOfflineError(f"Raspberry Pi'ye komut gönderilemedi: {exc}") from exc

    def get_status(self) -> dict:
        return {
            "bagli": self._ws is not None,
            "device_id": self._device_id,
            "baglanti_zamani": self._connected_at,
            "son_gorulme": self._last_seen,
            "machine": dict(self._machine) if self._machine is not None else None,
        }
