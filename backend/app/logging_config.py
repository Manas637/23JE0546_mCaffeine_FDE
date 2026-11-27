import logging
import sys
from datetime import datetime, timezone


class TimestampFormatter(logging.Formatter):
    """Formats logs with ISO-8601 UTC timestamp for cloud host log viewers."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        base = f"{ts} [{record.levelname}] {record.name}: {record.getMessage()}"
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def setup_logging() -> logging.Logger:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(TimestampFormatter())
    root.addHandler(stream_handler)

    return logging.getLogger("po_portal")


logger = setup_logging()
