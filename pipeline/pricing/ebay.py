"""eBay Browse API: live listings in the policyholder's own marketplace.

Used for: new-copy replacement cost of books, used-copy market value of books, and new replacement
ranges for non-book items. Every figure is an aggregate of real listings retrieved now, and keeps
the listing URLs as evidence. Nothing here comes from a model.

Docs: https://developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/search
"""
from __future__ import annotations

import base64
import re
import statistics
import time
from urllib.parse import quote_plus

import httpx
from rapidfuzz import fuzz

from ..http import get_json, now_iso

MARKETPLACES = {  # country -> (marketplace id, currency, public site for the human-readable search link)
    "US": ("EBAY_US", "USD", "https://www.ebay.com"),
    "GB": ("EBAY_GB", "GBP", "https://www.ebay.co.uk"),
    "UK": ("EBAY_GB", "GBP", "https://www.ebay.co.uk"),
    "DE": ("EBAY_DE", "EUR", "https://www.ebay.de"),
    "CA": ("EBAY_CA", "CAD", "https://www.ebay.ca"),
    "AU": ("EBAY_AU", "AUD", "https://www.ebay.com.au"),
}
BOOKS_CATEGORY = "267"
# Not a single copy of the book: multi-packs, sets, other formats. Found on real Google Shopping results
# ("25+ Copies Paperback", "2 Books Collection Set", "Audiobook by ...").
JUNK = re.compile(
    r"\b(lot|lots|set of|bundle|collection of|collection set|books? set|box(ed)? set|bulk|joblot|job lot|wholesale"
    r"|\d+\s*\+?\s*(copies|books|volumes|book set)|copies"
    r"|audio ?books?|audio ?cd|mp3|unabridged cd|ebook|e-book|kindle edition|digital edition)\b", re.I)


class EbayClient:
    def __init__(self, client_id: str, client_secret: str, http: httpx.AsyncClient, metrics=None):
        self.client_id, self.client_secret, self.http, self.metrics = client_id, client_secret, http, metrics
        self._token, self._exp = None, 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret)

    async def token(self) -> str | None:
        if self._token and time.time() < self._exp - 60:
            return self._token
        auth = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        r = await self.http.post(
            "https://api.ebay.com/identity/v1/oauth2/token",
            headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"},
        )
        if r.status_code != 200:
            return None
        j = r.json()
        self._token, self._exp = j["access_token"], time.time() + j.get("expires_in", 7200)
        return self._token

    async def search(self, country: str, query: str = "", gtin: str = "", condition: str = "NEW",
                     category: str | None = None, limit: int = 50) -> dict:
        """Returns {"listings": [...], "url": api url, "human_url": site search url, "retrieved_at", "currency"}."""
        mkt, currency, site = MARKETPLACES.get(country.upper(), (None, None, None))
        empty = {"listings": [], "url": "", "human_url": "", "retrieved_at": now_iso(), "currency": currency, "marketplace": f"eBay {mkt}"}
        if not mkt or not self.enabled:
            return empty
        tok = await self.token()
        if not tok:
            return empty
        params = {"limit": limit, "filter": f"conditions:{{{condition}}},buyingOptions:{{FIXED_PRICE}}"}
        if gtin:
            params["gtin"] = gtin
        if query:
            params["q"] = query
        if category:
            params["category_ids"] = category
        data, url, at = await get_json(
            self.http, "https://api.ebay.com/buy/browse/v1/item_summary/search", params,
            headers={"Authorization": f"Bearer {tok}", "X-EBAY-C-MARKETPLACE-ID": mkt},
            metrics=self.metrics, service="ebay",
        )
        cond_code = "1000" if condition == "NEW" else "3000"
        human = f"{site}/sch/i.html?_nkw={quote_plus(gtin or query)}&LH_ItemCondition={cond_code}&LH_BIN=1"
        listings = []
        for it in (data or {}).get("itemSummaries", []):
            p = it.get("price") or {}
            if p.get("currency") != currency:
                continue
            listings.append({"title": it.get("title", ""), "price": float(p["value"]), "url": it.get("itemWebUrl", ""),
                             "condition": it.get("condition", "")})
        return {"listings": listings, "url": url, "human_url": human, "retrieved_at": at, "currency": currency, "marketplace": f"eBay {mkt}"}


