from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

# ---------------------------------------------------------------------------
# Provider registry / resilience
# ---------------------------------------------------------------------------

# DeepSeek is OpenAI-compatible and supports vision on `deepseek-flash`
# (DeepSeek-V4.1-Flash). We keep it opt-in by key; free translation/fill runs
# before any LLM call so DeepSeek is only used for missing descriptions/vision.
TEXT_CHAIN = ("deepseek", "gemini", "groq", "openrouter", "custom")
VISION_CHAIN = ("deepseek", "gemini", "anthropic", "openai", "custom")
SEARCH_CHAIN = ("serper", "tavily", "serpapi")

CIRCUIT_THRESHOLD = 3
CIRCUIT_COOLDOWN_S = 300
HTTP_TIMEOUT = 60.0
HEALTH_TTL_S = 600

_model_overrides: dict[str, str] = {}
_circuits: dict[str, dict[str, float]] = {}
_health_cache: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


class ProviderError(Exception):
    def __init__(self, provider: str, kind: str, code: str, message: str = "") -> None:
        self.provider = provider
        self.kind = kind  # auth | quota | model | timeout | network | http | parse | disabled
        self.code = code
        self.message = message
        super().__init__(f"{provider}:{kind}:{code}")


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _http_timeout() -> float:
    """Read lazily so .env (loaded after this module) is honoured."""
    try:
        return max(5.0, float(_env("AI_HTTP_TIMEOUT") or HTTP_TIMEOUT))
    except Exception:
        return HTTP_TIMEOUT


def _mask(key: str) -> str:
    if not key:
        return "(unset)"
    if len(key) <= 8:
        return "***"
    return key[:3] + "***" + key[-2:]


def has_llm() -> bool:
    return any(_configured(p) for p in TEXT_CHAIN)


def has_vision_llm() -> bool:
    return any(_vision_configured(p) for p in VISION_CHAIN)


def has_search() -> bool:
    return bool(_env("SERPER_API_KEY") or _env("TAVILY_API_KEY") or _env("SERPAPI_API_KEY"))


def _key_for(provider: str) -> str:
    return {
        "deepseek": _env("DEEPSEEK_API_KEY"),
        "gemini": _env("GEMINI_API_KEY"),
        "groq": _env("GROQ_API_KEY"),
        "openrouter": _env("OPENROUTER_API_KEY"),
        "anthropic": _env("ANTHROPIC_API_KEY"),
        "openai": _env("OPENAI_API_KEY"),
        "custom": _env("CUSTOM_LLM_API_KEY"),
        "serper": _env("SERPER_API_KEY"),
        "tavily": _env("TAVILY_API_KEY"),
        "serpapi": _env("SERPAPI_API_KEY"),
    }.get(provider, "")


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw not in ("0", "false", "no", "off")


def _custom_base_url() -> str:
    """OpenAI-compatible endpoint, e.g. http://localhost:11434/v1 (Ollama),
    https://api.mistral.ai/v1, https://api.cerebras.ai/v1, or LM Studio."""
    return _env("CUSTOM_LLM_BASE_URL").rstrip("/")


