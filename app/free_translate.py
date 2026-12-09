"""Keyless machine translation (no model download, no API key).

Providers are tried in order (each is best-effort, and a failure falls through to
the next):

1. ``clients5.google.com/translate_a/t?client=dict-chrome-ex`` -- the endpoint
   the Chrome translation extension uses. Fast and unauthenticated.
2. ``deep_translator.MyMemoryTranslator`` -- the ``deep-translator`` package
   (MyMemory backend, works with no key).
3. ``api.mymemory.translated.net`` -- the raw MyMemory HTTP endpoint.
4. ``deep_translator.GoogleTranslator`` -- the ``deep-translator`` package
   (Google backend), throttled because Google allows only a few requests/sec.

A failure returns ``None`` and the caller decides what to do (fall back to the
LLM chain, or leave the field empty). Results are cached in memory so repeated
product names across rows cost a single request. Google-style providers are
globally rate-limited so parallel rows never trip ``TooManyRequests``.

Disable everything with ``FREE_TRANSLATE=0``.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any

import httpx

try:  # optional dependency: pip install deep-translator
    from deep_translator import GoogleTranslator as _DTGoogle
    from deep_translator import MyMemoryTranslator as _DTMyMemory

    _HAS_DEEP_TRANSLATOR = True
except Exception:  # pragma: no cover - package simply not installed
    _DTGoogle = None  # type: ignore[assignment]
    _DTMyMemory = None  # type: ignore[assignment]
    _HAS_DEEP_TRANSLATOR = False

DEFAULT_TIMEOUT = 20.0
CACHE_LIMIT = 50_000

_GOOGLE_URL = "https://clients5.google.com/translate_a/t"
_MYMEMORY_URL = "https://api.mymemory.translated.net/get"

_cache: dict[tuple[str, str, str], str] = {}
_cache_lock = threading.Lock()

# Consecutive failures trip a short cooldown so a dead endpoint does not slow
# down every row of a large job.
_failures = 0
_cooldown_until = 0.0
_state_lock = threading.Lock()
_FAILURE_THRESHOLD = 3
_COOLDOWN_S = 120.0

_LANG_CODE = {
    "ar": "ar",
    "en": "en",
    "arabic": "ar",
    "english": "en",
    "ar-en": "en",
}

# deep-translator backends want language names, not 2-letter codes.
_DT_LANG = {
    "ar": "arabic",
    "en": "english",
    "fr": "french",
    "de": "german",
    "es": "spanish",
    "it": "italian",
    "tr": "turkish",
}

# Google throttles callers (~5 req/s); keep a global minimum gap between Google
# calls so parallel Link Import rows do not all get TooManyRequests at once.
_google_lock = threading.Lock()
_google_last = 0.0


def _enabled() -> bool:
    raw = (os.environ.get("FREE_TRANSLATE") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _cooldown() -> float:
    raw = (os.environ.get("FREE_TRANSLATE_COOLDOWN_S") or "").strip()
    try:
        return max(10.0, float(raw)) if raw else _COOLDOWN_S
    except ValueError:
        return _COOLDOWN_S


def _norm_lang(code: str) -> str:
    code = (code or "").strip().lower()
    return _LANG_CODE.get(code, code.split("-")[0] if code else "")


def _configured_http() -> Any:
    proxy = (os.environ.get("FREE_TRANSLATE_PROXY") or "").strip()
    if proxy:
        return httpx.Client(proxy=proxy, follow_redirects=True)
    return httpx.Client(follow_redirects=True)


def _cache_get(key: tuple[str, str, str]) -> str | None:
    with _cache_lock:
        return _cache.get(key)


def _cache_put(key: tuple[str, str, str], value: str) -> None:
    with _cache_lock:
        if len(_cache) >= CACHE_LIMIT:
            # Cheap eviction: drop the oldest quarter.
            for k in list(_cache.keys())[: CACHE_LIMIT // 4]:
                _cache.pop(k, None)
        _cache[key] = value


def _allowed() -> bool:
    global _cooldown_until
    with _state_lock:
        if _cooldown_until and time.time() < _cooldown_until:
            return False
        if _cooldown_until and time.time() >= _cooldown_until:
            _cooldown_until = 0.0
            _failures_reset()
        return True


def _failures_reset() -> None:
    global _failures
    _failures = 0


def _record(ok: bool) -> None:
    global _failures, _cooldown_until
    with _state_lock:
        if ok:
            _failures = 0
            return
        _failures += 1
        if _failures >= _FAILURE_THRESHOLD:
            _cooldown_until = time.time() + _cooldown()


def _min_interval() -> float:
    raw = (os.environ.get("FREE_TRANSLATE_MIN_INTERVAL") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else 0.22
    except ValueError:
        return 0.22


def _throttle_google() -> None:
    """Space out Google calls to stay under the ~5 req/s anonymous limit."""
    global _google_last
    gap = _min_interval()
    if gap <= 0:
        return
    with _google_lock:
        wait = _google_last + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _google_last = time.time()


def _dt_lang(code: str) -> str:
    return _DT_LANG.get(code, code)


def _dt_mymemory(text: str, source: str, target: str, timeout: float) -> str | None:
    if not _HAS_DEEP_TRANSLATOR or _DTMyMemory is None:
        return None
    out = _DTMyMemory(source=_dt_lang(source), target=_dt_lang(target)).translate(text)
    return (out or "").strip() or None


def _dt_google(text: str, source: str, target: str, timeout: float) -> str | None:
    if not _HAS_DEEP_TRANSLATOR or _DTGoogle is None:
        return None
    _throttle_google()
    out = _DTGoogle(source=source, target=target).translate(text)
    return (out or "").strip() or None


def _google(text: str, source: str, target: str, timeout: float) -> str | None:
    _throttle_google()
    params = {"client": "dict-chrome-ex", "sl": source, "tl": target, "q": text}
    with _configured_http() as client:
        resp = client.get(_GOOGLE_URL, params=params, timeout=timeout)
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except Exception:
        return None
    if isinstance(data, str):
        return data.strip() or None
    if isinstance(data, list):
        first = data[0] if data else None
        if isinstance(first, str):
            return first.strip() or None
        if isinstance(first, list):
            joined = "".join(str(p) for p in first if p)
            return joined.strip() or None
    return None


def _mymemory(text: str, source: str, target: str, timeout: float) -> str | None:
    params = {"q": text, "langpair": f"{source}|{target}"}
    with _configured_http() as client:
        resp = client.get(_MYMEMORY_URL, params=params, timeout=timeout)
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except Exception:
        return None
    translated = ((data or {}).get("responseData") or {}).get("translatedText")
    if not isinstance(translated, str):
        return None
    translated = translated.strip()
    if not translated or translated.upper().startswith(("QUERY LENGTH LIMIT", "MYMEMORY WARNING")):
        return None
    return translated


def translate_text(text: str, source: str, target: str, timeout: float | None = None) -> str | None:
    """Translate ``text`` from ``source`` to ``target``; ``None`` on failure."""
    if not _enabled():
        return None
    text = (text or "").strip()
    source, target = _norm_lang(source), _norm_lang(target)
    if not text or not source or not target or source == target:
        return None
    if not _allowed():
        return None

    key = (source, target, text)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    timeout = timeout or float((os.environ.get("FREE_TRANSLATE_TIMEOUT") or "").strip() or DEFAULT_TIMEOUT)
    for fn in (_google, _dt_mymemory, _mymemory, _dt_google):
        try:
            out = fn(text, source, target, timeout)
        except Exception:
            out = None
        if out:
            _record(True)
            _cache_put(key, out)
            return out
    _record(False)
    return None


_CLEAN = re.compile(r"\s*-\s*Image\s*\d+\s*$", re.I)


def _chunks(text: str, max_chars: int) -> list[str]:
    """Split text on sentence/line boundaries, then hard-split very long pieces."""
    if max_chars <= 0:
        max_chars = 450
    parts = re.split(r"(?<=[.!?؟])\s+|\n+", text)
    chunks: list[str] = []
    current = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(part) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(part), max_chars):
                chunks.append(part[i:i + max_chars])
            continue
        if current and len(current) + 1 + len(part) > max_chars:
            chunks.append(current)
            current = part
        else:
            current = f"{current} {part}".strip()
    if current:
        chunks.append(current)
    return chunks


def translate_long_text(
    text: str,
    source: str,
    target: str,
    max_chars: int = 450,
    timeout: float | None = None,
) -> str | None:
    """Translate long text by splitting it into small, safe chunks.

    MyMemory rejects long queries and some providers cap GET URL length, so
    long product descriptions are translated piece by piece. Returns ``None`` if
    any chunk cannot be translated, letting the caller fall back to an LLM.
    """
    if not _enabled():
        return None
    text = (text or "").strip()
    if not text:
        return None
    if len(text) <= max_chars:
        return translate_text(text, source, target, timeout)
    pieces = _chunks(text, max_chars)
    if not pieces:
        return None
    out: list[str] = []
    for piece in pieces:
        translated = translate_text(piece, source, target, timeout)
        if not translated:
            return None
        out.append(translated)
    return "\n".join(out)


def clean_name(text: str | None) -> str:
    """Strip marketplace suffixes such as ``- Image 1`` before translating."""
    value = re.sub(r"\s+", " ", (text or "").strip())
    return _CLEAN.sub("", value).strip()


def translate_name(name: str | None) -> dict[str, str]:
    """Return the missing side of a bilingual product name.

    Arabic input -> ``{"name_en": ...}``; anything else -> ``{"name_ar": ...}``.
    ``source`` is guessed from the characters in the name.
    """
    value = clean_name(name)
    if not value:
        return {}
    arabic = bool(re.search(r"[\u0600-\u06FF]", value))
    if arabic:
        out = translate_text(value, "ar", "en")
        return {"name_en": out} if out else {}
    out = translate_text(value, "en", "ar")
    return {"name_ar": out} if out else {}


def health() -> dict[str, Any]:
    with _state_lock:
        cooling = max(0.0, _cooldown_until - time.time())
    return {
        "configured": _enabled(),
        "ok": _enabled() and cooling <= 0,
        "cooldown_s": int(cooling),
        "cache_entries": len(_cache),
        "deep_translator": _HAS_DEEP_TRANSLATOR,
        "providers": [p for p in (
            "google_http",
            "mymemory_deep_translator" if _HAS_DEEP_TRANSLATOR else None,
            "mymemory_http",
            "google_deep_translator" if _HAS_DEEP_TRANSLATOR else None,
        ) if p],
    }
