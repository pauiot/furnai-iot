"""SINUMERIK 828D/840D sl/ONE — OPC UA okuyucu (salt okunur kullanıcı).

Ön koşul: "Access MyMachine / OPC UA" opsiyonu, HMI'da OPC UA etkin, yalnız okuma hakkı olan kullanıcı.
Düğüm adları NCK değişken adlarıdır (`ns=2;s=/Channel/...`). Kurulumda UaExpert ile göz atıp bu tabloyu doğrulayın;
sürüm ve kanal sayısına göre farklılık gösterebilir.
"""
from __future__ import annotations

import asyncio
import logging
import pathlib
import time

from asyncua import Client

from ..model import Sample

log = logging.getLogger("sinumerik")

NODES = {
    "tool": "/Channel/State/actTNumber",
    "feed_actual": "/Channel/State/actFeedRateIpo",
    "feed_prog": "/Channel/State/cmdFeedRateIpo",
    "feed_override": "/Channel/State/feedRateIpoOvr",
    "spindle_rpm": "/Channel/Spindle/actSpeed",
    "rpm_cmd": "/Channel/Spindle/cmdSpeed",
    "spindle_override": "/Channel/Spindle/speedOvr",
    "spindle_load_pct": "/Channel/Spindle/driveLoad",
    "program": "/Channel/ProgramInfo/selectedWorkPProg",
    "line": "/Channel/ProgramInfo/actLineNumber",
    "ctrl_state": "/Channel/State/progStatus",
    "x": "/Channel/GeometricAxis/actToolBasePos[u1,1]",
    "y": "/Channel/GeometricAxis/actToolBasePos[u1,2]",
    "z": "/Channel/GeometricAxis/actToolBasePos[u1,3]",
}
IDENTITY = {
    "nck_version": "/Nck/Configuration/nckVersion",
    "nck_type": "/Nck/Configuration/nckType",
}


class SinumerikAdapter:
    name = "controller"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.period = 1.0 / cfg.get("poll_hz", 5)
        self.client: Client | None = None
        self.nodes: list = []

    async def _connect(self) -> Client:
        client = Client(self.cfg["url"], timeout=4)
        if self.cfg.get("security"):
            await client.set_security_string(self.cfg["security"])
        client.set_user(self.cfg["user"])
        client.set_password(pathlib.Path(self.cfg["password_file"]).read_text().strip())
        await client.connect()
        self.nodes = [client.get_node(f"ns=2;s={path}") for path in NODES.values()]
        return client

    async def identity(self) -> dict:
        info = {"app": "SINUMERIK", "comm": {"protocol": "opc-ua", "url": self.cfg["url"]}}
        if self.client:
            for key, path in IDENTITY.items():
                try:
                    info[key] = await self.client.get_node(f"ns=2;s={path}").read_value()
                except Exception:
                    info[key] = None
        return {"controller": info}

    async def run(self, queue: asyncio.Queue) -> None:
        backoff = 2
        while True:
            try:
                self.client = await self._connect()
                backoff = 2
                log.info("OPC UA bağlandı", extra={"url": self.cfg["url"]})
                while True:
                    started = time.monotonic()
                    raw = await self.client.read_values(self.nodes)
                    values = dict(zip(NODES.keys(), raw))
                    values["app"] = "SINUMERIK"
                    await queue.put(Sample(self.name, values))
                    await asyncio.sleep(max(0.0, self.period - (time.monotonic() - started)))
            except Exception as error:
                log.warning("OPC UA hatası", extra={"error": str(error), "retry_s": backoff})
                await queue.put(Sample(self.name, {"comm_ok": 0}))
                try:
                    if self.client:
                        await self.client.disconnect()
                except Exception:
                    pass
                self.client = None
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
