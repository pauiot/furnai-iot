"""MCC 172 (IEPE) ile periyodik titreşim ölçümü. Ham dalga gönderilmez; yalnız özellikler (processing/features.py)."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable

import numpy as np

from ..model import Sample
from ..processing.features import vibration_features

log = logging.getLogger("vibration")


class Mcc172Vibration:
    name = "vibration"

    def __init__(self, cfg: dict, rpm_provider: Callable[[], float | None]):
        self.address = cfg.get("address", 0)
        self.channels = list(cfg.get("channels", [0]))
        self.sensitivity = float(cfg.get("sensitivity_mv_per_g", 100))
        self.rate = float(cfg.get("sample_rate", 25600))
        self.burst = float(cfg.get("burst_seconds", 1.0))
        self.every = float(cfg.get("every_seconds", 10))
        self.rpm_provider = rpm_provider
        self.hat = None

    def _setup(self) -> None:
        from daqhats import SourceType, mcc172
        self.hat = mcc172(self.address)
        for channel in self.channels:
            self.hat.iepe_config_write(channel, 1)                       # sensöre IEPE akımı ver
            self.hat.a_in_sensitivity_write(channel, self.sensitivity)   # çıktı doğrudan g
        self.hat.a_in_clock_config_write(SourceType.LOCAL, self.rate)
        while not self.hat.a_in_clock_config_read().synchronized:
            time.sleep(0.005)
        self.rate = self.hat.a_in_clock_config_read().sample_rate_per_channel

    def _acquire(self) -> np.ndarray:
        from daqhats import OptionFlags
        samples = int(self.rate * self.burst)
        mask = sum(1 << channel for channel in self.channels)
        self.hat.a_in_scan_start(mask, samples, OptionFlags.DEFAULT)
        try:
            result = self.hat.a_in_scan_read(samples, self.burst + 2.0)
        finally:
            self.hat.a_in_scan_stop()
            self.hat.a_in_scan_cleanup()
        return np.asarray(result.data, dtype=np.float64).reshape(-1, len(self.channels))

    async def run(self, queue: asyncio.Queue) -> None:
        await asyncio.to_thread(self._setup)
        while True:
            started = time.monotonic()
            try:
                data = await asyncio.to_thread(self._acquire)
                features = vibration_features(data[:, 0], self.rate, self.rpm_provider())
                await queue.put(Sample(self.name, features))
            except Exception as error:
                log.warning("Titreşim ölçülemedi", extra={"error": str(error)})
            await asyncio.sleep(max(0.0, self.every - (time.monotonic() - started)))
