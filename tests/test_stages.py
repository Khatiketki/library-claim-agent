"""Offline tests for each pipeline stage (no API keys, no network)."""
import json

import cv2
import numpy as np
import pytest

from pipeline import identify, keyframes, quality, room, scale, tracking
from pipeline.packet import compute_totals, shelf_run_cm
from pipeline.pricing.ebay import clean, percentile
from pipeline.pricing.rules import book_appraisal_reasons, item_needs_appraisal
from pipeline.schema import Book, BookPrice, ClaimPacket, Item, ItemPrice, UsedValue


# ---------- packet / totals ----------

def test_totals_computed_from_lines_and_exclusions():
    books = [
        Book(id="B1", status="identified", replacement_cost=BookPrice(amount=10), used_value=UsedValue(amount=4),
             spine_thickness_cm=2, shelf="U1", position=1, orientation="vertical"),
        Book(id="B2", status="identified", replacement_cost=BookPrice(amount=20.5), used_value=UsedValue(),
             spine_thickness_cm=3, shelf="U1", position=2, orientation="vertical"),
        Book(id="B3", status="unidentified", spine_thickness_cm=1.5, shelf="U1", position=3, orientation="vertical"),
        # appraisal line with a stray amount must not count
        Book(id="B4", status="needs_appraisal", replacement_cost=BookPrice(amount=999), shelf="U2", position=1),
    ]
    items = [Item(id="I1", status="range", replacement_cost=ItemPrice(low=50, high=80)),
             Item(id="I2", status="needs_appraisal")]
    t = compute_totals(books, items)
    assert t.book_count == 4 and t.books_identified == 2 and t.books_unidentified == 1 and t.books_needs_appraisal == 1
    assert t.books_replacement_cost == 30.5
    assert t.books_used_value == 4
    assert (t.items_replacement_cost_low, t.items_replacement_cost_high) == (50, 80)
    assert t.excluded_from_totals == 3  # B3, B4, I2
    assert t.shelf_run_m == pytest.approx(0.065, abs=0.006)


def test_shelf_run_counts_flat_stack_once():
    books = [Book(id="a", shelf="S", position=1, orientation="vertical", spine_thickness_cm=3),
             Book(id="b", shelf="S", position=2, orientation="horizontal", spine_height_cm=24, spine_thickness_cm=2),
             Book(id="c", shelf="S", position=3, orientation="horizontal", spine_height_cm=21, spine_thickness_cm=2),
             Book(id="d", shelf="S", position=4, orientation="vertical", spine_thickness_cm=4)]
    assert shelf_run_cm(books) == 3 + 24 + 4


def test_packet_keeps_contract_fields():
    d = ClaimPacket().model_dump()
    for k in ("sweep", "room", "books", "items", "totals", "review_queue"):
        assert k in d
    for k in ("length_m", "width_m", "height_m", "floor_area_m2", "wall_area_m2", "shelved_wall_area_m2", "scale_method", "confidence"):
        assert k in d["room"]
    b = Book().model_dump()
    for k in ("id", "shelf", "position", "frame_ref", "status", "title", "author", "edition", "isbn", "spine_height_cm",
              "spine_thickness_cm", "id_confidence", "replacement_cost", "used_value"):
        assert k in b
    assert set(b["replacement_cost"]) >= {"amount", "source", "url", "retrieved_at", "converted"}
    assert set(b["used_value"]) >= {"amount", "source", "url", "retrieved_at", "condition_assumed"}
    # unknown means empty, never a made-up default
    assert b["title"] == "" and b["spine_height_cm"] is None and b["replacement_cost"]["amount"] is None


# ---------- identification ----------

CANDS = [
    {"title": "The Remains of the Day", "authors": ["Kazuo Ishiguro"], "publisher": "Vintage", "isbn13": "9780679731726", "published": "1990"},
    {"title": "Never Let Me Go", "authors": ["Kazuo Ishiguro"], "publisher": "Vintage", "isbn13": "9781400078776", "published": "2006"},
]


def test_identify_clear_spine():
    sp = {"spine_text": "THE REMAINS OF THE DAY KAZUO ISHIGURO VINTAGE", "title": "The Remains of the Day",
          "author": "Kazuo Ishiguro", "publisher": "Vintage", "legibility": "clear"}
    r = identify.decide(sp, CANDS)
    assert r["status"] == "identified" and r["candidate"]["title"] == "The Remains of the Day"
    assert not r["low_confidence"] and r["edition_confirmed"]


