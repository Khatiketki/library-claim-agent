"""Latency per stage and model cost per sweep.

Token prices are USD per 1M tokens. They change; override them with env vars
(PRICE_<MODEL>_IN / PRICE_<MODEL>_OUT, model name upper-cased with - and . replaced by _).
No defaults are shipped: an unpriced model is listed under price_not_configured instead of costing $0.
"""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager

DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    # Fill from https://ai.google.dev/gemini-api/docs/pricing, or set PRICE_<MODEL>_IN / _OUT in .env.
    # A model with no price is reported as "price not configured", never as $0.
}


def _price(model: str) -> tuple[float, float] | None:
    key = model.upper().replace("-", "_").replace(".", "_")
    base = DEFAULT_PRICES.get(model)
    pin, pout = os.getenv(f"PRICE_{key}_IN"), os.getenv(f"PRICE_{key}_OUT")
    if pin is not None and pout is not None:
        return float(pin), float(pout)
    return base


class Metrics:
    """Thread-safe accumulator. One instance per sweep run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.stages: dict[str, float] = {}
        self.tokens: dict[str, dict[str, int]] = {}
        self.http_calls: dict[str, int] = {}

    @contextmanager
    def stage(self, name: str):
        start = time.perf_counter()
        try:
            yield
        finally:
            with self._lock:
                self.stages[name] = round(self.stages.get(name, 0) + time.perf_counter() - start, 2)

    def add_tokens(self, model: str, prompt: int | None, output: int | None) -> None:
        with self._lock:
            t = self.tokens.setdefault(model, {"in": 0, "out": 0, "calls": 0})
            t["in"] += prompt or 0
            t["out"] += output or 0
            t["calls"] += 1

    def add_http(self, service: str) -> None:
        with self._lock:
            self.http_calls[service] = self.http_calls.get(service, 0) + 1

    def cost_usd(self) -> dict:
        per_model, unpriced = {}, []
        for model, t in self.tokens.items():
            price = _price(model)
            if price is None:
                unpriced.append(model)
                continue
            per_model[model] = round(t["in"] / 1e6 * price[0] + t["out"] / 1e6 * price[1], 4)
        return {"per_model": per_model, "total": round(sum(per_model.values()), 4),
                "price_not_configured": unpriced}

    def to_dict(self) -> dict:
        return {
            "latency_s": dict(self.stages),
            "latency_total_s": round(sum(self.stages.values()), 2),
            "tokens": self.tokens,
            "http_calls": self.http_calls,
            "cost_usd": self.cost_usd(),
        }
