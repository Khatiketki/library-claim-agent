"""Published book sizes from the catalogues (Open Library, then Google Books), for confidently identified books.

A spine in the video is only 20-30 px wide, so a measured thickness is easily 25-40% off (failure log 1d). For
a book the system is confident about, the catalogue's listed size of the work's editions is a better estimate.
Size = median over the editions that list `physical_dimensions` (the library's copy may be any of them).
Open Library lists sizes for few recent teen books, so Google Books (free key, 1,000 requests a day; only the
volume record carries `dimensions`) is the fallback. At most GB_MAX_LOOKUPS works per run stay under that quota.
Every request goes through the cached HTTP helper, so re-runs are offline."""
from __future__ import annotations

import asyncio
import re
import statistics

import httpx

from .http import get_json

OL = "https://openlibrary.org"
UA = {"User-Agent": "library-claim-agent/0.1 (catalogue sizes)"}
UNITS = {"centimeters": 1, "centimetres": 1, "cm": 1, "inches": 2.54, "inch": 2.54, "in": 2.54, "mm": 0.1}
CONFIDENT = 85  # identify score, same line as id_confidence 0.85
CONCURRENCY = 4
GB = "https://www.googleapis.com/books/v1/volumes"
GB_MAX_LOOKUPS = 400  # each is 1-2 requests; the free quota is 1,000 a day


def parse_dimensions(s: str) -> tuple[float, float] | None:
    """'21 x 14 x 3 centimeters' -> (height_cm, thickness_cm); None if not three sizes in a known unit or implausible."""
    if not s:
        return None
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]
    unit = next((v for k, v in UNITS.items() if re.search(r"\b" + k + r"\b", s.lower())), None)
    if unit is None or len(nums) < 3:
        return None
    thick, _, height = sorted(n * unit for n in nums[:3])
    if not (12 <= height <= 40 and 0.2 <= thick <= 10):
        return None
    return round(height, 1), round(thick, 1)


def _work_key(cand: dict) -> str | None:
    m = re.search(r"/works/(OL\d+W)", cand.get("url", "") or "")
    return m.group(1) if m else None


async def _work_for(client, cand: dict, metrics) -> str | None:
    key = _work_key(cand)
    if key:
        return key
    title = re.split(r"[:(]", cand.get("title", ""))[0].strip()
    author = (cand.get("authors") or [""])[0]
    data, _, _ = await get_json(client, f"{OL}/search.json",
                                {"title": title, "author": author, "fields": "key", "limit": 1},
                                metrics=metrics, service="open_library")
    docs = (data or {}).get("docs", [])
    return docs[0]["key"].rsplit("/", 1)[-1] if docs and docs[0].get("key") else None


async def lookup(client, cand: dict, metrics=None) -> dict | None:
    work = await _work_for(client, cand, metrics)
    if not work:
        return None
    data, _, _ = await get_json(client, f"{OL}/works/{work}/editions.json", {"limit": 50},
                                metrics=metrics, service="open_library")
    sizes = [d for e in (data or {}).get("entries", []) if (d := parse_dimensions(e.get("physical_dimensions", "")))]
    if not sizes:
        return None
    return {"height_cm": round(statistics.median(h for h, _ in sizes), 1),
            "thickness_cm": round(statistics.median(t for _, t in sizes), 1),
            "editions": len(sizes), "url": f"{OL}/works/{work}", "catalogue": "Open Library"}


def _gb_cm(v: str) -> float | None:
    m = re.match(r"\s*([\d.]+)\s*cm", v or "")
    return float(m.group(1)) if m else None


