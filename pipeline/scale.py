"""Stage 5a: metric scale (pixels per centimetre) for every keyframe.

Where scale comes from, best first:
1. reference_object  - a US Letter / A4 sheet or bank card the user props up against the shelf front.
                       The vision model only gives a rough box; the sheet's edges are measured here with
                       OpenCV (largest bright quadrilateral), so the number is a pixel measurement, not an estimate.
2. catalogue_height  - an identified book whose confirmed edition has a published height (Google Books
                       dimensions). Its spine height in pixels / its height in cm.
3. propagated        - a frame with no direct scale shares physical books with a frame that has one.
                       Each shared book's height in cm is known from the scaled frame, so
                       px_per_cm = shared book's pixel height / its cm height (median over shared books).
                       Repeated breadth-first; confidence decays per hop.
4. format_prior      - nothing else: assume the median upright book in the frame is a 21.6 cm trade
                       paperback. Low confidence, always sent to review.

Assumption: books on one shelf are close to one plane (the shelf front), and the reference object sits in
that plane. Strong camera tilt breaks this; it is detected by the sheet's aspect ratio.
"""
from __future__ import annotations

import statistics
from pathlib import Path

import cv2
import numpy as np

from app.config import REFERENCE_OBJECTS_CM

FORMAT_PRIOR_CM = 21.6
EDGE = 5                         # box coordinate (0-1000) this close to the photo edge counts as cut off
PLAUSIBLE_BOOK_CM = (14.0, 35.0)  # median upright book height a real reference must give (mass-market to atlas)
HOP_DECAY = 0.85


