"""Ortak veri tipleri ve kanonik değer adları.

Bütün adaptörler kendi verisini bu adlara eşler; segmentleyici ve sunucu yalnız bu adları tanır.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

# Ayrık (son değer anlamlı) büyüklükler; geri kalanlar sürekli kabul edilir (ort/min/maks).
DISCRETE = frozenset({
    "tool", "line", "program", "gcode_sha256", "ctrl_state", "alarm", "app", "app_version",
    "atc_clamped", "air_pressure_ok", "door_closed", "drive_status_word", "comm_ok", "machine_enabled",
})

CANONICAL = frozenset({
    # sürücü
    "spindle_rpm", "spindle_freq_hz", "spindle_current_a", "spindle_torque_nm", "spindle_power_kw",
    "spindle_load_pct", "dc_bus_v", "output_voltage_v", "vfd_temp_c", "drive_energy_kwh", "drive_status_word",
    "drive_fault_code",
    # enerji ölçer
    "meter_power_w", "meter_pf", "meter_energy_kwh", "meter_freq_hz",
    "meter_v_l1", "meter_v_l2", "meter_v_l3", "meter_i_l1", "meter_i_l2", "meter_i_l3",
    # kontrolcü
    "tool", "line", "program", "gcode_sha256", "ctrl_state", "alarm", "app", "app_version",
    "feed_prog", "feed_actual", "feed_override", "spindle_override", "rpm_cmd", "x", "y", "z",
    # sensörler
    "temp_spindle_c", "temp_cabinet_c", "temp_ambient_c", "vacuum_kpa",
    "atc_clamped", "air_pressure_ok", "door_closed",
    "vib_rms_g", "vib_peak_g", "vib_crest", "vib_kurtosis", "vib_vrms_mm_s", "vib_1x_g", "vib_2x_g", "vib_hf_g",
    "comm_ok", "machine_enabled",
})


@dataclass
class Sample:
    source: str
    values: dict
    ts: float = field(default_factory=time.time)


class StateStore:
    """Her kanonik ad için son değer + zaman damgası. Eski değerler anlık görüntüye girmez."""

    def __init__(self, stale_seconds: float = 3.0):
        self.stale = stale_seconds
        self.values: dict[str, tuple[object, float]] = {}

    def apply(self, sample: Sample) -> None:
        for key, value in sample.values.items():
            if value is not None:
                self.values[key] = (value, sample.ts)

    def snapshot(self, now: float | None = None) -> dict:
        now = now or time.time()
        return {key: value for key, (value, ts) in self.values.items() if now - ts <= self.stale}
