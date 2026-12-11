"""Stage 3: turn per-frame detections into physical objects (tracks), so a book seen in five
overlapping frames is counted once.

How:
- Between consecutive keyframes, estimate a homography from ORB feature matches (RANSAC).
  A shelf front is close to planar, so a homography maps one frame's spines onto the next.
- A detection in frame k+1 joins a track from frame k (or k-2, k-1 via composed homographies) when its box
  overlaps the warped box (IoU) and the orientation matches.
- When the homography fails (too few inliers: fast pan, turning to another wall) the chain breaks and a new
  "segment" starts. Segments approximate shelving units / walls.
- Legible books are additionally merged across segments by spine text, which catches a shelf the user
  re-captured later in the sweep. Spines with different volume numbers are never merged ("BLACK BUTLER 3" and
  "BLACK BUTLER 4" are 93% similar as text but two books). Unreadable spines cannot be merged this way.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from rapidfuzz import fuzz

MIN_INLIERS = 25
IOU_MATCH = 0.35
LOOKBACK = 2  # also try linking to frames k-1 and k-2 (covers one dropped/occluded frame)
TEXT_MERGE_RATIO = 92


def iou(a, b) -> float:
    ya, xa, yb, xb = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, yb - ya) * max(0, xb - xa)
    if inter == 0:
        return 0.0
    area = lambda r: max(0, r[2] - r[0]) * max(0, r[3] - r[1])
    return inter / (area(a) + area(b) - inter)


def overlap_min(a, b) -> float:
    """Intersection over the SMALLER box. A spine cut off at the frame edge is a sliver of the full spine,
    so its IoU with the full (warped) box is low even when it is the same book."""
    ya, xa, yb, xb = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, yb - ya) * max(0, xb - xa)
    area = lambda r: max(0, r[2] - r[0]) * max(0, r[3] - r[1])
    smaller = min(area(a), area(b))
    return inter / smaller if smaller else 0.0


EDGE_OVERLAP_MATCH = 0.6


def _volume(d: dict) -> str:
    """Volume number of a spine: the explicit field, else a 1-3 digit number in the spine text."""
    v = (d.get("volume") or "").strip()
    if v.isdigit():
        return str(int(v))
    nums = [t for t in _norm(d.get("spine_text", "")).split() if t.isdigit() and len(t) <= 3 and int(t) > 0]
    title_nums = set(_norm(d.get("title", "")).split())
    nums = [t for t in nums if t not in title_nums]
    return str(int(nums[0])) if len(nums) == 1 else ""


def box_to_px(box, w, h):
    """Gemini [ymin,xmin,ymax,xmax] 0-1000 -> pixel [ymin,xmin,ymax,xmax]."""
    return [box[0] / 1000 * h, box[1] / 1000 * w, box[2] / 1000 * h, box[3] / 1000 * w]


def warp_box(box_px, H):
    """Warp a pixel box with homography H; return the axis-aligned bounding box of the warped corners."""
    y0, x0, y1, x1 = box_px
    pts = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]).reshape(-1, 1, 2)
    w = cv2.perspectiveTransform(pts, H).reshape(-1, 2)
    return [float(w[:, 1].min()), float(w[:, 0].min()), float(w[:, 1].max()), float(w[:, 0].max())]


def homography(img_a: np.ndarray, img_b: np.ndarray) -> tuple[np.ndarray | None, int]:
    """Homography mapping pixels of img_a onto img_b, and the RANSAC inlier count."""
    orb = cv2.ORB_create(3000)
    ga, gb = cv2.cvtColor(img_a, cv2.COLOR_BGR2GRAY), cv2.cvtColor(img_b, cv2.COLOR_BGR2GRAY)
    ka, da = orb.detectAndCompute(ga, None)
    kb, db = orb.detectAndCompute(gb, None)
    if da is None or db is None or len(ka) < 10 or len(kb) < 10:
        return None, 0
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m for m, n in (p for p in matches if len(p) == 2) if m.distance < 0.75 * n.distance]
    if len(good) < MIN_INLIERS:
        return None, len(good)
    src = np.float32([ka[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([kb[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    inliers = int(mask.sum()) if mask is not None else 0
    if H is None or inliers < MIN_INLIERS:
        return None, inliers
    return H, inliers


@dataclass
class Track:
    id: str
    kind: str  # "book" | "item"
    observations: list[dict] = field(default_factory=list)  # {frame, idx, box_px, det}
    segment: int = 0

    def best(self) -> dict:
        """Observation used as evidence: most legible, fully in frame, largest box."""
        rank = {"clear": 2, "partial": 1, "unreadable": 0}

        def key(o):
            d = o["det"]
            area = (o["box_px"][2] - o["box_px"][0]) * (o["box_px"][3] - o["box_px"][1])
            return (rank.get(d.get("legibility", ""), 0), d.get("fully_in_frame", False), area)

        return max(self.observations, key=key)

    @property
    def frames(self) -> list[str]:
        return sorted({o["frame"] for o in self.observations})


def build_tracks(sweep_root: Path, keyframes: list[str], detections: dict[str, dict]) -> dict:
    frames = [f for f in keyframes if "error" not in detections.get(f, {"error": 1})]
    imgs = {f: cv2.imread(str(sweep_root / "frames" / f)) for f in frames}

    tracks: list[Track] = []
    # per frame: list of (track, box_px, kind) for linking
    live: dict[str, list[tuple[Track, list[float], str, str]]] = {}
    links = []  # homographies between consecutive frames: H[i] maps frames[i] -> frames[i+1]
    segment = 0
    seg_of_frame: dict[str, int] = {}

    for i, f in enumerate(frames):
        h, w = imgs[f].shape[:2]
        det = detections[f]
        H_prev = None
        if i > 0:
            H_prev, inl = homography(imgs[frames[i - 1]], imgs[f])
            links.append({"from": frames[i - 1], "to": f, "inliers": inl, "ok": H_prev is not None, "_H": H_prev})
            if H_prev is None:
                segment += 1
        seg_of_frame[f] = segment

        # composed homographies from up to LOOKBACK previous frames into this frame (same segment only)
        candidates: list[tuple[Track, list[float], str, str]] = []
        H_chain = None
        for back in range(1, LOOKBACK + 1):
            j = i - back
            if j < 0 or seg_of_frame.get(frames[j]) != segment:
                break
            Hstep = links[j]
            if not Hstep["ok"]:
                break
            Hj = Hstep["_H"]
            H_chain = Hj if H_chain is None else H_chain @ Hj
            for tr, bpx, kind, orient in live.get(frames[j], []):
                candidates.append((tr, warp_box(bpx, H_chain), kind, orient))

        current = []
        claimed: set[str] = set()
        entries = [("book", d, d.get("orientation", "")) for d in det.get("spines", [])] + [
            ("item", d, d.get("category", "")) for d in det.get("items", [])
        ]
        for idx, (kind, d, sub) in enumerate(entries):
            bpx = box_to_px(d["box_2d"], w, h)
            best, best_iou = None, IOU_MATCH
            partial = not d.get("fully_in_frame", True)
            for tr, wb, k2, sub2 in candidates:
                if k2 != kind or sub2 != sub or tr.id in claimed:
                    continue
                v = iou(bpx, wb)
                # cut-off detection (or a warped box that runs off this frame): match on overlap with the smaller box
                if partial or wb[1] < 0 or wb[3] > w:
                    v = max(v, overlap_min(bpx, wb) * (IOU_MATCH + 0.01) / EDGE_OVERLAP_MATCH)
                if v > best_iou:
                    best, best_iou = tr, v
            if best is None:
                best = Track(id=f"{'B' if kind == 'book' else 'I'}{len(tracks) + 1:04d}", kind=kind, segment=segment)
                tracks.append(best)
            claimed.add(best.id)
            best.observations.append({"frame": f, "idx": idx, "box_px": bpx, "det": d, "img_wh": [w, h]})
            current.append((best, bpx, kind, sub))
        live[f] = current

    merged = merge_by_text(tracks)
    for l in links:
        l.pop("_H", None)
    return {
        "tracks": [
            {"id": t.id, "kind": t.kind, "segment": t.segment, "frames": t.frames, "observations": t.observations}
            for t in merged
        ],
        "links": links,
        "segments": segment + 1,
        "frame_segments": seg_of_frame,
    }


def _norm(s: str) -> str:
    return " ".join("".join(c.lower() if c.isalnum() else " " for c in s).split())


def merge_by_text(tracks: list[Track]) -> list[Track]:
    """Merge book tracks from DIFFERENT segments whose clearly legible spine text matches (re-captured shelf).
    Same-segment tracks are never merged by text: two copies side by side are two books."""
    keep: list[Track] = []
    for t in tracks:
        if t.kind != "book":
            keep.append(t)
            continue
        txt = _norm(t.best()["det"].get("spine_text", ""))
        target = None
        if len(txt) >= 8 and t.best()["det"].get("legibility") == "clear":
            for k in keep:
                if k.kind != "book" or k.segment == t.segment:
                    continue
                kd = k.best()["det"]
                kt = _norm(kd.get("spine_text", ""))
                if _volume(kd) != _volume(t.best()["det"]):
                    continue  # "BLACK BUTLER 3" vs "BLACK BUTLER 4": same series, different books
                if len(kt) >= 8 and fuzz.ratio(txt, kt) >= TEXT_MERGE_RATIO:
                    target = k
                    break
        if target:
            target.observations.extend(t.observations)
        else:
            keep.append(t)
    return keep
