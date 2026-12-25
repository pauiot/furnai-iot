"""Pencere özetleri ve titreşim özellikleri (saf numpy, test edilebilir)."""
from __future__ import annotations

import math

import numpy as np

from ..model import DISCRETE

G_TO_MM_S2 = 9806.65
# Bu büyüklüklerin 1 sn içindeki maksimumu da tutulur (kısa süreli yük sıçramaları ortalamada kaybolur).
KEEP_MAX = frozenset({"meter_power_w", "spindle_power_kw", "spindle_current_a", "spindle_load_pct", "spindle_torque_nm"})


class SecondWindow:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.acc: dict[str, list[float]] = {}
        self.last: dict = {}

    def add(self, snapshot: dict) -> None:
        for key, value in snapshot.items():
            if key in DISCRETE or isinstance(value, str):
                self.last[key] = value
            elif isinstance(value, (int, float)) and math.isfinite(value):
                self.acc.setdefault(key, []).append(float(value))

    def flush(self, ts: float, state: str) -> dict:
        row: dict = {"t": round(ts, 3), "state": state}
        for key, values in self.acc.items():
            row[key] = round(sum(values) / len(values), 4)
            if key in KEEP_MAX:
                row[key + "_max"] = round(max(values), 4)
        row.update(self.last)
        self.reset()
        return row


def _band_rms(spectrum: np.ndarray, mask: np.ndarray, n: int, window_power: float) -> float:
    """Parseval: tek taraflı, pencerelenmiş FFT'den bant RMS'i."""
    return float(math.sqrt(2.0 * np.sum(np.abs(spectrum[mask]) ** 2) / (n * window_power)))


def vibration_features(signal, fs: float, rpm: float | None = None) -> dict:
    """İvme (g) → zaman ve frekans alanı özellikleri.

    vib_vrms_mm_s: 10–1000 Hz hız RMS'i (ISO 20816 değerlendirme bandı yaklaşımı).
    vib_hf_g: 5–12 kHz ivme RMS'i (rulman hasarının erken izi).
    vib_1x_g / vib_2x_g: iş mili devir frekansı ve ikinci harmonik genliği (dengesizlik, salgı, kırık ağız).
    """
    x = np.asarray(signal, dtype=np.float64)
    x = x - x.mean()
    n = len(x)
    rms = float(np.sqrt(np.mean(x ** 2)))
    peak = float(np.max(np.abs(x)))
    window = np.hanning(n)
    spectrum = np.fft.rfft(x * window)
    freqs = np.fft.rfftfreq(n, 1.0 / fs)
    window_power = float(np.sum(window ** 2))

    band = (freqs >= 10) & (freqs <= 1000)
    velocity = np.zeros_like(spectrum)
    velocity[band] = spectrum[band] * G_TO_MM_S2 / (2 * np.pi * freqs[band])
    features = {
        "vib_rms_g": round(rms, 5),
        "vib_peak_g": round(peak, 5),
        "vib_crest": round(peak / rms, 3) if rms > 0 else None,
        "vib_kurtosis": round(float(np.mean(x ** 4) / rms ** 4), 3) if rms > 0 else None,
        "vib_vrms_mm_s": round(_band_rms(velocity, band, n, window_power), 4),
        "vib_hf_g": round(_band_rms(spectrum, (freqs >= 5000) & (freqs <= min(12000, fs / 2.56)), n, window_power), 5),
    }
    if rpm and rpm > 60:
        amplitude = 2.0 * np.abs(spectrum) / np.sum(window)   # tepe genliği (g)
        for order, key in ((1, "vib_1x_g"), (2, "vib_2x_g")):
            target = order * rpm / 60.0
            near = (freqs >= target * 0.98) & (freqs <= target * 1.02)
            features[key] = round(float(amplitude[near].max()), 5) if near.any() else None
    return features
