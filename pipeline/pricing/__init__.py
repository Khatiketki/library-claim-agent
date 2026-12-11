"""Stage 6: pricing. Books get two figures (new replacement, used market value); items get a replacement range.

Sources, in order (each only if its keys are set): eBay Browse API, then Google Shopping via SerpApi.
For each figure and each source:
  1. policyholder's local market (country setting), in local currency
  2. US market, converted at the ECB rate -> converted=true
  3. nothing found in any source -> amount left empty, line excluded from totals and sent to review

Never priced automatically: lines flagged by rules.py (rare/signed/old/over threshold, art). For those the
amounts stay empty; a price seen during lookup is kept only as a note for the appraiser.
"""
from __future__ import annotations

import asyncio
import re
import statistics

import httpx

from app.config import settings

from .ebay import BOOKS_CATEGORY, MARKETPLACES, EbayClient, clean, percentile
from .fx import rate
from .google_shopping import GoogleShoppingClient

FALLBACK_COUNTRY = "US"


def short_titles(title: str) -> list[str]:
    """Shorter forms of a catalogue title that sellers actually use, longest first. Catalogue titles carry
    subtitles and series prefixes ("Fear Street Novel - The Dead Boyfriend", "A Girl Named Rosa: The True Story
    of Rosa Parks"), which no listing title contains in full, so the strict title check rejects every listing."""
    if re.search(r"\b(vol|volume|book|part|no)\.?\s*\d|,\s*\d+\s*$|#\s*\d", title, re.I):
        return []  # a numbered volume: the short form ("Bleach") would price another volume
    out = []
    main = re.split(r"\s*[:(\[]", title)[0].strip()
    if main and main != title:
        out.append(main)
    if " - " in main:
        out.append(main.split(" - ")[-1].strip())
    # one word ("Batman", "Wings") is a franchise or many books, not this one
    return [s for s in dict.fromkeys(out) if len(s) >= 4 and len(s.split()) >= 2]


def surname(authors: str) -> str:
    first = (authors or "").split(",")[0].strip()
    return first.split()[-1] if first else ""
MIN_LISTINGS = 1


def providers(http, metrics) -> list:
    """Price sources whose keys are configured, in priority order."""
    cfg = settings()
    found = [EbayClient(cfg.ebay_client_id, cfg.ebay_client_secret, http, metrics),
             GoogleShoppingClient(cfg.serpapi_key, http, metrics)]
    return [p for p in found if p.enabled]


NO_SOURCE = "no price source configured (set EBAY_CLIENT_ID/EBAY_CLIENT_SECRET or SERPAPI_KEY): prices left empty"


async def _lookup(sources: list, http, country: str, currency: str, *, query: str, gtin: str, condition: str,
                  category: str | None, expect: str, metrics) -> dict | None:
    for src in sources:
        agg = await _lookup_one(src, http, country, currency, query=query, gtin=gtin, condition=condition,
                                category=category, expect=expect, metrics=metrics)
        if agg:
            return agg
    return None


async def _lookup_one(ebay, http, country: str, currency: str, *, query: str, gtin: str, condition: str,
                      category: str | None, expect: str, metrics) -> dict | None:
    """Search local market, then fallback market with conversion. Returns aggregate or None."""
    tried = [country] + ([FALLBACK_COUNTRY] if country.upper() != FALLBACK_COUNTRY else [])
    for c in tried:
        # search by ISBN first when we have one, then by keywords
        attempts = ([{"gtin": gtin, "query": ""}] if gtin else []) + ([{"gtin": "", "query": query}] if query else [])
        for a in attempts:
            res = await ebay.search(c, query=a["query"], gtin=a["gtin"], condition=condition, category=category)
            # always check the title: Google Shopping treats an ISBN as a keyword, not an exact filter
            listings = clean(res["listings"], expect_title=expect)
            if len(listings) < MIN_LISTINGS:
                continue
            prices = [l["price"] for l in listings]
            agg = {
                "median": statistics.median(prices), "p25": percentile(prices, 0.25), "p75": percentile(prices, 0.75),
                "n": len(prices), "currency": res["currency"], "source": f"{res['marketplace']} {condition.lower()} listings"
                + (" (ISBN match)" if a["gtin"] else " (keyword match)"),
                "url": res["human_url"], "api_url": res["url"], "retrieved_at": res["retrieved_at"],
                "evidence": [l["url"] for l in listings[:5]], "converted": False,
            }
            if res["currency"] != currency:
                fx = await rate(http, res["currency"], currency, metrics)
                if not fx:
                    return None
                for k in ("median", "p25", "p75"):
                    agg[k] = agg[k] * fx["rate"]
                agg.update(converted=True, fx_rate=fx["rate"], fx_source=f"ECB via Frankfurter {fx['date']}",
                           original_currency=res["currency"])
            return agg
    return None


async def price_books(lines: list[dict], country: str, currency: str, ebay_id: str, ebay_secret: str, metrics,
                      concurrency: int = 6) -> dict:
    """lines: [{"id", "title", "author", "isbn"}] for identified books only. Returns id -> {replacement, used}."""
    out: dict[str, dict] = {}
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(timeout=20) as http:
        sources = providers(http, metrics)
        if not sources:
            return {"_error": NO_SOURCE}

        async def one(b):
            q = f"{b['title']} {b.get('author', '')}".strip()
            tries = [(q, b["title"])] + [(f"{s} {surname(b.get('author', ''))}".strip(), s) for s in short_titles(b["title"])]

            async def first(condition):
                for i, (query, expect) in enumerate(tries):
                    agg = await _lookup(sources, http, country, currency, query=query, gtin=b.get("isbn", "") if i == 0 else "",
                                        condition=condition, category=BOOKS_CATEGORY, expect=expect, metrics=metrics)
                    if agg:
                        if i:
                            agg["source"] += f" (short title '{expect}')"
                        return agg
                return None

            async with sem:
                # one after the other, not in parallel: Google Shopping returns new and used offers in the same
                # search, so the USED lookup is served from the cache the NEW lookup just wrote (1 credit, not 2)
                new = await first("NEW")
                used = await first("USED")
            note = ""
            if new and used and used["median"] > new["median"] and used["n"] < 3:
                # a used price above new from one or two listings is a collectable or a mislisting, not market value
                note = (f"used listings ({used['n']}) priced {used['median']:.2f}, above the new price "
                        f"{new['median']:.2f}; discarded")
                used = None
            out[b["id"]] = {"replacement": new, "used": used, **({"used_note": note} if note else {})}

        await asyncio.gather(*(one(b) for b in lines))
    return out


async def price_items(lines: list[dict], country: str, currency: str, ebay_id: str, ebay_secret: str, metrics) -> dict:
    """lines: [{"id", "query", "expect"}]. Returns id -> aggregate or None."""
    out: dict[str, dict | None] = {}
    async with httpx.AsyncClient(timeout=20) as http:
        sources = providers(http, metrics)
        if not sources:
            return {"_error": NO_SOURCE}
        for it in lines:
            out[it["id"]] = await _lookup(sources, http, country, currency, query=it["query"], gtin="", condition="NEW",
                                          category=None, expect=it.get("expect", ""), metrics=metrics)
    return out


__all__ = ["price_books", "price_items", "MARKETPLACES"]