def measure_reference(img: np.ndarray, box_px: list[float], kind: str) -> dict | None:
    """Measure a reference sheet/card inside a rough box. Returns px_per_cm and a quality note."""
    if kind not in REFERENCE_OBJECTS_CM:
        return None
    short_cm, long_cm = sorted(REFERENCE_OBJECTS_CM[kind])
    h, w = img.shape[:2]
    y0, x0, y1, x1 = box_px
    pad_y, pad_x = 0.15 * (y1 - y0), 0.15 * (x1 - x0)
    ys, ye = int(max(0, y0 - pad_y)), int(min(h, y1 + pad_y))
    xs, xe = int(max(0, x0 - pad_x)), int(min(w, x1 + pad_x))
    crop = img[ys:ye, xs:xe]
    if crop.size == 0:
        return None
    gray = cv2.GaussianBlur(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in contours:
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(approx) == 4 and cv2.contourArea(approx) > 0.2 * crop.shape[0] * crop.shape[1]:
            if best is None or cv2.contourArea(approx) > cv2.contourArea(best):
                best = approx
    if best is not None:
        p = best.reshape(4, 2).astype(float)
        sides = [float(np.linalg.norm(p[i] - p[(i + 1) % 4])) for i in range(4)]
        a, b = (sides[0] + sides[2]) / 2, (sides[1] + sides[3]) / 2
        long_px, short_px = max(a, b), min(a, b)
        aspect_err = abs((long_px / short_px) / (long_cm / short_cm) - 1)
        if aspect_err < 0.12:
            return {"px_per_cm": long_px / long_cm, "method": "contour", "aspect_err": round(aspect_err, 3)}
    # fallback: the model's box. Less precise, and it says so.
    long_px = max(y1 - y0, x1 - x0)
    return {"px_per_cm": long_px / long_cm, "method": "box_only", "aspect_err": None}


def _book_px_height(obs: dict) -> float:
    y0, x0, y1, x1 = obs["box_px"]
    return (y1 - y0) if obs["det"].get("orientation") == "vertical" else (x1 - x0)


def compute(
    sweep_root: Path,
    keyframes: list[str],
    detections: dict,
    tracks: list[dict],
    catalogue_heights: dict[str, float],
    reference_kind: str,
) -> dict:
    """catalogue_heights: track_id -> confirmed-edition height in cm (from identify stage)."""
    scale: dict[str, dict] = {}

    # 1. reference object
    for f in keyframes:
        det = detections.get(f, {})
        ref = det.get("reference_object") or {}
        if not ref.get("present"):
            continue
        b = ref["box_2d"]
        if min(b) <= EDGE or max(b) >= 1000 - EDGE:
            continue  # cut off by the photo edge: its full size is not visible (final sweep: a wall poster)
        img = cv2.imread(str(sweep_root / "frames" / f))
        h, w = img.shape[:2]
        box_px = [b[0] / 1000 * h, b[1] / 1000 * w, b[2] / 1000 * h, b[3] / 1000 * w]
        # The policyholder placed a known object (REFERENCE_OBJECT). The model often confuses Letter and A4,
        # which are 6% apart, so its guess is ignored unless no object was configured.
        kind = reference_kind if reference_kind in REFERENCE_OBJECTS_CM else ref.get("kind")
        m = measure_reference(img, box_px, kind)
        if m:
            conf = 0.9 if m["method"] == "contour" else 0.6
            scale[f] = {"px_per_cm": m["px_per_cm"], "source": f"reference_object:{kind}:{m['method']}", "confidence": conf, "hops": 0}

    # index observations by frame
    by_frame: dict[str, list[tuple[str, dict]]] = {}
    for t in tracks:
        if t["kind"] != "book":
            continue
        for o in t["observations"]:
            by_frame.setdefault(o["frame"], []).append((t["id"], o))

    # a reference whose scale makes this frame's books implausibly sized is not the sheet (it is a poster,
    # a sign, a box): drop it before it is propagated to other frames
    for f in [f for f, s in scale.items() if s["source"].startswith("reference_object")]:
        hs = [_book_px_height(o) / scale[f]["px_per_cm"] for _, o in by_frame.get(f, [])
              if o["det"].get("orientation") == "vertical"]
        if len(hs) >= 3 and not (PLAUSIBLE_BOOK_CM[0] <= statistics.median(hs) <= PLAUSIBLE_BOOK_CM[1]):
            del scale[f]

    # 2. catalogue heights
    for f, obs in by_frame.items():
        if f in scale:
            continue
        ests = [_book_px_height(o) / catalogue_heights[tid] for tid, o in obs if tid in catalogue_heights]
        if ests:
            scale[f] = {"px_per_cm": statistics.median(ests), "source": f"catalogue_height(n={len(ests)})", "confidence": 0.75, "hops": 0}

    # 3. propagate through shared books (breadth-first)
    changed = True
    while changed:
        changed = False
        # cm height of each book from the best-scaled frame it appears in
        track_cm: dict[str, tuple[float, float]] = {}
        for f, obs in by_frame.items():
            if f not in scale:
                continue
            for tid, o in obs:
                cm = _book_px_height(o) / scale[f]["px_per_cm"]
                conf = scale[f]["confidence"]
                if tid not in track_cm or conf > track_cm[tid][1]:
                    track_cm[tid] = (cm, conf)
        for f, obs in by_frame.items():
            if f in scale:
                continue
            shared = [(_book_px_height(o) / track_cm[tid][0], track_cm[tid][1]) for tid, o in obs if tid in track_cm and track_cm[tid][0] > 0]
            if len(shared) >= 2:
                scale[f] = {
                    "px_per_cm": statistics.median(s for s, _ in shared),
                    "source": f"propagated(shared_books={len(shared)})",
                    "confidence": round(min(c for _, c in shared) * HOP_DECAY, 3),
                    "hops": 1,
                }
                changed = True

    # 4. format prior
    for f, obs in by_frame.items():
        if f in scale:
            continue
        uprights = [_book_px_height(o) for _, o in obs if o["det"].get("orientation") == "vertical"]
        if len(uprights) >= 3:
            scale[f] = {"px_per_cm": statistics.median(uprights) / FORMAT_PRIOR_CM, "source": "format_prior", "confidence": 0.3, "hops": 0}

    return {"frames": scale, "frames_without_scale": [f for f in keyframes if f not in scale]}
