"""Uçta hızlı uyarı: takım başına sağlam taban (medyan/MAD) ve z-skoru.

Asıl ömür modeli sunucudadır (filo verisi, etiketler). Buradaki amaç bağlantı yokken bile kırık veya aşırı aşınmış
takımı dakikalar içinde fark etmektir.
"""
from __future__ import annotations

import json
import pathlib
import statistics


def baseline_key(segment: dict) -> str:
    rpm = segment.get("spindle_rpm") or 0
    thickness = segment.get("thickness_mm")
    return "|".join(str(part) for part in (segment.get("tool"), segment.get("material"),
                                            round(thickness) if thickness else None, int(rpm // 2000)))


class ToolBaseline:
    def __init__(self, path: str = "/var/lib/furnai/baselines.json", warmup: int = 5, z_alarm: float = 4.0,
                 consecutive: int = 3, min_path_mm: float = 300.0):
        self.path = pathlib.Path(path)
        self.warmup, self.z_alarm, self.consecutive, self.min_path = warmup, z_alarm, consecutive, min_path_mm
        self.state: dict = json.loads(self.path.read_text()) if self.path.exists() else {}

    def save(self) -> None:
        self.path.write_text(json.dumps(self.state))

    def reset_tool(self, tool) -> None:
        """Takım değiştirildiğinde (operatör onayı → sunucu `reset_tool_baseline` komutu) taban yeniden öğrenilir."""
        self.state = {key: value for key, value in self.state.items() if not key.startswith(f"{tool}|")}
        self.save()

    def observe(self, segment: dict) -> dict | None:
        value = segment.get("sce_j_per_mm")
        if value is None or (segment.get("path_mm") or 0) < self.min_path:
            return None
        key = baseline_key(segment)
        entry = self.state.setdefault(key, {"warm": [], "streak": 0})
        if len(entry["warm"]) < self.warmup:
            entry["warm"].append(value)
            self.save()
            return None
        median = statistics.median(entry["warm"])
        mad = statistics.median(abs(item - median) for item in entry["warm"]) * 1.4826
        scale = max(mad, 0.05 * median, 1e-6)
        z = (value - median) / scale
        ratio = value / median if median else None
        base = {"t": segment["ended"], "tool": segment.get("tool"), "key": key, "z": round(z, 2),
                "ratio": round(ratio, 3) if ratio else None, "job": segment.get("job")}
        # Kırık takım çoğunlukla kesmeyi bırakır: net enerji aniden tabanın çok altına düşer.
        if ratio is not None and ratio < 0.4:
            entry["streak"] = 0
            self.save()
            return {"kind": "tool_break_suspect", "severity": "high", **base}
        entry["streak"] = entry["streak"] + 1 if z > self.z_alarm else 0
        self.save()
        if entry["streak"] >= self.consecutive:
            return {"kind": "tool_wear_suspect", "severity": "medium", **base}
        return None
