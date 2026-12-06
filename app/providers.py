from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def has_llm() -> bool:
    return bool(_env("GEMINI_API_KEY") or _env("GROQ_API_KEY") or _env("OPENROUTER_API_KEY") or _env("OPENAI_API_KEY") or _env("ANTHROPIC_API_KEY"))


def has_vision_llm() -> bool:
    # Gemini/OpenAI/Anthropic/OpenRouter models may support vision depending on model; we attempt when key exists.
    return has_llm()


def llm_json(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    errors = []
    for fn in ( _gemini, _groq, _openrouter, _openai, _anthropic):
        try:
            res = fn(system, payload, image_path=image_path)
            if res.get("ai") == "skipped":
                continue
            return res
        except Exception as e:
            errors.append(str(e))
    if errors:
        return {"ai": "error", "issues": [], "error": " | ".join(errors[:3])}
    return {"ai": "skipped", "issues": []}


def _parse_json(text: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0) if m else text)
    if isinstance(data, list):
        data = {"issues": data}
    if not isinstance(data, dict):
        data = {"issues": []}
    data.setdefault("issues", [])
    return data


def _image_part(image_path: str | None) -> tuple[str, str] | None:
    if not image_path:
        return None
    p = __import__("pathlib").Path(image_path)
    if not p.exists():
        return None
    import base64
    mime = "image/png" if p.suffix.lower() == ".png" else "image/webp" if p.suffix.lower() == ".webp" else "image/jpeg"
    return mime, base64.b64encode(p.read_bytes()).decode("ascii")


