"""Runs the whole post-sweep pipeline on a synthetic sweep with cached detections and stubbed network
stages. Checks wiring: frame_refs resolve, totals add up from lines, appraisal lines carry no price."""
import asyncio
import json

import cv2
import numpy as np

import pipeline.run as run_mod
from pipeline.sweep_io import append_jsonl, write_json


def make_sweep(root):
    (root / "frames").mkdir(parents=True)
    (root / "stages" / "detections").mkdir(parents=True)
    write_json(root / "meta.json", {"id": "test", "captured_at": "2026-12-08T10:00:00Z", "device": "pytest", "duration_s": 3,
                                    "country": "US", "currency": "USD"})
    rng = np.random.default_rng(0)
    world = cv2.cvtColor(cv2.GaussianBlur((rng.random((1000, 2200)) * 255).astype(np.uint8), (5, 5), 0), cv2.COLOR_GRAY2BGR)
    W = 1600
    books = [(150, "Never Let Me Go Kazuo Ishiguro", "clear", ""), (450, "", "unreadable", ""), (750, "Dune Frank Herbert SIGNED", "clear", "signed")]
    for i, sx in enumerate([0, 200, 400]):
        name = f"f_{i + 1:06d}.jpg"
        img = world[:, sx:sx + W].copy()
        if i == 0:  # reference sheet in the first frame: 10 px/cm
            cv2.rectangle(img, (1200, 300), (1416, 579), (250, 250, 250), -1)
        cv2.imwrite(str(root / "frames" / name), img)
        append_jsonl(root / "frames.jsonl", {"frame": name, "t": i + 0.2, "blur": 500, "glare": 0, "brightness": 120})
        spines = []
        for bx, text, leg, cue in books:
            x0 = bx - sx
            spines.append({"box_2d": [200, int(x0 / W * 1000), 440, int((x0 + 30) / W * 1000)], "orientation": "vertical",
                           "spine_text": text, "title": text.split(" Kazuo")[0].split(" Frank")[0] if text else "",
                           "author": "", "publisher": "", "legibility": leg, "fully_in_frame": True, "rarity_cues": cue})
        det = {"spines": spines,
               "items": [{"box_2d": [100, 50, 300, 120], "category": "art", "description": "framed portrait", "material": "wood",
                          "visible_brand_model_text": "", "fully_in_frame": True}] if i == 0 else [],
               "reference_object": {"present": i == 0, "kind": "letter", "box_2d": [300, 750, 579, 885]},
               "shelf_boards": [], "capture_issues": [],
               "room": {"view": "shelf_closeup", "left_corner_x": None, "right_corner_x": None, "floor_line_y": None,
                        "ceiling_line_y": None, "doors": [], "windows": []}}
        (root / "stages" / "detections" / f"{name}.json").write_text(json.dumps(det))


def test_pipeline_end_to_end(tmp_path, monkeypatch):
    root = tmp_path / "sweep"
    make_sweep(root)

    async def fake_identify(spines, country, key, metrics):
        out = {}
        for tid, sp in spines.items():
            if sp.get("legibility") == "unreadable":
                out[tid] = {"status": "unidentified", "reason": "spine not legible", "score": 0}
            else:
                out[tid] = {"status": "identified", "score": 95, "low_confidence": False, "edition_confirmed": False,
                            "candidate": {"title": sp["title"], "authors": ["X"], "source": "stub", "url": "http://stub",
                                          "isbn13": "", "published": "2005", "height_cm": None}}
        return out

    async def fake_books(lines, country, currency, a, b, metrics):
        return {l["id"]: {"replacement": {"median": 15.0, "p25": 14, "p75": 16, "n": 5, "currency": currency, "source": "stub new",
                                          "url": "http://stub/new", "retrieved_at": "2026-12-08T10:05:00Z", "converted": False},
                          "used": {"median": 6.0, "p25": 5, "p75": 7, "n": 5, "currency": currency, "source": "stub used",
                                   "url": "http://stub/used", "retrieved_at": "2026-12-08T10:05:00Z", "converted": False}}
                for l in lines}

    async def fake_items(lines, *a):
        return {l["id"]: None for l in lines}

    monkeypatch.setattr(run_mod.identify_mod, "identify_all", fake_identify)
    monkeypatch.setattr(run_mod, "price_books", fake_books)
    monkeypatch.setattr(run_mod, "price_items", fake_items)

    p = asyncio.run(run_mod.run(root))

    assert p.totals.book_count == 3
    by_status = {b.status for b in p.books}
    assert by_status == {"identified", "unidentified", "needs_appraisal"}
    signed = next(b for b in p.books if "SIGNED" in b.spine_text)
    assert signed.status == "needs_appraisal" and signed.replacement_cost.amount is None
    # only the one identified, non-appraisal book is in the totals
    assert p.totals.books_replacement_cost == 15.0 and p.totals.books_used_value == 6.0
    assert p.items[0].status == "needs_appraisal"  # art, no 'is a print' statement
    for b in p.books:
        assert (root / b.frame_ref.split("@")[0]).exists()
        assert b.spine_height_cm is not None  # scale from the reference sheet, propagated
    unread = next(b for b in p.books if b.status == "unidentified")
    assert unread.title == ""
    assert any(r.ref_id == unread.id for r in p.review_queue)
    assert (root / "claim_packet.json").exists() and (root / "report.html").exists()
