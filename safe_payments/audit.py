"""Append-only, hash-chained JSONL audit log."""

import copy
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path

GENESIS = "0" * 64
RESERVED = frozenset({"event", "ts", "prev_hash", "hash"})


def _default(o):
    if isinstance(o, Enum):
        return o.value if isinstance(o.value, (str, int)) else str(o.value)
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, Path):
        return str(o)
    return str(o)


def _canonical(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), default=_default)


def _digest(entry: dict) -> str:
    return hashlib.sha256((entry["prev_hash"] + _canonical(entry)).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else None
        self._mem: list[dict] = []
        self._last = GENESIS
        if self.path is not None and self.path.exists():
            stored = self._read_file()
            if stored:
                self._last = stored[-1].get("hash", GENESIS)

    def _read_file(self) -> list[dict]:
        out = []
        for line in self.path.read_text().splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out

    def append(self, event: str, /, **fields) -> dict:
        reserved = RESERVED & fields.keys()
        if reserved:
            raise ValueError(f"reserved audit field(s): {sorted(reserved)}")
        # Round-trip so Decimals/enums become plain JSON values.
        clean = json.loads(json.dumps(fields, default=_default))
        entry = {
            **clean,
            "event": event,
            "ts": datetime.now(timezone.utc).isoformat(),
            "prev_hash": self._last,
        }
        entry["hash"] = _digest(entry)
        if self.path is not None:
            with self.path.open("a") as f:
                f.write(json.dumps(entry, sort_keys=True) + "\n")
        else:
            self._mem.append(copy.deepcopy(entry))
        self._last = entry["hash"]
        return copy.deepcopy(entry)

    def entries(self) -> list[dict]:
        if self.path is not None:
            return self._read_file() if self.path.exists() else []
        return copy.deepcopy(self._mem)

    def verify(self) -> bool:
        try:
            entries = self.entries()
        except (ValueError, OSError):
            return False
        prev = GENESIS
        for e in entries:
            if not isinstance(e, dict) or e.get("prev_hash") != prev:
                return False
            if e.get("hash") != _digest(e):
                return False
            prev = e["hash"]
        return True