def _gemini(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    key = _env("GEMINI_API_KEY")
    if not key:
        return {"ai": "skipped", "issues": []}
    model = _env("GEMINI_MODEL") or "gemini-2.0-flash"
    parts: list[dict[str, Any]] = [{"text": system + "\n\nINPUT:\n" + json.dumps(payload, ensure_ascii=False)}]
    img = _image_part(image_path)
    if img:
        parts.append({"inline_data": {"mime_type": img[0], "data": img[1]}})
    body = {"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    r = httpx.post(url, json=body, timeout=90)
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    data = _parse_json(text)
    data["ai"] = "ok"; data["provider"] = "gemini"
    return data


def _groq(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    key = _env("GROQ_API_KEY")
    if not key:
        return {"ai": "skipped", "issues": []}
    model = _env("GROQ_MODEL") or "llama-3.3-70b-versatile"
    content: Any = json.dumps(payload, ensure_ascii=False)
    if image_path:
        img = _image_part(image_path)
        if img:
            content = [{"type":"text","text":json.dumps(payload, ensure_ascii=False)}, {"type":"image_url","image_url":{"url":f"data:{img[0]};base64,{img[1]}"}}]
    body = {"model": model, "messages": [{"role":"system","content":system},{"role":"user","content":content}], "temperature":0.1, "response_format":{"type":"json_object"}}
    r = httpx.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body, timeout=90)
    r.raise_for_status()
    data = _parse_json(r.json()["choices"][0]["message"]["content"])
    data["ai"] = "ok"; data["provider"] = "groq"
    return data


def _openrouter(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    key = _env("OPENROUTER_API_KEY")
    if not key:
        return {"ai": "skipped", "issues": []}
    model = _env("OPENROUTER_MODEL") or "meta-llama/llama-3.3-70b-instruct:free"
    content: Any = json.dumps(payload, ensure_ascii=False)
    if image_path:
        img = _image_part(image_path)
        if img:
            content = [{"type":"text","text":json.dumps(payload, ensure_ascii=False)}, {"type":"image_url","image_url":{"url":f"data:{img[0]};base64,{img[1]}"}}]
    body = {"model": model, "messages": [{"role":"system","content":system},{"role":"user","content":content}], "temperature":0.1}
    headers = {"Authorization": f"Bearer {key}", "HTTP-Referer": "http://localhost", "X-Title": "Muraqib"}
    r = httpx.post("https://openrouter.ai/api/v1/chat/completions", headers=headers, json=body, timeout=90)
    r.raise_for_status()
    data = _parse_json(r.json()["choices"][0]["message"]["content"])
    data["ai"] = "ok"; data["provider"] = "openrouter"
    return data


def _openai(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    key = _env("OPENAI_API_KEY")
    if not key:
        return {"ai": "skipped", "issues": []}
    model = _env("OPENAI_MODEL") or "gpt-4o-mini"
    content: Any = json.dumps(payload, ensure_ascii=False)
    if image_path:
        img = _image_part(image_path)
        if img:
            content = [{"type":"text","text":json.dumps(payload, ensure_ascii=False)}, {"type":"image_url","image_url":{"url":f"data:{img[0]};base64,{img[1]}"}}]
    body = {"model": model, "messages": [{"role":"system","content":system},{"role":"user","content":content}], "temperature":0.1, "response_format":{"type":"json_object"}}
    r = httpx.post("https://api.openai.com/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body, timeout=90)
    r.raise_for_status()
    data = _parse_json(r.json()["choices"][0]["message"]["content"])
    data["ai"] = "ok"; data["provider"] = "openai"
    return data


def _anthropic(system: str, payload: dict[str, Any], image_path: str | None = None) -> dict[str, Any]:
    key = _env("ANTHROPIC_API_KEY")
    if not key:
        return {"ai": "skipped", "issues": []}
    model = _env("ANTHROPIC_MODEL") or "claude-3-5-haiku-latest"
    content: list[dict[str, Any]] = [{"type":"text","text":json.dumps(payload, ensure_ascii=False)}]
    if image_path:
        img = _image_part(image_path)
        if img:
            content.append({"type":"image","source":{"type":"base64","media_type":img[0],"data":img[1]}})
    body = {"model": model, "max_tokens": 1000, "system": system, "messages":[{"role":"user","content":content}]}
    r = httpx.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": key, "anthropic-version":"2023-06-01", "content-type":"application/json"}, json=body, timeout=90)
    r.raise_for_status()
    data = _parse_json(r.json()["content"][0]["text"])
    data["ai"] = "ok"; data["provider"] = "anthropic"
    return data


# ---------- search / price ----------

def search_market(query: str) -> dict[str, Any]:
    errors = []
    has_key = bool(_env("SERPER_API_KEY") or _env("TAVILY_API_KEY"))
    for fn in (_serper_search, _tavily_search):
        try:
            res = fn(query)
            if res.get("provider") == "none":
                continue
            if res.get("items"):
                return res
            if res.get("provider") not in ("none", "error"):
                errors.append(f"{res.get('provider')}:0")
                continue
        except Exception as e:
            errors.append(str(e))
    # DDGS fallback only when no paid key configured? skip by default because it's slow/unreliable at scale.
    if not has_key:
        if errors:
            return {"provider": "error", "items": [], "error": " | ".join(errors[:3])}
        return {"provider": "none", "items": []}
    try:
        res = _ddgs_search(query)
        if res.get("items") or res.get("provider") != "none":
            return res
    except Exception as e:
        errors.append(str(e))
    if errors:
        return {"provider": "error", "items": [], "error": " | ".join(errors[:3])}
    return {"provider": "none", "items": []}


def _extract_price_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .utils import parse_price
    out = []
    for it in items:
        title = it.get("title") or ""
        link = it.get("link") or it.get("url") or ""
        snippet = it.get("snippet") or it.get("content") or ""
        blob = " ".join([title, snippet])
        prices = []
        for m in re.finditer(r"(?:EGP|LE|ج\.م|جم)?\s*([0-9]{2,6}(?:\.[0-9]{1,2})?)", blob, re.I):
            v = parse_price(m.group(1))
            if v and 20 <= v <= 200000:
                prices.append(v)
        if prices:
            out.append({"title": title, "link": link, "price": min(prices), "all": prices[:4]})
    return out[:8]


def _serper_search(query: str) -> dict[str, Any]:
    key = _env("SERPER_API_KEY")
    if not key:
        return {"provider": "none", "items": []}
    r = httpx.post("https://google.serper.dev/search", headers={"X-API-KEY": key, "Content-Type":"application/json"}, json={"q": query, "gl":"eg","hl":"en","num":10}, timeout=30)
    r.raise_for_status()
    return {"provider":"serper", "items": _extract_price_items(r.json().get("organic", []))}


def _tavily_search(query: str) -> dict[str, Any]:
    key = _env("TAVILY_API_KEY")
    if not key:
        return {"provider": "none", "items": []}
    r = httpx.post("https://api.tavily.com/search", json={"api_key": key, "query": query, "search_depth":"basic", "max_results":10, "include_answer":False}, timeout=30)
    r.raise_for_status()
    items = []
    for it in r.json().get("results", []):
        items.append({"title": it.get("title"), "link": it.get("url"), "snippet": it.get("content")})
    return {"provider":"tavily", "items": _extract_price_items(items)}


def _ddgs_search(query: str) -> dict[str, Any]:
    try:
        from ddgs import DDGS  # type: ignore
    except Exception:
        try:
            from duckduckgo_search import DDGS  # type: ignore
        except Exception:
            return {"provider":"none","items":[]}
    items = []
    with DDGS() as ddgs:
        for it in ddgs.text(query, max_results=10):
            items.append({"title": it.get("title"), "link": it.get("href") or it.get("link"), "snippet": it.get("body")})
    return {"provider":"ddgs", "items": _extract_price_items(items)}

def search_images(query: str, limit: int = 5) -> dict[str, Any]:
    errors = []
    # DDGS image search is slow/unreliable at scale; use paid provider when configured.
    for fn in (_serper_images,):
        try:
            res = fn(query, limit=limit)
            if res.get("provider") == "none":
                continue
            if res.get("items"):
                return res
            errors.append(f"{res.get('provider')}:0")
        except Exception as e:
            errors.append(str(e))
    if errors:
        return {"provider": "error", "items": [], "error": " | ".join(errors[:3])}
    return {"provider": "none", "items": []}


def _serper_images(query: str, limit: int = 5) -> dict[str, Any]:
    key = _env("SERPER_API_KEY")
    if not key:
        return {"provider": "none", "items": []}
    r = httpx.post(
        "https://google.serper.dev/images",
        headers={"X-API-KEY": key, "Content-Type": "application/json"},
        json={"q": query, "gl": "eg", "hl": "en", "num": limit},
        timeout=30,
    )
    r.raise_for_status()
    items = []
    for it in r.json().get("images", [])[:limit]:
        items.append({
            "title": it.get("title"),
            "link": it.get("link"),
            "source": it.get("source"),
            "imageUrl": it.get("imageUrl"),
            "thumbnailUrl": it.get("thumbnailUrl"),
        })
    return {"provider": "serper-images", "items": items}


def _ddgs_images(query: str, limit: int = 5) -> dict[str, Any]:
    try:
        from ddgs import DDGS  # type: ignore
    except Exception:
        try:
            from duckduckgo_search import DDGS  # type: ignore
        except Exception:
            return {"provider": "none", "items": []}
    items = []
    with DDGS() as ddgs:
        for it in ddgs.images(query, max_results=limit):
            items.append({
                "title": it.get("title"),
                "link": it.get("source") or it.get("url"),
                "source": it.get("source"),
                "imageUrl": it.get("image"),
                "thumbnailUrl": it.get("thumbnail"),
            })
    return {"provider": "ddgs-images", "items": items[:limit]}
