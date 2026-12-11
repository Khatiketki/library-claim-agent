"""Google Shopping results through SerpApi: a second live price source, used when eBay keys are missing.

Same contract as ebay.EbayClient.search(), so pricing/__init__.py treats both sources identically:
local country first, ISBN before keywords, then the same cleaning (no bundles, outliers dropped).

- condition="NEW"  -> offers without a second-hand marker (retailers selling new copies)
- condition="USED" -> offers Google marks as second-hand / pre-owned / used
Prices are Google's parsed `extracted_price`. An offer is kept only when its price string carries the
expected currency symbol, so a stray foreign-currency offer cannot slip into a local total.

Docs: https://serpapi.com/google-shopping-api . Each uncached search costs one SerpApi credit; repeated
searches are served from the on-disk HTTP cache, and SERPAPI_MAX_SEARCHES caps credits spent per run.
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote_plus

from ..http import get_json, now_iso

COUNTRIES = {  # country -> (gl, google_domain, currency, symbol)
    "US": ("us", "google.com", "USD", "$"),
    "GB": ("uk", "google.co.uk", "GBP", "£"),
    "UK": ("uk", "google.co.uk", "GBP", "£"),
    "DE": ("de", "google.de", "EUR", "€"),
    "CA": ("ca", "google.ca", "CAD", "$"),
    "AU": ("au", "google.com.au", "AUD", "$"),
    "IN": ("in", "google.co.in", "INR", "₹"),
}
USED_WORDS = re.compile(r"\b(used|pre-?owned|second[- ]hand|refurbished|very good|good condition|acceptable)\b", re.I)


def is_used(offer: dict) -> bool:
    if offer.get("second_hand_condition"):
        return True
    text = " ".join(str(offer.get(k, "")) for k in ("title", "condition")) + " " + " ".join(map(str, offer.get("extensions", []) or []))
    return bool(USED_WORDS.search(text))


class GoogleShoppingClient:
    def __init__(self, api_key: str, http, metrics=None):
        self.api_key, self.http, self.metrics = api_key, http, metrics
        self.max_searches = int(os.getenv("SERPAPI_MAX_SEARCHES", "90"))

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def _spent(self) -> int:
        return (self.metrics.http_calls.get("serpapi", 0) if self.metrics else 0)

    async def search(self, country: str, query: str = "", gtin: str = "", condition: str = "NEW",
                     category: str | None = None, limit: int = 40) -> dict:
        gl, domain, currency, symbol = COUNTRIES.get(country.upper(), (None, None, None, None))
        q = gtin or (f"{query} book" if category else query)
        human = f"https://www.{domain}/search?tbm=shop&q={quote_plus(q)}" if domain else ""
        empty = {"listings": [], "url": "", "human_url": human, "retrieved_at": now_iso(), "currency": currency,
                 "marketplace": f"Google Shopping {gl.upper() if gl else country}"}
        if not gl or not self.enabled or not q:
            return empty
        params = {"engine": "google_shopping", "q": q, "gl": gl, "hl": "en", "google_domain": domain,
                  "num": limit, "api_key": self.api_key}
        # Credit cap: only uncached requests count (get_json counts a call only when it goes to the network).
        if self._spent() >= self.max_searches:
            return {**empty, "note": f"SERPAPI_MAX_SEARCHES={self.max_searches} reached"}
        data, url, at = await get_json(self.http, "https://serpapi.com/search.json", params,
                                       metrics=self.metrics, service="serpapi")
        listings, seen = [], set()
        for o in (data or {}).get("shopping_results", []) + (data or {}).get("inline_shopping_results", []):
            # the same offer is often listed in both blocks; count it once
            sig = (o.get("title", "").lower(), o.get("extracted_price"), (o.get("source") or "").lower())
            if sig in seen:
                continue
            seen.add(sig)
            price = o.get("extracted_price")
            if price is None or symbol not in str(o.get("price", "")):
                continue
            if (condition == "USED") != is_used(o):
                continue
            listings.append({"title": o.get("title", ""), "price": float(price),
                             "url": o.get("product_link") or o.get("link") or human,
                             "condition": "used" if is_used(o) else "new", "seller": o.get("source", "")})
        return {**empty, "listings": listings, "url": url, "retrieved_at": at}
