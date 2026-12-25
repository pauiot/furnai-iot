"""Raspberry Pi Global Shutter Camera (IMX296) — picamera2.

Dış tetik modunda sensör yalnız tetik darbesi geldiğinde kare üretir; `grab()` bir sonraki kareye kadar bekler.
Otomatik pozlama ve beyaz dengesi KAPALI: muayene tekrarlanabilirliği sabit ışık + sabit ayar ister.
Dış tetik için: kart değişikliği + `echo 1 | sudo tee /sys/module/imx296/parameters/trigger_mode`
(Raspberry Pi kamera belgesindeki güncel adımlarla doğrulayın).
"""
from __future__ import annotations

import time


class Camera:
    def __init__(self, cfg: dict):
        from picamera2 import Picamera2
        self.cam = Picamera2(cfg.get("index", 0))
        config = self.cam.create_still_configuration(
            main={"size": tuple(cfg.get("size", (1456, 1088))), "format": "RGB888"},   # dizi BGR sırasındadır (OpenCV)
            buffer_count=4, queue=False)
        self.cam.configure(config)
        self.cam.set_controls({
            "AeEnable": False, "AwbEnable": False,
            "ExposureTime": int(cfg.get("exposure_us", 300)),       # serbest çalışmada; dış tetikte darbe genişliği belirler
            "AnalogueGain": float(cfg.get("gain", 2.0)),
            "ColourGains": tuple(cfg.get("colour_gains", (1.8, 1.6))),
        })
        self.cam.start()
        time.sleep(0.5)

    def grab(self) -> tuple:
        request = self.cam.capture_request()
        try:
            return request.make_array("main"), request.get_metadata()
        finally:
            request.release()

    def close(self) -> None:
        self.cam.stop()
        self.cam.close()
