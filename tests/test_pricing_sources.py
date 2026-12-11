"""Price sources: Google Shopping parsing, key redaction, and source order. No network."""
import asyncio

import pytest


@pytest.fixture(autouse=True)
def _search_cap(monkeypatch):
    """Tests must not depend on the developer's .env (which may set the cap to 0 to save credits)."""
    monkeypatch.setenv("SERPAPI_MAX_SEARCHES", "90")

import pipeline.pricing as pricing
from pipeline import http as http_mod
from pipeline.pricing.google_shopping import GoogleShoppingClient, is_used

SERP = {"shopping_results": [
    {"title": "Never Let Me Go - Kazuo Ishiguro (Paperback)", "price": "$14.99", "extracted_price": 14.99, "product_link": "https://shop/a", "source": "Bookshop"},
    {"title": "Never Let Me Go", "price": "$12.50", "extracted_price": 12.5, "product_link": "https://shop/b", "source": "Target"},
    {"title": "Never Let Me Go - Used, Very Good", "price": "$5.10", "extracted_price": 5.1, "product_link": "https://shop/c", "source": "ThriftBooks"},
    {"title": "Never Let Me Go", "price": "$4.00", "extracted_price": 4.0, "second_hand_condition": "pre-owned", "product_link": "https://shop/d"},
    {"title": "Never Let Me Go (UK import)", "price": "£9.99", "extracted_price": 9.99, "product_link": "https://shop/e"},
]}


def fake_get_json(data):
    async def _get(client, url, params=None, headers=None, cache=True, metrics=None, service="http"):
        if metrics:
            metrics.add_http(service)
        return data, http_mod.redact(f"{url}?q={params['q']}&api_key={params['api_key']}"), "2026-12-09T12:00:00+00:00"
    return _get


def test_google_shopping_splits_new_and_used_and_guards_currency(monkeypatch):
    import pipeline.pricing.google_shopping as gs
    monkeypatch.setattr(gs, "get_json", fake_get_json(SERP))
    c = GoogleShoppingClient("SECRETKEY", None)
    new = asyncio.run(c.search("US", query="Never Let Me Go Kazuo Ishiguro", condition="NEW", category="267"))
    used = asyncio.run(c.search("US", query="Never Let Me Go Kazuo Ishiguro", condition="USED", category="267"))
    assert sorted(l["price"] for l in new["listings"]) == [12.5, 14.99]  # the £ offer is dropped from a USD search
    assert sorted(l["price"] for l in used["listings"]) == [4.0, 5.1]
    assert new["currency"] == "USD" and "SECRETKEY" not in new["url"]
    assert new["human_url"].startswith("https://www.google.com/search?tbm=shop")


def test_is_used():
    assert is_used({"second_hand_condition": "used"})
    assert is_used({"title": "Dune (Pre-Owned)"})
    assert not is_used({"title": "Dune, Penguin Classics, new"})


def test_redact_hides_keys_in_urls():
    u = http_mod.redact("https://serpapi.com/search.json?q=dune&api_key=abc123&gl=us")
    assert "abc123" not in u and "REDACTED" in u and "q=dune" in u
    assert http_mod.redact("https://openlibrary.org/search.json?q=dune") == "https://openlibrary.org/search.json?q=dune"


class FakeSource:
    def __init__(self, name, prices):
        self.name, self.prices, self.calls, self.enabled = name, prices, 0, True

    async def search(self, country, query="", gtin="", condition="NEW", category=None):
        self.calls += 1
        return {"listings": [{"title": query, "price": p, "url": "u"} for p in self.prices], "url": "", "human_url": f"https://{self.name}",
                "retrieved_at": "t", "currency": "USD", "marketplace": self.name}


def test_second_source_used_only_when_first_finds_nothing():
    empty, google = FakeSource("eBay EBAY_US", []), FakeSource("Google Shopping US", [10, 12, 14])
    agg = asyncio.run(pricing._lookup([empty, google], None, "US", "USD", query="Dune Herbert", gtin="", condition="NEW",
                                      category="267", expect="Dune", metrics=None))
    assert agg["median"] == 12 and agg["source"].startswith("Google Shopping US") and agg["url"] == "https://Google Shopping US"
    ebay_hit, google2 = FakeSource("eBay EBAY_US", [8, 9, 10]), FakeSource("Google Shopping US", [50])
    agg = asyncio.run(pricing._lookup([ebay_hit, google2], None, "US", "USD", query="Dune Herbert", gtin="", condition="NEW",
                                      category="267", expect="Dune", metrics=None))
    assert agg["median"] == 9 and google2.calls == 0
