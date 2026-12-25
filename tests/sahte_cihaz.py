"""Sahte edge cihazı: gerçek makine yokken sunucuya UYDURMA ölçüm gönderir. Ek paket istemez.

  python3 tests/sahte_cihaz.py --gecmis 6            # son 6 saati doldurur
  python3 tests/sahte_cihaz.py --canli 10            # 10 dakika canlı ölçüm gönderir

Sertifikalar --klasor altındadır: device.key, device.pem, ca.pem. Deneme dışındaki bir makineye karşı çalıştırmayın.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import random
import socket
import ssl
import struct
import time

TAKIM, DEVIR, CEVRIM_S, KESIM_S = 3, 18000, 240, 180   # 4 dakikalık çevrim: 3 dk kesim, 1 dk parça değişimi


class Mqtt:
    """MQTT 3.1.1'in yalnız gereken kısmı: bağlan, QoS 1 gönder, onay bekle."""

    def __init__(self, sunucu: str, port: int, kimlik: str, klasor: pathlib.Path):
        baglam = ssl.create_default_context(cafile=str(klasor / "ca.pem"))
        baglam.load_cert_chain(str(klasor / "device.pem"), str(klasor / "device.key"))
        self.s = baglam.wrap_socket(socket.create_connection((sunucu, port), timeout=20), server_hostname=sunucu)
        self.no = 0
        self._yaz(0x10, self._metin("MQTT") + bytes([4, 2]) + struct.pack("!H", 120) + self._metin(kimlik))
        tur, govde = self._oku()
        if tur != 0x20 or govde[1] != 0:
            raise SystemExit(f"Sunucu bağlantıyı reddetti (kod {govde[1] if len(govde) > 1 else '?'})")

    @staticmethod
    def _metin(deger: str) -> bytes:
        ham = deger.encode()
        return struct.pack("!H", len(ham)) + ham

    def _yaz(self, tur: int, govde: bytes) -> None:
        uzunluk, kalan = b"", len(govde)
        while True:
            kalan, bayt = divmod(kalan, 128)
            uzunluk += bytes([bayt | (0x80 if kalan else 0)])
            if not kalan:
                break
        self.s.sendall(bytes([tur]) + uzunluk + govde)

    def _tam(self, adet: int) -> bytes:
        veri = b""
        while len(veri) < adet:
            parca = self.s.recv(adet - len(veri))
            if not parca:
                raise ConnectionError("Sunucu bağlantıyı kapattı")
            veri += parca
        return veri

    def _oku(self) -> tuple[int, bytes]:
        tur, uzunluk, carpan = self._tam(1)[0], 0, 1
        while True:
            bayt = self._tam(1)[0]
            uzunluk += (bayt & 127) * carpan
            carpan *= 128
            if not bayt & 128:
                return tur & 0xF0, self._tam(uzunluk)

    def gonder(self, konu: str, govde: dict) -> None:
        self.no = self.no % 65535 + 1
        self._yaz(0x32, self._metin(konu) + struct.pack("!H", self.no) + json.dumps(govde).encode())
        while True:
            tur, yanit = self._oku()
            if tur == 0x40 and struct.unpack("!H", yanit[:2])[0] == self.no:
                return

    def kapat(self) -> None:
        self._yaz(0xE0, b"")
        self.s.close()


def olcum(t: float, asinma: float) -> dict:
    """asinma 0…1; kesim gücü ve titreşim onunla artar."""
    faz, g = t % CEVRIM_S, random.gauss
    kesim = faz < KESIM_S
    isinma = 1 - math.exp(-faz / 90) if kesim else math.exp(-(faz - KESIM_S) / 60)
    guc = (2.4 + 1.1 * asinma + 0.25 * math.sin(faz / 7) + g(0, 0.08)) if kesim else 0.05
    return {"t": round(t, 3), "state": "CUTTING" if kesim else "IDLE", "tool": TAKIM, "line": int(faz * 12) if kesim else None,
            "spindle_rpm": DEVIR + g(0, 25) if kesim else 0, "spindle_power_kw": round(max(guc, 0), 3),
            "spindle_power_kw_max": round(max(guc, 0) * 1.25, 3), "spindle_current_a": round(max(guc, 0) * 2.6, 2),
            "spindle_load_pct": round(max(guc, 0) / 6 * 100, 1), "meter_power_w": round(guc * 1150 + 420 + g(0, 15), 1),
            "feed_prog": 9000 if kesim else 0, "feed_actual": round(9000 + g(0, 60)) if kesim else 0, "feed_override": 100,
            "temp_spindle_c": round(34 + 11 * isinma + 5 * asinma + g(0, 0.2), 2), "temp_cabinet_c": round(31 + g(0, 0.2), 2),
            "temp_ambient_c": round(21 + g(0, 0.1), 2), "vib_rms_g": round(0.35 + 0.4 * asinma + g(0, 0.02), 3) if kesim else 0.03}


