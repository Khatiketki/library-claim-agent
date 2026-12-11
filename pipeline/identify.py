"""Stage 4: resolve each legible spine to a specific work (and edition, when the evidence supports it).

Input is only what was read off the spine. Candidates come from Google Books and Open Library search.
A candidate is accepted on string similarity between the spine text and the candidate's title+author:

  score >= ACCEPT        -> identified
  REVIEW <= score < ACCEPT -> identified, but sent to the review queue
  score < REVIEW or no text -> unidentified (title left empty; the spine text is kept as evidence)

Edition (publisher, ISBN, height) is only recorded when a publisher was read on the spine AND it matches
the candidate's publisher. Otherwise the work is identified but the edition is left blank.
"""
from __future__ import annotations

import asyncio
import re

import httpx
from rapidfuzz import fuzz

from .http import get_json

ACCEPT = 85
REVIEW = 70
PUBLISHER_MATCH = 80


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^0-9a-z]+", " ", (s or "").lower()).split())


VOLUME_UNCONFIRMED = 75  # spine shows a volume number the candidate title does not: identified, but reviewed
VOLUME_MISMATCH = 50     # spine and candidate show different volume numbers: a different book


_RANGE = re.compile(r"(?<!\d)\d{1,3}\s*(?:-|–|~)\s*\d{1,3}(?!\d)")


def _numbers(text: str) -> set[str]:
    """Volume-like numbers (1-999) in normalised text. Years and ISBN-like runs are not volume numbers."""
    return {str(int(t)) for t in _norm(text).split() if t.isdigit() and len(t) <= 3 and int(t) > 0}


TITLE_COVERAGE = 0.75   # share of the candidate's main-title words that must be on the spine
UNCOVERED_CAP = 78      # score cap when they are not and no matching author was read: identified, but reviewed
_SERIES_WORDS = {"vol", "volume", "book", "no", "part", "edition", "series"}
_STOP = {"a", "an", "the", "of", "and", "in", "on", "to", "for", "at", "by", "with", "from", "or", "is", "s"}


def _words(text: str) -> list[str]:
    return [t for t in _norm(text).split() if t not in _STOP]


def _title_coverage(spine: dict, cand: dict) -> float:
    """Share of the candidate's main title (before ':') whose words appear on the spine (fuzzy, so a cut-off
    'STEELSTRIKE' still covers 'Steelstriker'). 'SOLITAIRE' covers only half of 'Desert Solitaire'."""
    # volume words and numbers are checked by the volume rule below, not here
    main = [w for w in _words(re.split(r"[:(]", cand.get("title", ""))[0]) if w not in _SERIES_WORDS and not w.isdigit()]
    if not main:
        return 0.0
    read = _words(" ".join(x for x in [spine.get("title"), spine.get("spine_text")] if x))
    hit = sum(1 for w in main if any(fuzz.ratio(w, r) >= 85 for r in read))
    return hit / len(main)


def _author_confirmed(spine: dict, cand: dict) -> bool:
    """An author name read on the spine that matches one of the candidate's authors."""
    names = set(_words(" ".join(cand.get("authors", []))))
    read = set(_words(" ".join(x for x in [spine.get("author"), spine.get("spine_text")] if x)))
    return any(len(n) >= 3 and n in read for n in names)


def score_candidate(spine: dict, cand: dict) -> float:
    """0-100. Compares what was read against title + author of the candidate.
    Series volumes ("BLEACH 17") share every word with volume 1, so a volume number on the spine must also be
    in the candidate's title; otherwise the match is capped below ACCEPT (or rejected if the numbers differ).
    A one-word spine ("FERAL") is a subset of many titles ("Gone Feral: ..."), which token_set_ratio scores 100;
    unless an author on the spine confirms it, a candidate whose main title is mostly not on the spine is capped
    below ACCEPT, so it goes to review instead of being a confident wrong title."""
    raw = _score_text(spine, cand)
    if raw > UNCOVERED_CAP and _title_coverage(spine, cand) < TITLE_COVERAGE and not _author_confirmed(spine, cand):
        raw = UNCOVERED_CAP
    if _RANGE.search(cand.get("title", "")) and not _RANGE.search(spine.get("spine_text", "") or ""):
        return min(raw, VOLUME_MISMATCH)  # "Kagurabachi, Vol. 1-5" is a box set, not the single spine on the shelf
    if "volume" in spine:
        vols = _numbers(spine.get("volume") or "")
    else:  # detections made before the volume field existed: numbers on the spine that are not part of the title
        vols = _numbers(spine.get("spine_text") or "") - _numbers(spine.get("title") or "")
    if not vols:
        return raw
    cand_nums = _numbers(cand.get("title", ""))
    if vols & cand_nums:
        return raw
    return min(raw, VOLUME_MISMATCH if cand_nums else VOLUME_UNCONFIRMED)