# Collectable copies. A book reaching pricing was NOT flagged rare (rules.py sends rare/signed copies to an
# appraiser first), so its value is that of an ordinary copy: these listings are a different product.
# Found on real UK results: 'Never Let Me Go' used median of GBP 540 from signed first editions.
COLLECTABLE = re.compile(r"\b(signed|autographed|inscribed|1st|first edition|first printing|first print|first impression|"
                         r"rare|collectible|collectable|limited edition|numbered|proof copy|advance reading copy|"
                         r"royal ?edition|leather[- ]?bound|special edition|obi|shrink[- ]?wrap(ped)?|"
                         r"promo cards?|bonus (cards?|illustration)|special cards?)\b", re.I)

# Multi-volume listings: "Vol.1-15", "Volume 1-4", "Series 1-29", "Volumes 1,2 & 3", "Full Set", "Complete Comic".
# Volume numbers are 1-3 digits, so "1943-1946" (years) and ISBNs are not ranges.
SET_OR_RANGE = re.compile(
    r"(?<!\d)\d{1,3}\s*(?:-|–|~|to)\s*\d{1,3}(?!\d)"
    r"|\b(?:vol(?:ume)?s?\.?)\s*\d{1,3}\s*(?:,|&|and)\s*\d{1,3}"
    r"|\b(?:full|complete)\s+(?:set|series|collection|comics?|manga)\b", re.I)

LANGUAGES = ("japanese", "korean", "chinese", "german", "french", "spanish", "italian", "portuguese", "thai",
             "vietnamese", "indonesian", "russian", "ukrainian", "polish", "turkish", "arabic")


def _other_language(listing_title: str, expect_title: str) -> bool:
    """A translated/foreign edition is not a replacement for the copy on the shelf."""
    lt, et = listing_title.lower(), expect_title.lower()
    if any(w in lt and w not in et for w in LANGUAGES):
        return True
    # non-Latin script (Cyrillic, Hangul, CJK, ...) in the listing but not in the expected title
    non_latin = lambda t: any(ord(c) > 0x024F and c.isalpha() for c in t)
    return non_latin(listing_title) and not non_latin(expect_title)


def _volumes(text: str) -> set[str]:
    toks = re.sub(r"[^0-9a-z]+", " ", text.lower()).split()
    return {str(int(t)) for t in toks if t.isdigit() and len(t) <= 3 and int(t) > 0}


def clean(listings: list[dict], expect_title: str = "", ordinary_copy: bool = True) -> list[dict]:
    """Drop bundles/lots, other formats, collectable copies (for an ordinary copy), other products, outliers."""
    keep = [l for l in listings if not JUNK.search(l["title"])]
    if ordinary_copy:
        keep = [l for l in keep if not COLLECTABLE.search(l["title"])]
    if expect_title:
        if not SET_OR_RANGE.search(expect_title):
            keep = [l for l in keep if not SET_OR_RANGE.search(l["title"])]
        keep = [l for l in keep if not _other_language(l["title"], expect_title)]
        keep = [l for l in keep if fuzz.partial_ratio(expect_title.lower(), l["title"].lower()) >= 75]
        vols = _volumes(expect_title)
        if vols:  # "Komi Can't Communicate 29": a Vol. 30 listing is another book
            keep = [l for l in keep if vols & _volumes(l["title"])]
    if len(keep) >= 3:
        med = statistics.median(l["price"] for l in keep)
        keep = [l for l in keep if med / 3 <= l["price"] <= med * 3]
    elif len(keep) == 2:
        lo, hi = sorted(keep, key=lambda l: l["price"])
        if hi["price"] > 3 * lo["price"]:  # $10.99 vs $167.50 for one paperback: the dear one is not an ordinary copy
            keep = [lo]
    return keep


def percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    if not s:
        raise ValueError("empty")
    k = (len(s) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)
