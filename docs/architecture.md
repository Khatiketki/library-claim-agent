# Architecture (one page)

Full detail (confidence rules, scale steps, price cleaning): [architecture_appendix.md](architecture_appendix.md).

```
 PHONE (browser)              SERVER (FastAPI, app/)                                    EXTERNAL
 mic + camera ──ws──►  live_session.py ── audio + 1 fps video ─────────────────────► Gemini Live (voice)
 speaker, live    ◄──   ├─ save every frame → sweeps/<id>/frames/
 inventory              ├─ capture monitor (blur/glare/dark) → "[capture monitor]" note → agent speaks
                        └─ inventory worker: keyframe → detect → track → counts on screen ─► Gemini Flash

 end_sweep ─► pipeline/run.py  (each stage writes stages/<stage>.json; re-run any stage with --from)
   1 keyframes  sharpest frame per second; gaps → review queue
   2 detect     spine boxes + verbatim spine text, items, wall geometry       Gemini Flash (JSON schema, temp 0)
   3 track      ORB + RANSAC homography, IoU linking → each book counted once
   4 identify   spine text → catalogue candidates → fuzzy match thresholds    Google Books, Open Library
   5 measure    px/cm per frame → spine height/thickness; row fit; calibration
   6 events     link the policyholder's spoken statements and exclusions to objects
   7 price      books: new + used medians; items: 25th-75th percentile range   eBay Browse → Google Shopping (SerpApi)
   8 room       wall size from a scale reference; fallback Depth Pro (local)   Frankfurter (FX)
   9 packet     totals in Python, review queue, claim_packet.json + report.html
```

## Which model does what

| Task | Model / method |
|---|---|
| Talk, steer the capture, take corrections | Gemini Live, native audio |
| Find spines, read text, find items | Gemini Flash, JSON schema, temperature 0, "empty if not readable" |
| Count each book once | OpenCV ORB + homography (no model) |
| Identify the book | catalogue search + RapidFuzz; `id_confidence` ≥ 0.85 = confident, else review queue |
| Measure | OpenCV pixels × scale (no model) |
| Room fallback | Apple Depth Pro, run locally |
| Price, totals | API listings and Python; no model writes a price or a total |

## Where metric scale comes from

1. **Reference sheet** (US Letter, 27.94 cm) propped against a bookcase, found with OpenCV; rejected if cut off
   by the photo edge or if it makes the books measure outside 14-35 cm.
2. **Catalogue height** of a confirmed edition, then **propagation** through books shared between frames.
3. **Format prior** (median upright book = 21.6 cm), last resort, always sent to review.
4. **Spine refinement:** box widths fitted to the shelf row's length; published sizes (Open Library, Google
   Books) used when they agree with the video, and those books calibrate the rest.
5. **Room:** a shelving unit or door of known height on each wall; if none, Depth Pro (metres from one photo),
   with a shelf-spacing check that warns when its scale looks wrong. On the final sweep no reference was visible.

## Where prices come from

- **eBay Browse API** in the policyholder's marketplace and currency, then **Google Shopping** for the same
  country. Search by ISBN if the edition is confirmed, else title + author.
- **Replacement cost** = median of New listings; **used value** = median of Used listings; **items** = a
  25th-75th percentile range. Lots, mismatched titles and outliers are dropped.
- Each figure keeps its source, URL and retrieval time. No local listing → US price converted at the ECB rate
  and labelled `converted`. No listing → empty, excluded from totals, sent to review. Art → "needs appraisal".
