"""Room size fallback: monocular metric depth, used only when no wall could be measured with a size reference.

Apple Depth Pro (https://arxiv.org/abs/2410.02073) predicts, from a single photo, a depth map in metres and the
camera's focal length, so it needs no reference object. For each wide photo of the far wall (the vision model
gave its floor line, ceiling line and both corners):

  distance Z = median depth over the middle half of the wall (the wall faces the camera)
  height     = (floor_line_y - ceiling_line_y) px * Z / focal_px      (pinhole camera)
  width      = (right_corner_x - left_corner_x) px * Z / focal_px

Medians over several photos give the far wall's width and height; the camera-to-wall distance is the room depth,
assuming the sweep starts at the open side / entrance (the agent asks the user to start there). Floor = width x
depth; wall area = height x (width + 2 x depth) for three walls with an open fourth side.

Scale check: shelf boards on the far wall are converted to metres at the same scale; book shelves are usually
0.25-0.40 m apart, so a median gap outside that range means the depth scale is off. The room is then kept as the
model gave it but marked with a warning and confidence 0.15 (on the final sweep the gap came out near 0.46 m).

Accuracy caveat (reported in the packet): published benchmarks give depth error, not room-size error; on the
final sweep the photos agreed within about +-8 % (height, depth) and +-13 % (width). Confidence is set low and
the room always goes to the review queue.

Slow on a CPU (about 3 minutes per photo), so it is off unless ROOM_DEPTH_PHOTOS > 0, and every per-photo result
is cached in stages/depth_room.json. Needs the optional packages in requirements-depth.txt.
"""
from __future__ import annotations

import json
import math
import os
import statistics
from pathlib import Path

MODEL_ID = "apple/DepthPro-hf"
CONFIDENCE = 0.35
_model = None


def enabled_photos() -> int:
    return int(os.getenv("ROOM_DEPTH_PHOTOS", "0") or 0)


def pick_frames(detections: dict, frames: list[dict], n: int) -> list[str]:
    """Wide photos of one wall with floor, ceiling and both corners located, sharpest first."""
    blur = {f["frame"]: f.get("blur", 0) for f in frames}
    ok = []
    for f, d in detections.items():
        r = (d or {}).get("room") or {}
        if r.get("view") == "wall_overview" and None not in (r.get("floor_line_y"), r.get("ceiling_line_y"),
                                                              r.get("left_corner_x"), r.get("right_corner_x")):
            if r["floor_line_y"] > r["ceiling_line_y"] and r["right_corner_x"] > r["left_corner_x"]:
                ok.append(f)
    return sorted(ok, key=lambda f: -blur.get(f, 0))[:n]


def wall_from_depth(depth, focal_px: float, room_det: dict) -> dict:
    """Pure geometry on a depth map (numpy array H x W, metres). Unit-tested without the model."""
    import numpy as np
    H, W = depth.shape
    yf, yc = room_det["floor_line_y"] / 1000 * H, room_det["ceiling_line_y"] / 1000 * H
    xl, xr = room_det["left_corner_x"] / 1000 * W, room_det["right_corner_x"] / 1000 * W
    u0, u1 = int(xl + 0.25 * (xr - xl)), int(xr - 0.25 * (xr - xl))
    v0, v1 = int(yc + 0.25 * (yf - yc)), int(yf - 0.25 * (yf - yc))
    z = float(np.median(depth[v0:max(v1, v0 + 1), u0:max(u1, u0 + 1)]))
    return {"camera_to_wall_m": round(z, 2), "wall_height_m": round((yf - yc) * z / focal_px, 2),
            "wall_width_m": round((xr - xl) * z / focal_px, 2), "focal_px": round(focal_px, 1),
            "hfov_deg": round(math.degrees(2 * math.atan(W / 2 / focal_px)), 1)}


def _predict(path: Path):
    global _model
    import torch
    from PIL import Image
    from transformers import DepthProForDepthEstimation, DepthProImageProcessorFast
    if _model is None:
        _model = (DepthProImageProcessorFast.from_pretrained(MODEL_ID),
                  DepthProForDepthEstimation.from_pretrained(MODEL_ID).eval())
    proc, model = _model
    img = Image.open(path).convert("RGB")
    with torch.no_grad():
        out = model(**proc(images=img, return_tensors="pt"))
    post = proc.post_process_depth_estimation(out, target_sizes=[(img.size[1], img.size[0])])[0]
    return post["predicted_depth"].numpy(), float(post["focal_length"])


