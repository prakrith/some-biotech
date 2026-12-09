"""JSON-lines logging shared by the transfer job and the poller Lambda."""

from __future__ import annotations

import json
import logging
import re
import sys

# requests/urllib3 errors embed the URL, and a presigned URL's query string is a credential.
_QUERY = re.compile(r"\?[^\s'\"]*")


def redact(text: object) -> str:
    """Drop URL query strings (presigned S3 credentials) from an error message."""
    return _QUERY.sub("?<redacted>", str(text))

_STD = set(vars(logging.makeLogRecord({})))


class JsonFormatter(logging.Formatter):
    """One JSON object per line (CloudWatch Logs Insights can query the fields)."""

    def format(self, record: logging.LogRecord) -> str:
        out = {"level": record.levelname, "msg": record.getMessage(), "logger": record.name}
        out.update({k: v for k, v in vars(record).items() if k not in _STD})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:  # Lambda's runtime installs its own handler; reuse it
        root.addHandler(logging.StreamHandler(sys.stdout))
    for h in root.handlers:
        h.setFormatter(JsonFormatter())
    for noisy in ("botocore", "boto3", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
