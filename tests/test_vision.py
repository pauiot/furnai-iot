"""Sentetik görüntüyle muayene testi (kamera gerekmez): ölçü + paralaks, kenar kırığı, QR."""
from __future__ import annotations

import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "vision")]

import cv2                                                   # noqa: E402

from furnai_vision.inspect import Calibration, inspect      # noqa: E402

PPM, CAMERA_H, THICKNESS = 2.5, 1000.0, 18.0


def synthetic(width_mm=400.0, height_mm=300.0, chip=None, qr_width_mm=None) -> tuple[np.ndarray, Calibration]:
    # Üst yüz kameraya 18 mm yakın → bant düzleminde H/(H−t) kat büyük görünür.
    grow = CAMERA_H / (CAMERA_H - THICKNESS)
    w, h = width_mm * grow * PPM, height_mm * grow * PPM
    size = (int(w + 400), int(h + 400))
    image = np.full((size[1], size[0], 3), 30, np.uint8)                     # koyu bant
    x0, y0 = 200.0, 200.0
    corners = np.array([[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]])
    cv2.fillPoly(image, [np.round(corners * 16).astype(np.int32)], (215, 205, 190), lineType=cv2.LINE_AA, shift=4)
    if chip:                                                                  # alt kenarda çentik
        at, length, depth = (value * PPM for value in chip)
        cv2.rectangle(image, (int(x0 + at), int(y0 + h - depth)), (int(x0 + at + length), int(y0 + h + 2)), (30, 30, 30), -1)
    qr = cv2.QRCodeEncoder.create().encode(f"FAI1;k=k1;p=P1;d={qr_width_mm or width_mm:g}x{height_mm:g}x{THICKNESS:g};m=MDF;e=1000;h=A0B0E0;r=C")
    qr = cv2.resize(qr, None, fx=6, fy=6, interpolation=cv2.INTER_NEAREST)
    qr = cv2.copyMakeBorder(qr, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
    qy, qx = int(y0 + 120), int(x0 + 120)
    image[qy:qy + qr.shape[0], qx:qx + qr.shape[1]] = cv2.cvtColor(qr, cv2.COLOR_GRAY2BGR)
    calibration = Calibration(K=np.eye(3), dist=np.zeros(5), H_px=np.eye(3), px_per_mm=PPM,
                              camera_height_mm=CAMERA_H, out_size=size)
    return image, calibration


def test_good_part_measures_within_tolerance():
    image, calibration = synthetic()
    result = inspect(image, calibration)
    assert result.part and result.part["uid"] == "P1", result.reasons
    errors = result.measured["dimension_error_mm"]
    assert max(abs(e) for e in errors) < 0.5, result.measured
    assert result.decision == "OK", result.reasons


def test_wrong_size_is_nok():
    image, calibration = synthetic(width_mm=402.0, qr_width_mm=400.0)      # parça 2 mm büyük kesilmiş
    result = inspect(image, calibration)
    assert result.decision == "NOK", result.reasons
    assert any("ölçü dışı" in reason for reason in result.reasons)


def test_edge_chip_detected():
    image, calibration = synthetic(chip=(120.0, 6.0, 3.0))
    result = inspect(image, calibration)
    chips = [d for d in result.defects if d["kind"] == "edge_chip"]
    assert chips, result.reasons
    assert 2.0 < chips[0]["depth_mm"] < 4.0 and 4.0 < chips[0]["length_mm"] < 8.0, chips
    assert result.decision == "NOK"


if __name__ == "__main__":
    for name, function in list(globals().items()):
        if name.startswith("test_"):
            function()
            print("ok", name)