def estimate(sweep_root: Path, detections: dict, frames: list[dict], cache_path: Path, n: int) -> dict | None:
    """Per-photo measurements (cached) and their medians, or None when disabled, unavailable or no usable photo."""
    if n <= 0:
        return None
    chosen = pick_frames(detections, frames, n)
    if not chosen:
        return None
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    for f in chosen:
        if f in cache:
            continue
        try:
            depth, focal = _predict(sweep_root / "frames" / f)
        except ImportError as e:  # optional packages not installed
            return {"error": f"depth model not available: {e}".splitlines()[0]}
        cache[f] = wall_from_depth(depth, focal, detections[f]["room"])
        cache_path.write_text(json.dumps(cache, indent=1))
    per = {f: cache[f] for f in chosen}
    gaps = []
    for f, v in per.items():
        det = detections[f]
        if "img_h" not in v:
            from PIL import Image
            v["img_h"] = Image.open(sweep_root / "frames" / f).size[1]
        g = shelf_gap_px(det["room"], det.get("shelf_boards"), v["img_h"])
        if g:
            gaps.append(g * v["camera_to_wall_m"] / v["focal_px"])
    med = {k: round(statistics.median(v[k] for v in per.values()), 2)
           for k in ("camera_to_wall_m", "wall_height_m", "wall_width_m")}
    spread = {k: round((max(v[k] for v in per.values()) - min(v[k] for v in per.values())) / 2 / med[k], 3)
              for k in med}
    return {"photos": per, "median": med, "half_spread": spread, "model": MODEL_ID,
            "shelf_gap_m": round(statistics.median(gaps), 3) if gaps else None}


SHELF_GAP_M = (0.25, 0.40)  # usual vertical spacing of book shelves; outside it the depth scale is suspect
LOW_CONFIDENCE = 0.15


def shelf_gap_px(room_det: dict, boards: list, img_h: int) -> float | None:
    """Median vertical gap between shelf boards on the far wall (boards inside its corners and floor/ceiling)."""
    xl, xr = room_det["left_corner_x"], room_det["right_corner_x"]
    yc, yf = room_det["ceiling_line_y"], room_det["floor_line_y"]
    cols: dict[int, list[float]] = {}
    for b in boards or []:
        y0, x0, y1, x1 = b
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        if xl <= xm <= xr and yc <= ym <= yf and (x1 - x0) > (y1 - y0):
            cols.setdefault(round(xm / 50), []).append(ym)  # boards of one shelving section share an x position
    gaps = []
    for ys in cols.values():
        ys = sorted(ys)
        gaps += [b - a for a, b in zip(ys, ys[1:]) if b - a > 5]
    return statistics.median(gaps) / 1000 * img_h if gaps else None


def room_from_depth(est: dict, walls_marked: int) -> dict:
    """Room fields from the depth estimate. Three marked walls = open fourth side (not counted as wall)."""
    m = est["median"]
    gap = est.get("shelf_gap_m")
    scale_note, conf = "", CONFIDENCE
    if gap and not (SHELF_GAP_M[0] <= gap <= SHELF_GAP_M[1]):
        factor = gap / statistics.mean(SHELF_GAP_M)
        conf = LOW_CONFIDENCE
        scale_note = (f"WARNING: scale check failed: at this scale the shelf boards on the far wall are {gap:.2f} m apart, "
                      f"usual is {SHELF_GAP_M[0]:.2f}-{SHELF_GAP_M[1]:.2f} m, so the depth model reads the room about "
                      f"{factor:.1f}x too {'big' if factor > 1 else 'small'} (areas about {factor ** 2:.1f}x); "
                      "lengths and areas are left as the model gave them; ")
    w, d, h = m["wall_width_m"], m["camera_to_wall_m"], m["wall_height_m"]
    walls_len = w + 2 * d if walls_marked == 3 else 2 * (w + d)
    sp = est["half_spread"]
    return {
        "length_m": w, "width_m": d, "height_m": h,
        "floor_area_m2": round(w * d, 2), "wall_area_m2": round(h * walls_len, 2),
        "scale_method": f"monocular metric depth ({est['model']}), median of {len(est['photos'])} photos",
        "confidence": conf,
        "shape_note": scale_note + (f"estimated without a size reference: far wall {w} m wide x {h} m high, {d} m from the camera "
                       f"(taken as the room depth: assumes the sweep started at the open side); photos agree within "
                       f"+-{sp['wall_width_m']:.0%} width, +-{sp['wall_height_m']:.0%} height, +-{sp['camera_to_wall_m']:.0%} depth; "
                       f"wall area is gross ({'3 walls, open fourth side' if walls_marked == 3 else '4 walls'}), no openings subtracted; "
                       "check with a tape measure"),
        "depth_estimate": est,
    }