def _deepseek_base_url() -> str:
    """DeepSeek is OpenAI-compatible. Overridable for proxies/local fakes."""
    return (_env("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")


def _configured(provider: str) -> bool:
    """A provider is usable when it has a key; the custom endpoint only needs a
    base URL (local Ollama/LM Studio accept any or no key)."""
    if provider == "custom":
        return bool(_custom_base_url())
    return bool(_key_for(provider))


def _vision_configured(provider: str) -> bool:
    """Custom endpoints are text-only unless CUSTOM_LLM_VISION=1 is set, so a
    local text model never receives an image part it cannot handle."""
    if provider == "custom":
        return bool(_custom_base_url()) and _env_bool("CUSTOM_LLM_VISION", False)
    return _configured(provider)


_DEEPSEEK_MODEL_ALIASES = {
    "deepseek-flash-v1": "deepseek-flash",
    "flash-v1": "deepseek-flash",
    "deepseek-v1-flash": "deepseek-flash",
    "deepseek-chat": "deepseek-flash",      # retired alias, still routed server-side
    "deepseek-reasoner": "deepseek-flash",  # retired alias
    "deepseek-v4-flash": "deepseek-flash",
    "deepseek-v4-flash-vision-exp": "deepseek-flash",
}


def _default_model(provider: str) -> str:
    model = {
        # DeepSeek's current model id is `deepseek-flash` (V4.1-Flash, vision+text).
        # Legacy names like deepseek-v4-flash are still accepted by the API.
        "deepseek": _env("DEEPSEEK_MODEL") or "deepseek-flash",
        "gemini": _env("GEMINI_MODEL") or "gemini-2.0-flash",
        "groq": _env("GROQ_MODEL") or "llama-3.3-70b-versatile",
        "openrouter": _env("OPENROUTER_MODEL") or "meta-llama/llama-3.3-70b-instruct:free",
        "anthropic": _env("ANTHROPIC_MODEL") or "claude-3-5-haiku-latest",
        "openai": _env("OPENAI_VISION_MODEL") or _env("OPENAI_MODEL") or "gpt-4o-mini",
        "custom": _env("CUSTOM_LLM_MODEL") or "llama3.2",
    }.get(provider, "")
    if provider == "deepseek":
        model = _DEEPSEEK_MODEL_ALIASES.get(model.strip().lower(), model)
    return model


def _circuit(provider: str) -> dict[str, float]:
    return _circuits.setdefault(provider, {"failures": 0, "open_until": 0.0})


def _can_use(provider: str) -> bool:
    c = _circuit(provider)
    if c["open_until"] and time.time() < c["open_until"]:
        return False
    if c["open_until"] and time.time() >= c["open_until"]:
        c["open_until"] = 0.0
        c["failures"] = 0
    return True


def _record_success(provider: str) -> None:
    c = _circuit(provider)
    c["failures"] = 0
    c["open_until"] = 0.0


def _record_failure(provider: str) -> None:
    c = _circuit(provider)
    c["failures"] += 1
    if c["failures"] >= CIRCUIT_THRESHOLD:
        c["open_until"] = time.time() + CIRCUIT_COOLDOWN_S


def reset_llm_circuits() -> None:
    """Clear in-process provider circuit breakers (used by explicit retries)."""
    _circuits.clear()


def circuits_snapshot() -> dict[str, dict[str, Any]]:
    now = time.time()
    out = {}
    for name, c in _circuits.items():
        out[name] = {
            "failures": int(c["failures"]),
            "open": bool(c["open_until"] and now < c["open_until"]),
            "retry_in_s": int(max(0, c["open_until"] - now)),
        }
    return out


def _classify(provider: str, status: int, body: str) -> ProviderError:
    low = (body or "").lower()
    if status in (401, 403):
        return ProviderError(provider, "auth", str(status), "Invalid or missing API key")
    if status == 429:
        return ProviderError(provider, "quota", "429", "Rate limit or quota exceeded")
    if status == 404 or "not found" in low or "does not exist" in low:
        return ProviderError(provider, "model", str(status), "Model not found")
    if status >= 500:
        return ProviderError(provider, "http", str(status), "Provider server error")
    return ProviderError(provider, "http", str(status), "Provider rejected the request")


def _request(method: str, url: str, *, provider: str, retries: int = 3, **kwargs: Any) -> dict[str, Any]:
    if not _can_use(provider):
        raise ProviderError(provider, "disabled", "circuit_open", "Provider temporarily disabled after repeated failures")
    last: Exception | None = None
    for attempt in range(retries):
        try:
            resp = httpx.request(method, url, timeout=_http_timeout(), **kwargs)
        except httpx.TimeoutException:
            last = ProviderError(provider, "timeout", "timeout", "Request timed out")
        except httpx.HTTPError:
            last = ProviderError(provider, "network", "network", "Network/DNS error")
        else:
            if resp.status_code < 400:
                _record_success(provider)
                try:
                    return resp.json()
                except Exception:
                    _record_failure(provider)
                    raise ProviderError(provider, "parse", "bad_json", "Provider returned invalid JSON")
            err = _classify(provider, resp.status_code, resp.text[:400])
            # Auth/model errors are not worth retrying.
            if err.kind in ("auth", "model"):
                _record_failure(provider)
                raise err
            last = err
        _record_failure(provider)
        # A local endpoint that refuses the connection will not recover within
        # seconds, so retrying only adds latency to every row.
        if provider == "custom" and isinstance(last, ProviderError) and last.kind == "network":
            break
        if attempt < retries - 1:
            time.sleep(min(4.0, 0.5 * (2 ** attempt)))
    raise last if isinstance(last, ProviderError) else ProviderError(provider, "network", "unknown", "Request failed")


# ---------------------------------------------------------------------------
# JSON parsing / validation
# ---------------------------------------------------------------------------

def _parse_json(text: str) -> dict[str, Any]:
    if not isinstance(text, str):
        return {"issues": []}
    m = re.search(r"\{.*\}", text, re.S)
    raw = m.group(0) if m else text
    try:
        data = json.loads(raw)
    except Exception:
        return {"issues": []}
    if isinstance(data, list):
        data = {"issues": data}
    if not isinstance(data, dict):
        data = {"issues": []}
    issues = data.get("issues")
    if not isinstance(issues, list):
        issues = []
    data["issues"] = [i for i in issues if isinstance(i, dict)]
    return data


def _image_part(image_path: str | None) -> tuple[str, str] | None:
    if not image_path:
        return None
    p = Path(image_path)
    if not p.exists():
        return None
    mime = {
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(p.suffix.lower(), "image/jpeg")
    # Shrink large images to keep payloads small.
    try:
        from PIL import Image
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((1024, 1024))
            import io
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=85)
            return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return mime, base64.b64encode(p.read_bytes()).decode("ascii")


def _models_url(provider: str, api_key: str) -> str:
    if provider == "custom":
        return _custom_base_url() + "/models"
    return {
        "deepseek": _deepseek_base_url() + "/models",
        "gemini": "https://generativelanguage.googleapis.com/v1beta/models",
        "groq": "https://api.groq.com/openai/v1/models",
        "openrouter": "https://openrouter.ai/api/v1/models",
        "anthropic": "https://api.anthropic.com/v1/models",
        "openai": "https://api.openai.com/v1/models",
    }[provider]


def _list_models(provider: str, api_key: str) -> list[str]:
    url = _models_url(provider, api_key)
    headers: dict[str, str] = {}
    if provider == "gemini":
        headers["x-goog-api-key"] = api_key
    elif provider == "anthropic":
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        data = _request("GET", url, provider=provider, headers=headers, retries=1)
    except ProviderError:
        return []
    if provider == "gemini":
        return [m.get("name", "").split("/")[-1] for m in data.get("models", []) if m.get("name")]
    if provider == "anthropic":
        return [m.get("id") for m in data.get("data", []) if m.get("id")]
    return [m.get("id") for m in data.get("data", []) if m.get("id")]


def _choose_closest(model: str, candidates: list[str]) -> str | None:
    if not candidates:
        return None
    base = model.split("/")[-1].lower()
    family = re.split(r"[-.:]", base)[0]
    scored = []
    for c in candidates:
        cl = c.lower()
        score = 0
        if family and family in cl:
            score += 5
        for token in base.split("-"):
            if token and token in cl:
                score += 1
        scored.append((score, c))
    scored.sort(reverse=True)
    return scored[0][1] if scored and scored[0][0] > 0 else candidates[0]


def _fix_model(provider: str, api_key: str, current: str) -> str | None:
    with _lock:
        if provider in _model_overrides:
            return _model_overrides[provider]
    models = _list_models(provider, api_key)
    chosen = _choose_closest(current, models)
    if chosen:
        with _lock:
            _model_overrides[provider] = chosen
        _log_decision(
            f"Provider `{provider}` model `{current}` was unavailable; using `{chosen}` "
            f"(discovered via models API)."
        )
    return chosen


def _log_decision(message: str) -> None:
    try:
        path = Path(__file__).resolve().parent.parent / "DECISIONS.md"
        if not path.exists():
            return
        existing = path.read_text(encoding="utf-8")
        if message in existing:
            return
        stamp = time.strftime("%Y-%m-%d")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"- {stamp}: {message}\n")
    except Exception:
        pass


