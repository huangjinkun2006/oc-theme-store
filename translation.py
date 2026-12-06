#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Theme-copy translation backed by an OpenAI-compatible chat endpoint.

Configuration (injected by systemd from /etc/oc-theme-store/admin.env):
    STORE_TRANSLATE_BASE_URL   default http://127.0.0.1:3425/v1
    STORE_TRANSLATE_API_KEY    required; never written to the repo or logs
    STORE_TRANSLATE_MODEL      default workbuddy/hy4flash-free

Translations are cached on disk by (target language, text hash), so a phrase is
only sent to the model once. Any failure returns the original strings: a
translation outage must never break the storefront.
"""

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib import request as url_request

LANG_NAMES = {"en": "English", "ja": "Japanese", "ko": "Korean"}
_CACHE_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()
_RATE = {}


def _cache_file() -> Path:
    root = Path(os.environ.get("STORE_DATA", Path(__file__).resolve().parent / "store_data"))
    return root / "translations.json"


def _load_cache() -> dict:
    try:
        data = json.loads(_cache_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_cache(cache: dict) -> None:
    path = _cache_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _key(text: str, target: str) -> str:
    return target + ":" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def configured() -> bool:
    return bool(os.environ.get("STORE_TRANSLATE_API_KEY", "").strip())


def model_name() -> str:
    return os.environ.get("STORE_TRANSLATE_MODEL", "workbuddy/hy4flash-free").strip()


def allow_request(ip: str, limit: int = 30, window: int = 300) -> bool:
    """Tiny in-process throttle; enough to stop a runaway tab, not a DDoS."""
    now = time.time()
    with _RATE_LOCK:
        bucket = _RATE.get(ip)
        if not bucket or now - bucket[0] > window:
            _RATE[ip] = (now, 1)
            return True
        if bucket[1] >= limit:
            return False
        _RATE[ip] = (bucket[0], bucket[1] + 1)
        return True


def _parse_numbered(text: str, count: int) -> list:
    found = {}
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(\d+)\s*[.、:：)]\s*(.*)$", line)
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < count:
                found[idx] = m.group(2).strip()
    return [found.get(i, "") for i in range(count)]


def translate(texts: list, target: str) -> list:
    """Translate a batch of Chinese strings. Returns originals on any failure."""
    if target not in LANG_NAMES or not texts:
        return list(texts)
    cache = _load_cache()
    result = [None] * len(texts)
    pending = []
    for i, text in enumerate(texts):
        text = str(text)
        cached = cache.get(_key(text, target))
        if isinstance(cached, str):
            result[i] = cached
        else:
            pending.append((i, text))

    if not pending:
        return result

    api_key = os.environ.get("STORE_TRANSLATE_API_KEY", "").strip()
    base = os.environ.get("STORE_TRANSLATE_BASE_URL", "http://127.0.0.1:3425/v1").rstrip("/")
    if not api_key:
        return list(texts)

    lines = "\n".join("%d. %s" % (i + 1, t) for i, (_, t) in enumerate(pending))
    prompt = (
        "Translate the following Chinese OpenCore theme descriptions into %s. "
        "Keep proper nouns, file names and version numbers unchanged. "
        "Output only the translations, one per line, each prefixed with its number "
        "and a dot, e.g. '1. Aurora theme'. Do not add explanations.\n\n%s"
        % (LANG_NAMES[target], lines)
    )
    payload = json.dumps({
        "model": model_name(),
        "messages": [
            {"role": "system", "content": "You are a precise technical translator."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": min(8000, 600 * len(pending) + 2000),
    }).encode("utf-8")
    req = url_request.Request(
        base + "/chat/completions", data=payload,
        headers={"Authorization": "Bearer " + api_key,
                 "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with url_request.urlopen(req, timeout=60) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        content = raw["choices"][0]["message"]["content"]
        parsed = _parse_numbered(content, len(pending))
        with _CACHE_LOCK:
            cache = _load_cache()
            for (idx, text), value in zip(pending, parsed):
                if value:
                    result[idx] = value
                    cache[_key(text, target)] = value
                else:
                    result[idx] = text
            _save_cache(cache)
    except Exception:
        # Never leak the API key or upstream body into logs/response.
        return list(texts)

    return [r if isinstance(r, str) and r else str(t) for r, t in zip(result, texts)]
