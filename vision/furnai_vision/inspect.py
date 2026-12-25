"""Parça muayenesi: düzeltme → maske → QR → ölçü/diklik → kenar kırığı → delik → yüzey anomalisi → karar.

Klasik ölçümler deterministiktir ve modelden bağımsızdır; yapay zekâ yalnız yüzey kusurunda kullanılır.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import partqr

DEFAULTS = {
    "dimension_tol_mm": 0.8,
    "squareness_tol_deg": 0.3,
    "chip_depth_mm": 0.6,          # kenar doğrusundan içeri sapma
    "chip_min_length_mm": 1.0,
    "chip_nok_depth_mm": 1.5,
    "corner_margin_mm": 8.0,       # köşe yarıçapı/pah bölgesi kırık sayılmaz
    "hole_diameters_mm": [5, 8, 15, 35],
    "anomaly_review": 0.5,
    "anomaly_nok": 0.75,
    "defect_min_area_mm2": 2.0,
    "belt_is_dark": True,
}


@dataclass
class Calibration:
    K: np.ndarray
    dist: np.ndarray
    H_px: np.ndarray
    px_per_mm: float
    camera_height_mm: float
    out_size: tuple

    @classmethod
    def load(cls, path: str) -> "Calibration":
        data = np.load(path)
        return cls(data["K"], data["dist"], data["H_px"], float(data["px_per_mm"]), float(data["camera_height_mm"]),
                   tuple(int(v) for v in data["out_size"]))

    def rectify(self, image: np.ndarray) -> np.ndarray:
        return cv2.warpPerspective(cv2.undistort(image, self.K, self.dist), self.H_px, self.out_size,
                                   flags=cv2.INTER_LINEAR)


@dataclass
class Result:
    decision: str = "OK"                       # OK | NOK | REVIEW
    reasons: list = field(default_factory=list)
    part: dict | None = None
    measured: dict = field(default_factory=dict)
    defects: list = field(default_factory=list)
    anomaly_score: float | None = None
    heatmap: np.ndarray | None = None

    def flag(self, decision: str, reason: str) -> None:
        self.reasons.append(reason)
        if decision == "NOK" or (decision == "REVIEW" and self.decision == "OK"):
            self.decision = decision


def part_mask(rectified: np.ndarray, belt_is_dark: bool) -> tuple[np.ndarray, np.ndarray] | None:
    gray = cv2.GaussianBlur(cv2.cvtColor(rectified, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    mode = cv2.THRESH_BINARY if belt_is_dark else cv2.THRESH_BINARY_INV
    _, mask = cv2.threshold(gray, 0, 255, mode | cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    filled = np.zeros_like(mask)
    cv2.drawContours(filled, [contour], -1, 255, cv2.FILLED)
    return contour.reshape(-1, 2).astype(np.float64), filled


def _intersect(l1, l2) -> np.ndarray:
    (vx1, vy1, x1, y1), (vx2, vy2, x2, y2) = l1, l2
    A = np.array([[vx1, -vx2], [vy1, -vy2]])
    t = np.linalg.solve(A, np.array([x2 - x1, y2 - y1]))
    return np.array([x1 + t[0] * vx1, y1 + t[0] * vy1])


def measure_edges(points: np.ndarray, ppm: float, cfg: dict) -> dict:
    """Konturu dikdörtgenin dört kenarına ayırır, her kenara doğru uydurur, köşe/uzunluk/açı ve kırıkları çıkarır."""
    box = cv2.boxPoints(cv2.minAreaRect(points.astype(np.float32)))
    centroid = points.mean(axis=0)
    sides = [(box[i], box[(i + 1) % 4]) for i in range(4)]

    def seg_distance(p, a, b):
        ab = b - a
        t = np.clip(((p - a) @ ab) / (ab @ ab), 0, 1)
        return np.linalg.norm(p - (a + np.outer(t, ab)), axis=1)

    nearest = np.argmin(np.stack([seg_distance(points, a, b) for a, b in sides]), axis=0)
    margin = cfg["corner_margin_mm"] * ppm
    lines, chips = [], []
    for index, (a, b) in enumerate(sides):
        side_points = points[nearest == index]
        along = (side_points - a) @ ((b - a) / np.linalg.norm(b - a))
        length = np.linalg.norm(b - a)
        core = side_points[(along > margin) & (along < length - margin)]
        if len(core) < 20:
            return {"error": "kenar noktası yetersiz"}
        vx, vy, x0, y0 = cv2.fitLine(core.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((vx, vy, x0, y0))
        normal = np.array([-vy, vx])
        if (centroid - [x0, y0]) @ normal < 0:
            normal = -normal
        inward = (core - [x0, y0]) @ normal / ppm                     # mm, + içeri
        order = np.argsort(((core - a) @ ((b - a) / length)))
        inward, positions = inward[order], (((core - a) @ ((b - a) / length)) / ppm)[order]
        run_start = None
        for k, depth in enumerate(np.append(inward, 0.0)):
            if depth > cfg["chip_depth_mm"] and run_start is None:
                run_start = k
            elif depth <= cfg["chip_depth_mm"] and run_start is not None:
                span = positions[min(k, len(positions) - 1)] - positions[run_start]
                if span >= cfg["chip_min_length_mm"]:
                    chips.append({"side": index, "at_mm": round(float(positions[run_start]), 1),
                                  "length_mm": round(float(span), 2),
                                  "depth_mm": round(float(inward[run_start:k].max()), 2)})
                run_start = None
    corners = [_intersect(lines[i], lines[(i + 1) % 4]) for i in range(4)]
    side_mm = [float(np.linalg.norm(corners[(i + 1) % 4] - corners[i]) / ppm) for i in range(4)]
    angles = []
    for i in range(4):
        u, v = corners[i - 1] - corners[i], corners[(i + 1) % 4] - corners[i]
        angles.append(math.degrees(math.acos(np.clip(u @ v / np.linalg.norm(u) / np.linalg.norm(v), -1, 1))))
    return {"sides_mm": side_mm, "corner_deg": angles, "chips": chips, "corners_px": [c.tolist() for c in corners]}


def count_holes(rectified: np.ndarray, mask: np.ndarray, ppm: float, diameters: list) -> list[dict]:
    gray = cv2.cvtColor(rectified, cv2.COLOR_BGR2GRAY)
    inner = cv2.erode(mask, np.ones((int(6 * ppm), int(6 * ppm)), np.uint8))
    dark = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 51, 15)
    dark = cv2.bitwise_and(dark, inner)
    contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    holes = []
    for contour in contours:
        area = cv2.contourArea(contour)
        perimeter = cv2.arcLength(contour, True)
        if area < 10 or perimeter == 0 or 4 * math.pi * area / perimeter ** 2 < 0.75:
            continue
        diameter = 2 * math.sqrt(area / math.pi) / ppm
        match = min(diameters, key=lambda d: abs(d - diameter))
        if abs(match - diameter) <= 1.5:
            (x, y), _ = cv2.minEnclosingCircle(contour)
            holes.append({"d_nominal": match, "d_mm": round(diameter, 2), "x_mm": round(x / ppm, 1), "y_mm": round(y / ppm, 1)})
    return holes


def read_qr(image: np.ndarray) -> dict | None:
    detector = cv2.QRCodeDetector()
    text, _, _ = detector.detectAndDecode(image)
    if not text:
        ok, texts, _, _ = detector.detectAndDecodeMulti(image)
        text = next((item for item in (texts if ok else []) if item.startswith(partqr.QR_PREFIX)), "")
    return partqr.parse(text)


def inspect(frame: np.ndarray, calibration: Calibration, model=None, cfg: dict | None = None) -> Result:
    cfg = {**DEFAULTS, **(cfg or {})}
    result = Result()
    ppm = calibration.px_per_mm
    rectified = calibration.rectify(frame)
    found = part_mask(rectified, cfg["belt_is_dark"])
    if found is None:
        result.flag("REVIEW", "parça bulunamadı")
        return result
    contour, mask = found

    result.part = read_qr(frame) or read_qr(rectified)
    if result.part is None:
        result.flag("REVIEW", "QR okunamadı")

    edges = measure_edges(contour, ppm, cfg)
    if "error" in edges:
        result.flag("REVIEW", edges["error"])
        return result
    # Paralaks: üst yüz kameraya kalınlık kadar yakın → ölçülen boyut (H − t)/H ile küçültülür.
    thickness = (result.part or {}).get("size", {}).get("thickness", 0.0)
    scale = (calibration.camera_height_mm - thickness) / calibration.camera_height_mm
    sides = [value * scale for value in edges["sides_mm"]]
    width, height = (sides[0] + sides[2]) / 2, (sides[1] + sides[3]) / 2
    result.measured = {"width_mm": round(width, 2), "height_mm": round(height, 2), "corner_deg": [round(a, 3) for a in edges["corner_deg"]],
                       "parallax_scale": round(scale, 5)}

    if result.part:
        expected = sorted([result.part["size"]["width"], result.part["size"]["height"]])
        measured = sorted([width, height])
        errors = [m - e for m, e in zip(measured, expected)]
        result.measured["dimension_error_mm"] = [round(e, 2) for e in errors]
        if max(abs(e) for e in errors) > cfg["dimension_tol_mm"]:
            result.flag("NOK", f"ölçü dışı ({errors[0]:+.2f}/{errors[1]:+.2f} mm)")
    if max(abs(a - 90.0) for a in edges["corner_deg"]) > cfg["squareness_tol_deg"]:
        result.flag("NOK", "diklik dışı")

    for chip in edges["chips"]:
        severe = chip["depth_mm"] >= cfg["chip_nok_depth_mm"]
        result.defects.append({"kind": "edge_chip", **chip})
        result.flag("NOK" if severe else "REVIEW", f"kenar kırığı {chip['depth_mm']} mm")

    holes = count_holes(rectified, mask, ppm, cfg["hole_diameters_mm"])
    result.measured["holes_visible"] = len(holes)
    if result.part and result.part.get("holes"):
        expected_faces = {result.part["holes"]["faceA"], result.part["holes"]["faceB"]}
        if len(holes) not in expected_faces:     # hangi yüzün üstte olduğu bilinmiyor
            result.flag("REVIEW", f"delik sayısı {len(holes)} (beklenen A={result.part['holes']['faceA']}, B={result.part['holes']['faceB']})")

    if model is not None:
        score, heatmap = model.score_image(rectified, mask)
        result.anomaly_score, result.heatmap = round(float(score), 4), heatmap
        blobs = (heatmap >= cfg["anomaly_review"]).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(blobs)
        for label in range(1, count):
            x, y, w, h, area = stats[label]
            area_mm2 = area / ppm ** 2
            if area_mm2 < cfg["defect_min_area_mm2"]:
                continue
            peak = float(heatmap[labels == label].max())
            result.defects.append({"kind": "surface", "bbox_mm": [round(v / ppm, 1) for v in (x, y, w, h)],
                                   "area_mm2": round(area_mm2, 1), "score": round(peak, 3)})
            result.flag("NOK" if peak >= cfg["anomaly_nok"] else "REVIEW", "yüzey anomalisi")
    return result
