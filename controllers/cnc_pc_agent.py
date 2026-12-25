"""CNC PC ajanı (Windows) — Mach3 veya Mach4'ten SALT OKUNUR veri toplar, G-code dosyasının SHA-256'sını ekler,
HMAC ile imzalayıp Raspberry Pi'ye UDP ile gönderir.

    pip install pywin32           # yalnız mach3 modu için
    python cnc_pc_agent.py --mode mach3 --pi 192.168.10.50 --key C:\\furnai\\agent.key
    python cnc_pc_agent.py --mode mach4 --pi 192.168.10.50 --key C:\\furnai\\agent.key

Windows hizmeti olarak çalıştırmak için NSSM veya Görev Zamanlayıcı ("oturum açıldığında") kullanın; Mach3 COM nesnesi
yalnız Mach3 ile aynı kullanıcı oturumunda erişilebilir.

Neden ayrı bir ajan? Dosya hash'i (işin kimliği), HMAC ve yeniden bağlanma mantığı Lua/VBScript'te kırılgandır;
Mach'in kendi süreci içinde mümkün olan en az kodu çalıştırıyoruz.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import socket
import time

AGENT_VERSION = "0.1.0"

# Mach3 OEM DRO numaraları sürüme ve ekran setine göre değişebilir; Mach3 "OEM codes" listesinden doğrulayın.
MACH3_DRO = {"x": 800, "y": 801, "z": 802, "feed_prog": 818, "line": 816}


class FileHasher:
    """Aynı dosya için hash'i (yol, boyut, mtime) değişmedikçe yeniden hesaplamaz."""

    def __init__(self):
        self.cache: dict[tuple, str] = {}

    def sha256(self, path: str | None) -> str | None:
        if not path or not os.path.isfile(path):
            return None
        stat = os.stat(path)
        key = (path, stat.st_size, stat.st_mtime_ns)
        if key not in self.cache:
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            self.cache = {key: digest.hexdigest()}
        return self.cache[key]


class Mach3Source:
    def __init__(self):
        import win32com.client  # pywin32
        self.mach = win32com.client.GetActiveObject("Mach4.Document")   # Mach3'ün COM nesnesinin tarihî adı
        self.script = self.mach.GetScriptObject()

    def read(self) -> dict:
        s = self.script

        def safe(fn, *args):
            try:
                return fn(*args)
            except Exception:
                return None

        values = {key: safe(s.GetOEMDRO, dro) for key, dro in MACH3_DRO.items()}
        values.update(tool=safe(s.GetCurrentTool), spindle_rpm=safe(s.GetRPM))
        return {"app": "Mach3", "app_version": safe(s.GetParam, "Version"),
                "file": safe(s.GetLoadedGCodeFileName), "values": values}


class Mach4Source:
    """Mach4 Lua modülünün localhost'a gönderdiği son paketi okur."""

    def __init__(self, port: int = 47111):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.sock.settimeout(1.0)

    def read(self) -> dict | None:
        try:
            data, _ = self.sock.recvfrom(65535)
            return json.loads(data)
        except (socket.timeout, json.JSONDecodeError):
            return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("mach3", "mach4"), required=True)
    parser.add_argument("--pi", required=True, help="Raspberry Pi IP adresi")
    parser.add_argument("--port", type=int, default=47110)
    parser.add_argument("--key", required=True, help="Pi ile paylaşılan HMAC anahtar dosyası")
    parser.add_argument("--hz", type=float, default=5.0)
    args = parser.parse_args()

    key = open(args.key, "rb").read().strip()
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    hasher = FileHasher()
    source = None

    while True:
        started = time.monotonic()
        try:
            if source is None:
                source = Mach3Source() if args.mode == "mach3" else Mach4Source()
            message = source.read()
        except Exception as error:   # Mach kapalı/yeniden başlıyor
            print(json.dumps({"level": "warn", "message": "Kaynak okunamadı", "error": str(error)}), flush=True)
            source = None
            time.sleep(5)
            continue
        if message:
            message["values"]["gcode_sha256"] = hasher.sha256(message.get("file"))
            message["values"]["program"] = os.path.basename(message.get("file") or "") or None
            message["agent_version"] = AGENT_VERSION
            message.pop("file", None)          # tam yol (kullanıcı adı içerebilir) gönderilmez
            body = json.dumps(message, separators=(",", ":")).encode()
            signature = hmac.new(key, body, hashlib.sha256).hexdigest().encode()
            out.sendto(signature + b"." + body, (args.pi, args.port))
        if args.mode == "mach3":
            time.sleep(max(0.0, 1.0 / args.hz - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
