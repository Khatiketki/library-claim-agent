"""Merge repeat item detections: one physical object seen in several frames must be one claim line.

Tracking links an item across neighbouring frames only, so when the camera walks back along a wall the same
carpet, poster or chair starts a new track (the final sweep listed the carpet 8 times). Two rules:

1. Group: same kind of object (a head noun like chair, carpet, poster), and, for objects with their own text
   ("BOOKS UNITE US"), overlapping text. A generic "wall poster" never merges with a named one.
2. Count: a group keeps as many lines as the most of its members visible in any single frame. Three chairs
   seen together in one photo are three chairs; a carpet is never seen twice in one photo.
The kept lines take over the frames of the merged ones; `merged_ids` says which detections were folded in."""
from __future__ import annotations

import re
from collections import Counter

NOUNS = [  # first match wins, so objects that sit ON others come first ("laptop on table", "backpack on chair")
    ("laptop", ("laptop", "computer")),
    ("bag", ("backpack", "bag")),
    ("label", ("label",)),
    ("bookend", ("bookend",)),
    ("display", ("easel", "display stand", "display rack", "wire book display", "book display")),
    ("mural", ("mural",)),
    ("light", ("fluorescent", "ceiling light", "lamp", "light panel")),
    ("chair", ("chair", "stool", "seat")),
    ("table", ("table", "desk")),
    ("carpet", ("carpet", "rug", "floor")),
    ("poster", ("poster", "sign", "artwork", "print", "painting", "framed")),
    ("shelving", ("shelf", "shelves", "shelving", "bookcase", "bookshelf", "track standard")),
]
GENERIC = set("""
a an the and or of on in at to with near by above below top bottom upper lower left right side center middle
foreground background visible partial part back wall walls reading text says saying labeled small large big tall
long wide framed hanging mounted wall-mounted informational colorful colourful multi multi-colored multicolored
patterned geometric square grid motif purple blue grey gray black white silver red orange green yellow brown
dark light metal wooden wood plastic fabric study school library unit units system aisle double-sided multiple
rows row books book chair table carpet rug floor flooring mural poster posters sign signs artwork print painting
shelf shelves shelving bookcase bookshelf track standards standard light lights lamp panels fluorescent overhead
ceiling laptop computer backpack bag label labels holder easel display stand rack wire bookend legs is
multi-color multi-coloured
""".split())
# kinds where text never separates two detections (a carpet or a mural described two ways is still one)
TEXT_BLIND = {"carpet", "mural", "light"}


def noun(desc: str) -> str:
    d = desc.lower()
    for key, words in NOUNS:
        if any(w in d for w in words):
            return key
    return ""


def text_tokens(desc: str) -> frozenset:
    """Distinctive words (a poster's own text), without kind, colour, material and position words."""
    words = re.findall(r"[a-z0-9][a-z0-9'-]*", desc.lower().replace("/", " "))
    return frozenset(w for w in words if w not in GENERIC and len(w) > 1)


def _same_text(a: frozenset, b: frozenset) -> bool:
    if not a or not b:
        return not a and not b          # generic only with generic
    return len(a & b) / min(len(a), len(b)) >= 0.5


def merge_repeats(lines: list[dict]) -> list[dict]:
    groups: list[list[dict]] = []
    keys: list[tuple] = []
    for ln in lines:
        n, t = noun(ln["description"]), text_tokens(ln["description"])
        if not n:  # unknown kind: never merged
            groups.append([ln])
            keys.append((None, t))
            continue
        for i, (gn, gt) in enumerate(keys):
            if gn == n and (n in TEXT_BLIND or _same_text(gt, t)):
                groups[i].append(ln)
                keys[i] = (gn, gt | t)
                break
        else:
            groups.append([ln])
            keys.append((n, t))
    out = []
    for g in groups:
        if len(g) == 1:
            out.append(dict(g[0], merged_ids=[]))
            continue
        per_frame = Counter(f for ln in g for f in set(ln["frames"]))
        keep_n = max(per_frame.values())
        g = sorted(g, key=lambda ln: (len(ln["frames"]), ln["confidence"]), reverse=True)
        kept = [dict(ln, merged_ids=[]) for ln in g[:keep_n]]
        category = Counter(ln["category"] for ln in g).most_common(1)[0][0]
        for k in kept:
            k["category"] = category
        for i, ln in enumerate(g[keep_n:]):
            k = kept[i % keep_n]
            k["merged_ids"].append(ln["id"])
            k["frames"] = sorted(set(k["frames"]) | set(ln["frames"]))
            k["confidence"] = max(k["confidence"], ln["confidence"])
        out.extend(kept)
    return out
