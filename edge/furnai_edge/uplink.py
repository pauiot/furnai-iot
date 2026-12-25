"""MQTT 5 / TLS istemci sertifikasıyla outbox'ı boşaltır, `cmd` konusundan izinli komutları alır.

Konu düzeni: <prefix>/<cihaz kimliği>/<tür>. Cihaz kimliği sertifika CN'idir; broker ACL'i cihazın yalnız kendi
konularına yazmasına izin verir. Müşteri/makine eşlemesi sunucudadır.
"""
from __future__ import annotations

import asyncio
import json
import logging
import ssl
import time
from typing import Awaitable, Callable

import aiomqtt

from .buffer import Outbox

log = logging.getLogger("uplink")

# Makineyi süren hiçbir komut yoktur; yalnız ajanın kendi davranışı.
ALLOWED_COMMANDS = frozenset({"reset_tool_baseline", "reload_manifest", "send_identity", "ping"})


def tls_context(cfg: dict) -> ssl.SSLContext:
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=cfg["ca"])
    context.load_cert_chain(cfg["cert"], cfg["key"])
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class Uplink:
    def __init__(self, cfg: dict, device_id: str, outbox: Outbox):
        self.cfg, self.device_id, self.outbox = cfg, device_id, outbox
        self.handlers: dict[str, Callable[[dict], Awaitable[None]]] = {}
        self.connected = False

    def topic(self, kind: str) -> str:
        return f"{self.cfg['topic_prefix']}/{self.device_id}/{kind}"

    def on_command(self, name: str, handler: Callable[[dict], Awaitable[None]]) -> None:
        if name not in ALLOWED_COMMANDS:
            raise ValueError(f"İzinsiz komut: {name}")
        self.handlers[name] = handler

    async def run(self) -> None:
        backoff = 1
        while True:
            try:
                will = aiomqtt.Will(self.topic("status"), json.dumps({"online": False}), qos=1, retain=True)
                async with aiomqtt.Client(self.cfg["host"], self.cfg["port"], identifier=self.device_id,
                                          tls_context=tls_context(self.cfg), will=will, keepalive=30,
                                          clean_session=False) as client:
                    self.connected, backoff = True, 1
                    await client.publish(self.topic("status"), json.dumps({"online": True, "ts": time.time()}),
                                         qos=1, retain=True)
                    await client.subscribe(self.topic("cmd"), qos=1)
                    log.info("MQTT bağlandı", extra={"host": self.cfg["host"]})
                    tasks = {asyncio.create_task(self._drain(client)), asyncio.create_task(self._commands(client))}
                    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
                    for task in pending:
                        task.cancel()
                    for task in done:
                        task.result()          # hatayı yeniden fırlat → yeniden bağlan
            except (aiomqtt.MqttError, OSError) as error:
                self.connected = False
                log.warning("MQTT bağlantısı koptu", extra={"error": str(error), "retry_s": backoff,
                                                            "pending": self.outbox.pending()})
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _drain(self, client: aiomqtt.Client) -> None:
        while True:
            rows = await asyncio.to_thread(self.outbox.peek, 200)
            if not rows:
                await asyncio.sleep(0.5)
                continue
            for seq, kind, payload, qos in rows:
                body = json.loads(payload)
                body.update(seq=seq, epoch=self.outbox.epoch, device=self.device_id)
                # aiomqtt 2.x: QoS1'de PUBACK gelene kadar bekler; ancak ondan sonra siliyoruz.
                await client.publish(self.topic(kind), json.dumps(body, separators=(",", ":")), qos=qos)
                await asyncio.to_thread(self.outbox.ack, seq)

    async def _commands(self, client: aiomqtt.Client) -> None:
        async for message in client.messages:
            try:
                command = json.loads(message.payload)
                name = command.get("name")
                if name not in self.handlers:
                    log.warning("Bilinmeyen/izinsiz komut reddedildi", extra={"command": name})
                    continue
                await self.handlers[name](command.get("args") or {})
            except Exception:
                log.exception("Komut işlenemedi")
