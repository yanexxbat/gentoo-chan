"""Optional JSONL debug log, enabled with GENTOO_CHAN_DEBUG=1."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

DEBUG_LOG = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "gentoo-chan" / "debug.jsonl"


def debug_log(record: dict) -> None:
    if not os.environ.get("GENTOO_CHAN_DEBUG"):
        return
    DEBUG_LOG.parent.mkdir(parents=True, exist_ok=True)
    with DEBUG_LOG.open("a") as f:
        f.write(json.dumps({"t": round(time.time(), 3), **record}, ensure_ascii=False) + "\n")
