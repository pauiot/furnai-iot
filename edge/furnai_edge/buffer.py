"""Depola-ilet (store-and-forward) kuyruğu.

Her mesaj önce SQLite'a (WAL) yazılır, MQTT PUBACK gelince silinir. `seq` hiçbir zaman yeniden kullanılmaz
(AUTOINCREMENT); veritabanı dosyası kaybolursa yeni `epoch` üretilir. Sunucu tekrarları (cihaz, epoch, seq) ile ayıklar.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid

# Kota aşılınca silme önceliği: önce telemetri, en son olay/segment/vision.
EVICTION_ORDER = ("telemetry", "raw", "identity")


class Outbox:
    def __init__(self, path: str, max_mb: int = 1024):
        self.lock = threading.Lock()
        self.max_bytes = max_mb * 1024 * 1024
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,"
            " payload BLOB NOT NULL, qos INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row = self.db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()
        if row:
            self.epoch = row[0]
        else:
            self.epoch = uuid.uuid4().hex[:12]
            self.db.execute("INSERT INTO meta VALUES ('epoch', ?)", (self.epoch,))

    def put(self, kind: str, body: dict, qos: int = 1) -> int:
        payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False, default=float).encode()
        with self.lock:
            cursor = self.db.execute("INSERT INTO outbox (kind, payload, qos, created) VALUES (?,?,?,?)",
                                     (kind, payload, qos, time.time()))
            self._trim()
            return cursor.lastrowid

    def peek(self, limit: int = 200) -> list[tuple[int, str, bytes, int]]:
        with self.lock:
            return self.db.execute("SELECT seq, kind, payload, qos FROM outbox ORDER BY seq LIMIT ?", (limit,)).fetchall()

    def ack(self, seq: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM outbox WHERE seq = ?", (seq,))

    def pending(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]

    def _trim(self) -> None:
        size = self.db.execute("SELECT COALESCE(SUM(LENGTH(payload)), 0) FROM outbox").fetchone()[0]
        for kind in EVICTION_ORDER:
            if size <= self.max_bytes:
                return
            # En eski %10'u sil.
            self.db.execute(
                "DELETE FROM outbox WHERE seq IN (SELECT seq FROM outbox WHERE kind = ? ORDER BY seq"
                " LIMIT MAX(1, (SELECT COUNT(*) FROM outbox WHERE kind = ?) / 10))", (kind, kind))
            size = self.db.execute("SELECT COALESCE(SUM(LENGTH(payload)), 0) FROM outbox").fetchone()[0]
