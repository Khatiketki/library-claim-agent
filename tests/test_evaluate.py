import csv
import json

from eval.evaluate import evaluate
from pipeline.schema import Book, BookPrice, ClaimPacket, Item, Room


def test_evaluate_counts_misses_and_wrong_titles(tmp_path):
    rows = [{"shelf_unit": 1, "position": i, "title": t, "author": "", "legible": "y" if t else "n",
             "height_cm": h, "thickness_cm": "2" if h else "", "price_new": p, "price_used": "", "price_source": "", "packet_id": ""}
            for i, (t, h, p) in enumerate([("Dune", "24", "20"), ("Emma", "20", ""), ("", "", "")])]
    with open(tmp_path / "books.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    (tmp_path / "items.csv").write_text("category,description\nlamp,floor lamp\nart,portrait\n", encoding="utf-8")
    (tmp_path / "room.json").write_text(json.dumps({"floor_area_m2": 12, "wall_area_m2": 30}), encoding="utf-8")
    p = ClaimPacket(books=[Book(id="B1", status="identified", title="Dune", id_confidence=0.95, spine_height_cm=23, spine_thickness_cm=2.1,
                                replacement_cost=BookPrice(amount=22)),
                           Book(id="B2", status="identified", title="Moby Dick", id_confidence=0.9),
                           Book(id="B3", status="unidentified")],
                    items=[Item(id="I1", category="lamp")], room=Room(floor_area_m2=12.5, wall_area_m2=40))
    p.totals.book_count = 3
    res = {r["measure"]: r for r in evaluate(p.model_dump(), tmp_path)}
    assert res["Book count"]["pass"]
    assert not res["Title identification"]["pass"]  # Moby Dick is confidently wrong, Emma missed
    assert res["Book prices"]["pass"]
    assert not res["Non-book items"]["pass"]
    assert res["Floor area"]["pass"] and not res["Wall area"]["pass"]