def _model(provider: str) -> str:
    with _lock:
        if provider in _model_overrides:
            return _model_overrides[provider]
    return _default_model(provider)


# ---------------------------------------------------------------------------
# Text / vision providers
# ---------------------------------------------------------------------------

def _gemini(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    key = _key_for("gemini")
    if not key:
        return {"ai": "skipped", "issues": []}
    model = _model("gemini")
    parts: list[dict[str, Any]] = [{"text": system + "\n\nINPUT:\n" + json.dumps(payload, ensure_ascii=False)}]
    img = _image_part(image_path)
    if img:
        parts.append({"inline_data": {"mime_type": img[0], "data": img[1]}})
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    headers = {"x-goog-api-key": key}
    try:
        data = _request(
            "POST",
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            provider="gemini",
            headers=headers,
            json=body,
        )
    except ProviderError as e:
        if e.kind == "model":
            fixed = _fix_model("gemini", key, model)
            if fixed and fixed != model:
                return _gemini(system, payload, image_path)
        raise
    text = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])[0].get("text", "")
    out = _parse_json(text)
    usage_raw = data.get("usageMetadata") or {}
    usage = None
    if isinstance(usage_raw, dict) and usage_raw:
        def _i(v):
            try:
                return int(v)
            except Exception:
                return None
        pt = _i(usage_raw.get("promptTokenCount"))
        ct = _i(usage_raw.get("candidatesTokenCount"))
        tt = _i(usage_raw.get("totalTokenCount"))
        if any(v is not None for v in (pt, ct, tt)):
            usage = {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}
    out.update({"ai": "ok", "provider": "gemini"})
    if usage:
        out["usage"] = usage
    return out


