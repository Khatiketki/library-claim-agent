"""Deterministic capture-quality checks, shared by the live monitor and the keyframe selector.

blur:  sharpness 0-100 (100 = sharp), from the Crete-Roffet no-reference blur metric: re-blur the frame and
       measure how much edge contrast is lost. Taken in the worse of the two directions, so one-directional
       motion blur (a moving phone) is caught. The earlier Laplacian variance scored smeared phone frames as
       sharp because JPEG block edges and shelf lines kept the variance high.
glare: fraction of near-white pixels. High = glare / blown highlights.
"""
from __future__ import annotations

import cv2
import numpy as np

BLUR_MIN = 60.0  # below this spine text is smeared (tuned on a real phone sweep: sharp ~63-77, smeared 35-56)
GLARE_MAX = 0.08  # more than 8% of pixels saturated
DARK_MAX_MEAN = 45.0  # mean brightness below this = too dark


def decode(jpeg_bytes: bytes) -> np.ndarray:
    return cv2.imdecode(np.frombuffer(jpeg_bytes, np.uint8), cv2.IMREAD_COLOR)


def _crete_blur(gray: np.ndarray) -> float:
    """0 = sharp, 1 = fully blurred; the worse of the horizontal and vertical directions."""
    g = gray.astype(np.float64)
    worst = 0.0
    for axis, k in ((1, np.ones((1, 9)) / 9), (0, np.ones((9, 1)) / 9)):
        b = cv2.filter2D(g, -1, k)
        d_f = np.abs(np.diff(g, axis=axis))
        d_b = np.abs(np.diff(b, axis=axis))
        s_f = d_f.sum()
        lost = np.maximum(0.0, d_f - d_b).sum()
        worst = max(worst, (s_f - lost) / s_f if s_f else 1.0)
    return worst


def score(img: np.ndarray) -> dict:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # Normalise size so the blur score does not depend on capture resolution.
    gray = cv2.resize(gray, (640, int(640 * gray.shape[0] / gray.shape[1])), interpolation=cv2.INTER_AREA)
    blur = 100.0 * (1.0 - _crete_blur(gray))
    glare = float((gray >= 250).mean())
    brightness = float(gray.mean())
    return {"blur": round(blur, 1), "glare": round(glare, 4), "brightness": round(brightness, 1)}


def problems(q: dict) -> list[str]:
    out = []
    if q["blur"] < BLUR_MIN:
        out.append("blurry")
    if q["glare"] > GLARE_MAX:
        out.append("glare")
    if q["brightness"] < DARK_MAX_MEAN:
        out.append("too_dark")
    return out
