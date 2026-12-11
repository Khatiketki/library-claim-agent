"""Post-sweep pipeline. Each stage reads the previous stage's JSON from stages/ and writes its own,
so any stage can be re-run and inspected on its own:

    python -m pipeline.run sweeps/<id>                 # everything
    python -m pipeline.run sweeps/<id> --from price    # re-run from pricing onwards
    python -m pipeline.run sweeps/<id> --country GB --currency GBP --out claim_packet_GB.json

Stages: keyframes -> detect -> track -> identify -> measure -> events -> price -> items -> room -> packet
"""
from __future__ import annotations

import argparse
import os
import asyncio
import statistics
import time
from collections import Counter
from pathlib import Path

import cv2

from app.config import settings
from . import identify as identify_mod
from . import keyframes as keyframes_mod
from . import catalogue_size
from . import depth_room
from . import item_merge
from . import room as room_mod
from . import scale as scale_mod
from . import tracking, vision
from .metrics import Metrics
from .packet import compute_totals, review_queue
from .pricing import price_books, price_items
from .pricing.rules import book_appraisal_reasons, item_needs_appraisal
from .report import write_report
from .schema import (Book, BookPrice, ClaimPacket, Dimensions, Item, ItemPrice, ReviewEntry, Room, Sweep,
                     UsedValue)
from .sweep_io import SweepDir, write_json

OUTLIER_X = 3  # a book priced over 3x the sweep median goes to review
STAGES = ["keyframes", "detect", "track", "identify", "measure", "events", "price", "items", "room", "packet"]


def frame_ref(sd: SweepDir, frame: str) -> str:
    """frame_ref = path relative to the sweep folder plus capture time, e.g. 'frames/f_000123.jpg@41.2s'."""
    t = next((f["t"] for f in sd.frames() if f["frame"] == frame), None)
    return f"frames/{frame}" + (f"@{t:.1f}s" if t is not None else "")


# ---------- measure ----------

ROW_MIN_BOOKS = 3
FACE_OUT_RATIO = 0.4  # a spine thicker than 40% of the book's height is really a cover shown face-out


