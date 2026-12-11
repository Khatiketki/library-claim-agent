"""Stage 1: pick keyframes. Sharpest usable frame in each time window; unusable frames are dropped
and the gaps they leave are reported (they feed the review queue and the failure log)."""
from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np

from .quality import problems

WINDOW_S = 1.0
# A keyframe that looks the same as the last one sent to the vision model (camera held still on a wall, or the user
# talking) adds nothing and costs a full Gemini call. Mean absolute difference of a blurred 48x64 grey thumbnail:
# held-still frames measured 0-5, the slowest real pans 7+.
STILL_MAD = float(os.getenv("STILL_MAD", "6"))
_thumbs: dict[str, np.ndarray] = {}


def _thumb(path: Path) -> np.ndarray | None:
    key = str(path)
    if key not in _thumbs:
        g = cv2.imread(key, cv2.IMREAD_GRAYSCALE)
        if g is None:
            return None
        g = cv2.resize(g, (48, 64), interpolation=cv2.INTER_AREA)
        _thumbs[key] = cv2.GaussianBlur(g, (3, 3), 0).astype(np.float32)
    return _thumbs[key]


def drop_still(root: Path, keyframes: list[str], still_mad: float = STILL_MAD) -> tuple[list[str], list[str]]:
    """Keep a keyframe only if it differs from the last KEPT one; slow drift still adds up and gets kept."""
    kept, still, last = [], [], None
    for k in keyframes:
        th = _thumb(root / "frames" / k)
        if th is not None and last is not None and float(np.mean(np.abs(th - last))) < still_mad:
            still.append(k)
            continue
        kept.append(k)
        if th is not None:
            last = th
    return kept, still


def select(frames: list[dict], window_s: float = WINDOW_S, root: Path | None = None) -> dict:
    frames = sorted(frames, key=lambda f: f["t"])
    buckets: dict[int, list[dict]] = {}
    for f in frames:
        buckets.setdefault(int(f["t"] // window_s), []).append(f)

    keyframes, gaps = [], []
    for b in sorted(buckets):
        usable = [f for f in buckets[b] if not problems(f)]
        if usable:
            keyframes.append(max(usable, key=lambda f: f["blur"])["frame"])
        else:
            worst = buckets[b][0]
            gaps.append({"t": worst["t"], "frame": worst["frame"], "problems": problems(worst)})
    still: list[str] = []
    if root is not None and STILL_MAD > 0:
        keyframes, still = drop_still(Path(root), keyframes)
    return {"keyframes": keyframes, "unusable_windows": gaps, "window_s": window_s, "still_skipped": still}
