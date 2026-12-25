"""Makine durum makinesi ve (iş × takım) segmentleri.

Takım aşınmasının asıl sinyali **net kesim gücüdür**: toplam iş mili gücünden aynı devirdeki rölanti gücü çıkarılır.
Rölanti gücü, iş mili dönerken eksenler dururken (SPINDLE_IDLE) devir kovası başına EWMA ile öğrenilir; rulman
sürtünmesi arttıkça bu değer de yavaşça yükselir (bakım sinyali, sunucuda trend olarak izlenir).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

RPM_BUCKET = 1000
MOVING_FEED = 1.0          # mm/dk
MOVING_STEP = 0.01         # mm / örnek


@dataclass
class Accumulator:
    job: str | None
    tool: int | None
    program: str | None
    started: float
    ended: float = 0.0
    line_from: int | None = None
    line_to: int | None = None
    cut_s: float = 0.0
    air_s: float = 0.0
    path_mm: float = 0.0
    energy_j: float = 0.0
    net_energy_j: float = 0.0
    net_valid_s: float = 0.0
    power_max_w: float = 0.0
    sums: dict = field(default_factory=dict)
    counts: dict = field(default_factory=dict)
    manifest_segments: dict = field(default_factory=dict)
    temp_max: float | None = None

    def add_mean(self, key: str, value) -> None:
        if isinstance(value, (int, float)) and math.isfinite(value):
            self.sums[key] = self.sums.get(key, 0.0) + float(value)
            self.counts[key] = self.counts.get(key, 0) + 1

    def mean(self, key: str) -> float | None:
        return round(self.sums[key] / self.counts[key], 4) if self.counts.get(key) else None


class Segmenter:
    def __init__(self, cut_margin_w: float = 120.0, idle_alpha: float = 0.05, gap_seconds: float = 30.0):
        self.cut_margin_w, self.idle_alpha, self.gap = cut_margin_w, idle_alpha, gap_seconds
        self.idle_w: dict[int, float] = {}
        self.acc: Accumulator | None = None
        self.state = "OFF"
        self.prev_pos: tuple | None = None
        self.prev_tool = None
        self.prev_job = None
        self.quiet_s = 0.0

    # --- yardımcılar -------------------------------------------------------------------------
    @staticmethod
    def spindle_w(snap: dict) -> float | None:
        if "spindle_power_kw" in snap:
            return float(snap["spindle_power_kw"]) * 1000.0
        if "meter_power_w" in snap:          # sürücü verisi yoksa makine toplamı (daha gürültülü)
            return float(snap["meter_power_w"])
        return None

    def idle_power(self, rpm: float) -> float | None:
        bucket = int(rpm // RPM_BUCKET)
        if bucket in self.idle_w:
            return self.idle_w[bucket]
        known = sorted(self.idle_w, key=lambda key: abs(key - bucket))
        return self.idle_w[known[0]] if known and abs(known[0] - bucket) <= 2 else None

    def _moving(self, snap: dict) -> tuple[bool, float]:
        step = 0.0
        position = tuple(snap.get(axis) for axis in ("x", "y", "z"))
        if None not in position:
            if self.prev_pos:
                step = math.dist(position, self.prev_pos)
            self.prev_pos = position
        feed = snap.get("feed_actual") or 0.0
        return (feed > MOVING_FEED or step > MOVING_STEP), step

    def classify(self, snap: dict, moving: bool) -> tuple[str, float | None]:
        if snap.get("alarm"):
            return "ALARM", None
        power, rpm = self.spindle_w(snap), snap.get("spindle_rpm") or 0.0
        if power is None and not snap:
            return "OFF", None
        if rpm < 100:
            return "IDLE", None
        if not moving:
            if power is not None:   # rölanti gücünü öğren
                bucket = int(rpm // RPM_BUCKET)
                old = self.idle_w.get(bucket)
                self.idle_w[bucket] = power if old is None else old + self.idle_alpha * (power - old)
            return "SPINDLE_IDLE", None
        idle = self.idle_power(rpm)
        if power is None or idle is None:
            return "CUTTING", None   # net güç bilinmiyor; hareket + dönen iş mili kesim sayılır
        net = power - idle
        return ("CUTTING" if net > self.cut_margin_w else "AIR_CUT"), net

    # --- ana adım ----------------------------------------------------------------------------
    def update(self, snap: dict, now: float, dt: float, manifest=None) -> tuple[list[dict], list[dict]]:
        closed: list[dict] = []
        events: list[dict] = []
        moving, step = self._moving(snap)
        state, net = self.classify(snap, moving)
        tool, job = snap.get("tool"), snap.get("gcode_sha256")

        if state != self.state:
            if state == "ALARM" or self.state == "ALARM":
                events.append({"kind": "alarm" if state == "ALARM" else "alarm_cleared", "t": now,
                               "code": snap.get("alarm") or snap.get("drive_fault_code")})
            self.state = state
        if tool is not None and tool != self.prev_tool:
            if self.prev_tool is not None:
                events.append({"kind": "tool_change", "t": now, "from": self.prev_tool, "to": tool})
            self.prev_tool = tool
        if job is not None and job != self.prev_job:
            events.append({"kind": "job_loaded", "t": now, "gcode_sha256": job, "program": snap.get("program")})
            self.prev_job = job

        key_changed = self.acc and (self.acc.job, self.acc.tool) != (job, tool)
        if self.acc and (key_changed or state == "ALARM" or self.quiet_s > self.gap):
            closed.append(self.close(manifest))
        if state in ("CUTTING", "AIR_CUT"):
            self.quiet_s = 0.0
            if self.acc is None:
                self.acc = Accumulator(job=job, tool=tool, program=snap.get("program"), started=now)
            self._accumulate(snap, now, dt, state, net, step, manifest)
        else:
            self.quiet_s += dt
        return closed, events

    def _accumulate(self, snap, now, dt, state, net, step, manifest) -> None:
        acc = self.acc
        acc.ended = now
        line = snap.get("line")
        if isinstance(line, (int, float)):
            acc.line_from = int(line) if acc.line_from is None else min(acc.line_from, int(line))
            acc.line_to = int(line) if acc.line_to is None else max(acc.line_to, int(line))
            if manifest is not None:
                segment = manifest.at_line(line)
                if segment:
                    acc.manifest_segments[segment["line_from"]] = segment
        if state == "AIR_CUT":
            acc.air_s += dt
            return
        acc.cut_s += dt
        distance = step if step > 0 else (snap.get("feed_actual") or 0.0) / 60.0 * dt
        acc.path_mm += distance
        power = self.spindle_w(snap)
        if power is not None:
            acc.energy_j += power * dt
            acc.power_max_w = max(acc.power_max_w, power)
        if net is not None:
            acc.net_energy_j += max(net, 0.0) * dt
            acc.net_valid_s += dt
        for key in ("feed_prog", "feed_actual", "feed_override", "spindle_override", "spindle_rpm", "spindle_current_a",
                    "spindle_load_pct", "vib_rms_g", "vib_vrms_mm_s", "vib_1x_g", "vib_hf_g", "vfd_temp_c"):
            acc.add_mean(key, snap.get(key))
        temp = snap.get("temp_spindle_c")
        if isinstance(temp, (int, float)):
            acc.temp_max = temp if acc.temp_max is None else max(acc.temp_max, temp)

    def close(self, manifest=None) -> dict:
        acc, self.acc, self.quiet_s = self.acc, None, 0.0
        segments = list(acc.manifest_segments.values())
        expected_s = sum(item.get("expected_s") or 0 for item in segments) or None
        first = segments[0] if segments else {}
        net_ok = acc.cut_s > 0 and acc.net_valid_s / acc.cut_s > 0.8
        summary = {
            "job": acc.job, "program": acc.program, "tool": acc.tool,
            "started": round(acc.started, 3), "ended": round(acc.ended, 3),
            "line_from": acc.line_from, "line_to": acc.line_to,
            "cut_s": round(acc.cut_s, 2), "air_s": round(acc.air_s, 2), "path_mm": round(acc.path_mm, 1),
            "energy_j": round(acc.energy_j, 1), "net_energy_j": round(acc.net_energy_j, 1) if net_ok else None,
            "mean_net_power_w": round(acc.net_energy_j / acc.net_valid_s, 1) if net_ok and acc.net_valid_s else None,
            "power_max_w": round(acc.power_max_w, 1),
            # Özgül kesme enerjisi: aynı takım/malzeme/kalınlık/devirde yükselmesi aşınmanın birincil belirtisidir.
            "sce_j_per_mm": round(acc.net_energy_j / acc.path_mm, 4) if net_ok and acc.path_mm > 50 else None,
            "expected_s": expected_s,
            "time_ratio": round((acc.cut_s + acc.air_s) / expected_s, 3) if expected_s else None,
            "tool_type": first.get("tool_type"), "tool_diameter_mm": first.get("diameter"),
            "material": manifest.material if manifest else None,
            "thickness_mm": manifest.thickness_mm if manifest else None,
            "depth_mm": first.get("depth"),
            "temp_spindle_max_c": acc.temp_max,
        }
        summary.update({key: acc.mean(key) for key in acc.counts})
        return summary