def row_fit(tracks: list[dict]) -> dict:
    """Per (track id, frame): factor that fits upright spine boxes to their shelf row.

    The vision model's spine boxes overlap their neighbours, so in one row the box widths add up to more than
    the row is long (15-85% more on the final sweep) and every thickness comes out too big. Books standing
    side by side cannot overlap, so each row's widths are scaled down until they add up to the row's length.
    Relative widths are kept, so a thin comic stays thinner than a thick novel."""
    by_frame: dict[str, list] = {}
    for t in tracks:
        if t["kind"] != "book":
            continue
        for o in t["observations"]:
            if o["det"].get("orientation") == "vertical":
                by_frame.setdefault(o["frame"], []).append((t["id"], o["box_px"]))
    fit = {}
    for frame, boxes in by_frame.items():
        heights = sorted(b[2] - b[0] for _, b in boxes)
        tol = 0.3 * heights[len(heights) // 2]
        boxes.sort(key=lambda x: (x[1][0] + x[1][2]) / 2)
        rows, cur = [], []
        for tid, b in boxes:  # same row: vertical centres within 30% of a typical spine height
            yc = (b[0] + b[2]) / 2
            if cur and abs(yc - cur[-1][2]) > tol:
                rows.append(cur)
                cur = []
            cur.append((tid, b, yc))
        rows.append(cur)
        for row in rows:
            row.sort(key=lambda x: x[1][1])
            widths = sorted(b[3] - b[1] for _, b, _ in row)
            gap_split = 1.5 * widths[len(widths) // 2]
            run = [row[0]]
            for prev, nxt in zip(row, row[1:]):  # a wide empty gap starts a new run (another section)
                if nxt[1][1] - prev[1][3] > gap_split:
                    _fit_run(run, frame, fit)
                    run = []
                run.append(nxt)
            _fit_run(run, frame, fit)
    return fit


def _fit_run(run: list, frame: str, fit: dict) -> None:
    if len(run) < ROW_MIN_BOOKS:
        return
    total = sum(b[3] - b[1] for _, b, _ in run)
    extent = max(b[3] for _, b, _ in run) - min(b[1] for _, b, _ in run)
    factor = min(1.0, extent / total) if total > 0 else 1.0
    for tid, _, _ in run:
        fit[(tid, frame)] = factor


def measure_books(tracks: list[dict], scale: dict) -> dict:
    """Spine height/thickness per book track: median over observations in frames that have scale,
    preferring the best scale source; partially-visible observations are not used for height.
    Thickness of upright books is fitted to the shelf row (row_fit) so overlapping boxes don't inflate it."""
    fit = row_fit(tracks)
    out = {}
    for t in tracks:
        if t["kind"] != "book":
            continue
        ests = []
        for o in t["observations"]:
            s = scale["frames"].get(o["frame"])
            if not s:
                continue
            y0, x0, y1, x1 = o["box_px"]
            vertical = o["det"].get("orientation") == "vertical"
            length_px, thick_px = ((y1 - y0), (x1 - x0)) if vertical else ((x1 - x0), (y1 - y0))
            thick_px *= fit.get((t["id"], o["frame"]), 1.0) if vertical else 1.0
            ests.append({"h": length_px / s["px_per_cm"], "t": thick_px / s["px_per_cm"], "conf": s["confidence"],
                         "src": s["source"], "full": o["det"].get("fully_in_frame", False)})
        if not ests:
            out[t["id"]] = {"height_cm": None, "thickness_cm": None, "scale_source": ""}
            continue
        top = max(e["conf"] for e in ests)
        best = [e for e in ests if e["conf"] >= top - 0.05]
        full = [e for e in best if e["full"]] or best
        h_cm = statistics.median(e["h"] for e in full)
        t_cm = statistics.median(e["t"] for e in best)
        if t_cm > FACE_OUT_RATIO * h_cm:  # wider than any spine: a book displayed face-out, its cover was measured
            t_cm = None
        out[t["id"]] = {
            "height_cm": round(h_cm, 1),
            "thickness_cm": None if t_cm is None else round(t_cm, 1),
            "scale_source": best[0]["src"],
            "scale_confidence": top,
        }
    return out


# ---------- events (what the policyholder said) ----------

def attach_events(events: list[dict], frames: list[dict], tracks: list[dict], keyframes: list[str]) -> dict:
    """Link each user statement to the object most central in view at that moment; compute exclusions."""
    kf_t = {f["frame"]: f["t"] for f in frames if f["frame"] in set(keyframes)}
    track_frames: dict[str, list[tuple[str, dict]]] = {}
    for t in tracks:
        for o in t["observations"]:
            track_frames.setdefault(o["frame"], []).append((t["id"], t["kind"], o))

    by_track: dict[str, list[dict]] = {}
    excluded: set[str] = set()
    windows, open_start = [], None
    for e in sorted(events, key=lambda e: e["t"]):
        if e.get("type") == "exclude_start":
            open_start = e["t"]
        elif e.get("type") == "exclude_end" and open_start is not None:
            windows.append((open_start, e["t"]))
            open_start = None
        elif e.get("type") == "user_statement":
            kind = "book" if e.get("statement_type") in {"first_edition", "signed", "rare"} else (
                "item" if e.get("statement_type") in {"is_print", "is_original", "antique"} else None)
            near = sorted(kf_t, key=lambda f: abs(kf_t[f] - e["t"]))[:3]
            best, best_d = None, 1e9
            for f in near:
                for tid, k, o in track_frames.get(f, []):
                    if kind and k != kind:
                        continue
                    if kind == "item" and e.get("statement_type") in {"is_print", "is_original"} and o["det"].get("category") != "art":
                        continue
                    w, h = o["img_wh"]
                    cy, cx = (o["box_px"][0] + o["box_px"][2]) / 2 / h, (o["box_px"][1] + o["box_px"][3]) / 2 / w
                    d = (cy - 0.5) ** 2 + (cx - 0.5) ** 2 + abs(kf_t[f] - e["t"]) * 0.01
                    if d < best_d:
                        best, best_d = tid, d
            if best:
                by_track.setdefault(best, []).append(e)
    if open_start is not None:
        windows.append((open_start, 1e9))
    for t in tracks:
        first_t = min(kf_t.get(o["frame"], 1e9) for o in t["observations"])
        if any(a <= first_t <= b for a, b in windows):
            excluded.add(t["id"])
    return {"by_track": by_track, "excluded": sorted(excluded), "exclude_windows": windows}


# ---------- items ----------

def build_item_lines(tracks: list[dict], scale: dict, sd: SweepDir) -> list[dict]:
    lines = []
    for t in tracks:
        if t["kind"] != "item":
            continue
        cats = Counter(o["det"]["category"] for o in t["observations"])
        cat, n = cats.most_common(1)[0]
        best = max(t["observations"], key=lambda o: (o["det"].get("fully_in_frame", False),
                                                     (o["box_px"][2] - o["box_px"][0]) * (o["box_px"][3] - o["box_px"][1])))
        brand = next((o["det"]["visible_brand_model_text"] for o in t["observations"] if o["det"].get("visible_brand_model_text")), "")
        dims = {"w": None, "h": None, "d": None}
        s = scale["frames"].get(best["frame"])
        if s and best["det"].get("fully_in_frame"):
            y0, x0, y1, x1 = best["box_px"]
            # only meaningful when the item is near the shelf plane the scale was measured on
            dims = {"w": round((x1 - x0) / s["px_per_cm"], 0), "h": round((y1 - y0) / s["px_per_cm"], 0), "d": None}
        conf = round(min(0.95, 0.5 + 0.1 * len(t["observations"])) * (n / sum(cats.values())), 2)
        lines.append({"id": t["id"], "category": cat, "description": best["det"]["description"],
                      "material": best["det"].get("material", ""), "brand_model": brand, "frame": best["frame"],
                      "frames": t["frames"], "dims": dims, "dims_scale": s["source"] if s and dims["w"] else "",
                      "confidence": conf})
    # one physical object seen on several passes is one claim line (ITEM_MERGE=0 turns this off)
    return item_merge.merge_repeats(lines) if os.environ.get("ITEM_MERGE", "1") != "0" else \
        [dict(ln, merged_ids=[]) for ln in lines]


# ---------- orchestrator ----------

def _price_title(title: str, spine: dict) -> str:
    """Price the volume on the shelf: 'BLEACH 17' matched only to the series 'Bleach' is searched as 'Bleach 17'."""
    vol = tracking._volume(spine)
    return f"{title} {vol}" if vol and vol not in identify_mod._numbers(title) else title


async def run(sweep_path: Path, start: str = "keyframes", country: str | None = None, currency: str | None = None,
              out_name: str = "claim_packet.json") -> ClaimPacket:
    cfg = settings()
    country = (country or cfg.country).upper()
    currency = (currency or cfg.currency).upper()
    sd = SweepDir(sweep_path)
    m = Metrics()
    t0 = time.perf_counter()
    todo = STAGES[STAGES.index(start):]
    frames = sd.frames()

    if "keyframes" in todo:
        with m.stage("keyframes"):
            sd.save_stage("keyframes", keyframes_mod.select(frames, root=sweep_path))
    kf = sd.stage("keyframes")

    if "detect" in todo:
        with m.stage("detect"):
            # wall overview photos first: with a small daily quota the room measurement must not be the part that is lost
            markers = [e for e in sd.events() if e.get("type") == "wall"] if hasattr(sd, "events") else []
            wall_frames = []
            for mk in markers:
                near = [f for f in frames if abs(f["t"] - mk["t"]) <= 1.5]
                if near:
                    wall_frames.append(max(near, key=lambda f: f["blur"])["frame"])
            order = list(dict.fromkeys(wall_frames + kf["keyframes"]))
            # spending guard for the whole sweep (live reads + this pass): photos already read are free to reuse;
            # new reads go to wall photos first, then the sharpest keyframes, up to MAX_VISION_FRAMES in total
            cap = int(os.getenv("MAX_VISION_FRAMES", "60"))
            cache_dir = sd.root / "stages" / "detections"
            cached = [f for f in order if (cache_dir / f"{f}.json").exists()]
            blur = {f["frame"]: f["blur"] for f in frames}
            fresh = [f for f in order if f not in cached]
            fresh = [f for f in fresh if f in wall_frames] + sorted([f for f in fresh if f not in wall_frames], key=lambda f: -blur.get(f, 0))
            allowed = fresh[:max(0, cap - len(cached))]
            if len(fresh) > len(allowed):
                print(f"read cap: {len(cached)} photos already read, reading {len(allowed)} more, skipping {len(fresh) - len(allowed)}", flush=True)
            order = [f for f in order if f in cached or f in allowed]
            dets = await vision.detect_all(sd.root, order, cfg.google_api_key, cfg.vision_model, m,
                                           concurrency=cfg.vision_concurrency, fallback=cfg.vision_model_fallback)
            sd.save_stage("detect", dets)
    dets = sd.stage("detect")
    if dets and all("error" in d for d in dets.values()):
        # nothing was read: a packet with 0 books would look like an empty room, so fail loudly instead
        raise RuntimeError(f"spine reading failed on all {len(dets)} keyframes: "
                           f"{vision.short_error(next(iter(dets.values()))['error'])}")

    if "track" in todo:
        with m.stage("track"):
            sd.save_stage("track", tracking.build_tracks(sd.root, kf["keyframes"], dets))
    tr = sd.stage("track")
    tracks = tr["tracks"]
    book_tracks = {t["id"]: t for t in tracks if t["kind"] == "book"}

    def best_obs(t):
        return tracking.Track(id=t["id"], kind=t["kind"], observations=t["observations"]).best()

    if "identify" in todo:
        with m.stage("identify"):
            spines = {tid: best_obs(t)["det"] for tid, t in book_tracks.items()}
            sd.save_stage("identify", await identify_mod.identify_all(spines, country, cfg.google_books_api_key, m))
    ident = sd.stage("identify")

    if "measure" in todo:
        with m.stage("measure"):
            heights = {tid: r["candidate"]["height_cm"] for tid, r in ident.items()
                       if r.get("edition_confirmed") and (r.get("candidate") or {}).get("height_cm")}
            sc = scale_mod.compute(sd.root, kf["keyframes"], dets, tracks, heights, cfg.reference_object)
            # published sizes for confident books (Open Library, free, cached); CATALOGUE_SIZES=0 turns it off
            cat = await catalogue_size.sizes_for(ident, m, cfg.google_books_api_key) if os.environ.get("CATALOGUE_SIZES", "1") != "0" else {}
            sd.save_stage("measure", {"scale": sc, "books": measure_books(tracks, sc), "catalogue": cat})
    meas = sd.stage("measure")

    if "events" in todo:
        with m.stage("events"):
            sd.save_stage("events", attach_events(sd.events(), frames, tracks, kf["keyframes"]))
    ev = sd.stage("events")
    excluded = set(ev["excluded"])

    # appraisal decision before pricing: flagged books are never auto-priced
    appraisal: dict[str, list[str]] = {}
    for tid, t in book_tracks.items():
        if tid in excluded:
            continue
        r = ident.get(tid, {})
        cand = dict(r.get("candidate") or {}, _edition_confirmed=r.get("edition_confirmed", False)) if r.get("status") == "identified" else None
        kinds = {e.get("statement_type") for e in ev["by_track"].get(tid, [])}
        reasons = book_appraisal_reasons(best_obs(t)["det"], cand, kinds, None, cfg.appraisal_threshold)
        if reasons:
            appraisal[tid] = reasons

    trk = {t["id"]: t for t in tracks}
    if "price" in todo:
        with m.stage("price"):
            lines = [{"id": tid, "title": _price_title(r["candidate"]["title"], best_obs(trk[tid])["det"]),
                      "author": ", ".join(r["candidate"].get("authors", [])),
                      # an ISBN pins one edition: only search by it when the spine confirmed that edition
                      "isbn": r["candidate"].get("isbn13", "") if r.get("edition_confirmed") else ""}
                     for tid, r in ident.items()
                     if r.get("status") == "identified" and tid not in excluded and tid not in appraisal]
            sd.save_stage(f"price_{country}", await price_books(lines, country, currency, cfg.ebay_client_id, cfg.ebay_client_secret, m))
    prices = sd.stage(f"price_{country}", {})
    _new = [p["replacement"]["median"] for k, p in prices.items() if not k.startswith("_") and isinstance(p, dict) and p.get("replacement")]
    typical_new = statistics.median(_new) if _new else float("inf")

    item_lines = build_item_lines(tracks, meas["scale"], sd)
    if "items" in todo:
        with m.stage("items"):
            to_price = []
            for it in item_lines:
                ids = [it["id"], *it["merged_ids"]]
                kinds = {e.get("statement_type") for i in ids for e in ev["by_track"].get(i, [])}
                if excluded & set(ids) or item_needs_appraisal(it["category"], kinds):
                    continue
                q = it["brand_model"] or f"{it['description']}"
                if it["category"] == "art":
                    q = f"framed art print {it['dims']['w'] or ''}cm".strip()
                to_price.append({"id": it["id"], "query": q, "expect": it["brand_model"]})
            sd.save_stage(f"items_price_{country}", await price_items(to_price, country, currency, cfg.ebay_client_id, cfg.ebay_client_secret, m))
    item_prices = sd.stage(f"items_price_{country}", {})

    extra_review: list[ReviewEntry] = []
    for err_src in (prices, item_prices):
        if "_error" in err_src:
            extra_review.append(ReviewEntry(ref_id="pricing", reason=err_src["_error"]))

    # ----- assemble book lines -----
    books: list[Book] = []
    def first_seen(t):
        """(index of the first keyframe showing the book, its x in that frame): left-to-right sweep order."""
        o = min(t["observations"], key=lambda o: kf["keyframes"].index(o["frame"]))
        return kf["keyframes"].index(o["frame"]), o["box_px"][1]

    ordered = sorted((t for tid, t in book_tracks.items() if tid not in excluded),
                     key=lambda t: (t["segment"], *first_seen(t)))
    pos_in_shelf: Counter = Counter()
    catalogue = meas.get("catalogue", {})
    cal = catalogue_size.calibration([(meas["books"][tid], c) for tid, c in catalogue.items() if tid in meas["books"]])
    for t in ordered:
        tid = t["id"]
        bo = best_obs(t)
        d = bo["det"]
        r = ident.get(tid, {})
        mb = meas["books"].get(tid, {})
        cat = catalogue.get(tid)
        video = f"video measured {mb.get('height_cm')} x {mb.get('thickness_cm')} cm"
        if cat and catalogue_size.agrees(mb, cat):
            # a catalogue size that agrees with the video beats a 20-30 px spine measurement
            mb = {"height_cm": cat["height_cm"], "thickness_cm": cat["thickness_cm"],
                  "scale_source": f"catalogue: {cat.get('catalogue', 'Open Library')}, median of {cat['editions']} "
                                  f"edition(s) {cat['url']}; {video}"}
        elif mb.get("height_cm"):
            # video measurement, corrected by the books whose catalogue size agreed (the video runs thick)
            note = [mb.get("scale_source", "")]
            if cal["thickness"] != 1.0 or cal["height"] != 1.0:
                note.append(f"calibrated against {cal['books']} catalogue-sized books "
                            f"(height /{cal['height']}, thickness /{cal['thickness']}); {video}")
            if cat:
                note.append(f"catalogue size {cat['height_cm']} x {cat['thickness_cm']} cm ({cat['url']}) disagrees "
                            f"with the video, probably another edition; not used")
            mb = {"height_cm": round(mb["height_cm"] / cal["height"], 1),
                  "thickness_cm": None if mb.get("thickness_cm") is None else round(mb["thickness_cm"] / cal["thickness"], 1),
                  "scale_source": "; ".join(n for n in note if n)}
        shelf = f"U{t['segment'] + 1}"
        pos_in_shelf[shelf] += 1
        b = Book(id=tid, shelf=shelf, position=pos_in_shelf[shelf], frame_ref=frame_ref(sd, bo["frame"]),
                 spine_text=d.get("spine_text", ""), publisher=d.get("publisher", ""), orientation=d.get("orientation", ""),
                 frames_seen=[frame_ref(sd, f) for f in t["frames"]],
                 spine_height_cm=mb.get("height_cm"), spine_thickness_cm=mb.get("thickness_cm"),
                 scale_source=mb.get("scale_source", ""),
                 user_notes=[f"{e.get('statement_type')}: {e.get('details', '')}" for e in ev["by_track"].get(tid, [])])
        if r.get("status") == "identified":
            c = r["candidate"]
            b.status = "identified"
            b.title, b.author = c["title"], ", ".join(c.get("authors", []))
            # a match flagged low-confidence (ambiguous or below ACCEPT) must stay under the 0.85 "confident" line,
            # or a 100-score ambiguous match (0.9) would count as confident and skip the review queue
            b.id_confidence = round(min(r["score"] / 100 * 0.9, 0.84) if r.get("low_confidence") else r["score"] / 100, 2)
            b.match_source = f"{c['source']}: {c['url']}"
            if r.get("edition_confirmed"):
                b.edition = f"{c.get('publisher') or 'publisher on spine: ' + b.publisher}, {c.get('published', '')}".strip(", ")
                b.isbn = c.get("isbn13", "")
        if tid in appraisal:
            b.status = "needs_appraisal"
            extra_review.append(ReviewEntry(ref_id=tid, reason="needs human appraisal: " + "; ".join(appraisal[tid])))
        p = prices.get(tid) or {}
        rep, used = p.get("replacement"), p.get("used")
        if p.get("used_note"):
            extra_review.append(ReviewEntry(ref_id=tid, reason=p["used_note"]))
        if b.status == "identified":
            # a market price over the threshold also triggers appraisal (and the price is withheld)
            over = [x for x in (rep, used) if x and x["median"] >= cfg.appraisal_threshold]
            if over:
                b.status = "needs_appraisal"
                extra_review.append(ReviewEntry(ref_id=tid, reason=f"market price {over[0]['median']:.2f} {currency} >= appraisal threshold; not auto-priced (lookup: {over[0]['url']})"))
            else:
                if rep and rep["median"] > OUTLIER_X * typical_new:
                    # far above this sweep's typical new book: often a mislisted or collector's copy, so it is checked
                    # by a person; with fewer than 3 listings the evidence is too thin to use at all
                    thin = rep["n"] < 3
                    extra_review.append(ReviewEntry(ref_id=tid, reason=(
                        f"new price {rep['median']:.2f} is over {OUTLIER_X}x this sweep's typical book ({typical_new:.2f}) "
                        f"from {rep['n']} listing(s)" + ("; withheld, too few listings" if thin else "; check the edition")
                        + f" (lookup: {rep['url']})")))
                    if thin:
                        rep = None
                if rep:
                    b.replacement_cost = BookPrice(amount=round(rep["median"], 2), source=f"{rep['source']}, median of {rep['n']}",
                                                   url=rep["url"], retrieved_at=rep["retrieved_at"], converted=rep["converted"],
                                                   fx_rate=rep.get("fx_rate"), original_currency=rep.get("original_currency", ""))
                if used:
                    b.used_value = UsedValue(amount=round(used["median"], 2), source=f"{used['source']}, median of {used['n']}",
                                             url=used["url"], retrieved_at=used["retrieved_at"],
                                             condition_assumed="used, good (median of 'Used' listings; condition not graded from video)",
                                             converted=used["converted"], sample_size=used["n"])
        books.append(b)

    # ----- assemble item lines -----
    items: list[Item] = []
    merged_away = {}
    for it in item_lines:
        ids = [it["id"], *it["merged_ids"]]
        if excluded & set(ids):  # the policyholder excluded this object in one of its views
            continue
        if it["merged_ids"]:
            merged_away[it["id"]] = it["merged_ids"]
        events = [e for i in ids for e in ev["by_track"].get(i, [])]
        kinds = {e.get("statement_type") for e in events}
        item = Item(id=it["id"], category=it["category"], description=it["description"], material=it["material"],
                    brand_model=it["brand_model"], frame_ref=frame_ref(sd, it["frame"]),
                    frames_seen=[frame_ref(sd, f) for f in it["frames"]], dimensions_cm=Dimensions(**it["dims"]),
                    confidence=it["confidence"],
                    user_notes=[f"{e.get('statement_type')}: {e.get('details', '')}" for e in events])
        reason = item_needs_appraisal(it["category"], kinds)
        agg = item_prices.get(it["id"])
        if reason:
            item.status = "needs_appraisal"
            extra_review.append(ReviewEntry(ref_id=it["id"], reason=reason))
        elif agg:
            item.status = "priced" if it["brand_model"] and agg["n"] >= 3 else "range"
            item.replacement_cost = ItemPrice(low=round(agg["p25"], 2), high=round(agg["p75"], 2),
                                              source=f"{agg['source']}, 25th-75th percentile of {agg['n']}", url=agg["url"],
                                              retrieved_at=agg["retrieved_at"], converted=agg["converted"], sample_size=agg["n"])
            if item.status == "range":
                extra_review.append(ReviewEntry(ref_id=it["id"], reason="brand/model not legible: generic price range"))
        items.append(item)

    # ----- room -----
    if "room" in todo or sd.stage("room") is None:
        with m.stage("room"):
            markers = [e for e in sd.events() if e.get("type") == "wall"]
            walls = room_mod.pick_wall_frames(markers, frames, dets)
            shelving = [i.model_dump() for i in items if i.category == "shelving"]
            measured, ceiling = [], None
            for w in walls:
                if not w.get("frame"):
                    measured.append(w)
                    continue
                det = dets[w["frame"]]
                img = cv2.imread(str(sd.root / "frames" / w["frame"]))
                hh, ww = img.shape[:2]
                # shelving units visible in this wall frame with a known height from the items stage
                shelf_h = []
                for i in items:
                    if i.category == "shelving" and i.dimensions_cm.h and any(f.startswith(f"frames/{w['frame']}") for f in i.frames_seen):
                        tr_obs = next((o for t in tracks if t["id"] == i.id for o in t["observations"] if o["frame"] == w["frame"]), None)
                        if tr_obs:
                            shelf_h.append((tr_obs["det"]["box_2d"], i.dimensions_cm.h))
                res = room_mod.measure_wall(det, (ww, hh), shelf_h, ceiling)
                if res.get("height_cm") and ceiling is None:
                    ceiling = res["height_cm"]
                measured.append({**w, **res, "frame_ref": frame_ref(sd, w["frame"])})
            summary = room_mod.summarise(measured, shelving)
            if summary.get("floor_area_m2") is None and depth_room.enabled_photos() > 0:
                # no wall had a size reference: fall back to monocular metric depth on the wide wall photos
                est = depth_room.estimate(sd.root, dets, frames, sd.root / "stages" / "depth_room.json",
                                          depth_room.enabled_photos())
                if est and "error" not in est:
                    failed = summary["shape_note"]
                    summary.update(depth_room.room_from_depth(est, len(markers)))
                    summary["shape_note"] += f"; reference-based measurement failed: {failed}"
                    for k in ("floor_area", "wall_area"):
                        summary[f"{k}_ft2"] = round(summary[f"{k}_m2"] * room_mod.M2_TO_FT2, 1)
                elif est:
                    summary["shape_note"] += f"; depth fallback skipped: {est['error']}"
            sd.save_stage("room", summary)
    room = Room(**sd.stage("room"))

    meta = sd.meta
    packet = ClaimPacket(
        sweep=Sweep(id=meta.get("id", sd.root.name), captured_at=meta.get("captured_at", ""), device=meta.get("device", ""),
                    duration_s=meta.get("duration_s", 0), country=country, currency=currency,
                    frame_count=len(frames), keyframe_count=len(kf["keyframes"])),
        room=room, books=books, items=items,
    )
    packet.totals = compute_totals(books, items)
    for g in kf["unusable_windows"]:
        extra_review.append(ReviewEntry(ref_id=f"frames/{g['frame']}", reason=f"capture gap at {g['t']:.1f}s: {', '.join(g['problems'])}"))
    for f, d in dets.items():
        if "error" in d:
            extra_review.append(ReviewEntry(ref_id=f"frames/{f}", reason=f"detection failed: {d['error'][:120]}"))
    packet.review_queue = review_queue(packet, extra_review)
    m.stages["total_wall_clock"] = round(time.perf_counter() - t0, 2)
    live = sd.stage("live_metrics")
    pipe = m.to_dict()
    pipe["cost_usd"]["per_sweep_total_incl_live"] = round(pipe["cost_usd"]["total"] + ((live or {}).get("cost_usd") or {}).get("total", 0), 4)
    packet.stage_metrics = {**pipe, "spine_calibration": cal, "items_merged": merged_away, "live_session": live, "excluded_by_user": ev["excluded"], "scale_frames": len(meas["scale"]["frames"]),
                            "frames_without_scale": len(meas["scale"]["frames_without_scale"])}
    write_json(sd.root / out_name, packet.model_dump())
    write_report(packet, sd.root / out_name.replace(".json", ".html").replace("claim_packet", "report"))
    return packet


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sweep")
    ap.add_argument("--from", dest="start", default="keyframes", choices=STAGES)
    ap.add_argument("--country")
    ap.add_argument("--currency")
    ap.add_argument("--out", default="claim_packet.json")
    a = ap.parse_args()
    p = asyncio.run(run(Path(a.sweep), a.start, a.country, a.currency, a.out))
    t = p.totals
    print(f"books {t.book_count} (identified {t.books_identified}, unidentified {t.books_unidentified}, appraisal {t.books_needs_appraisal}); "
          f"items {len(p.items)}; review {len(p.review_queue)}; {p.stage_metrics['latency_total_s']}s; ${p.stage_metrics['cost_usd']['total']}")


if __name__ == "__main__":
    main()
