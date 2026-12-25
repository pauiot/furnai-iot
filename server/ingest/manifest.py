"""FurnAI dışı (veya manifesti gelmemiş) G-code'dan yaklaşık iş manifestosu.

FurnAI kendi ürettiği G-code için manifesti deterministik domain motorundan üretmelidir (README §10); bu modül yalnız
yedek yoldur. Kalınlık bilinmez: Z0 tabla yüzeyi kabul edilirse en derin kesim ≈ kalınlık (+ tabla payı) sayılır.
"""
from __future__ import annotations

import hashlib
import math
import re

WORD = re.compile(r"([A-Z])\s*([-+]?\d*\.?\d+)")


def _strip(line: str) -> str:
    line = re.sub(r"\(.*?\)", "", line)
    return line.split(";", 1)[0].upper().strip()


def build_manifest(text: str, rapid_mm_min: float = 20000.0) -> dict:
    sha256 = hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()
    lines = text.splitlines()
    state = {"tool": None, "feed": 0.0, "rpm": 0.0, "mode": 0, "x": 0.0, "y": 0.0, "z": 0.0, "absolute": True, "inch": False}
    segments: list[dict] = []
    current: dict | None = None

    def open_segment(line_no: int) -> dict:
        return {"line_from": line_no, "line_to": line_no, "tool": state["tool"], "feed": None, "rpm": state["rpm"] or None,
                "depth": 0.0, "cut_length_mm": 0.0, "expected_s": 0.0}

    for index, raw in enumerate(lines, start=1):
        code = _strip(raw)
        if not code:
            continue
        words = WORD.findall(code)
        values: dict[str, list[float]] = {}
        for letter, number in words:
            values.setdefault(letter, []).append(float(number))
        for g in values.get("G", []):
            if g in (0, 1, 2, 3):
                state["mode"] = int(g)
            elif g == 90:
                state["absolute"] = True
            elif g == 91:
                state["absolute"] = False
            elif g == 20:
                state["inch"] = True
            elif g == 21 or g == 71:
                state["inch"] = False
        scale = 25.4 if state["inch"] else 1.0
        if "T" in values and (6 in values.get("M", []) or current is None or int(values["T"][0]) != state["tool"]):
            state["tool"] = int(values["T"][0])
            if current:
                segments.append(current)
            current = open_segment(index)
        if "S" in values:
            state["rpm"] = values["S"][0]
        if "F" in values:
            state["feed"] = values["F"][0] * scale
        if current is None:
            current = open_segment(index)
        current["line_to"] = index
        if not any(axis in values for axis in "XYZ"):
            continue
        start = (state["x"], state["y"], state["z"])
        for axis in "xyz":
            if axis.upper() in values:
                value = values[axis.upper()][0] * scale
                state[axis] = value if state["absolute"] else state[axis] + value
        end = (state["x"], state["y"], state["z"])
        distance = math.dist(start, end)
        if state["mode"] in (2, 3) and ("I" in values or "J" in values):
            i, j = (values.get("I", [0])[0] * scale, values.get("J", [0])[0] * scale)
            radius = math.hypot(i, j)
            center = (start[0] + i, start[1] + j)
            a0 = math.atan2(start[1] - center[1], start[0] - center[0])
            a1 = math.atan2(end[1] - center[1], end[0] - center[0])
            sweep = (a1 - a0) % (2 * math.pi) if state["mode"] == 3 else (a0 - a1) % (2 * math.pi)
            distance = math.hypot(radius * (sweep or 2 * math.pi), end[2] - start[2])
        if state["mode"] == 0:
            current["expected_s"] += distance / rapid_mm_min * 60
        else:
            current["cut_length_mm"] += distance
            current["expected_s"] += distance / max(state["feed"], 1.0) * 60
            current["feed"] = state["feed"]
            current["depth"] = min(current["depth"], state["z"])
    if current:
        segments.append(current)
    for item in segments:
        item["cut_length_mm"] = round(item["cut_length_mm"], 1)
        item["expected_s"] = round(item["expected_s"], 1)
        item["depth"] = round(item["depth"], 2)
    deepest = min((item["depth"] for item in segments), default=0.0)
    return {"gcode_sha256": sha256, "source": "uploaded", "thickness_mm": None,
            "deepest_cut_mm": round(-deepest, 2), "segments": [item for item in segments if item["cut_length_mm"] > 0]}