def test_identify_author_only_does_not_pick_a_title():
    sp = {"spine_text": "ISHIGURO", "title": "", "author": "Ishiguro", "publisher": "", "legibility": "partial"}
    r = identify.decide(sp, CANDS)
    assert r["status"] == "unidentified"


def test_identify_unreadable_never_guesses():
    r = identify.decide({"spine_text": "", "legibility": "unreadable"}, CANDS)
    assert r["status"] == "unidentified"


def test_identify_no_publisher_means_no_edition():
    sp = {"spine_text": "Never Let Me Go Ishiguro", "title": "Never Let Me Go", "author": "Ishiguro", "publisher": "", "legibility": "clear"}
    r = identify.decide(sp, CANDS)
    assert r["status"] == "identified" and not r["edition_confirmed"]


# ---------- scale ----------

def test_reference_sheet_measured_from_pixels():
    img = np.full((1200, 1600, 3), 60, np.uint8)
    # a letter sheet 279.4 px tall -> 10 px/cm
    cv2.rectangle(img, (500, 300), (500 + 216, 300 + 279), (245, 245, 245), -1)
    m = scale.measure_reference(img, [300, 500, 579, 716], "letter")
    assert m["method"] == "contour"
    assert m["px_per_cm"] == pytest.approx(10, rel=0.03)


def test_scale_propagates_through_shared_books(tmp_path):
    (tmp_path / "frames").mkdir()

    def obs(frame, h_px):
        return {"frame": frame, "box_px": [0, 0, h_px, 30], "det": {"orientation": "vertical", "fully_in_frame": True}, "img_wh": [100, 100]}

    tracks = [
        {"id": "B1", "kind": "book", "observations": [obs("a.jpg", 240)]},
        {"id": "B2", "kind": "book", "observations": [obs("a.jpg", 210), obs("b.jpg", 420)]},
        {"id": "B3", "kind": "book", "observations": [obs("a.jpg", 180), obs("b.jpg", 360)]},
    ]
    # frame a has a catalogue height for B1 (24 cm -> 10 px/cm); frame b only shares B2, B3 with a,
    # so it must inherit 20 px/cm through them
    res = scale.compute(tmp_path, ["a.jpg", "b.jpg"], {}, tracks, {"B1": 24.0}, "letter")
    assert res["frames"]["a.jpg"]["px_per_cm"] == pytest.approx(10)
    assert res["frames"]["b.jpg"]["px_per_cm"] == pytest.approx(20)
    assert res["frames"]["b.jpg"]["source"].startswith("propagated")


# ---------- tracking ----------

def test_tracking_counts_each_book_once_across_overlapping_frames(tmp_path):
    (tmp_path / "frames").mkdir()
    rng = np.random.default_rng(0)
    world = (rng.random((1000, 2400)) * 255).astype(np.uint8)
    world = cv2.GaussianBlur(world, (5, 5), 0)
    world = cv2.cvtColor(world, cv2.COLOR_GRAY2BGR)
    W, H = 1600, 1000
    shifts = [0, 300, 600]
    books_world_x = [100, 400, 700, 1000, 1300, 1600, 1900, 2200]  # 8 books
    dets = {}
    for i, sx in enumerate(shifts):
        name = f"f{i}.jpg"
        cv2.imwrite(str(tmp_path / "frames" / name), world[:, sx:sx + W])
        spines = []
        for bx in books_world_x:
            x0 = bx - sx
            if 0 <= x0 and x0 + 80 <= W:
                spines.append({"box_2d": [200, int(x0 / W * 1000), 800, int((x0 + 80) / W * 1000)], "orientation": "vertical",
                               "spine_text": "", "legibility": "unreadable", "fully_in_frame": True})
        dets[name] = {"spines": spines, "items": []}
    res = tracking.build_tracks(tmp_path, list(dets), dets)
    books = [t for t in res["tracks"] if t["kind"] == "book"]
    visible = {bx for bx in books_world_x if any(0 <= bx - sx and bx - sx + 80 <= W for sx in shifts)}
    assert len(books) == len(visible)
    assert all(l["ok"] for l in res["links"])


def test_iou():
    assert tracking.iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1
    assert tracking.iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0


# ---------- capture quality / keyframes ----------

