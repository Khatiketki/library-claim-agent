"""Currency conversion from the European Central Bank reference rates (via the Frankfurter API).
Used only when no local price exists; any converted figure is labelled converted=true with its rate."""
from __future__ import annotations

from ..http import get_json

ENDPOINTS = ["https://api.frankfurter.dev/v1/latest", "https://api.frankfurter.app/latest"]


async def rate(http, base: str, target: str, metrics=None) -> dict | None:
    if base == target:
        return {"rate": 1.0, "url": "", "retrieved_at": "", "date": ""}
    for ep in ENDPOINTS:
        data, url, at = await get_json(http, ep, {"base": base, "symbols": target}, metrics=metrics, service="fx")
        if data and target in (data.get("rates") or {}):
            return {"rate": float(data["rates"][target]), "url": url, "retrieved_at": at, "date": data.get("date", "")}
    return None
