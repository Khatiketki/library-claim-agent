"""Stage 7: room dimensions and surface areas, from the same sweep.

The live agent asks the user to show each wall corner to corner, and records a `wall` marker
(mark_wall tool) when a full wall is in view. For each marker the sharpest frame within +-1.5 s is used.

Per wall frame (the vision model gives corner x positions and floor/ceiling line y positions; boxes of
doors/windows/shelving):
  * wall height in px  = floor_line_y - ceiling_line_y
  * scale for that wall, best first:
      - a shelving unit on that wall whose real height is already known from the book scale (items stage)
      - a door: interior doors are a standard height (DOOR_HEIGHT_CM, configurable per country)
      - the ceiling height already measured on another wall (ceiling height is the same all round)
  * wall length = (right_corner_x - left_corner_x) px / px_per_cm

Room: length = mean of walls 1 & 3, width = mean of walls 2 & 4. If opposite walls disagree by more than
15 %, or more than 4 walls were marked, the room is flagged as non-rectangular / inconsistent and the
rectangle is an approximation (noted in shape_note and the review queue).

Accuracy caveat (be honest in the report): the corner-to-corner span is measured in the image plane, so
a wall filmed at an angle comes out short. The agent asks the user to face each wall squarely.
"""
from __future__ import annotations

import os
import statistics

M2_TO_FT2 = 10.7639
DOOR_HEIGHT_CM = float(os.getenv("DOOR_HEIGHT_CM", "203.2"))  # US standard interior door, 80 in
DOOR_AREA_M2 = DOOR_HEIGHT_CM / 100 * 0.81
OPPOSITE_TOLERANCE = 0.15


def pick_wall_frames(markers: list[dict], frames: list[dict], detections: dict) -> list[dict]:
    """For each wall marker choose the best detected frame near its timestamp."""
    walls = []
    for m in markers:
        near = [f for f in frames if abs(f["t"] - m["t"]) <= 1.5 and f["frame"] in detections and "error" not in detections[f["frame"]]]
        good = [f for f in near if detections[f["frame"]]["room"].get("view") == "wall_overview"] or near
        if not good:
            walls.append({"label": m.get("label", ""), "t": m["t"], "frame": None, "problem": "no detected frame near marker"})
            continue
        best = max(good, key=lambda f: f["blur"])
        walls.append({"label": m.get("label", ""), "t": m["t"], "frame": best["frame"]})
    return walls


def measure_wall(det: dict, img_wh: tuple[int, int], shelving_heights_cm: list[tuple[list[int], float]],
                 known_ceiling_cm: float | None) -> dict:
    w, h = img_wh
    r = det["room"]
    out: dict = {"problems": []}
    if r.get("floor_line_y") is None or r.get("ceiling_line_y") is None:
        out["problems"].append("floor or ceiling line not visible")
        return out
    wall_px_h = (r["floor_line_y"] - r["ceiling_line_y"]) / 1000 * h
    if wall_px_h <= 0:
        out["problems"].append("floor/ceiling lines inconsistent")
        return out

    px_per_cm, source = None, ""
    if shelving_heights_cm:  # a shelving unit with known height on this wall
        b, cm = max(shelving_heights_cm, key=lambda x: x[1])
        px_per_cm, source = ((b[2] - b[0]) / 1000 * h) / cm, f"shelving unit height {cm:.0f} cm"
    elif r.get("doors"):
        b = max(r["doors"], key=lambda b: b[2] - b[0])
        px_per_cm, source = ((b[2] - b[0]) / 1000 * h) / DOOR_HEIGHT_CM, f"standard door height {DOOR_HEIGHT_CM:.0f} cm"
    elif known_ceiling_cm:
        px_per_cm, source = wall_px_h / known_ceiling_cm, "ceiling height from another wall"
    if not px_per_cm:
        out["problems"].append("no scale reference on this wall")
        return out

    out["height_cm"] = wall_px_h / px_per_cm
    out["scale_source"] = source
    if r.get("left_corner_x") is not None and r.get("right_corner_x") is not None:
        out["length_cm"] = (r["right_corner_x"] - r["left_corner_x"]) / 1000 * w / px_per_cm
    else:
        out["problems"].append("both corners not in frame")
    out["openings_m2"] = sum(((b[2] - b[0]) / 1000 * h / px_per_cm) * ((b[3] - b[1]) / 1000 * w / px_per_cm) / 1e4
                             for b in (r.get("doors") or []) + (r.get("windows") or []))
    return out


def summarise(walls: list[dict], shelving_items: list[dict]) -> dict:
    """walls: measured walls in sweep order. shelving_items: items with category shelving and dimensions."""
    lengths = [w.get("length_cm") for w in walls]
    heights = [w["height_cm"] for w in walls if w.get("height_cm")]
    room = {"walls": walls, "scale_method": "", "confidence": 0.0, "shape_note": ""}
    notes, conf = [], 0.8

    if len(walls) < 4 or sum(1 for l in lengths[:4] if l) < 2:
        room["shape_note"] = f"only {sum(1 for l in lengths if l)} wall length(s) measured; room dimensions not computed"
        room["confidence"] = 0.0
    else:
        a = [l for l in (lengths[0], lengths[2] if len(lengths) > 2 else None) if l]
        b = [l for l in (lengths[1], lengths[3] if len(lengths) > 3 else None) if l]
        if not a or not b:
            room["shape_note"] = "need at least one measured wall in each direction"
        else:
            L, W = statistics.mean(a) / 100, statistics.mean(b) / 100
            for pair, name in ((a, "length"), (b, "width")):
                if len(pair) == 2 and abs(pair[0] - pair[1]) / max(pair) > OPPOSITE_TOLERANCE:
                    notes.append(f"opposite walls disagree on {name} ({pair[0]:.0f} vs {pair[1]:.0f} cm)")
                    conf -= 0.25
                elif len(pair) == 1:
                    notes.append(f"{name} from one wall only")
                    conf -= 0.15
            if len(walls) > 4:
                notes.append(f"{len(walls)} walls marked: room is not a simple rectangle; treated as its bounding rectangle")
                conf -= 0.2
            room.update(length_m=round(L, 2), width_m=round(W, 2))
            if heights:
                H = statistics.median(heights) / 100
                openings = sum(w.get("openings_m2", 0) for w in walls)
                room.update(
                    height_m=round(H, 2),
                    floor_area_m2=round(L * W, 2),
                    wall_area_m2=round(2 * (L + W) * H - openings, 2),
                )
                notes.append(f"wall area is net of {openings:.2f} m2 of doors/windows")
            else:
                room.update(floor_area_m2=round(L * W, 2))
                notes.append("ceiling height not measured; wall area not computed")
            room["shape_note"] = "; ".join(notes) or "rectangular; opposite walls agree"
            room["confidence"] = round(max(conf, 0.1), 2)

    shelved = [it["dimensions_cm"]["w"] * it["dimensions_cm"]["h"] / 1e4 for it in shelving_items
               if it["dimensions_cm"].get("w") and it["dimensions_cm"].get("h")]
    room["shelved_wall_area_m2"] = round(sum(shelved), 2) if shelved else None
    for k in ("floor_area", "wall_area", "shelved_wall_area"):
        v = room.get(f"{k}_m2")
        room[f"{k}_ft2"] = round(v * M2_TO_FT2, 1) if v is not None else None
    room["scale_method"] = "; ".join(sorted({w.get("scale_source", "") for w in walls if w.get("scale_source")})) or "none"
    return room
