"""Free headless-browser HTML fetching fallback (Playwright + local Chrome/Edge).

Used when direct HTTP and the reader proxy cannot reach a JS-heavy or blocked
page (for example Noon product pages). Playwright is optional: if it is not
installed or disabled, callers simply get an error and keep their existing
fallbacks.

Settings (all optional, read lazily from the environment):
  LINK_PLAYWRIGHT=1                set 0/off to disable
  LINK_PLAYWRIGHT_CHANNEL=auto     auto | chrome | msedge | chromium | <channel>
  LINK_PLAYWRIGHT_TIMEOUT_MS=25000 navigation timeout
  LINK_PLAYWRIGHT_CONCURRENCY=2    max browser sessions at once
  LINK_PLAYWRIGHT_SETTLE_MS=700    wait after DOMContentLoaded for hydrated prices
  LINK_PLAYWRIGHT_HEADLESS=1       set 0 to show the browser window
  LINK_PLAYWRIGHT_EXECUTABLE=      explicit browser executable path
"""
from __future__ import annotations

import os
import threading
from typing import Any

_sem_lock = threading.Lock()
_sem: threading.BoundedSemaphore | None = None
_sem_size = 0

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def enabled() -> bool:
    raw = (os.environ.get("LINK_PLAYWRIGHT", "1") or "").strip().lower()
    return raw not in ("0", "off", "false", "no", "none", "disabled")


def _timeout_ms() -> int:
    try:
        return max(3000, int(float(os.environ.get("LINK_PLAYWRIGHT_TIMEOUT_MS", "25000"))))
    except Exception:
        return 25000


def _concurrency() -> int:
    try:
        return max(1, min(8, int(float(os.environ.get("LINK_PLAYWRIGHT_CONCURRENCY", "2")))))
    except Exception:
        return 2


def _settle_ms() -> int:
    # Short wait after DOMContentLoaded so client-side frameworks can hydrate
    # and paint prices fetched from their API.
    try:
        return max(0, min(10000, int(float(os.environ.get("LINK_PLAYWRIGHT_SETTLE_MS", "700")))))
    except Exception:
        return 700


def _get_semaphore() -> threading.BoundedSemaphore:
    global _sem, _sem_size
    want = _concurrency()
    with _sem_lock:
        if _sem is None or _sem_size != want:
            _sem = threading.BoundedSemaphore(want)
            _sem_size = want
        return _sem


def _channels() -> list[str | None]:
    raw = (os.environ.get("LINK_PLAYWRIGHT_CHANNEL", "auto") or "auto").strip().lower()
    if raw in ("auto", ""):
        # Prefer an already-installed desktop browser (no extra download).
        return ["chrome", "msedge", None]
    if raw in ("chromium", "bundled", "playwright"):
        return [None]
    return [raw]


def _should_block(resource_type: str) -> bool:
    return resource_type in ("image", "media", "font")


def _fetch_page(url: str, timeout_ms: int | None = None, *, want_html: bool = True) -> tuple[str, dict[str, Any]]:
    info: dict[str, Any] = {
        "error": None,
        "status": None,
        "channel": None,
        "blocked_resources": 0,
    }
    if not url:
        info["error"] = "missing_url"
        return "", info
    if not enabled():
        info["error"] = "disabled"
        return "", info
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # optional dependency
        info["error"] = f"not_installed:{type(e).__name__}"
        return "", info

    timeout = int(timeout_ms or _timeout_ms())
    executable = (os.environ.get("LINK_PLAYWRIGHT_EXECUTABLE") or "").strip()
    headless_raw = (os.environ.get("LINK_PLAYWRIGHT_HEADLESS", "1") or "1").strip().lower()
    headless = headless_raw not in ("0", "false", "no", "off")
    last_error = "playwright_failed"
    sem = _get_semaphore()
    with sem:
        try:
            with sync_playwright() as p:
                for chan in _channels():
                    browser = None
                    try:
                        launch_kwargs: dict[str, Any] = {
                            "headless": headless,
                            "args": [
                                "--disable-blink-features=AutomationControlled",
                                "--disable-dev-shm-usage",
                            ],
                        }
                        if executable:
                            launch_kwargs["executable_path"] = executable
                        elif chan:
                            launch_kwargs["channel"] = chan
                        browser = p.chromium.launch(**launch_kwargs)
                        context = browser.new_context(
                            locale="ar-EG",
                            user_agent=_USER_AGENT,
                            viewport={"width": 1366, "height": 900},
                        )
                        page = context.new_page()
                        blocked = {"n": 0}

                        def _route(route: Any, request: Any) -> None:
                            try:
                                if _should_block(request.resource_type):
                                    blocked["n"] += 1
                                    route.abort()
                                else:
                                    route.continue_()
                            except Exception:
                                pass

                        page.route("**/*", _route)
                        resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout)
                        if want_html:
                            settle = _settle_ms()
                            if settle:
                                try:
                                    page.wait_for_timeout(settle)
                                except Exception:
                                    pass
                            out = page.content() or ""
                        else:
                            # Raw response body (e.g. Shopify products.json) instead of
                            # the browser's JSON-viewer HTML wrapper.
                            try:
                                out = resp.text() if resp is not None else (page.content() or "")
                            except Exception:
                                out = page.content() or ""
                        info["blocked_resources"] = blocked["n"]
                        info["status"] = getattr(resp, "status", None) if resp is not None else None
                        info["channel"] = chan or "chromium"
                        info["error"] = None
                        return out, info
                    except Exception as e:
                        last_error = type(e).__name__
                        msg = str(e)
                        # A missing browser/channel is retryable with the next candidate;
                        # a navigation timeout/failure would repeat with every browser.
                        launch_failed = (
                            "Executable doesn't exist" in msg
                            or "channel" in msg.lower()
                            or "browserType.launch" in msg
                        )
                        if not launch_failed:
                            break
                    finally:
                        if browser is not None:
                            try:
                                browser.close()
                            except Exception:
                                pass
        except Exception as e:
            last_error = type(e).__name__
    info["error"] = last_error
    return "", info


def fetch_html(url: str, timeout_ms: int | None = None) -> tuple[str, dict[str, Any]]:
    """Render ``url`` in a headless browser and return ``(html, info)``.

    ``info`` contains ``error`` (str | None), ``status`` (HTTP status),
    ``channel`` (browser used) and ``blocked_resources`` (count).
    """
    return _fetch_page(url, timeout_ms, want_html=True)


def fetch_text(url: str, timeout_ms: int | None = None) -> tuple[str, dict[str, Any]]:
    """Fetch a non-HTML resource (JSON/text) through the local browser.

    Useful for API endpoints (e.g. Shopify ``products.json``) that reject plain
    HTTP clients with 429/403 but are still served to a real browser context.
    """
    return _fetch_page(url, timeout_ms, want_html=False)
