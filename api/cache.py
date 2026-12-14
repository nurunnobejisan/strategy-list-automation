from __future__ import annotations

"""Zero-dependency In-Memory + /tmp JSON TTL Cache for directory audits."""

import json
import os
import time
from pathlib import Path

CACHE_FILE = Path("/tmp/strategy_audit_cache.json")
DEFAULT_TTL = int(os.getenv("CACHE_TTL_SECONDS", "86400"))  # 24 hours

_MEM_CACHE: dict[str, dict] = {}
_LOADED = False


def _load_disk() -> None:
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    try:
        if CACHE_FILE.exists():
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _MEM_CACHE.update(data)
    except Exception:
        pass


def _save_disk() -> None:
    try:
        CACHE_FILE.write_text(json.dumps(_MEM_CACHE), encoding="utf-8")
    except Exception:
        pass


def make_key(target_url: str, dir_domain: str, mode: str = "audit") -> str:
    return f"{target_url.lower().strip()}|{dir_domain.lower().strip()}|{mode}"


def get_cached(key: str, ttl: int = DEFAULT_TTL) -> dict | None:
    _load_disk()
    entry = _MEM_CACHE.get(key)
    if not entry:
        return None
    if time.time() - entry.get("ts", 0) > ttl:
        _MEM_CACHE.pop(key, None)
        return None
    return entry.get("value")


def set_cached(key: str, value: dict) -> None:
    _load_disk()
    _MEM_CACHE[key] = {"ts": time.time(), "value": value}
    _save_disk()
