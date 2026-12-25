"""Donanımsız birim testleri: python -m pytest tests  (veya doğrudan: python tests/test_core.py)."""
from __future__ import annotations

import math
import pathlib
import sys
import tempfile

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "edge"), str(ROOT / "server" / "ingest"), str(ROOT / "vision")]

from furnai_edge.buffer import Outbox                       # noqa: E402
from furnai_edge.processing.anomaly import ToolBaseline     # noqa: E402
from furnai_edge.processing.features import SecondWindow, vibration_features  # noqa: E402
from furnai_edge.processing.segmenter import Segmenter      # noqa: E402
from furnai_vision import partqr                            # noqa: E402
from manifest import build_manifest                         # noqa: E402


def test_vibration_features_sine():
    fs, f = 25600.0, 100.0
    t = np.arange(int(fs)) / fs
    features = vibration_features(np.sin(2 * np.pi * f * t), fs, rpm=6000)
    assert abs(features["vib_rms_g"] - 1 / math.sqrt(2)) < 1e-3
    expected_vrms = 9806.65 / (2 * math.pi * f) / math.sqrt(2)          # 11,04 mm/s
    assert abs(features["vib_vrms_mm_s"] - expected_vrms) / expected_vrms < 0.02
    assert abs(features["vib_1x_g"] - 1.0) < 0.02
    assert abs(features["vib_crest"] - math.sqrt(2)) < 0.01


def test_segmenter_net_power_and_specific_energy():
    segmenter, now, dt = Segmenter(idle_alpha=0.5), 1000.0, 0.1
    for _ in range(50):          # iş mili 18000'de, eksen duruyor → rölanti 800 W öğrenilir
        now += dt
        segmenter.update({"spindle_rpm": 18000, "spindle_power_kw": 0.8, "tool": 1, "feed_actual": 0}, now, dt)
    assert abs(segmenter.idle_w[18] - 800) < 1
    for _ in range(600):         # 60 sn kesim: 1800 W, 6000 mm/dk
        now += dt
        closed, _ = segmenter.update({"spindle_rpm": 18000, "spindle_power_kw": 1.8, "tool": 1, "feed_actual": 6000,
                                      "line": 10}, now, dt)
        assert not closed
    now += dt
    closed, events = segmenter.update({"spindle_rpm": 18000, "spindle_power_kw": 1.8, "tool": 2, "feed_actual": 6000}, now, dt)
    assert [event["kind"] for event in events] == ["tool_change"]
    segment = closed[0]
    assert segment["tool"] == 1
    assert abs(segment["cut_s"] - 60) < 0.2
    assert abs(segment["path_mm"] - 6000) < 20
    assert abs(segment["net_energy_j"] - 60000) < 300
    assert abs(segment["sce_j_per_mm"] - 10) < 0.1


def test_segmenter_air_cut_is_not_cutting():
    segmenter, now, dt = Segmenter(idle_alpha=0.5), 0.0, 0.1
    for _ in range(20):
        now += dt
        segmenter.update({"spindle_rpm": 12000, "spindle_power_kw": 0.5, "feed_actual": 0}, now, dt)
    now += dt
    segmenter.update({"spindle_rpm": 12000, "spindle_power_kw": 0.55, "feed_actual": 3000}, now, dt)
    assert segmenter.state == "AIR_CUT"


def test_second_window():
    window = SecondWindow()
    for power in (100, 300):
        window.add({"meter_power_w": power, "tool": 3})
    row = window.flush(5.0, "CUTTING")
    assert row["meter_power_w"] == 200 and row["meter_power_w_max"] == 300 and row["tool"] == 3


def test_tool_baseline_wear_and_break():
    with tempfile.TemporaryDirectory() as folder:
        baseline = ToolBaseline(path=f"{folder}/b.json", warmup=5, consecutive=3)
        segment = {"tool": 1, "material": "MDF", "thickness_mm": 18, "spindle_rpm": 18000, "path_mm": 1000, "ended": 0}
        for value in (10, 10.2, 9.8, 10.1, 9.9):
            assert baseline.observe({**segment, "sce_j_per_mm": value}) is None
        assert baseline.observe({**segment, "sce_j_per_mm": 14}) is None
        assert baseline.observe({**segment, "sce_j_per_mm": 14}) is None
        assert baseline.observe({**segment, "sce_j_per_mm": 14})["kind"] == "tool_wear_suspect"
        assert baseline.observe({**segment, "sce_j_per_mm": 3})["kind"] == "tool_break_suspect"
        baseline.reset_tool(1)
        assert baseline.observe({**segment, "sce_j_per_mm": 3}) is None     # yeniden öğreniyor


def test_manifest_from_gcode():
    gcode = "\n".join([
        "G21 G90", "T1 M6", "S18000 M3", "G0 X0 Y0 Z5", "G1 Z-18.5 F1000", "G1 X100 F6000", "G1 Y50",
        "T2 M6", "G0 X0 Y0", "G2 X20 Y0 I10 J0 F3000",
    ])
    manifest = build_manifest(gcode)
    first, second = manifest["segments"]
    assert first["tool"] == 1 and second["tool"] == 2
    assert abs(first["cut_length_mm"] - (23.5 + 100 + 50)) < 0.1
    assert abs(second["cut_length_mm"] - math.pi * 10) < 0.1        # yarım daire (saat yönü)
    assert manifest["deepest_cut_mm"] == 18.5
    assert len(manifest["gcode_sha256"]) == 64


def test_part_qr_matches_furnai_format():
    part = partqr.parse("FAI1;k=abc123;p=P7-2;d=564x720x18;m=MDF;c=W980;e=1010;h=A4B0E2;r=PEDC;s=R1")
    assert part["size"] == {"width": 564, "height": 720, "thickness": 18}
    assert part["edges"] == ["v0", "v1"]
    assert part["holes"] == {"faceA": 4, "faceB": 0, "edges": 2}
    assert part["route"] == ["saw", "edge", "drill", "cnc"]
    assert partqr.parse("başka bir QR") is None


def test_outbox_survives_and_dedupes_keys():
    with tempfile.TemporaryDirectory() as folder:
        outbox = Outbox(f"{folder}/o.db", max_mb=1)
        first = outbox.put("event", {"kind": "a"})
        second = outbox.put("event", {"kind": "b"})
        outbox.ack(first)
        epoch = outbox.epoch
        reopened = Outbox(f"{folder}/o.db")
        assert reopened.epoch == epoch
        assert [row[0] for row in reopened.peek()] == [second]
        assert reopened.put("event", {"kind": "c"}) > second            # seq yeniden kullanılmaz


def test_modbus_decode_and_blocks():
    try:
        from furnai_edge.adapters.modbus import decode, plan_blocks
    except ImportError:
        return                                                          # pymodbus kurulu değil
    import struct
    registers = list(struct.unpack(">HH", struct.pack(">f", 231.5)))
    assert decode(registers, "f32") == 231.5
    assert decode([0xFFFF], "s16") == -1
    points = {"a": {"table": "input", "address": 0, "type": "f32"}, "b": {"table": "input", "address": 2, "type": "f32"},
              "c": {"table": "input", "address": 0x34, "type": "f32"}}
    blocks = plan_blocks(points, max_gap=4)
    assert [(b["start"], b["count"]) for b in blocks] == [(0, 4), (0x34, 2)]


if __name__ == "__main__":
    for name, function in list(globals().items()):
        if name.startswith("test_"):
            function()
            print("ok", name)
