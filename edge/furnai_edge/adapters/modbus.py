"""Modbus RTU okuyucu — SALT OKUNUR.

Bu modülde yazma fonksiyonu (FC05/06/15/16) yoktur ve eklenmemelidir: bir sürücüye yanlış register yazmak iş milini
başlatabilir veya durdurabilir. Bir seri port tek RS-485 hattıdır ve hattın tek master'ı vardır (README §1.1).
"""
from __future__ import annotations

import asyncio
import logging
import struct
import time

from pymodbus.client import AsyncModbusSerialClient

from ..model import Sample

log = logging.getLogger("modbus")

TYPES = {"u16": (1, ">H"), "s16": (1, ">h"), "u32": (2, ">I"), "s32": (2, ">i"), "f32": (2, ">f")}
READ_FUNCTIONS = {"holding": "read_holding_registers", "input": "read_input_registers"}


def decode(registers: list[int], kind: str, word_order: str = "big") -> float:
    count, fmt = TYPES[kind]
    words = list(registers[:count])
    if word_order == "little":
        words.reverse()
    return struct.unpack(fmt, b"".join(struct.pack(">H", word) for word in words))[0]


def plan_blocks(points: dict, max_gap: int = 4, max_len: int = 60) -> list[dict]:
    """Yakın register'ları tek istekte okumak için bloklar (hat süresi kısalır)."""
    items = sorted((p["table"], p["address"], TYPES[p["type"]][0], name, p) for name, p in points.items())
    blocks: list[dict] = []
    for table, address, count, name, point in items:
        last = blocks[-1] if blocks else None
        if (last and last["table"] == table and address - (last["start"] + last["count"]) <= max_gap
                and address + count - last["start"] <= max_len):
            last["count"] = max(last["count"], address + count - last["start"])
            last["points"].append((name, point))
        else:
            blocks.append({"table": table, "start": address, "count": count, "points": [(name, point)]})
    return blocks


class ModbusBus:
    """Aynı porttaki cihazlar tek kilit altında sırayla okunur."""

    _buses: dict[str, "ModbusBus"] = {}

    @classmethod
    def for_port(cls, cfg: dict) -> "ModbusBus":
        bus = cls._buses.get(cfg["port"])
        if bus is None:
            bus = cls._buses[cfg["port"]] = cls(cfg)
        elif (bus.settings != (cfg["baudrate"], cfg["parity"], cfg["stopbits"])):
            raise ValueError(f"{cfg['port']} hattındaki cihazların baud/parite/stop ayarları aynı olmalı")
        return bus

    def __init__(self, cfg: dict):
        self.settings = (cfg["baudrate"], cfg["parity"], cfg["stopbits"])
        self.client = AsyncModbusSerialClient(port=cfg["port"], baudrate=cfg["baudrate"], parity=cfg["parity"],
                                              stopbits=cfg["stopbits"], bytesize=8, timeout=0.3, retries=1)
        self.lock = asyncio.Lock()
        self.requests = self.errors = 0

    async def read(self, unit: int, table: str, address: int, count: int) -> list[int]:
        async with self.lock:
            if not self.client.connected:
                await self.client.connect()
            self.requests += 1
            response = await getattr(self.client, READ_FUNCTIONS[table])(address, count=count, slave=unit)
            if response.isError():
                self.errors += 1
                raise IOError(f"Modbus hata: unit={unit} {table}@{address}+{count}: {response}")
            return response.registers


class ModbusDevice:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.name, self.unit, self.map = cfg["name"], cfg["unit"], cfg["map"]
        self.period = 1.0 / cfg.get("poll_hz", 2)
        self.bus = ModbusBus.for_port(cfg)
        gap = self.map.get("max_gap", 4)
        self.blocks = plan_blocks(self.map["points"], max_gap=gap)
        self.identity_blocks = plan_blocks(self.map.get("identity") or {}, max_gap=gap)

    async def _read(self, blocks: list[dict]) -> dict:
        values = {}
        for block in blocks:
            registers = await self.bus.read(self.unit, block["table"], block["start"], block["count"])
            for name, point in block["points"]:
                raw = decode(registers[point["address"] - block["start"]:], point["type"], self.map.get("word_order", "big"))
                values[name] = round(raw * point.get("scale", 1) + point.get("offset", 0), 4)
        return values

    async def identity(self) -> dict:
        """Model/firmware gibi değişmeyen bilgiler + haberleşme ayarları (baud rate buradan sunucuya gider)."""
        info = {"vendor_model": self.map.get("device"), "map_verified": bool(self.map.get("verified")),
                "comm": {"port": self.cfg["port"], "baudrate": self.cfg["baudrate"], "parity": self.cfg["parity"],
                         "stopbits": self.cfg["stopbits"], "unit": self.unit, "protocol": "modbus-rtu"}}
        try:
            info.update(await self._read(self.identity_blocks))
        except Exception as error:
            info["identity_error"] = str(error)
        return {self.name: info}

    async def run(self, queue: asyncio.Queue) -> None:
        failures = 0
        while True:
            started = time.monotonic()
            try:
                values = await self._read(self.blocks)
                values["comm_ok"] = 1
                await queue.put(Sample(self.name, values))
                failures = 0
            except Exception as error:
                failures += 1
                if failures in (1, 10) or failures % 100 == 0:
                    log.warning("Modbus okunamadı", extra={"device": self.name, "failures": failures, "error": str(error)})
                await queue.put(Sample(self.name, {"comm_ok": 0}))
                if failures > 5:
                    await asyncio.sleep(min(30, failures))   # cihaz kapalıysa hattı meşgul etme
            await asyncio.sleep(max(0.0, self.period - (time.monotonic() - started)))