def _openai_compatible(system: str, payload: dict[str, Any], image_path: str | None, provider: str, base_url: str, extra_headers: dict[str, str] | None = None) -> dict[str, Any]:
    if not _configured(provider):
        return {"ai": "skipped", "issues": []}
    key = _key_for(provider)
    model = _model(provider)
    content: Any = json.dumps(payload, ensure_ascii=False)
    if image_path:
        img = _image_part(image_path)
        if img:
            content = [
                {"type": "text", "text": json.dumps(payload, ensure_ascii=False)},
                {"type": "image_url", "image_url": {"url": f"data:{img[0]};base64,{img[1]}"}},
            ]
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
        "temperature": 0.1,
    }
    # Some local servers reject response_format; allow opting out.
    if provider != "custom" or _env_bool("CUSTOM_LLM_JSON_MODE", True):
        body["response_format"] = {"type": "json_object"}
    # DeepSeek-flash defaults to thinking mode; disable it for cheap/fast JSON extraction.
    if provider == "deepseek" and _env_bool("DEEPSEEK_THINKING", False):
        body["thinking"] = {"type": "enabled"}
    elif provider == "deepseek":
        body["thinking"] = {"type": "disabled"}
    headers: dict[str, str] = {}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if extra_headers:
        headers.update(extra_headers)
    try:
        data = _request("POST", base_url, provider=provider, headers=headers, json=body)
    except ProviderError as e:
        if e.kind == "model":
            fixed = _fix_model(provider, key, model)
            if fixed and fixed != model:
                return _openai_compatible(system, payload, image_path, provider, base_url, extra_headers)
        raise
    text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    out = _parse_json(text)
    usage_raw = data.get("usage") or {}
    usage = None
    if isinstance(usage_raw, dict) and usage_raw:
        def _i(v):
            try:
                return int(v)
            except Exception:
                return None
        pt = _i(usage_raw.get("prompt_tokens"))
        ct = _i(usage_raw.get("completion_tokens"))
        tt = _i(usage_raw.get("total_tokens"))
        if tt is None and pt is not None and ct is not None:
            tt = pt + ct
        if any(v is not None for v in (pt, ct, tt)):
            usage = {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}
    out.update({"ai": "ok", "provider": provider})
    if usage:
        out["usage"] = usage
    return out


