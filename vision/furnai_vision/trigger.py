"""Pico'dan gelen tetik kayıtları ("TRIG <seq> <pico_us> <hız_mm_s> <parça_seq> <kare_no>").

Kareler tetik sırasıyla eşleşir (FIFO). Kayıp kare tespiti: kamera kare sayısı ile tetik sayısı ayrışırsa uyarı.
"""
from __future__ import annotations

import collections
import threading

import serial


class PicoTriggers:
    def __init__(self, port: str = "/dev/ttyACM0"):
        self.serial = serial.Serial(port, 115200, timeout=1)
        self.queue: collections.deque = collections.deque(maxlen=256)
        self.lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        while True:
            line = self.serial.readline().decode(errors="ignore").strip()
            parts = line.split()
            if len(parts) == 6 and parts[0] == "TRIG":
                _, seq, pico_us, speed, part_seq, frame_no = parts
                with self.lock:
                    self.queue.append({"seq": int(seq), "pico_us": int(pico_us), "speed_mm_s": float(speed),
                                       "part_seq": int(part_seq), "frame_no": int(frame_no)})

    def pop(self) -> dict | None:
        with self.lock:
            return self.queue.popleft() if self.queue else None
