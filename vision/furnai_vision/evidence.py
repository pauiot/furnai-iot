"""Kusur kanıtı: diske yaz (spool) → presigned URL al → HTTPS PUT → MQTT olayı.

Görseller MQTT'den geçmez. Bağlantı yokken spool birikir; kota aşılırsa önce OK örnekleri silinir.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import pathlib
import shutil
import time

import cv2
import httpx
import numpy as np

log = logging.getLogger("evidence")


def crop(image: np.ndarray, bbox_mm: list, ppm: float, pad_mm: float = 15.0) -> np.ndarray:
    x, y, w, h = (int(v * ppm) for v in bbox_mm)
    pad = int(pad_mm * ppm)
    return image[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]


class EvidenceStore:
    def __init__(self, spool: str = "/var/lib/furnai/vision-spool", max_gb: float = 20.0):
        self.root = pathlib.Path(spool)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_bytes = int(max_gb * 1024 ** 3)

    def save(self, inspection_id: str, images: dict[str, np.ndarray], meta: dict) -> pathlib.Path:
        folder = self.root / inspection_id
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for name, image in images.items():
            if image is None or image.size == 0:
                continue
            lossless = name.startswith(("crop", "heatmap"))
            ext, params = (".png", [cv2.IMWRITE_PNG_COMPRESSION, 3]) if lossless else (".jpg", [cv2.IMWRITE_JPEG_QUALITY, 92])
            ok, encoded = cv2.imencode(ext, image, params)
            if not ok:
                continue
            data = encoded.tobytes()
            (folder / f"{name}{ext}").write_bytes(data)
            files.append({"name": f"{name}{ext}", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                          "content_type": "image/png" if lossless else "image/jpeg"})
        meta = {**meta, "files": files}
        (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, default=float))
        self._enforce_quota()
        return folder

    def pending(self) -> list[pathlib.Path]:
        return sorted(path for path in self.root.iterdir() if path.is_dir() and not (path / ".uploaded").exists())

    def _enforce_quota(self) -> None:
        folders = sorted(self.root.iterdir(), key=lambda path: path.stat().st_mtime)
        total = sum(file.stat().st_size for folder in folders for file in folder.glob("*"))
        # Önce yüklenmişler, sonra OK örnekleri silinir; NOK kanıtı en son.
        def priority(folder):
            meta = json.loads((folder / "meta.json").read_text()) if (folder / "meta.json").exists() else {}
            return ((folder / ".uploaded").exists() is False, meta.get("decision") != "OK", folder.stat().st_mtime)
        for folder in sorted(folders, key=priority):
            if total <= self.max_bytes:
                break
            total -= sum(file.stat().st_size for file in folder.glob("*"))
            shutil.rmtree(folder, ignore_errors=True)


class Uploader:
    def __init__(self, store: EvidenceStore, uplink_cfg: dict, outbox):
        self.store, self.outbox = store, outbox
        self.api = uplink_cfg["api"].rstrip("/")
        self.tls = {"verify": uplink_cfg["ca"], "cert": (uplink_cfg["cert"], uplink_cfg["key"])}

    async def upload(self, folder: pathlib.Path, client: httpx.AsyncClient) -> None:
        meta = json.loads((folder / "meta.json").read_text())
        response = await client.post(f"{self.api}/v1/uploads/presign",
                                     json={"inspection_id": meta["inspection_id"], "files": meta["files"]})
        response.raise_for_status()
        targets = response.json()["files"]               # {ad: {url, key}}
        for file in meta["files"]:
            target = targets[file["name"]]
            body = (folder / file["name"]).read_bytes()
            put = await client.put(target["url"], content=body, headers={"Content-Type": file["content_type"]})
            put.raise_for_status()
            file["key"] = target["key"]
        self.outbox.put("vision_evidence", {"inspection_id": meta["inspection_id"], "t": time.time(), "files": meta["files"]})
        (folder / ".uploaded").touch()

    async def run(self) -> None:
        async with httpx.AsyncClient(timeout=30, **self.tls) as client:
            while True:
                for folder in self.store.pending():
                    try:
                        await self.upload(folder, client)
                    except (httpx.HTTPError, OSError, KeyError) as error:
                        log.warning("Kanıt yüklenemedi", extra={"folder": folder.name, "error": str(error)})
                        break                                  # bağlantı yok; sırayı koru, sonra dene
                await asyncio.sleep(3)
