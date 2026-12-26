"""Timestamp'li ve UTF-8 Türkçe destekli sunucu JSONL komut kayıt motoru."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path

from shared.protocol import now_iso


class CommandLogger:
    """Her sesli/metin komutu güvenli şekilde logs/commands.jsonl dosyasına ekler."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def build_record(self, payload: dict) -> dict:
        return {
            "id": f"cmd-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}",
            "timestamp": now_iso(),
            **payload,
        }

    def append(self, payload: dict) -> dict:
        record = self.build_record(payload) if "timestamp" not in payload else payload
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        return record

    def read_all(self) -> list[dict]:
        with self._lock:
            if not self.log_path.is_file():
                return []
            records: list[dict] = []
            for raw in self.log_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            return records

    def read_recent(self, limit: int = 50) -> list[dict]:
        records = self.read_all()
        if limit <= 0:
            return []
        return list(reversed(records[-limit:]))

    def clear(self) -> None:
        with self._lock:
            if self.log_path.is_file():
                self.log_path.write_text("", encoding="utf-8")
