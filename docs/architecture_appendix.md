# Architecture: appendix (full detail)

The one-page note is [architecture.md](architecture.md).

```
 PHONE (browser)                    SERVER (FastAPI, app/)                                  EXTERNAL
 ───────────────                    ─────────────────────                                   ────────
 mic 16 kHz PCM ──ws──►  live_session.py ── audio + 1 fps video ──────────────────────────► Gemini Live
 camera 2 fps JPEG ─ws─►   │  ◄── voice, transcripts, tool calls ─────────────────────────── (native audio)
 speaker ◄──ws── voice     │   tools: log_user_statement, mark_wall, exclude_*, set_locale, end_sweep
 live inventory ◄──ws──    │
                           ├─ save every frame ─► sweeps/<id>/frames/ + frames.jsonl
                           ├─ capture monitor (quality.py: blur/glare/dark) ── "[capture monitor]" note ─► Live
                           └─ inventory worker: keyframe rule → vision.detect_frame ───────────► Gemini 3.8 Flash
                                 → tracking.build_tracks → counts on screen, "[inventory]" note ─► Live
                                 (detections cached in stages/detections/: reused by the pipeline)

 end_sweep ─► pipeline/run.py (each stage writes stages/<stage>.json and can be re-run with --from)
   1 keyframes   sharpest usable frame per 1 s; gaps → review queue
   2 detect      boxes + verbatim spine text + items + reference sheet + wall geometry      Gemini 3.8 Flash
   3 track       ORB + RANSAC homography between keyframes, IoU linking, text merge across segments
   4 identify    spine text → candidates → fuzzy match thresholds; edition only if publisher read  Google Books, Open Library
   5 measure     px/cm per frame: reference sheet (OpenCV contour) → catalogue height → propagation → format prior
   6 events      link the policyholder's statements to the object in view; apply exclusions
   7 price       books: NEW and USED medians, local market → US + ECB conversion → empty    eBay Browse, then
                 items: NEW 25th-75th percentile; art → appraisal unless "print"             Google Shopping (SerpApi),
                                                                                              Frankfurter
   8 room        marked wall frames → wall length/height; L×W, net wall area, shelved area
   9 packet      totals in code, review queue, claim_packet.json + report.html
```

## Which model does what

| Task | Model / method | Why |
|---|---|---|
| Talk, steer the capture, take corrections | Gemini Live native audio | low-latency voice, sees about 1 fps |
| Find spines, read text, find items | Gemini 3.8 Flash, JSON schema, temperature 0 | strong OCR on spines; the schema forces "empty if not readable" |
| Count each book once | OpenCV ORB + homography | a shelf front is roughly planar; deterministic and testable |
| Identify the book | catalogue search + RapidFuzz | a title has to exist in a catalogue and match the text that was read |
| Measure | OpenCV pixels × scale | the model only gives boxes; centimetres come from a physical reference |
| Price | eBay listings, then Google Shopping offers | retrievable, dated and local; no model involved |
| Totals | Python | brief rule: never written by a model |

## When a title counts as confident

`id_confidence` >= 0.85 means confident; anything lower goes to the review queue. A catalogue match is capped
below that line when:
- most words of the candidate's main title are not on the spine and no author on the spine confirms it
  ("SOLITAIRE" is not "Desert Solitaire");
- only one title word was read, there is no author, and another work in the results shares that word;
- it is ambiguous between works or scores below the accept threshold (capped at 0.84).

## Where metric scale comes from

1. **Reference sheet:** a US Letter sheet propped against each bookcase. The model gives a rough box, and OpenCV
   finds the sheet's quadrilateral and measures its long edge in pixels against 27.94 cm. An aspect-ratio check
   rejects views with strong tilt. A box cut off by the photo edge is ignored. So is a "sheet" that makes the
   frame's upright books measure outside 14–35 cm, because it is a poster or a sign, and it is dropped before it
   can spread to other frames.
2. **Catalogue height:** an identified book whose confirmed edition lists a height in Google Books.
3. **Propagation:** a frame with no reference shares physical books with a frame that has one. Those books'
   centimetre heights give this frame's pixels per centimetre. Confidence drops at each step away from the reference.
4. **Format prior:** the median upright book is assumed to be 21.6 cm tall. Used only as a last resort, and
   always sent to review.
5. **Room:** the scale on each wall comes from a shelving unit of known height, then a standard 203 cm interior
   door, then the ceiling height measured on another wall.
6. **Room fallback when no wall has a reference:** Apple Depth Pro is run on the wide photos of the far wall
   (`pipeline/depth_room.py`, enabled with `ROOM_DEPTH_PHOTOS`). It gives depth in metres and the focal length
   from a single photo, so metres = pixels × distance ÷ focal length. The median over several photos gives the far
   wall's width and height; the camera-to-wall distance is taken as the room depth. Confidence 0.35, so it is
   always reviewed. A scale check converts the far wall's shelf boards to metres: if the gap between them is outside
   0.25-0.40 m, the room is flagged with a WARNING and confidence drops to 0.15. It takes about 3 minutes per photo on a CPU, so it is off by default and the results are
   cached.

**Repeat items:** detections of the same kind of object (with overlapping text, for posters and signs) are merged,
keeping as many as were ever visible together in one frame (`pipeline/item_merge.py`).

**Spine sizes (per book, after the frame scale):**
1. **Thickness from the row:** overlapping spine boxes are scaled down so that each shelf row's widths add up to
   the row's length. A "thickness" over 40% of the height is a face-out cover and is left blank.
2. **Catalogue size:** for a confidently identified book, the published size is looked up in Open Library
   (median over the work's editions), then Google Books. It is used only when it roughly agrees with the
   video (height within 25%, thickness 0.5-2.5x), because the catalogue may describe another edition.
3. **Calibration:** the agreeing books give the video's bias (on the final sweep: thickness 1.25x, height 1.05x).
   Every other book's video size is divided by it. `scale_source` on each book says which of these was used.

## Where prices come from

- **Sources, in order:** the eBay Browse API (fixed-price listings in the policyholder's marketplace: EBAY_US in
  USD, EBAY_GB in GBP, and so on), then Google Shopping results through SerpApi for the same country. The second
  source is asked only when the first is not configured or finds nothing. Google Shopping offers are split into
  new and used by Google's second-hand marker, and an offer is dropped unless its price carries the local currency
  symbol. Credentials never appear in stored or shown URLs.
- **Search:** by ISBN when the edition is confirmed, otherwise by title and author within the Books category.
  If nothing matches, it retries with the main title (before ':' or after a series prefix) plus the author's
  surname. It never does this for numbered volumes, and never with a single word.
- **Cleaning:** lots and bundles are dropped, as are listings whose titles don't match and outliers beyond 3× the
  median. A book priced over 3× the sweep's median new book goes to review, and with fewer than 3 listings its
  price is withheld.
- **Figures:**
  - Replacement cost: the median of "New" listings.
  - Used value: the median of "Used" listings.
  - Items: a 25th–75th percentile range.
- **Evidence:** each figure keeps a search URL a person can open, the API URL, up to five listing URLs and the
  retrieval time.
- **No local listing:** the US marketplace is used and converted at the ECB rate (Frankfurter). The line is
  labelled `converted` and gets a review entry.
- **No listing at all:** the amount is left empty, the line is excluded from totals, and it goes to the review queue.
