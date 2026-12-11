"""Score a claim packet against hand-collected ground truth, one line per pass bar.

    python -m eval.evaluate sweeps/<id>/claim_packet.json eval/ground_truth   > results.md

Ground truth folder (templates in eval/ground_truth_template/):
  books.csv   one row per physical book: shelf_unit, position, title, author, legible (y/n),
              height_cm, thickness_cm (fill for your 20 hand-measured spines),
              price_new, price_used, price_source (fill for your 15 hand-checked prices),
              packet_id (optional: the packet book id, to link books the system could not identify)
  items.csv   one row per non-book item: category, description
  room.json   {"length_m", "width_m", "height_m", "floor_area_m2", "wall_area_m2", "shelved_wall_area_m2"}

Matching is by title for identified books (or by packet_id when given). Every miss counts: accuracy is
reported over ALL ground-truth rows, not only the shelves that worked.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from rapidfuzz import fuzz


def _norm(s):
    return " ".join("".join(c.lower() if c.isalnum() else " " for c in (s or "")).split())


def same_title(a, b) -> bool:
    return fuzz.token_set_ratio(_norm(a), _norm(b)) >= 90


def rel_err(got, true):
    if got is None or not true:
        return None
    return abs(got - true) / true


def link(gt_books, packet_books):
    """gt row index -> packet book (or None). packet_id wins; else identified title match, each used once."""
    used, out = set(), {}
    by_id = {b["id"]: b for b in packet_books}
    for i, g in enumerate(gt_books):
        pid = (g.get("packet_id") or "").strip()
        if pid and pid in by_id:
            out[i] = by_id[pid]
            used.add(pid)
    for i, g in enumerate(gt_books):
        if i in out or not g.get("title"):
            continue
        for b in packet_books:
            if b["id"] not in used and b.get("title") and same_title(b["title"], g["title"]):
                out[i] = b
                used.add(b["id"])
                break
    return out


def evaluate(packet: dict, gt_dir: Path) -> list[dict]:
    gt_books = list(csv.DictReader(open(gt_dir / "books.csv", encoding="utf-8")))
    gt_items = list(csv.DictReader(open(gt_dir / "items.csv", encoding="utf-8")))
    gt_room = json.loads((gt_dir / "room.json").read_text(encoding="utf-8"))
    books = packet["books"]
    links = link(gt_books, books)
    rows = []
    # counts.json {"book_count": N}: a hand count of every book, for when books.csv holds only a sample
    counts_path = gt_dir / "counts.json"
    hand_count = json.loads(counts_path.read_text(encoding="utf-8")).get("book_count") if counts_path.exists() else None

    if not gt_books:  # room measured first; book sheet not filled in yet
        if hand_count:
            got_n = packet["totals"]["book_count"]
            e = abs(got_n - hand_count) / hand_count
            rows.append({"measure": "Book count", "bar": "within 5%",
                         "result": f"{got_n} vs {hand_count} hand-counted ({e:.1%} off)", "pass": e <= 0.05})
        else:
            rows.append({"measure": "Book count", "bar": "within 5%",
                         "result": "not measured (books.csv is empty)", "pass": False})
        for measure, bar in (("Title identification", ">=70% of legible correct, <=3% confidently wrong"),
                             ("Spine dimensions", "within 15% on a sample of 20"),
                             ("Book prices", "within 25% of hand-checked, sample of 15")):
            rows.append({"measure": measure, "bar": bar, "result": "not measured (books.csv is empty)", "pass": False})
        return rows + _items_room_time(packet, gt_items, gt_room)

    # book count
    true_n, got_n = hand_count or len(gt_books), packet["totals"]["book_count"]
    e = abs(got_n - true_n) / true_n
    rows.append({"measure": "Book count", "bar": "within 5%", "result": f"{got_n} vs {true_n} true ({e:.1%} off)", "pass": e <= 0.05})

    # titles
    legible = [i for i, g in enumerate(gt_books) if g.get("legible", "").lower().startswith("y")]
    correct = sum(1 for i in legible if i in links and links[i].get("title") and same_title(links[i]["title"], gt_books[i]["title"]))
    gt_titles = [g["title"] for g in gt_books if g.get("title")]
    confident = [b for b in books if b["status"] == "identified" and b["id_confidence"] >= 0.85]
    rate = correct / len(legible) if legible else 0
    sample = bool(hand_count) and len(gt_titles) < 0.9 * hand_count
    if sample:  # titles were hand-checked for a sample only: judge confident answers on those books alone
        checked = [links[i] for i in legible if i in links]
        wrong = [links[i] for i in legible if i in links and links[i]["status"] == "identified"
                 and links[i]["id_confidence"] >= 0.85 and not same_title(links[i]["title"], gt_books[i]["title"])]
        wrong_rate = len(wrong) / max(1, len(checked))
    else:
        wrong = [b for b in confident if not any(same_title(b["title"], t) for t in gt_titles)]
        wrong_rate = len(wrong) / max(1, len(books))
    if not legible:  # books.csv holds only a spine or price sample, so titles were not checked
        rows.append({"measure": "Title identification", "bar": ">=70% of legible correct, <=3% confidently wrong",
                     "result": "not measured (no rows marked legible in books.csv)", "pass": False})
    else:
      rows.append({"measure": "Title identification", "bar": ">=70% of legible correct, <=3% confidently wrong",
                 "result": f"{correct}/{len(legible)} legible correct ({rate:.0%}); {len(wrong)} confidently wrong ({wrong_rate:.1%}"
                           f"{' of the hand-checked sample' if sample else ''})"
                           + (f": {', '.join(b['id'] + ' ' + repr(b['title']) for b in wrong[:5])}" if wrong else ""),
                 "pass": rate >= 0.7 and wrong_rate <= 0.03})

    # spine dimensions
    measured = [i for i, g in enumerate(gt_books) if g.get("height_cm")]
    errs, missing = [], 0
    for i in measured:
        b = links.get(i)
        if not b or b.get("spine_height_cm") is None:
            missing += 1
            continue
        errs.append(max(rel_err(b["spine_height_cm"], float(gt_books[i]["height_cm"])) or 0,
                        rel_err(b["spine_thickness_cm"], float(gt_books[i]["thickness_cm"] or 0)) or 0))
    within = sum(1 for e in errs if e <= 0.15)
    rows.append({"measure": "Spine dimensions", "bar": "within 15% on a sample of 20",
                 "result": f"{within}/{len(measured)} within 15% (height and thickness); {missing} not linked/measured; "
                           f"median worst-axis error {sorted(errs)[len(errs) // 2]:.0%}" if errs else f"0/{len(measured)} measured",
                 "pass": len(measured) > 0 and within / len(measured) >= 0.8})

    # prices
    priced = [i for i, g in enumerate(gt_books) if g.get("price_new")]
    ok, n, detail = 0, 0, []
    for i in priced:
        b = links.get(i)
        got = b and b["replacement_cost"]["amount"]
        n += 1
        if got is None:
            detail.append(f"{gt_books[i]['title'][:25]}: none")
            continue
        e = rel_err(got, float(gt_books[i]["price_new"]))
        ok += e <= 0.25
    rows.append({"measure": "Book prices", "bar": "within 25% of hand-checked, sample of 15",
                 "result": f"{ok}/{n} within 25%" + (f"; missing: {'; '.join(detail[:5])}" if detail else ""),
                 "pass": n > 0 and ok / n >= 0.8})
    return rows + _items_room_time(packet, gt_items, gt_room)


def _items_room_time(packet: dict, gt_items: list, gt_room: dict) -> list[dict]:
    rows = []
    # items
    if not gt_items:
        rows.append({"measure": "Non-book items", "bar": ">=80% found with correct category",
                     "result": "not measured (items.csv is empty)", "pass": False})
    else:
        remaining = [it["category"] for it in packet["items"]]
        found = 0
        for g in gt_items:
            if g["category"] in remaining:
                remaining.remove(g["category"])
                found += 1
        rows.append({"measure": "Non-book items", "bar": ">=80% found with correct category",
                     "result": f"{found}/{len(gt_items)} found ({found / max(1, len(gt_items)):.0%}); {len(remaining)} extra detections",
                     "pass": found / max(1, len(gt_items)) >= 0.8})

    # room
    r = packet["room"]
    for key, label, bar in (("floor_area_m2", "Floor area", 0.10), ("wall_area_m2", "Wall area", 0.15)):
        e = rel_err(r.get(key), gt_room.get(key))
        rows.append({"measure": label, "bar": f"within {bar:.0%}",
                     "result": "not measured" if e is None else f"{r[key]} vs {gt_room[key]} m2 ({e:.1%} off)",
                     "pass": e is not None and e <= bar})

    # time to packet
    lat = packet.get("stage_metrics", {}).get("latency_s", {}).get("total_wall_clock")
    rows.append({"measure": "Time to packet", "bar": "under 5 minutes after sweep ends",
                 "result": f"{lat:.0f} s" if lat else "unknown", "pass": bool(lat and lat < 300)})
    return rows


def main():
    packet = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    rows = evaluate(packet, Path(sys.argv[2]))
    print("| Measure | Pass bar | Result | Pass |\n|---|---|---|---|")
    for r in rows:
        print(f"| {r['measure']} | {r['bar']} | {r['result']} | {'PASS' if r['pass'] else 'FAIL'} |")


if __name__ == "__main__":
    main()
