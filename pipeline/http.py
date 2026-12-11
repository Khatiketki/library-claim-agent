"""Small cached HTTP helper. Every external lookup goes through here so it is logged, cached on disk
(re-runs are free and reproducible) and stamped with a retrieval time."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import SWEEPS_DIR

CACHE_DIR = SWEEPS_DIR / "_http_cache"


SECRET_PARAMS = {"key", "api_key", "apikey", "token"}


def redact(url: str) -> str:
    """Remove credentials from a URL before it is stored, logged or shown (SerpApi and Google Books take keys
    in the query string). The cache key still hashes the full URL."""
    u = httpx.URL(url)
    if not any(k in SECRET_PARAMS for k in u.params.keys()):
        return url
    return str(u.copy_with(params=[(k, "REDACTED" if k in SECRET_PARAMS else v) for k, v in u.params.multi_items()]))


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


async def get_json(client: httpx.AsyncClient, url: str, params: dict | None = None, headers: dict | None = None,
                   cache: bool = True, metrics=None, service: str = "http") -> tuple[dict | None, str, str]:
    """Returns (json or None, final_url, retrieved_at)."""
    req = client.build_request("GET", url, params=params, headers=headers)
    # headers that change the answer (eBay's marketplace id picks the country) must be part of the key, or a UK
    # search is served the cached US response; credentials are left out so a rotated key keeps its cache
    vary = sorted((k.lower(), v) for k, v in (headers or {}).items()
                  if k.lower() not in ("authorization", "x-goog-api-key", "api-key"))
    key = hashlib.sha1((str(req.url) + (repr(vary) if vary else "")).encode()).hexdigest()
    final_url = redact(str(req.url))
    path = CACHE_DIR / f"{key}.json"
    if cache and path.exists():
        c = json.loads(path.read_text(encoding="utf-8"))
        return c["data"], final_url, c["retrieved_at"]
    try:
        resp = await client.send(req)
        if metrics:
            metrics.add_http(service)
        if resp.status_code != 200:
            return None, final_url, now_iso()
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None, final_url, now_iso()
    retrieved = now_iso()
    if cache:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"data": data, "retrieved_at": retrieved, "url": final_url}), encoding="utf-8")
    return data, final_url, retrieved
