"""Structured JSON and human-readable logging setup for container/Kubernetes stdout."""
from datetime import datetime, timezone
import json
import logging
import sys


class JsonLogFormatter(logging.Formatter):
    """Emit single-line JSON log records compatible with Loki, Fluent Bit, and Vector."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(log_format: str = "text", log_level: str = "INFO"):
    """Configure root logger for either 'json' (production K8s) or 'text' (local dev)."""
    level = getattr(logging, (log_level or "INFO").upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    if (log_format or "text").lower() == "json":
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    root.addHandler(handler)