async def lookup_google(client, cand: dict, key: str, metrics=None) -> dict | None:
    vid = None
    m = re.search(r"[?&]id=([\w-]+)", cand.get("url", "") or "")
    if m and cand.get("source") == "Google Books":
        vid = m.group(1)
    else:
        title = re.split(r"[:(]", cand.get("title", ""))[0].strip()
        author = (cand.get("authors") or [""])[0]
        q = f'intitle:"{title}"' + (f' inauthor:"{author}"' if author else "")
        data, _, _ = await get_json(client, GB, {"q": q, "maxResults": 1, "key": key},
                                    metrics=metrics, service="google_books")
        items = (data or {}).get("items") or []
        vid = items[0]["id"] if items else None
    if not vid:
        return None
    data, _, _ = await get_json(client, f"{GB}/{vid}", {"key": key}, metrics=metrics, service="google_books")
    d = ((data or {}).get("volumeInfo") or {}).get("dimensions") or {}
    h, t = _gb_cm(d.get("height")), _gb_cm(d.get("thickness"))
    if not (h and t and 12 <= h <= 40 and 0.2 <= t <= 10):
        return None
    return {"height_cm": round(h, 1), "thickness_cm": round(t, 1), "editions": 1,
            "url": f"https://books.google.com/books?id={vid}", "catalogue": "Google Books"}


def confident(r: dict) -> bool:
    return r.get("status") == "identified" and r.get("score", 0) >= CONFIDENT and not r.get("low_confidence")


async def sizes_for(ident: dict, metrics=None, google_books_key: str = "") -> dict:
    """track id -> published size, for confidently identified books. Same work looked up once."""
    wanted = {tid: r["candidate"] for tid, r in ident.items() if confident(r)}
    by_key: dict[tuple, list[str]] = {}
    for tid, c in wanted.items():
        by_key.setdefault((c.get("title", ""), tuple(c.get("authors") or []), _work_key(c)), []).append(tid)
    sem = asyncio.Semaphore(CONCURRENCY)
    out: dict[str, dict] = {}
    gb_left = [GB_MAX_LOOKUPS]
    async with httpx.AsyncClient(timeout=20, headers=UA) as client:
        async def one(tids):
            async with sem:
                try:
                    res = await lookup(client, wanted[tids[0]], metrics)
                    if res is None and google_books_key and gb_left[0] > 0:
                        gb_left[0] -= 1
                        res = await lookup_google(client, wanted[tids[0]], google_books_key, metrics)
                except Exception:  # a failed lookup keeps the video measurement
                    res = None
            for tid in tids:
                if res:
                    out[tid] = res
        await asyncio.gather(*(one(t) for t in by_key.values()))
    return out


# ---- combining the catalogue with the video ----
# The catalogue can describe another edition (a 0.9 cm single comic issue for a thick library collection), and
# the video overstates thickness (failure log 1d). A catalogue size is used only when it roughly agrees with
# the video; the agreeing books then calibrate the video measurement of every other book.
HEIGHT_TOL = 0.25            # catalogue height within 25% of the video height
THICK_RATIO = (0.5, 2.5)     # video thickness / catalogue thickness (video runs about 1.35x thick)
MIN_CALIBRATION_BOOKS = 10
CALIBRATION_LIMITS = (0.7, 2.0)


def agrees(video: dict, cat: dict) -> bool:
    vh, vt = video.get("height_cm"), video.get("thickness_cm")
    if not vh or not vt:
        return False
    return (abs(vh - cat["height_cm"]) / cat["height_cm"] <= HEIGHT_TOL
            and THICK_RATIO[0] <= vt / cat["thickness_cm"] <= THICK_RATIO[1])


def calibration(pairs: list[tuple[dict, dict]]) -> dict:
    """Median video/catalogue ratio for height and thickness over agreeing books. A factor of 1.0 (no change)
    when there are too few books or the ratio is outside sane limits."""
    good = [(v, c) for v, c in pairs if agrees(v, c)]
    out = {"books": len(good), "height": 1.0, "thickness": 1.0}
    if len(good) < MIN_CALIBRATION_BOOKS:
        return out
    for axis, key in (("height", "height_cm"), ("thickness", "thickness_cm")):
        k = statistics.median(v[key] / c[key] for v, c in good)
        if CALIBRATION_LIMITS[0] <= k <= CALIBRATION_LIMITS[1]:
            out[axis] = round(k, 3)
    return out
