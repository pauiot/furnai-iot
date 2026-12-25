"""CNC PC ajanından (Mach3 COM / Mach4 Lua) gelen UDP paketleri.

Paket: `<hex hmac-sha256>.<json>`. Anahtar CNC PC ajanı ile Pi arasında paylaşılır; aynı LAN'daki başka bir cihazın
sahte takım/satır bilgisi göndermesini engeller. Yalnız izinli kaynak IP'leri kabul edilir.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import pathlib

from ..model import CANONICAL, Sample

log = logging.getLogger("mach_udp")


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, adapter: "MachUdpAdapter"):
        self.adapter = adapter

    def datagram_received(self, data: bytes, addr) -> None:
        self.adapter.handle(data, addr[0])


class MachUdpAdapter:
    name = "controller"

    def __init__(self, cfg: dict):
        host, port = cfg.get("listen", "0.0.0.0:47110").rsplit(":", 1)
        self.host, self.port = host, int(port)
        self.allowed = set(cfg.get("allowed_sources", []))
        self.key = pathlib.Path(cfg["hmac_key_file"]).read_bytes().strip()
        self.queue: asyncio.Queue | None = None
        self.last_identity: dict = {}
        self.rejected = 0

    def handle(self, data: bytes, source: str) -> None:
        if self.allowed and source not in self.allowed:
            self.rejected += 1
            return
        try:
            signature, body = data.split(b".", 1)
            expected = hmac.new(self.key, body, hashlib.sha256).hexdigest().encode()
            if not hmac.compare_digest(signature, expected):
                self.rejected += 1
                return
            message = json.loads(body)
        except (ValueError, json.JSONDecodeError):
            self.rejected += 1
            return
        values = {key: value for key, value in message.get("values", {}).items() if key in CANONICAL}
        self.last_identity = {"app": message.get("app"), "app_version": message.get("app_version"),
                              "agent_version": message.get("agent_version"), "comm": {"protocol": "udp-hmac", "source": source}}
        values["app"] = message.get("app")
        # Zaman damgası Pi'nin alış anıdır: CNC PC saati senkron olmayabilir; LAN gecikmesi ms düzeyindedir.
        if self.queue:
            self.queue.put_nowait(Sample(self.name, values))

    async def identity(self) -> dict:
        return {"controller": self.last_identity}

    async def run(self, queue: asyncio.Queue) -> None:
        self.queue = queue
        loop = asyncio.get_running_loop()
        await loop.create_datagram_endpoint(lambda: _Protocol(self), local_addr=(self.host, self.port))
        log.info("CNC PC ajanı dinleniyor", extra={"port": self.port})
        while True:
            await asyncio.sleep(60)
            if self.rejected:
                log.warning("Reddedilen UDP paketi", extra={"count": self.rejected})
                self.rejected = 0
