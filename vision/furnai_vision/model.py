"""Yüzey anomali modeli — karolar halinde çalışır, parça maskesi dışını yok sayar.

Arka uçlar:
  * hailo: AI HAT+ üzerinde `.hef`. Tamamen evrişimli modeller (anomalib EfficientAD) Hailo'ya sorunsuz derlenir;
    PatchCore'un kNN bellek bankası Hailo'da çalışmaz (yalnız omurga Hailo'da, kNN CPU'da yapılmalı).
  * onnx: ONNX Runtime CPU (PatchCore/EfficientAD dışa aktarımı). Pi 5'te karo başına ~0,1–0,5 sn.
Çıktı: [0, 1] aralığına normalize edilmiş ısı haritası (eğitimdeki doğrulama setinden alınan min/maks ile).
"""
from __future__ import annotations

import numpy as np

MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class TiledModel:
    def __init__(self, cfg: dict):
        self.tile = int(cfg.get("tile", 256))
        self.stride = int(cfg.get("stride", 224))
        self.low, self.high = float(cfg.get("norm_min", 0.0)), float(cfg.get("norm_max", 1.0))
        self.version = cfg.get("version", "unknown")

    def infer_tile(self, tile_bgr: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def score_image(self, image: np.ndarray, mask: np.ndarray) -> tuple[float, np.ndarray]:
        h, w = image.shape[:2]
        heat = np.zeros((h, w), np.float32)
        ys = list(range(0, max(h - self.tile, 0) + 1, self.stride)) or [0]
        xs = list(range(0, max(w - self.tile, 0) + 1, self.stride)) or [0]
        for y in ys:
            for x in xs:
                if mask[y:y + self.tile, x:x + self.tile].mean() < 128:      # karonun yarısı parça değilse atla
                    continue
                tile_map = self.infer_tile(image[y:y + self.tile, x:x + self.tile])
                region = heat[y:y + self.tile, x:x + self.tile]
                np.maximum(region, tile_map[:region.shape[0], :region.shape[1]], out=region)
        heat = np.clip((heat - self.low) / max(self.high - self.low, 1e-6), 0, 1)
        heat[mask == 0] = 0
        return float(heat.max()), heat


class OnnxModel(TiledModel):
    def __init__(self, cfg: dict):
        super().__init__(cfg)
        import onnxruntime as ort
        self.session = ort.InferenceSession(cfg["path"], providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        self.output = cfg.get("map_output", "anomaly_map")

    def infer_tile(self, tile_bgr: np.ndarray) -> np.ndarray:
        import cv2
        rgb = cv2.cvtColor(cv2.resize(tile_bgr, (self.tile, self.tile)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        x = ((rgb - MEAN) / STD).transpose(2, 0, 1)[None]
        outputs = dict(zip([o.name for o in self.session.get_outputs()], self.session.run(None, {self.input: x})))
        return np.asarray(outputs[self.output]).reshape(self.tile, self.tile)


class HailoModel(TiledModel):
    def __init__(self, cfg: dict):
        super().__init__(cfg)
        from picamera2.devices import Hailo
        self.hailo = Hailo(cfg["path"])
        self.input_h, self.input_w, _ = self.hailo.get_input_shape()

    def infer_tile(self, tile_bgr: np.ndarray) -> np.ndarray:
        import cv2
        rgb = cv2.cvtColor(cv2.resize(tile_bgr, (self.input_w, self.input_h)), cv2.COLOR_BGR2RGB)
        output = self.hailo.run(rgb)                       # modelde normalizasyon katmanı derlenmiş olmalı
        amap = np.asarray(output if not isinstance(output, dict) else next(iter(output.values())), np.float32).squeeze()
        return cv2.resize(amap, (self.tile, self.tile), interpolation=cv2.INTER_LINEAR)


def load(cfg: dict | None):
    if not cfg or cfg.get("backend") in (None, "none"):
        return None
    return {"onnx": OnnxModel, "hailo": HailoModel}[cfg["backend"]](cfg)