def _groq(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    return _openai_compatible(system, payload, image_path, "groq", "https://api.groq.com/openai/v1/chat/completions")


def _openrouter(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    return _openai_compatible(
        system,
        payload,
        image_path,
        "openrouter",
        "https://openrouter.ai/api/v1/chat/completions",
        {"HTTP-Referer": "http://localhost", "X-Title": "Muraqib"},
    )


def _openai(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    return _openai_compatible(system, payload, image_path, "openai", "https://api.openai.com/v1/chat/completions")


def _deepseek(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    # OpenAI-compatible; vision supported on deepseek-flash.
    return _openai_compatible(system, payload, image_path, "deepseek", _deepseek_base_url() + "/chat/completions")


def _custom(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    base = _custom_base_url()
    if not base:
        return {"ai": "skipped", "issues": []}
    return _openai_compatible(system, payload, image_path, "custom", base + "/chat/completions")


def _anthropic(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    key = _key_for("anthropic")
    if not key:
        return {"ai": "skipped", "issues": []}
    model = _model("anthropic")
    content: list[dict[str, Any]] = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]
    if image_path:
        img = _image_part(image_path)
        if img:
            content.append({"type": "image", "source": {"type": "base64", "media_type": img[0], "data": img[1]}})
    body = {"model": model, "max_tokens": 1200, "system": system, "messages": [{"role": "user", "content": content}], "temperature": 0.1}
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    try:
        data = _request("POST", "https://api.anthropic.com/v1/messages", provider="anthropic", headers=headers, json=body)
    except ProviderError as e:
        if e.kind == "model":
            fixed = _fix_model("anthropic", key, model)
            if fixed and fixed != model:
                return _anthropic(system, payload, image_path)
        raise
    text = (((data.get("content") or [{}])[0]).get("text") or "")
    out = _parse_json(text)
    out.update({"ai": "ok", "provider": "anthropic"})
    return out


_TEXTS = {"deepseek": _deepseek, "gemini": _gemini, "groq": _groq, "openrouter": _openrouter, "custom": _custom}
_VISIONS = {"deepseek": _deepseek, "gemini": _gemini, "anthropic": _anthropic, "openai": _openai, "custom": _custom}


def llm_json(system: str, payload: dict[str, Any], image_path: str | None = None, purpose: str = "text") -> dict[str, Any]:
    """Try providers in order. Technical failures never become product issues.

    When an image is present we try the vision chain first, then fall back to the
    text-only chain with the image removed. Without that fallback a job where
    vision providers are exhausted (quota/auth) would skip perfectly good text
    providers such as Groq/OpenRouter and leave names/descriptions empty.
    """
    plans: list[tuple[tuple[str, ...], dict[str, Any], str | None]] = []
    if image_path:
        plans.append((VISION_CHAIN, _VISIONS, image_path))
        plans.append((TEXT_CHAIN, _TEXTS, None))
    else:
        plans.append((TEXT_CHAIN, _TEXTS, None))

    errors: list[dict[str, str]] = []
    skipped = True
    attempted: set[str] = set()
    for chain, funcs, img in plans:
        for provider in chain:
            if provider in attempted:
                continue
            if not _configured(provider):
                continue
            skipped = False
            if not _can_use(provider):
                errors.append({"provider": provider, "kind": "disabled", "code": "circuit_open"})
                attempted.add(provider)
                continue
            attempted.add(provider)
            try:
                res = funcs[provider](system, payload, image_path=img)
                if res.get("ai") == "skipped":
                    continue
                return res
            except ProviderError as e:
                errors.append({"provider": e.provider, "kind": e.kind, "code": e.code})
            except Exception as e:  # never expose key/raw internals
                errors.append({"provider": provider, "kind": "error", "code": type(e).__name__})
    if skipped:
        return {"ai": "skipped", "issues": []}
    return {"ai": "error", "issues": [], "errors": errors}


def llm_generate(system: str, payload: dict[str, Any], image_path: str | None = None, purpose: str = "text") -> dict[str, Any]:
    """Generic LLM JSON call (extraction/translation). Returns full parsed JSON + ai/provider/errors."""
    return llm_json(system, payload, image_path=image_path, purpose=purpose)


def llm_health() -> dict[str, Any]:
    """Cheap per-provider health check (one call), cached for HEALTH_TTL_S."""
    providers = sorted({*TEXT_CHAIN, *VISION_CHAIN})
    now = time.time()
    report: dict[str, Any] = {}
    for p in providers:
        if not _configured(p):
            report[p] = {"configured": False, "ok": None}
            continue
        key = _key_for(p)
        cached = _health_cache.get(p)
        if cached and now - cached["checked_at"] < HEALTH_TTL_S:
            report[p] = cached["value"]
            continue
        ok = False
        code = ""
        kind = ""
        try:
            models = _list_models(p, key)
            ok = bool(models)
        except ProviderError as e:
            kind, code = e.kind, e.code
        except Exception as e:
            kind, code = "error", type(e).__name__
        value = {"configured": True, "ok": ok, "error_kind": kind or None, "error_code": code or None}
        _health_cache[p] = {"checked_at": now, "value": value}
        report[p] = value
    return report


# ---------------------------------------------------------------------------
# Search / market prices — no HTML scraping
# ---------------------------------------------------------------------------

def _extract_prices(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .utils import parse_price

    out = []
    for it in items:
        title = it.get("title") or ""
        link = it.get("link") or it.get("url") or ""
        snippet = it.get("snippet") or it.get("content") or ""
        blob = " ".join([title, snippet])
        prices: list[float] = []
        for m in re.finditer(r"(?:EGP|LE|ج\.م|جنيه)?\s*([0-9]{2,6}(?:\.[0-9]{1,2})?)", blob, re.I):
            v = parse_price(m.group(1))
            if v and 20 <= v <= 200000:
                prices.append(v)
        if prices:
            out.append({"title": title, "link": link, "price": min(prices), "all": prices[:4]})
    return out[:8]


def _serper_search(query: str) -> dict[str, Any]:
    key = _key_for("serper")
    if not key:
        return {"provider": "none", "items": []}
    data = _request(
        "POST",
        "https://google.serper.dev/search",
        provider="serper",
        headers={"X-API-KEY": key, "Content-Type": "application/json"},
        json={"q": query, "gl": "eg", "hl": "ar", "num": 10},
    )
    return {"provider": "serper", "items": _extract_prices(data.get("organic", []))}


def _tavily_search(query: str) -> dict[str, Any]:
    key = _key_for("tavily")
    if not key:
        return {"provider": "none", "items": []}
    data = _request(
        "POST",
        "https://api.tavily.com/search",
        provider="tavily",
        json={"api_key": key, "query": query, "search_depth": "basic", "max_results": 10, "include_answer": False},
    )
    items = [{"title": it.get("title"), "link": it.get("url"), "snippet": it.get("content")} for it in data.get("results", [])]
    return {"provider": "tavily", "items": _extract_prices(items)}


def _serpapi_search(query: str) -> dict[str, Any]:
    key = _key_for("serpapi")
    if not key:
        return {"provider": "none", "items": []}
    data = _request(
        "GET",
        "https://serpapi.com/search.json",
        provider="serpapi",
        params={"q": query, "gl": "eg", "hl": "ar", "num": 10, "api_key": key},
    )
    items = [{"title": it.get("title"), "link": it.get("link"), "snippet": it.get("snippet")} for it in data.get("organic_results", [])]
    return {"provider": "serpapi", "items": _extract_prices(items)}


def search_market(query: str) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    for provider, fn in (("serper", _serper_search), ("tavily", _tavily_search), ("serpapi", _serpapi_search)):
        if not _key_for(provider):
            continue
        if not _can_use(provider):
            errors.append({"provider": provider, "kind": "disabled", "code": "circuit_open"})
            continue
        try:
            res = fn(query)
        except ProviderError as e:
            errors.append({"provider": e.provider, "kind": e.kind, "code": e.code})
            continue
        except Exception as e:
            errors.append({"provider": provider, "kind": "error", "code": type(e).__name__})
            continue
        if res.get("items"):
            return res
    if not has_search():
        return {"provider": "none", "items": [], "not_checked": "no_search_key"}
    if errors:
        return {"provider": "error", "items": [], "errors": errors}
    return {"provider": "none", "items": [], "not_checked": "no_results"}


def search_images(query: str, limit: int = 5) -> dict[str, Any]:
    key = _key_for("serper")
    if not key:
        return {"provider": "none", "items": [], "not_checked": "no_search_key"}
    try:
        data = _request(
            "POST",
            "https://google.serper.dev/images",
            provider="serper",
            headers={"X-API-KEY": key, "Content-Type": "application/json"},
            json={"q": query, "gl": "eg", "hl": "en", "num": limit},
        )
    except ProviderError as e:
        return {"provider": "error", "items": [], "errors": [{"provider": e.provider, "kind": e.kind, "code": e.code}]}
    items = [
        {
            "title": it.get("title"),
            "link": it.get("link"),
            "source": it.get("source"),
            "imageUrl": it.get("imageUrl"),
            "thumbnailUrl": it.get("thumbnailUrl"),
        }
        for it in (data.get("images") or [])[:limit]
    ]
    return {"provider": "serper-images", "items": items}
