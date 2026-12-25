"""Kamera kalibrasyonu (ChArUco, OpenCV ≥ 4.7).

1) İç parametreler:  python -m furnai_vision.calibrate intrinsics kareler/*.png
2) Bant düzlemi:     python -m furnai_vision.calibrate plane duz_bant.png --camera-height 1000 --px-per-mm 2.5
Çıktı: calibration.npz (K, dist, H_px, px_per_mm, camera_height_mm, out_size)
"""
from __future__ import annotations

import argparse
import glob

import cv2
import numpy as np

# A3'e basılan tahta: 7×5 kare, kare 40 mm, işaret 30 mm.
BOARD = cv2.aruco.CharucoBoard((7, 5), 40.0, 30.0, cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100))
DETECTOR = cv2.aruco.CharucoDetector(BOARD)


def detect(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    corners, ids, _, _ = DETECTOR.detectBoard(gray)
    return corners, ids, gray.shape[::-1]


def intrinsics(paths: list[str]):
    object_points, image_points, size = [], [], None
    for path in paths:
        corners, ids, size = detect(cv2.imread(path))
        if ids is None or len(ids) < 8:
            print(f"atlandı (az köşe): {path}")
            continue
        obj, img = BOARD.matchImagePoints(corners, ids)
        object_points.append(obj)
        image_points.append(img)
    error, K, dist, _, _ = cv2.calibrateCamera(object_points, image_points, size, None, None)
    print(f"yeniden izdüşüm hatası: {error:.3f} px (≤ 0,5 hedef)")
    return K, dist


def plane(image, K, dist, px_per_mm: float, margin_mm: float = 50.0):
    """Bant üzerine düz konan tahtadan görüntü → bant düzlemi (mm) homografisi, sonra mm → çıktı pikseli."""
    undistorted = cv2.undistort(image, K, dist)
    corners, ids, _ = detect(undistorted)
    obj, img = BOARD.matchImagePoints(corners, ids)
    H_mm, _ = cv2.findHomography(img.reshape(-1, 2), obj.reshape(-1, 3)[:, :2], cv2.RANSAC, 1.0)
    # Görüntünün tamamını kapsayan çıktı alanı.
    h, w = image.shape[:2]
    frame = cv2.perspectiveTransform(np.float32([[[0, 0]], [[w, 0]], [[w, h]], [[0, h]]]), H_mm).reshape(-1, 2)
    origin = frame.min(axis=0) - margin_mm
    span = frame.max(axis=0) - frame.min(axis=0) + 2 * margin_mm
    S = np.array([[px_per_mm, 0, -origin[0] * px_per_mm], [0, px_per_mm, -origin[1] * px_per_mm], [0, 0, 1]])
    out_size = (int(span[0] * px_per_mm), int(span[1] * px_per_mm))
    return S @ H_mm, out_size


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("intrinsics")
    a.add_argument("pattern")
    a.add_argument("--out", default="intrinsics.npz")
    b = sub.add_parser("plane")
    b.add_argument("image")
    b.add_argument("--intrinsics", default="intrinsics.npz")
    b.add_argument("--camera-height", type=float, required=True, help="lens ön yüzü – bant mesafesi (mm)")
    b.add_argument("--px-per-mm", type=float, default=2.5)
    b.add_argument("--out", default="calibration.npz")
    args = parser.parse_args()
    if args.cmd == "intrinsics":
        K, dist = intrinsics(sorted(glob.glob(args.pattern)))
        np.savez(args.out, K=K, dist=dist)
    else:
        data = np.load(args.intrinsics)
        H_px, out_size = plane(cv2.imread(args.image), data["K"], data["dist"], args.px_per_mm)
        np.savez(args.out, K=data["K"], dist=data["dist"], H_px=H_px, px_per_mm=args.px_per_mm,
                 camera_height_mm=args.camera_height, out_size=np.array(out_size))
        print(f"kaydedildi: {args.out}, çıktı {out_size[0]}×{out_size[1]} px")


if __name__ == "__main__":
    main()