def _spines_image():
    img = np.full((1920, 1080, 3), 230, np.uint8)
    for x in range(40, 1040, 60):  # dark spine edges with text-like marks
        cv2.rectangle(img, (x, 300), (x + 25, 1500), (40, 40, 40), -1)
        for y in range(320, 1480, 40):
            cv2.putText(img, "A", (x + 2, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    return img


def test_blur_detection():
    sharp = _spines_image()
    blurry = cv2.GaussianBlur(sharp, (31, 31), 10)
    assert "blurry" not in quality.problems(quality.score(sharp))
    assert "blurry" in quality.problems(quality.score(blurry))


def test_motion_blur_detection():
    """A phone panned sideways smears in one direction only; Laplacian variance missed this on a real sweep."""
    img = _spines_image()
    smeared = cv2.filter2D(img, -1, np.ones((1, 45)) / 45)
    assert "blurry" not in quality.problems(quality.score(img))
    assert "blurry" in quality.problems(quality.score(smeared))


def test_keyframes_pick_sharpest_and_report_gaps():
    frames = [{"frame": "a", "t": 0.1, "blur": 100, "glare": 0, "brightness": 120},
              {"frame": "b", "t": 0.6, "blur": 300, "glare": 0, "brightness": 120},
              {"frame": "c", "t": 1.2, "blur": 10, "glare": 0, "brightness": 120}]
    r = keyframes.select(frames)
    assert r["keyframes"] == ["b"]
    assert r["unusable_windows"][0]["frame"] == "c"


# ---------- pricing ----------

def test_clean_drops_lots_and_outliers():
    ls = [{"title": "Never Let Me Go Ishiguro", "price": p, "url": ""} for p in (9, 10, 11, 12)]
    ls += [{"title": "Never Let Me Go lot of 5 books", "price": 30, "url": ""},
           {"title": "Never Let Me Go signed", "price": 400, "url": ""},
           {"title": "Never Let Me Go - First Edition, First Printing", "price": 540, "url": ""}]
    kept = clean(ls, "Never Let Me Go")
    assert sorted(l["price"] for l in kept) == [9, 10, 11, 12]
    assert percentile([1, 2, 3, 4, 5], 0.5) == 3


def test_appraisal_rules():
    assert book_appraisal_reasons({"rarity_cues": "signed by author"}, None, set(), None, 150)
    assert book_appraisal_reasons({}, None, {"first_edition"}, None, 150)
    assert book_appraisal_reasons({}, None, set(), 200, 150)
    assert not book_appraisal_reasons({"spine_text": "Dune"}, {"published": "1965"}, set(), 12, 150)
    assert item_needs_appraisal("art", set())
    assert item_needs_appraisal("art", {"is_print"}) is None
    assert item_needs_appraisal("lamp", set()) is None


# ---------- room ----------

def test_room_rectangle_from_four_walls():
    walls = [{"length_cm": 400, "height_cm": 250, "openings_m2": 1.6}, {"length_cm": 300, "height_cm": 252, "openings_m2": 0},
             {"length_cm": 410, "height_cm": 248, "openings_m2": 0}, {"length_cm": 295, "height_cm": 250, "openings_m2": 1.0}]
    r = room.summarise(walls, [{"dimensions_cm": {"w": 80, "h": 200}}])
    assert r["length_m"] == 4.05 and r["width_m"] == 2.98
    assert r["floor_area_m2"] == pytest.approx(4.05 * 2.975, rel=0.01)
    assert r["wall_area_m2"] == pytest.approx(2 * (4.05 + 2.975) * 2.5 - 2.6, rel=0.01)
    assert r["shelved_wall_area_m2"] == 1.6
    assert r["floor_area_ft2"] == pytest.approx(r["floor_area_m2"] * 10.7639, rel=0.01)
    assert r["confidence"] >= 0.6


def test_room_not_computed_from_too_few_walls():
    r = room.summarise([{"length_cm": 400, "height_cm": 250}], [])
    assert r.get("floor_area_m2") is None and r["confidence"] == 0


def test_measure_wall_with_door_scale():
    det = {"room": {"view": "wall_overview", "left_corner_x": 100, "right_corner_x": 900, "floor_line_y": 900,
                    "ceiling_line_y": 100, "doors": [[200, 600, 850, 750]], "windows": []}}
    # door is 650/1000 of 1000 px = 650 px tall -> 203.2 cm => 3.2 px/cm; wall 800 px wide (w=1000) -> 250 cm
    r = room.measure_wall(det, (1000, 1000), [], None)
    assert r["length_cm"] == pytest.approx(800 / (650 / 203.2), rel=0.01)
    assert r["height_cm"] == pytest.approx(800 / (650 / 203.2), rel=0.01)


def test_cut_off_sliver_at_frame_edge_is_not_a_new_book():
    full_warped = [200, -50, 800, 24]   # previous frame's box mapped into this frame, mostly off the left edge
    sliver = [198, 0, 818, 23]          # what the model boxes in this frame: the visible 23 px
    assert tracking.iou(sliver, full_warped) < tracking.IOU_MATCH
    assert tracking.overlap_min(sliver, full_warped) >= tracking.EDGE_OVERLAP_MATCH


def test_clean_drops_real_world_non_single_copies():
    titles = ["25+ Copies Paperback Book Never Let Me Go by Kazuo Ishiguro", "Kazuo Ishiguro 2 Books Collection Set (Never Let Me Go)",
              "Never Let Me Go - Audiobook by Kazuo Ishiguro", "Never Let Me Go by Kazuo Ishiguro (25 copies)",
              "Never Let Me Go Kindle Edition"]
    keep = ["Ishiguro Kazuo Never Let Me Go Twentieth Anniversary Edition", "Never Let Me Go"]
    ls = [{"title": t, "price": 10.0, "url": ""} for t in titles + keep]
    assert [l["title"] for l in clean(ls, "Never Let Me Go")] == keep


def test_used_above_new_goes_to_review():
    from pipeline.packet import review_queue
    pk = ClaimPacket(books=[Book(id="B1", status="identified", id_confidence=0.95, spine_height_cm=20,
                                 replacement_cost=BookPrice(amount=14.0), used_value=UsedValue(amount=17.7, sample_size=5))])
    pk.room.confidence = 1
    assert any("above the new price" in r.reason for r in review_queue(pk, []))


def test_series_volume_must_match():
    """'BLEACH 17' shares every word with 'Bleach, Vol. 1'; a real library sweep matched all volumes to vol 1."""
    cands = [{"title": "Bleach, Vol. 1", "authors": ["Tite Kubo"], "publisher": "VIZ", "isbn13": "9781591164418"},
             {"title": "Bleach", "authors": ["Tite Kubo"], "publisher": "VIZ", "isbn13": "9781591160001"}]
    sp = {"spine_text": "BLEACH 17", "title": "BLEACH", "author": "", "publisher": "", "volume": "17", "legibility": "clear"}
    assert identify.score_candidate(sp, cands[0]) <= identify.VOLUME_MISMATCH
    r = identify.decide(sp, cands)
    assert r["status"] == "unidentified" or (r["candidate"]["title"] == "Bleach" and r["low_confidence"])
    sp1 = {**sp, "spine_text": "BLEACH 1", "volume": "1"}
    assert identify.decide(sp1, cands)["candidate"]["title"] == "Bleach, Vol. 1"
    # older detections without a volume field: number taken from spine text, not from the title
    old = {"spine_text": "BLEACH 17", "title": "BLEACH", "author": "", "publisher": "", "legibility": "clear"}
    assert identify.score_candidate(old, cands[0]) <= identify.VOLUME_MISMATCH
    novel = {"spine_text": "1984 GEORGE ORWELL", "title": "1984", "author": "George Orwell", "publisher": "", "legibility": "clear"}
    assert identify.score_candidate(novel, {"title": "1984", "authors": ["George Orwell"]}) >= identify.ACCEPT


def test_text_merge_keeps_series_volumes_apart():
    """'BLACK BUTLER 3' and 'BLACK BUTLER 4' are 93% similar as text but are two books; a re-captured
    'BLACK BUTLER 3' in a later segment is the same book."""
    def tr(tid, seg, text, vol=None):
        det = {"spine_text": text, "legibility": "clear", "fully_in_frame": True}
        if vol is not None:
            det["volume"] = vol
        return tracking.Track(tid, "book", [{"frame": f"f{tid}", "idx": 0, "box_px": [0, 0, 100, 10], "det": det}], seg)
    out = tracking.merge_by_text([tr("B1", 0, "BLACK BUTLER 3", "3"), tr("B2", 1, "BLACK BUTLER 4", "4"),
                                  tr("B3", 2, "BLACK BUTLER 3", "3"), tr("B4", 3, "BLACK BUTLER 4")])
    assert sorted(t.id for t in out) == ["B1", "B2"]  # B3 joins B1; B4 (number from text) joins B2


def test_clean_drops_sets_premium_foreign_and_wrong_volume():
    """Real Google Shopping titles from a library sweep that pushed single manga volumes over the appraisal
    threshold ($155-216 'market price' for a $10 paperback)."""
    L = lambda t, p: {"title": t, "price": p}
    listings = [
        L("Komi Can't Communicate, Vol. 29", 10.51),
        L("Komi Can't Communicate Vol. 29", 25.80),
        L("Komi Can't Communicate, Vol. 29 By Oda, Tomohito [royaledition]", 215.98),   # premium rebind
        L("Komi Can't Communicate, Vol. 30 By Oda, Tomohito [royaledition]", 194.39),
        L("Komi Can't Communicate Manga Series 1-29 In English", 250.00),               # range
        L("Komi Can't Communicate Tomohito Oda Volumes 1,2 & 3", 26.97),                # list of volumes
        L("KOMI CAN'T COMMUNICATE MANGA VOL.1-29 ENGLISH COMIC BOOK FULL SET", 149.03),
        L("Komi Can't Communicate Vol. 30", 6.58),                                      # wrong volume
        L("Komi Can't Communicate Vol. 29 Japanese Manga", 12.00),                      # other language
        L("코미 양은 29", 9.00),
    ]
    kept = clean(listings, expect_title="Komi can't communicate 29")
    assert sorted(l["price"] for l in kept) == [10.51, 25.80]


def test_clean_keeps_years_and_isbns():
    L = lambda t, p: {"title": t, "price": p}
    kept = clean([L("Batman Sunday Classics 1943-1946 hardcover", 40.0),
                  L("Kagurabachi 4 by Hokazono, Takeru (9783551806703)", 11.0)], expect_title="Batman Sunday Classics")
    assert [l["price"] for l in kept] == [40.0]
    kept = clean([L("Kagurabachi 4 by Hokazono, Takeru (9781974750177)", 11.0),
                  L("Kagurabachi Vol. 4 1st Print Obi Shrink Wrapped", 100.0)], expect_title="Kagurabachi, Vol. 4")
    assert [l["price"] for l in kept] == [11.0]


def test_box_set_candidate_does_not_match_single_spine():
    sp = {"spine_text": "KAGURABACHI 1", "title": "KAGURABACHI", "author": "", "publisher": "", "volume": "1",
          "legibility": "clear"}
    assert identify.score_candidate(sp, {"title": "Kagurabachi, Vol. 1-5", "authors": ["Takeru Hokazono"]}) <= identify.VOLUME_MISMATCH
    assert identify.score_candidate(sp, {"title": "Kagurabachi, Vol. 1", "authors": ["Takeru Hokazono"]}) >= identify.ACCEPT


def test_clean_two_listings_far_apart_keeps_ordinary_copy():
    L = lambda t, p: {"title": t, "price": p}
    kept = clean([L("Phantom of the Idol 3", 167.5), L("Phantom of the Idol 3", 10.99)], expect_title="Phantom of the Idol 3")
    assert [l["price"] for l in kept] == [10.99]
    kept = clean([L("Gallant", 12.0), L("Gallant", 18.0)], expect_title="Gallant")
    assert len(kept) == 2


def test_still_keyframes_are_skipped(tmp_path):
    import cv2
    import numpy as np
    from pipeline import keyframes as K
    (tmp_path / "frames").mkdir()
    a = np.zeros((640, 480), dtype=np.uint8)
    for i in range(0, 480, 60):  # book-spine-like vertical bands
        a[:, i:i + 30] = 200
    a[100:250, :] = 90
    b = np.roll(a, 30, axis=1)  # camera panned by half a spine
    for name, img in (("f1.jpg", a), ("f2.jpg", a), ("f3.jpg", a), ("f4.jpg", b)):
        cv2.imwrite(str(tmp_path / "frames" / name), img)
    kept, still = K.drop_still(tmp_path, ["f1.jpg", "f2.jpg", "f3.jpg", "f4.jpg"])
    assert kept == ["f1.jpg", "f4.jpg"]
    assert still == ["f2.jpg", "f3.jpg"]


def _cand(title, authors=()):
    return {"title": title, "authors": list(authors), "publisher": "", "isbn13": ""}


def test_one_word_spine_is_not_a_confident_longer_title():
    # final sweep 151104: "SOLITAIRE" -> "Desert Solitaire", "FERAL" -> "Gone Feral", "CIVIL WAR" -> an encyclopedia
    for spine, wrong in [("SOLITAIRE", "Desert solitaire"), ("FERAL", "Gone Feral: Tracking My Dad Through the Wild"),
                         ("CIVIL WAR", "The Encyclopedia of Civil War Medicine"),
                         ("HEARTSTRINGS", "And Now, Back to You: Série Heartstrings")]:
        sp = {"spine_text": spine, "legibility": "clear"}
        assert identify.score_candidate(sp, _cand(wrong, ["Someone Else"])) < identify.ACCEPT, wrong
    # the exact title still wins when it is a candidate
    sp = {"spine_text": "SOLITAIRE", "legibility": "clear"}
    r = identify.decide(sp, [_cand("Desert solitaire", ["Edward Abbey"]), _cand("Solitaire", ["Alice Oseman"])])
    assert r["candidate"]["title"] == "Solitaire"


def test_author_on_spine_keeps_a_cut_off_or_series_title():
    sp = {"spine_text": "STEELSTRIKE MARIE LU", "legibility": "clear"}
    assert identify.score_candidate(sp, _cand("Steelstriker", ["Marie Lu"])) >= identify.ACCEPT
    sp = {"spine_text": "THE CHAMPION TARAN MATHARU", "legibility": "clear"}
    assert identify.score_candidate(sp, _cand("Contender : the Champion", ["Taran Matharu"])) >= identify.ACCEPT


def _scale_tracks(frame, n=5, px=300):
    return [{"id": f"T{i}", "kind": "book", "observations": [
        {"frame": frame, "box_px": [100, 10 + 40 * i, 100 + px, 40 + 40 * i], "det": {"orientation": "vertical"}}]}
        for i in range(n)]


def test_reference_cut_off_by_photo_edge_is_ignored(tmp_path):
    # final sweep 151104 f_000094: a wall poster cut off at the top was taken for the letter sheet
    det = {"f1.jpg": {"reference_object": {"present": True, "kind": "letter", "box_2d": [0, 298, 201, 526]}}}
    s = scale.compute(tmp_path, ["f1.jpg"], det, _scale_tracks("f1.jpg"), {}, "letter")
    assert not s["frames"].get("f1.jpg", {}).get("source", "").startswith("reference_object")


def test_reference_giving_implausible_book_sizes_is_dropped(tmp_path, monkeypatch):
    import cv2 as _cv2
    (tmp_path / "frames").mkdir()
    _cv2.imwrite(str(tmp_path / "frames" / "f1.jpg"), np.zeros((1000, 1000, 3), np.uint8))
    det = {"f1.jpg": {"reference_object": {"present": True, "kind": "letter", "box_2d": [300, 300, 600, 500]}}}
    # 300 px books at 25 px/cm -> 12 cm: not plausible, so this "sheet" is not trusted
    monkeypatch.setattr(scale, "measure_reference", lambda img, box, kind: {"px_per_cm": 25.0, "method": "contour"})
    s = scale.compute(tmp_path, ["f1.jpg"], det, _scale_tracks("f1.jpg"), {}, "letter")
    assert not s["frames"].get("f1.jpg", {}).get("source", "").startswith("reference_object")
    # 300 px at 13 px/cm -> 23 cm: plausible, kept
    monkeypatch.setattr(scale, "measure_reference", lambda img, box, kind: {"px_per_cm": 13.0, "method": "contour"})
    s = scale.compute(tmp_path, ["f1.jpg"], det, _scale_tracks("f1.jpg"), {}, "letter")
    assert s["frames"]["f1.jpg"]["source"].startswith("reference_object")


def test_short_titles_for_pricing():
    from pipeline.pricing import short_titles, surname
    assert short_titles("Fear Street Novel - The Dead Boyfriend") == ["The Dead Boyfriend"]
    assert short_titles("A Girl Named Rosa: The True Story of Rosa Parks") == ["A Girl Named Rosa"]
    assert short_titles("Kill You Last") == []
    assert surname("Robert Lawrence Stine, Brandon Dorman") == "Stine"
    assert short_titles("Batman: Private Casebook") == []          # one word is a franchise
    assert short_titles("Bleach (3-in-1 Edition), Vol. 9") == []   # a volume is never shortened
    assert short_titles("Avatar: The High Ground Volume 3") == []
