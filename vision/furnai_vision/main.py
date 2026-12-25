"""Vision servisi: tetik → kare → muayene → karar → kanıt/olay.

Çalıştırma: python -m furnai_vision.main /etc/furnai/vision.yaml
Gölge modu (`mode: shadow`): karar hatta bildirilmez, yalnız kaydedilir — ilk 2–4 hafta böyle çalışın.
"""
from __future__ import annotations

import asyncio
import logging
import random
import sys
import time
import uuid

import cv2
import numpy as np
import yaml

from furnai_edge import logjson
from furnai_edge.buffer import Outbox
from furnai_edge.uplink import Uplink

from . import model as model_module
from .camera import Camera
from .evidence import EvidenceStore, Uploader, crop
from .inspect import Calibration, inspect

log = logging.getLogger("vision")


def heatmap_overlay(image: np.ndarray, heat: np.ndarray | None) -> np.ndarray | None:
    if heat is None:
        return None
    colored = cv2.applyColorMap((heat * 255).astype(np.uint8), cv2.COLORMAP_JET)
    return cv2.addWeighted(image, 0.6, colored, 0.4, 0)


async def inspection_loop(cfg: dict, outbox: Outbox, store: EvidenceStore) -> None:
    calibration = Calibration.load(cfg["calibration"])
    camera = Camera(cfg["camera"])
    anomaly_model = model_module.load(cfg.get("model"))
    triggers = None
    if cfg.get("trigger", {}).get("kind") == "pico":
        from .trigger import PicoTriggers
        triggers = PicoTriggers(cfg["trigger"].get("port", "/dev/ttyACM0"))
    sample_ok = float(cfg.get("sample_ok_ratio", 0.01))
    shadow = cfg.get("mode", "shadow") == "shadow"

    while True:
        frame, meta = await asyncio.to_thread(camera.grab)
        trigger = triggers.pop() if triggers else None
        started = time.perf_counter()
        result = await asyncio.to_thread(inspect, frame, calibration, anomaly_model, cfg.get("inspection"))
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        inspection_id = f"{int(time.time() * 1000):013d}-{uuid.uuid4().hex[:8]}"
        event = {
            "inspection_id": inspection_id, "t": time.time(), "station": cfg["station"], "mode": "shadow" if shadow else "active",
            "decision": result.decision, "reasons": result.reasons, "measured": result.measured, "defects": result.defects,
            "anomaly_score": result.anomaly_score, "part": result.part, "trigger": trigger,
            "sensor_ts": meta.get("SensorTimestamp"), "elapsed_ms": elapsed_ms,
            "model_version": getattr(anomaly_model, "version", None),
        }
        outbox.put("vision", event)

        keep = result.decision != "OK" or random.random() < sample_ok
        if keep:
            images = {"full": frame}
            rectified = calibration.rectify(frame)
            for index, defect in enumerate(result.defects):
                if "bbox_mm" in defect:
                    images[f"crop_{index}"] = crop(rectified, defect["bbox_mm"], calibration.px_per_mm)
            images["heatmap"] = heatmap_overlay(rectified, result.heatmap)
            await asyncio.to_thread(store.save, inspection_id, images, event)
        log.info("Muayene", extra={"id": inspection_id, "decision": result.decision, "ms": elapsed_ms,
                                   "part": (result.part or {}).get("uid")})


async def main(path: str) -> None:
    with open(path, encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle)
    logjson.setup("furnai-vision", cfg.get("log_level", "INFO"))
    outbox = Outbox(cfg["buffer"]["path"], cfg["buffer"].get("max_mb", 512))
    store = EvidenceStore(cfg.get("spool", "/var/lib/furnai/vision-spool"), cfg.get("spool_max_gb", 20))
    uplink = Uplink(cfg["uplink"], cfg["device_id"], outbox)
    await asyncio.gather(uplink.run(), Uploader(store, cfg["uplink"], outbox).run(), inspection_loop(cfg, outbox, store))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "/etc/furnai/vision.yaml"))
