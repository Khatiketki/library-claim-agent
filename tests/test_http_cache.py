"""The HTTP cache must keep answers for different eBay marketplaces apart."""
import asyncio

import httpx

from pipeline import http as h


def test_cache_key_includes_marketplace_header(tmp_path, monkeypatch):
    monkeypatch.setattr(h, "CACHE_DIR", tmp_path)
    calls = []

    def handler(request):
        mkt = request.headers.get("X-EBAY-C-MARKETPLACE-ID")
        calls.append(mkt)
        return httpx.Response(200, json={"marketplace": mkt})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            url = "https://api.ebay.com/buy/browse/v1/item_summary/search"
            us, _, _ = await h.get_json(c, url, {"q": "x"}, headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_US", "Authorization": "a"})
            gb, _, _ = await h.get_json(c, url, {"q": "x"}, headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_GB", "Authorization": "a"})
            # same marketplace with a new token is still a cache hit
            us2, _, _ = await h.get_json(c, url, {"q": "x"}, headers={"X-EBAY-C-MARKETPLACE-ID": "EBAY_US", "Authorization": "b"})
            return us, gb, us2

    us, gb, us2 = asyncio.run(run())
    assert us["marketplace"] == "EBAY_US"
    assert gb["marketplace"] == "EBAY_GB"
    assert us2["marketplace"] == "EBAY_US"
    assert calls == ["EBAY_US", "EBAY_GB"]
