"""Read KEY=value lines from a .env file into os.environ. Variables already set are left alone.

Used by the entry points (CLI, demo, API server), not by the library: an application that imports
model_router decides for itself where its settings come from.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def _value(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[1:-1]
    return re.split(r"\s+#", raw, maxsplit=1)[0]


def load_env_file(path: str | os.PathLike[str] | None = None) -> Path | None:
    """Load MODEL_ROUTER_ENV_FILE, else the given path, else ./.env. Returns the file read, if any."""
    target = Path(os.environ.get("MODEL_ROUTER_ENV_FILE") or path or ".env")
    if not target.is_file():
        return None
    for line in target.read_text(encoding="utf-8-sig").splitlines():
        match = LINE.match(line)
        if match and not line.lstrip().startswith("#"):
            os.environ.setdefault(match.group(1), _value(match.group(2)))
    return target
