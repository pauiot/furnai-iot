"""Pi'ye doğrudan bağlı sensörler: DS18B20 (1-Wire), PT100 (MAX31865), 24 V dijital girişler (optokuplör)."""
from __future__ import annotations

import asyncio
import glob
import logging
import pathlib

from ..model import Sample

log = logging.getLogger("sensors")


class OneWireTemperatures:
    name = "onewire"

    def __init__(self, mapping: dict[str, str], period: float = 5.0):
        self.mapping, self.period = mapping, period

    def _read(self) -> dict:
        values = {}
        for device_id, canonical in self.mapping.items():
            path = pathlib.Path(f"/sys/bus/w1/devices/{device_id}/temperature")
            try:
                values[canonical] = int(path.read_text().strip()) / 1000.0
            except (OSError, ValueError):
                values[canonical] = None
        return values

    @staticmethod
    def discover() -> list[str]:
        return [pathlib.Path(path).name for path in glob.glob("/sys/bus/w1/devices/28-*")]

    async def run(self, queue: asyncio.Queue) -> None:
        while True:
            await queue.put(Sample(self.name, await asyncio.to_thread(self._read)))
            await asyncio.sleep(self.period)


class Pt100:
    name = "pt100"

    def __init__(self, cfg: dict, period: float = 2.0):
        import adafruit_max31865
        import board
        import digitalio
        cs = digitalio.DigitalInOut(getattr(board, cfg.get("cs_pin", "D5")))
        self.sensor = adafruit_max31865.MAX31865(board.SPI(), cs, rtd_nominal=100, ref_resistor=430.0, wires=3)
        self.canonical, self.period = cfg.get("name", "temp_spindle_c"), period

    async def run(self, queue: asyncio.Queue) -> None:
        while True:
            temperature = await asyncio.to_thread(lambda: self.sensor.temperature)
            fault = self.sensor.fault
            await queue.put(Sample(self.name, {self.canonical: None if any(fault) else round(temperature, 2)}))
            if any(fault):
                self.sensor.clear_faults()
            await asyncio.sleep(self.period)


class DigitalInputs:
    """Optokuplörlü girişler aktif düşüktür: saha sinyali varken pin LOW → değer 1."""
    name = "digital"

    def __init__(self, mapping: dict[int, str], period: float = 0.1):
        from gpiozero import DigitalInputDevice
        self.inputs = {name: DigitalInputDevice(int(pin), pull_up=True) for pin, name in mapping.items()}
        self.period = period

    async def run(self, queue: asyncio.Queue) -> None:
        while True:
            await queue.put(Sample(self.name, {name: int(device.is_active) for name, device in self.inputs.items()}))
            await asyncio.sleep(self.period)
