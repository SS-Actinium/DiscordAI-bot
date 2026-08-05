"""Pure helpers for Discord AI bot (unit-testable, no Discord runtime)."""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from typing import Optional

__version__ = "0.3.0"

DISCORD_MSG_LIMIT = 2000

_KEY_EXHAUSTED_MARKERS = (
    "429",
    "resource_exhausted",
    "resource exhausted",
    "quota",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "exceeded",
    "billing",
    "permission_denied",
    "api key not valid",
    "invalid api key",
    "api_key_invalid",
    "unauthenticated",
    "insufficient_quota",
    "401",
    "403",
    "502",
    "503",
    "overloaded",
    "capacity",
)

_SECRETISH = re.compile(
    r"(?i)(api[_-]?key|token|bearer|authorization)\s*[:=]\s*['\"]?[\w\-./+=]{8,}"
)


def env_int(raw: Optional[str], default: int) -> int:
    if raw is None:
        return default
    s = str(raw).strip()
    if not s:
        return default
    try:
        return int(s)
    except ValueError:
        return default


def env_bool(raw: Optional[str], default: bool = False) -> bool:
    if raw is None:
        return default
    s = str(raw).strip().lower()
    if not s:
        return default
    if s in ("1", "true", "yes", "on", "y"):
        return True
    if s in ("0", "false", "no", "off", "n"):
        return False
    return default


def parse_id_set(raw: Optional[str]) -> set[int]:
    out: set[int] = set()
    if not raw:
        return out
    for part in str(raw).replace(";", ",").split(","):
        p = part.strip()
        if not p:
            continue
        try:
            out.add(int(p))
        except ValueError:
            continue
    return out


def collect_keys(
    env_get,
    *env_names: str,
    numbered_prefix: Optional[str] = None,
    max_numbered: int = 20,
) -> list[str]:
    keys: list[str] = []
    for name in env_names:
        raw = env_get(name, "") or ""
        for part in raw.replace(";", ",").split(","):
            k = part.strip()
            if k:
                keys.append(k)
    if numbered_prefix:
        for i in range(2, max_numbered + 1):
            k = (env_get(f"{numbered_prefix}_{i}", "") or "").strip()
            if k:
                keys.append(k)
    out, seen = [], set()
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def mask_key(key: str) -> str:
    if not key:
        return "****"
    return "****" if len(key) <= 8 else f"{key[:4]}...{key[-4:]}"


def sanitize_log_text(text: str, limit: int = 400) -> str:
    if not text:
        return ""
    redacted = _SECRETISH.sub(r"\1=***", str(text))
    redacted = re.sub(r"\bAIza[0-9A-Za-z\-_]{20,}\b", "***", redacted)
    redacted = re.sub(r"\bsk-[A-Za-z0-9]{20,}\b", "***", redacted)
    if len(redacted) > limit:
        return redacted[: limit - 12] + "...[truncated]"
    return redacted


def is_key_exhausted_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (401, 403, 429, 502, 503):
        return True
    status = getattr(exc, "status", None)
    if status in ("RESOURCE_EXHAUSTED", "PERMISSION_DENIED", "UNAUTHENTICATED", "UNAVAILABLE"):
        return True
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", None) in (401, 403, 429, 502, 503):
        return True
    return any(m in msg for m in _KEY_EXHAUSTED_MARKERS)


def is_thinking_config_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "thinking" in msg and any(
        x in msg
        for x in (
            "thinking_level",
            "thinking_config",
            "thinking_budget",
            "invalid",
            "unsupported",
            "unknown",
        )
    )


def truncate(text: str, limit: int) -> str:
    if not text or len(text) <= limit:
        return text or ""
    if limit <= 20:
        return text[:limit]
    return text[: limit - 20].rstrip() + "\n...[truncated]"


def split_discord(text: str, limit: int = DISCORD_MSG_LIMIT) -> list[str]:
    if not text:
        return [""]
    if len(text) <= limit:
        return [text]
    return [text[i : i + limit] for i in range(0, len(text), limit)]


def pick_meme_image(data: dict, image_exts: tuple[str, ...]) -> Optional[str]:
    url = data.get("url") or ""
    if url and url.split("?")[0].lower().endswith(image_exts):
        return url
    for p in data.get("preview") or []:
        if isinstance(p, str) and p.split("?")[0].lower().endswith(image_exts):
            return p
    return None


def is_allowed_image_mime(mime: str) -> bool:
    m = (mime or "").lower().split(";")[0].strip()
    return m in (
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/gif",
        "image/webp",
    )


class TTLCache:
    """Bounded TTL map with LRU eviction (no full wipe)."""

    def __init__(self, max_size: int = 256):
        self.max_size = max(1, max_size)
        self._data: OrderedDict[int, float] = OrderedDict()

    def get_expiry(self, key: int) -> float:
        exp = self._data.get(key)
        if exp is None:
            return 0.0
        self._data.move_to_end(key)
        return exp

    def set(self, key: int, expiry: float) -> None:
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = expiry
        while len(self._data) > self.max_size:
            self._data.popitem(last=False)

    def purge_expired(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        dead = [k for k, exp in self._data.items() if exp <= now]
        for k in dead:
            self._data.pop(k, None)


class SlidingWindowBudget:
    """Per-key sliding window rate budget (timestamps)."""

    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = max(0, limit)
        self.window = window_seconds
        self._hits: dict[int, list[float]] = {}

    def _prune(self, key: int, now: float) -> list[float]:
        cutoff = now - self.window
        hits = [t for t in self._hits.get(key, []) if t > cutoff]
        self._hits[key] = hits
        return hits

    def retry_after(self, key: int, now: Optional[float] = None) -> float:
        if self.limit <= 0:
            return 0.0
        now = time.time() if now is None else now
        hits = self._prune(key, now)
        if len(hits) < self.limit:
            return 0.0
        return max(0.0, self.window - (now - hits[0]))

    def allow(self, key: int, now: Optional[float] = None) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds). limit 0 = unlimited. Records on success."""
        if self.limit <= 0:
            return True, 0.0
        now = time.time() if now is None else now
        hits = self._prune(key, now)
        if len(hits) < self.limit:
            hits.append(now)
            self._hits[key] = hits
            return True, 0.0
        return False, max(0.0, self.window - (now - hits[0]))

    def remaining(self, key: int, now: Optional[float] = None) -> int:
        if self.limit <= 0:
            return 999999
        now = time.time() if now is None else now
        return max(0, self.limit - len(self._prune(key, now)))


def anonymize_lines(names_and_text: list[tuple[str, str]]) -> list[str]:
    """Map display names to User A/B/... for privacy-safe export."""
    alias: dict[str, str] = {}
    n = 0
    out: list[str] = []
    for name, content in names_and_text:
        if name not in alias:
            n += 1
            alias[name] = f"User {chr(64 + n) if n <= 26 else n}"
        out.append(f"{alias[name]}: {content}")
    return out
