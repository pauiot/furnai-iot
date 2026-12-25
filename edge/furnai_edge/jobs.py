"""İş manifestosu: G-code SHA-256 → (proje, malzeme, kalınlık, satır aralığı başına takım/ilerleme/beklenen süre).

Malzeme kalınlığı ve takım tipi makinede yoktur; buradan gelir. Manifest yoksa segmentler `job=None` ile devam eder.
"""
from __future__ import annotations

import asyncio
import bisect
import json
import logging
import pathlib
import time

import httpx

log = logging.getLogger("jobs")


class Manifest:
    def __init__(self, data: dict):
        self.data = data
        self.segments = sorted(data.get("segments", []), key=lambda item: item["line_from"])
        self.starts = [item["line_from"] for item in self.segments]

    def at_line(self, line: int | None) -> dict | None:
        if line is None or not self.segments:
            return None
        index = bisect.bisect_right(self.starts, int(line)) - 1
        if index < 0:
            return None
        segment = self.segments[index]
        return segment if int(line) <= segment["line_to"] else None

    @property
    def material(self) -> str | None:
        return self.data.get("material")

    @property
    def thickness_mm(self) -> float | None:
        return self.data.get("thickness_mm")


class ManifestCache:
    def __init__(self, uplink_cfg: dict, cache_dir: str = "/var/lib/furnai/manifests"):
        self.api = uplink_cfg["api"].rstrip("/")
        self.tls = {"verify": uplink_cfg["ca"], "cert": (uplink_cfg["cert"], uplink_cfg["key"])}
        self.dir = pathlib.Path(cache_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.memory: dict[str, Manifest | None] = {}
        self.retry_at: dict[str, float] = {}
        self.inflight: dict[str, asyncio.Task] = {}

    async def get(self, sha256: str | None) -> Manifest | None:
        """Ana döngüyü bekletmez: önbellekte yoksa indirmeyi arka planda başlatır ve şimdilik None döner."""
        if not sha256:
            return None
        if sha256 in self.memory:
            return self.memory[sha256]
        file = self.dir / f"{sha256}.json"
        if file.exists():
            self.memory[sha256] = Manifest(json.loads(file.read_text()))
            return self.memory[sha256]
        if sha256 not in self.inflight and time.monotonic() >= self.retry_at.get(sha256, 0):
            self.inflight[sha256] = asyncio.create_task(self._fetch(sha256, file))
        return None

    async def _fetch(self, sha256: str, file: pathlib.Path) -> None:
        try:
            async with httpx.AsyncClient(timeout=10, **self.tls) as client:
                response = await client.get(f"{self.api}/v1/manifests/{sha256}")
            if response.status_code == 404:
                log.info("Manifest yok (FurnAI dışı G-code olabilir)", extra={"sha256": sha256})
                self.memory[sha256] = None
                return
            response.raise_for_status()
            file.write_text(response.text)
            self.memory[sha256] = Manifest(response.json())
        except httpx.HTTPError as error:
            # Çevrimdışı: kalıcı olarak "yok" işaretleme; 60 sn sonra yeniden dener.
            log.warning("Manifest alınamadı", extra={"sha256": sha256, "error": str(error)})
            self.retry_at[sha256] = time.monotonic() + 60
        finally:
            self.inflight.pop(sha256, None)

    def forget(self, sha256: str) -> None:
        self.memory.pop(sha256, None)
        self.retry_at.pop(sha256, None)
