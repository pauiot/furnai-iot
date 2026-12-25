"""ECS uyumlu tek satır JSON log (sunucudaki ops/observability ile aynı alan adları)."""
from __future__ import annotations

import json
import logging
import time

_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None)))


class EcsFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        body = {
            "@timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "log.level": record.levelname.lower(),
            "log.logger": record.name,
            "message": record.getMessage(),
            "service.name": self.service,
        }
        extra = {key: value for key, value in vars(record).items() if key not in _STANDARD}
        if extra:
            body["labels"] = extra
        if record.exc_info:
            body["error.stack_trace"] = self.formatException(record.exc_info)
        return json.dumps(body, ensure_ascii=False, default=str)


def setup(service: str, level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(EcsFormatter(service))
    logging.basicConfig(level=level, handlers=[handler], force=True)