def _score_text(spine: dict, cand: dict) -> float:
    read = _norm(" ".join(x for x in [spine.get("title"), spine.get("author")] if x)) or _norm(spine.get("spine_text", ""))
    if not read:
        return 0.0
    full = _norm(f"{cand.get('title', '')} {' '.join(cand.get('authors', []))}")
    title_only = _norm(cand.get("title", ""))
    # Title evidence = the title read on the spine, or the spine text with the candidate's author names removed.
    # An author name alone ("ISHIGURO") is not evidence for any particular title, so it can never identify a book.
    author_tokens = set(_norm(" ".join(cand.get("authors", [])) + " " + spine.get("author", "")).split())
    title_read = _norm(spine.get("title", "")) or " ".join(
        t for t in _norm(spine.get("spine_text", "")).split() if t not in author_tokens)
    if len(title_read) < 3 or fuzz.partial_ratio(title_only, title_read) < 70:
        return min(fuzz.token_set_ratio(read, full), 60.0)
    # token_set_ratio tolerates extra words on the spine (series name, publisher); the title-only ratio
    # rewards an exact title even when the author was not read.
    s1 = fuzz.token_set_ratio(read, full)
    s2 = fuzz.ratio(title_only, title_read) if len(title_only) >= 4 else 0
    return max(s1, 0.95 * s2)


def _cm(s: str | None) -> float | None:
    m = re.match(r"\s*([\d.]+)\s*cm", s or "")
    return float(m.group(1)) if m else None


async def google_books(client, spine: dict, country: str, api_key: str, metrics) -> list[dict]:
    q = []
    if spine.get("title"):
        q.append(f'intitle:{spine["title"]}')
    if spine.get("author"):
        q.append(f'inauthor:{spine["author"]}')
    if not q:
        q.append(spine.get("spine_text", ""))
    params = {"q": " ".join(q), "maxResults": 10, "printType": "books", "country": country}
    if api_key:
        params["key"] = api_key
    data, url, at = await get_json(client, "https://www.googleapis.com/books/v1/volumes", params, metrics=metrics, service="google_books")
    out = []
    for it in (data or {}).get("items", []):
        v = it.get("volumeInfo", {})
        isbn13 = next((i["identifier"] for i in v.get("industryIdentifiers", []) if i.get("type") == "ISBN_13"), "")
        out.append({
            "source": "Google Books", "url": v.get("infoLink") or url, "query_url": url, "retrieved_at": at,
            "title": v.get("title", "") + (f": {v['subtitle']}" if v.get("subtitle") else ""),
            "authors": v.get("authors", []), "publisher": v.get("publisher", ""),
            "published": v.get("publishedDate", ""), "isbn13": isbn13,
            "height_cm": _cm((v.get("dimensions") or {}).get("height")),
        })
    return out


async def open_library(client, spine: dict, metrics) -> list[dict]:
    params = {"limit": 10, "fields": "title,author_name,publisher,first_publish_year,isbn,key"}
    if spine.get("title"):
        params["title"] = spine["title"]
        if spine.get("author"):
            params["author"] = spine["author"]
    else:
        params["q"] = spine.get("spine_text", "")
    data, url, at = await get_json(client, "https://openlibrary.org/search.json", params, metrics=metrics, service="open_library")
    out = []
    for d in (data or {}).get("docs", []):
        isbns = [i for i in d.get("isbn", []) if len(i) == 13]
        out.append({
            "source": "Open Library", "url": f"https://openlibrary.org{d.get('key', '')}", "query_url": url, "retrieved_at": at,
            "title": d.get("title", ""), "authors": d.get("author_name", []),
            "publisher": "", "publishers": d.get("publisher", [])[:20],
            "published": str(d.get("first_publish_year", "")), "isbn13": isbns[0] if isbns else "", "height_cm": None,
        })
    return out