def kesim_kaydi(bas: float, asinma: float) -> dict:
    yol, enerji = 24000.0, 10 + 7 * asinma + random.gauss(0, 0.25)
    return {"tool": TAKIM, "program": "DENEME-KAPAK.nc", "started": bas, "ended": bas + KESIM_S, "cut_s": KESIM_S - 20.0, "air_s": 20.0,
            "path_mm": yol, "sce_j_per_mm": round(enerji, 3), "net_energy_j": round(enerji * yol), "expected_s": KESIM_S, "time_ratio": 1.0,
            "tool_type": "compression", "tool_diameter_mm": 8, "material": "suntalam", "thickness_mm": 18, "depth_mm": 18.2,
            "spindle_rpm": DEVIR, "feed_prog": 9000, "feed_actual": 9000, "feed_override": 100,
            "vib_rms_g": round(0.35 + 0.4 * asinma, 3), "temp_spindle_max_c": round(45 + 5 * asinma, 1)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sunucu", default="cihaz.iot.baylivo.com")
    p.add_argument("--port", type=int, default=8883)
    p.add_argument("--kimlik", default="deneme-edge-1")
    p.add_argument("--klasor", type=pathlib.Path, default=pathlib.Path(__file__).parent / "sahte")
    p.add_argument("--gecmis", type=float, default=0, help="saat")
    p.add_argument("--canli", type=float, default=0, help="dakika")
    a = p.parse_args()
    m, konu = Mqtt(a.sunucu, a.port, a.kimlik, a.klasor), f"furnai/v1/{a.kimlik}"
    epoch, sira = f"sahte-{int(time.time())}", 0

    def yolla(tur: str, **govde) -> None:
        nonlocal sira
        sira += 1
        m.gonder(f"{konu}/{tur}", {"epoch": epoch, "seq": sira, **govde})

    yolla("status", online=True)
    olcumler = kesimler = 0
    if a.gecmis:
        son = time.time() - 5
        bas = son - a.gecmis * 3600
        yolla("event", t=bas, kind="deneme_basladi", severity="info", aciklama="Uydurma veri")
        satirlar = []
        for i in range(int((son - bas) // 10)):
            t = bas + i * 10
            satirlar.append(olcum(t, (t - bas) / (son - bas)))
            if len(satirlar) == 100:
                yolla("telemetry", rows=satirlar)
                olcumler, satirlar = olcumler + 100, []
        if satirlar:
            yolla("telemetry", rows=satirlar)
            olcumler += len(satirlar)
        t = (bas // CEVRIM_S + 1) * CEVRIM_S
        while t + KESIM_S < son:
            yolla("segment", **kesim_kaydi(t, (t - bas) / (son - bas)))
            kesimler, t = kesimler + 1, t + CEVRIM_S
        yolla("event", t=son, kind="takim_asiniyor", severity="warning", tool=TAKIM, aciklama="Uydurma veri")
    bitis = time.time() + a.canli * 60
    while time.time() < bitis:
        yolla("telemetry", rows=[olcum(time.time(), 1.0)])
        olcumler += 1
        time.sleep(2)
    yolla("status", online=False)
    m.kapat()
    print(f"Gönderildi ve sunucu onayladı: {olcumler} ölçüm, {kesimler} kesim")


if __name__ == "__main__":
    main()
