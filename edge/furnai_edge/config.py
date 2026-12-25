"""YAML yapılandırma yükleyici. Register haritaları yapılandırma dosyasına göre göreli yoldan okunur."""
from __future__ import annotations

import logging
import pathlib

import yaml

log = logging.getLogger("config")
REQUIRED = ("device", "uplink", "buffer")


def register_address(point: dict) -> int:
    """`register: 40025` (1 tabanlı, 4xxxx/3xxxx) veya `address: 0x18` (protokol adresi, 0 tabanlı) kabul eder."""
    if "address" in point:
        return int(point["address"])
    register = int(point["register"])
    for base in (40001, 30001):
        if register >= base:
            return register - base
    raise ValueError(f"Geçersiz register: {register}")


def load(path: str) -> dict:
    file = pathlib.Path(path)
    data = yaml.safe_load(file.read_text(encoding="utf-8"))
    missing = [key for key in REQUIRED if key not in data]
    if missing:
        raise ValueError(f"Eksik yapılandırma bölümü: {', '.join(missing)}")
    for device in data.get("modbus", []):
        register_map = yaml.safe_load((file.parent / device["map"]).read_text(encoding="utf-8"))
        for section in ("points", "identity"):
            for point in (register_map.get(section) or {}).values():
                point["address"] = register_address(point)
                if "table" not in point:
                    point["table"] = "input" if int(point.get("register", 40001)) < 40001 else "holding"
        if not register_map.get("verified", False):
            log.warning("Doğrulanmamış register haritası", extra={"map": device["map"], "device": device["name"]})
        device["map"] = register_map
    return data