def same_work(a: dict, b: dict) -> bool:
    """Editions of one work: titles agree apart from subtitles like 'A Novel', and authors overlap."""
    ta, tb = _norm(a["title"]).split(" a novel")[0], _norm(b["title"]).split(" a novel")[0]
    titles = fuzz.token_set_ratio(ta, tb) >= 90
    aa, ab = set(_norm(" ".join(a.get("authors", []))).split()), set(_norm(" ".join(b.get("authors", []))).split())
    return titles and (not aa or not ab or bool(aa & ab))


def decide(spine: dict, candidates: list[dict]) -> dict:
    """Pure function: pick the best candidate and decide status. Unit-tested without network."""
    has_text = bool(_norm(spine.get("spine_text", "")) or _norm(spine.get("title", "")))
    if not has_text or spine.get("legibility") == "unreadable":
        return {"status": "unidentified", "reason": "spine not legible", "score": 0}
    scored = sorted(((score_candidate(spine, c), c) for c in candidates), key=lambda x: -x[0])
    if not scored or scored[0][0] < REVIEW:
        return {"status": "unidentified", "reason": f"no catalogue match above {REVIEW} (best {round(scored[0][0]) if scored else 0})",
                "score": scored[0][0] if scored else 0, "best_candidate": scored[0][1] if scored else None}
    score, best = scored[0]
    # ambiguity: two different works scoring almost the same -> do not pick one confidently
    rivals = [c for s, c in scored[1:] if s >= score - 3 and not same_work(c, best)]
    # one title word read and no author: if other works also have that word in their title ("CEMETERY" ->
    # "Cemetery Boys", "The Cemetery"), the spine does not say which one it is
    words = [w for w in _words(spine.get("title") or spine.get("spine_text") or "") if not w.isdigit()]
    if len(words) == 1 and not _author_confirmed(spine, best):
        rivals += [c for s, c in scored[1:] if not same_work(c, best)
                   and any(fuzz.ratio(words[0], w) >= 85 for w in _words(c.get("title", "")))][:1]
    result = {
        "status": "identified", "score": score, "candidate": best,
        "low_confidence": score < ACCEPT or bool(rivals),
        "reason": "ambiguous between works" if rivals else ("match below accept threshold" if score < ACCEPT else ""),
        "edition_confirmed": False,
    }
    pub_read = _norm(spine.get("publisher", ""))
    if pub_read:
        for s, c in scored:
            if s < REVIEW or not same_work(c, best):
                continue
            pubs = [c.get("publisher", "")] + c.get("publishers", [])
            if any(fuzz.partial_ratio(pub_read, _norm(p)) >= PUBLISHER_MATCH for p in pubs if p):
                result["candidate"] = c if c.get("isbn13") else best
                result["edition_confirmed"] = bool(c.get("isbn13"))
                break
    return result


async def identify_all(spines: dict[str, dict], country: str, api_key: str, metrics, concurrency: int = 12) -> dict:
    """spines: track_id -> best spine detection."""
    sem = asyncio.Semaphore(concurrency)
    out: dict[str, dict] = {}
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "library-claim-agent/0.1"}) as client:

        async def one(tid: str, sp: dict):
            if sp.get("legibility") == "unreadable" or not (sp.get("spine_text") or sp.get("title")):
                out[tid] = decide(sp, [])
                return
            async with sem:
                gb, ol = await asyncio.gather(google_books(client, sp, country, api_key, metrics), open_library(client, sp, metrics))
            res = decide(sp, gb + ol)
            res["candidates_checked"] = len(gb) + len(ol)
            out[tid] = res

        await asyncio.gather(*(one(t, s) for t, s in spines.items()))
    return out
