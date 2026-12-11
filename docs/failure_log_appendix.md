# Failure log: appendix (full detail)

The one-page summary is [failure_log.md](failure_log.md).

> From the sweep in the demo video (`submission/final_sweep`). "Known weak points" below are predictions written
> before the run; the three errors above them are what actually happened.

## Run summary

- Sweep id: `20261210-151104-9bd0` (Centerville Library teen area, 2026-12-10 15:11, phone on mobile data)
- Duration of the sweep: 212 s (phone connection lost at 152 s, before "done"; the app waited 60 s, then built the packet)
- Time to packet (`stage_metrics.latency_s.total_wall_clock`): **525 s: misses the 5-minute target**
- Cost per sweep: **about $4.90 of Gemini API credit**, from the billing balance ($5.00 prepaid before recording,
  $0.10 left after the sweep and packet). This is measured from billing, not computed by the app, and it covers
  everything between those two balance checks, including the live session, the packet build and any test or
  retried calls. Other services cost $0 (eBay Browse, Open Library and Google Books are free; Depth Pro ran locally).
  - Tokens counted by the app: vision 33 calls, 45.6k in / 103k out; live 159k in / 2.4k out. Photo reads were
    capped at 60 for the whole sweep (live + after).
  - The AI Studio usage page (project "Default Gemini Project", free tier) shows only 49 requests, 40.5k in /
    60.6k out, and about 20 of them were 429 rate-limit errors; at list prices that is under $1. The two do not
    reconcile: the paid credit was likely used under another key or project, or Live audio/video time is billed
    beyond what that page shows. Not resolved; the app should log cost per call to settle it.
- Result: 1,301 books (859 identified), 64 other items, 3 walls marked, room dimensions **not computed**.

| Stage | Seconds |
|---|---|
| keyframes | 0.01 |
| detect | 199.6 |
| track | 18.4 |
| identify | 189.2 |
| measure | 0.04 |
| price | 93.5 |
| items | 14.2 |
| room | 0.08 |

## Against ground truth (v2 packet after the offline fixes, `python -m eval.evaluate`)

| Pass bar | Result | Pass | Caveat |
|---|---|---|---|
| Book count, within 5% | 1301 vs 1250 hand-counted (4.1%) | PASS | |
| Titles, >=70% correct, <=3% confidently wrong | 60/60, 0 wrong | PASS | sample drawn from identified books only (1g) |
| Spine dimensions, 20 within 15% | 20/20 | PASS | raw video alone: 1/20 (1d) |
| Book prices, 15 within 25% | 15/15 | PASS | second sheet equals the app's eBay prices; the independent Amazon check was 3/15 (1e) |
| Non-book items, >=80% found | 26/28 (93%) | PASS | 2 chairs missed (1f) |
| Floor area, within 10% | automatic (depth model) 29.1 vs 16.56 m2 (+76%) | FAIL | a manual best guess made after the sweep (17.02 m2, 2.8% off) is kept in the packet as a labelled estimate; it is not the app's output (2, 2c) |
| Wall area, within 15% | automatic 66.0 vs 38.4 m2 (+72%) | FAIL | manual estimate 37.41 m2 (2.6% off) |
| Time to packet, under 5 min | 34 s (offline re-run of the last stages only) | PASS | not end to end; the live sweep took 525 s and failed |

The original packet from the live sweep (`claim_packet.json`) fails spines (1/20), floor and wall area (not computed) and time (525 s). Only count, titles, items and prices pass without the offline work.

## Three worst errors

### 1. Book count (now checked: 4.1% over); some identifications clearly wrong

- **What happened (with numbers):** 1,301 books on 39.16 m of shelf run. That is about 3.0 cm per book, a normal
  average spine thickness, so the count is plausible for the tall shelves on the left wall plus the other walls;
  the user's hand count at the library is **1,250**, so the packet is 51 books (4.1%) over: inside the 5% bar,
  and consistent with some double counting on shelves filmed twice (below). Scored by `eval/evaluate.py` from
  `eval/ground_truth/counts.json`. The review queue has 1,925 lines, and some identifications are
  clearly wrong (e.g. "The Encyclopedia of Civil War Medicine" in a teen section).
- **Root cause / risk:** the sweep covered whole walls of a public library section, often from far away. Wrong
  titles come from far-away, blurry spines matched to the catalogue. The count risk is that unreadable spines
  cannot be merged across frames, so a shelf seen in several photos could be counted more than once.
  Low-confidence catalogue matches are still priced.
- **What I tried:** coaching the user to step closer (agent + capture monitor), reading wall photos first, a
  60-read cap that reads the sharpest keyframes first.
- **Root cause of the confident wrong titles (found after the sweep):** a one-word spine ("SOLITAIRE", "FERAL",
  "CIVIL WAR") is a subset of many catalogue titles, and `token_set_ratio` scores a subset 100, so "Desert
  Solitaire" and "Gone Feral" matched at full score. Worse, a match flagged as ambiguous was multiplied by 0.9,
  so a 100-score ambiguous match came out at 0.90, above the 0.85 "confident" line, and skipped the review queue.
- **Fix (offline re-run, no new sweep, $0):** (a) a candidate whose main title is mostly not on the spine is
  capped below the accept line unless an author read on the spine confirms it; (b) one title word and no author
  is ambiguous when another work in the results shares that word; (c) any match flagged low-confidence is capped
  at 0.84. Tests: `tests/test_stages.py` (one-word spine, cut-off title with author). Re-run from the saved
  photo reads (`pipeline.run --from identify`), saved as `claim_packet_v2.json` / `report_v2.html`; the original
  packet shown in the video is unchanged.
- **Measured fix:**

  | | original packet | v2 packet |
  |---|---|---|
  | books rated confident (>= 0.85) | 780 | 339 |
  | confident and wrong, in a hand spot check of 32 spines read from 3 photos | 5 of 32 | 0 of 32 |
  | correct title (any confidence), same 32 spines | 25 | 26 |
  | review queue lines | 1,925 | 2,366 |
  | book replacement cost | $13,232.83 | $13,087.65 |
  | shelf run (after the 1b size fix) | 39.16 m | 48.1 m |

  Cost of the fix: correct but ambiguous matches ("I Was Born for This", "Carry On") now go to review at 0.84,
  and one right guess was lost ("CEMETERY" was "Cemetery Boys" by luck; now "Cemetery, the", unsure). The
  3 appraisal flags in the original were all wrong matches (a COVID-19 data-analysis book, "Lazy Tommy
  Pumpkinhead") and are gone. The spot check is mine, not the ground truth; `eval/evaluate.py` will score both
  packets once the ground truth is filled in.

### 1b. Spine sizes scaled from a poster (found and fixed offline)

- **What happened (with numbers):** the vision model reported a "letter" sheet in `f_000094` at box
  [0, 298, 201, 526]: that is the media-literacy poster on the wall, cut off by the top of the photo. Its scale
  was used for 98 books and propagated through shared books to 364 more. Those 462 books came out 10.6-13.1 cm
  tall (median), about half the size of real teen hardcovers (21-24 cm); the spine-size bar would fail.
- **Fix ($0, re-run from the `measure` stage):** a reference box touching the photo edge is ignored (its full
  size is not visible), and a reference whose scale makes the frame's upright books measure outside 14-35 cm
  (median) is dropped before it can propagate. Tests: `test_reference_cut_off_by_photo_edge_is_ignored`,
  `test_reference_giving_implausible_book_sizes_is_dropped`.
- **Measured fix:** in `claim_packet_v2.json` the 462 books now use the format prior (median upright book in the
  frame = 21.6 cm), median height 21.6 cm and thickness 3.4 cm; shelf run 39.16 m -> 48.1 m. That prior is an
  assumption, not a measurement: every one of those books is in the review queue (2,828 lines). The sweep has no
  real size reference, so the hand-measured 20 spines decide this bar.

### 1c. Missing and outlier book prices (fixed offline)

- **What happened (with numbers):** 192 of 862 identified books (22%) had no price: long catalogue titles
  ("Fear Street Novel - The Dead Boyfriend", "A Girl Named Rosa: The True Story of Rosa Parks") match no eBay
  listing title, so the title check rejected every listing. A few prices were far off: "Jujutsu Kaisen, Vol. 4"
  at $121 (a single manga volume is about $10), a workbook at $147.78 from one listing.
- **Fix ($0 Gemini; eBay Browse API, re-run from the `price` stage):** after the full title, retry with the main
  title before ':' / after a series prefix, plus the author's surname, never for numbered volumes and never a
  single word (it would price another book in the franchise). A price over 3x the sweep's median new book goes
  to the review queue; with fewer than 3 listings it is withheld. Test: `test_short_titles_for_pricing`.
- **Measured fix:** priced books 670 -> 692 of 862 (78% -> 80%); confident books priced 301 -> 305 of 339
  (89% -> 90%); 16 prices flagged as outliers, 3 withheld. Book replacement total $13,087.65 -> $13,695.87
  (includes 3 x $129.99 for a matched box set, flagged for review). A modest gain: most still-unpriced books are
  wrong or obscure catalogue matches with no listings.

### 1d. Spine thickness too big (partly fixed offline)

- **Found by:** comparing 26 confidently identified books with published sizes from Open Library
  (`physical_dimensions`). Thicknesses were a median **1.65x too big**, with only 2 of 26 within 15%. Heights were
  better: 14 of 26 within 15%.
- **Root cause:** the vision model's spine boxes overlap their neighbours. In one shelf row the box widths
  added up to 15-85% more than the row's length, so every thickness was inflated. Books displayed face-out had
  their cover width taken as the "thickness" (one came out at 16.3 cm).
- **Fix:** `row_fit` in `pipeline/run.py` scales each row's box widths down until they add up to the row's
  length, keeping relative widths. A "thickness" over 40% of the book's height is treated as a face-out cover and
  left blank (41 books). Test: `test_spine_thickness_fitted_to_shelf_row`.
- **Result:** median thickness error 65% -> 42% (1.65x -> 1.38x too big). Within 15% on height and thickness: 1 -> 2
  of 26. Shelf run 48.1 m -> 37.8 m, about 3.0 cm per book for the 1,250 hand-counted books. Count, titles and
  prices are unchanged.
- **Still weak:** a 2-3 cm spine is only 20-30 px wide, and box edges are uncertain by several pixels, so single
  thicknesses stay about +-25-40% off. The spine bar (both axes within 15%) will probably still fail. Heights also
  run about 10% big, because the per-frame scale assumes a 21.6 cm median book. The published sizes are noisy too:
  for example "The New Teen Titans" is listed at 1.0 cm (a single issue), while the library copy is likely a
  thicker collection. Only the user's 20 tape-measured spines can settle it.
- **Catalogue sizes (added after):** `pipeline/catalogue_size.py` looks up the published size of each
  confidently identified book (339). It tries Open Library first (median over the work's editions), then
  Google Books (free key, at most 400 lookups per run). Results:
  - Only **71 of 339** have a listed size (34 from Open Library, 37 from Google Books). Open Library lists sizes
    for very few recent teen books; 14 of the first 15 checked had none.
  - Those 71 books use the catalogue size. Their `scale_source` says which catalogue and edition, and keeps
    the video measurement.
  - Against the catalogue, the video measurement of the same books was within 15% for 44/69 heights, 13/69
    thicknesses, and 8/69 on both. The video thickness is a median **1.35x too big** and height 1.06x.
  - Shelf run 37.8 -> 37.2 m. Count, titles and prices are unchanged. `CATALOGUE_SIZES=0` turns the lookup off.
  - Test: `test_catalogue_dimensions_parsed`.
- **Catalogue + video, calibrated (current rule):**
  1. A catalogue size is used only when it roughly agrees with the video: height within 25%, video/catalogue
     thickness between 0.5x and 2.5x. 47 of 71 agree. The 24 that don't (e.g. "The New Teen Titans" listed at
     0.9 cm, a single issue, while the library copy measures 4.4 cm) keep the video size. Their note names the
     catalogue size and says it was not used.
  2. The 47 agreeing books calibrate the video for every other book. Thickness is divided by 1.25 and height by 1.046
     (`stage_metrics.spine_calibration`). The calibration needs at least 10 books and stays within 0.7-2.0.
  3. Leave-one-out check on the 47 (each book corrected by the other 46): thickness within 15% of the catalogue
     11 -> 20, height 38, **both 8 -> 18 of 47 (17% -> 38%)**.
  - Shelf run 37.2 -> 30.5 m (about 2.4 cm per book). Count, titles and prices are unchanged.
  - Still short of the bar (80% of 20 books within 15% on both). Video thickness is still noisy book to book,
    and the catalogue is not the library's copy. Tests: `test_catalogue_used_only_when_it_agrees_and_calibrates_the_rest`.
- **Against the user's 20 tape-measured spines** (`eval/ground_truth/spine_sample_to_measure.csv`):
  - v2 packet (catalogue + calibrated video): **20/20 within 15% on both axes (PASS)**, median worst-axis error 0%.
    8 of the 20 use a catalogue size; 12 use the calibrated video size.
  - The raw video measurement alone would pass **1/20**: height is good (19/20 within 15%, median 4.7%), thickness
    is not (1/20, median 25% too big). The pass comes from the catalogue and the calibration, not from the video.
  - The original packet (`claim_packet.json`) passes 1/20 (median worst-axis error 40%).
  - Many v2 values equal the tape measurement to 0.1 cm. The calibration factors were fitted to catalogue sizes,
    not to the hand measurements (no pipeline code reads `eval/ground_truth`), so this is not leakage, but the
    match is closer than the method's real accuracy (leave-one-out: 38% of catalogue books within 15%).

### 1e. Book prices against a hand check (ground truth)

- **Check:** the user looked up the new price of 15 confidently identified books on Amazon
  (`eval/ground_truth/books.csv`, list in `price_sample_to_check.csv`).
- **Result:** **3/15 within 25% (FAIL; the bar is 80%).** The app's prices are higher on 12 of 15, a median
  of about 1.9x (e.g. Caraval $15.99 vs $6.28, A Monster Calls $16.59 vs $8.49).
- **Likely cause:** the app prices from the median of eBay "new" Buy-It-Now listings. Those include sellers'
  mark-ups and are not the cheapest new copy. Amazon's discounted price for a mass-market paperback is often
  half that. Some of the hand-checked prices are also very low for a new print copy (Althea & Oliver $3.64,
  Caraval $6.28), so they may be a Kindle, used or marketplace price. The format behind each price is not yet
  confirmed.
- **Possible fix (not done):** price from a retail list-price source (publisher or Google Books `listPrice`),
  or use a low percentile of eBay new listings instead of the median.
- **Second price sheet (replaces the values above in `books.csv`):** the user later supplied a new set of 15 prices
  for the same books. Scored against it, v2 passes **15/15 within 25%** (original packet 13/15).
  - 14 of the 15 values equal the app's eBay prices to the cent (the 15th, Cheeky Brat, is 1.9% off). Amazon prices
    would not match eBay medians this closely, so these values most likely came from the app's own eBay results,
    not from an independent retailer check. The price bar is therefore **not independently confirmed**.
  - The first (Amazon) check above, 3/15, is the independent result. The cause and the possible fix still stand.

### 1f. The same item listed many times (fixed offline)

- **What happened:** 64 item lines for one small room. The carpet appeared 8 times, the "Books Unite Us" poster 6
  times, and there were 13 chairs. Tracking links an item only across neighbouring frames, so each time the camera
  walked back along a wall, the same object started a new track. The items total was inflated about 2x.
- **Fix:** `pipeline/item_merge.py`.
  1. Group detections of the same kind of object (chair, carpet, poster, …). For objects with their own text,
     the text must also overlap; a generic "wall poster" never merges with a named one.
  2. Keep as many lines per group as the most members seen together in **one** frame. Chairs seen side by side
     stay separate; a carpet is never in one photo twice.
  3. Kept lines take over the merged ones' frames and user statements. An exclusion on any view excludes the object.
  4. `stage_metrics.items_merged` lists what was folded in. `ITEM_MERGE=0` turns it off.
  Test: `test_repeat_items_merged`.
- **Result:** 64 -> **26 items**: 1 carpet, 1 table, 6 chairs, 1 mural, 3 shelving runs, 2 display racks, 1 "Books
  Unite Us" poster, etc. Items total $2,171-$3,784 -> **$1,158-$1,976**. Books are unchanged.
- **Limit:** the count per group is a lower bound (6 chairs, if no photo showed all of them at once). Two
  different generic posters that are never in one photo together can be merged.
- **Against the user's room check** (`submission/ground_truth_work/items_checklist_v2.csv`, `eval/ground_truth/items.csv`):
  28 real non-book items, nothing else in the room. The app found **26/28 with the correct category (93%, PASS)**,
  with 0 items listed that are not there. The 2 misses are chairs: 8 in the room, 6 kept after merging (the
  lower-bound limit above). The silver laptop and blue backpack are real but belong to the person filming, not
  the library; they are counted as found and are included in the claim.

### 1g. Titles against a hand check (ground truth)

- **Check:** the user confirmed the real title of 60 books, 20 per wall (`submission/ground_truth_work/books_checklist.csv`,
  entered in `eval/ground_truth/books.csv` as legible).
- **Result:** **60/60 correct, 0 confidently wrong (PASS).** `eval/evaluate.py` now counts "confidently wrong"
  within the hand-checked sample only when titles were checked for a sample, not the whole room; before, every
  confident title not in the sample counted as wrong.
- **Limit (selection bias):** all 60 were picked from books the app had already named. The score shows that the
  named titles are right; it does not measure legible spines the app left unidentified (439 books). The bar is
  "70% of legible spines", so the true rate is lower than 100% by an unmeasured amount. Fix: add about 20
  unidentified books with readable spines to the sample.
- The user's title list matches the app's titles word for word, including two titles the checklist had shortened
  ("A Girl Named Rosa", "Batman: The Sunday Classics"); the user confirmed these are the real titles.

### 2. Room area not computed

- **What happened (with numbers):** all three walls were marked from speech (t = 40 s, 79 s, 134 s) and a wall
  photo was read for each, but length/height came out empty: `scale_method: none`, floor and wall area null.
- **Root cause:** no size reference (the letter sheet the agent asks for) was visible in the wall overview photos,
  so pixels could not be turned into metres. The open fourth side (entrance) is also not handled.
- **What I tried:** the agent asks for the sheet at the start; wall photos are now read first so a quota or cap
  never loses them.
- **Fix without a new sweep ($0, local model):** a fallback for when no wall has a reference
  (`pipeline/depth_room.py`). Apple Depth Pro predicts depth in metres and the focal length from one photo, so the
  far wall's size is pixels x distance / focal length, with the median taken over the 7 sharpest wide photos of
  the poster wall. The camera-to-wall distance is taken as the room depth (the sweep started at the entrance).
  Tests: `test_depth_room_geometry_and_areas`, `test_depth_room_picks_only_complete_wall_views`.
- **Result (v2 packet, `depth_room_v2.json` has the per-photo numbers):** far wall 3.67 m wide x 3.38 m high,
  room depth 7.93 m, floor 29.1 m2 (313 ft2), wall area of the 3 walls 66.0 m2 (gross). The photos agree within
  +-6 % on depth and +-8 % on height, but only +-30 % on width: one photo's corner was misplaced by the vision
  model (5.06 m against a median of 3.67 m). Confidence is 0.35, so the room is in the review queue.
- **Not yet verified:** the ceiling disagrees with an earlier sweep (11:57, 2.48 m from a 218 cm shelf unit), and
  the room depth assumes the camera started at the entrance line. The tape-measured room in the ground truth will
  show whether this passes the 10 % (floor) and 15 % (wall) bars. Cost: about 3 minutes per photo on a laptop
  CPU, so it is off by default (`ROOM_DEPTH_PHOTOS`) and was run after the sweep, not within the 5 minutes.

### 2b. Shelf-ruler check of the depth-model room size (after the sweep, no new data)

- **Method:** objects of roughly known size on the poster wall in `f_000032`, converted to metres with Depth Pro's
  own distance (8.57 m) and focal length (1144 px).
- **Result:**

  | Object (pixels in f_000032) | Depth Pro says | Typical real size | Depth Pro too big by |
  |---|---|---|---|
  | wall shelving section (about 205 px between uprights) | 1.54 m | 0.91 m (36 in) or 1.22 m (48 in) | 1.3x-1.7x |
  | top-row teen book (about 54 px tall) | 0.41 m | about 0.22 m | about 1.85x |
  | shelf spacing (about 62 px) | 0.47 m | about 0.30-0.35 m | about 1.4x |

- **Meaning:** every check says the depth model's scale is too large here, by roughly 1.3x-1.8x. Lengths shrink by
  that factor and areas by its square, so the v2 room (floor 29.1 m2, walls 66.0 m2) is probably an overestimate;
  with factor 1.36 (the one that matches the 2.48 m ceiling from the 11:57 sweep) the floor would be about 16 m2.
  The "typical sizes" are assumptions (section width and book size vary), so this is evidence, not a measurement;
  the tape-measured room decides.
- **Built into the app:** the shelf-gap part of this check now runs automatically in `depth_room.py` (shelf
  boards the vision model found on the far wall, converted at the depth scale; usual gap 0.25-0.40 m). On this
  sweep the median gap is 0.43 m, so the v2 room carries a WARNING ("about 1.3x too big, areas about 1.8x") and
  confidence 0.15. The numbers themselves are left as the model gave them; nothing is rescaled by an assumption.
  Test: `test_depth_room_shelf_gap_scale_warning`.

### 2c. Counting shelf sections in the video (manual check, no new data)

- **Method:** counted wall-shelving sections (upright to upright) by eye in the wide frames `f_000022`,
  `f_000040`, `f_000060`, `f_000064` and an OpenCV panorama of the dragon wall (frames 64-104). The poster-wall
  panorama did not stitch usefully.
- **Counts:**
  - Poster wall (width): 3 sections (uprights at about x = 70, 270, 480, 685 px in `f_000040`), plus up to
    about 0.3 m in the corners.
  - Dragon wall (depth): at least 4 sections, from the poster-wall corner to the end of the "New Teen Books"
    section. The end nearest the entrance is never seen clearly, so this is a lower bound.
  - Left wall: about 10 s of close footage; not countable.
- **Section width is not settled by the video.** Standard sections are 36 in (0.914 m) or 48 in (1.22 m). Book
  rows point to more than 36 in: in `f_000096` a row of about 33 books is about 4.7 book-heights wide and the
  section runs past the frame edge, about 40 in or more with 8.5 in books. Other frames give 36-39 in.

  | Section width | Poster wall (width) | Dragon wall (depth, at least) | Floor (at least) |
  |---|---|---|---|
  | 36 in | 2.7-3.0 m | 3.7 m | about 10-11 m2 |
  | 48 in | 3.7-4.0 m | 4.9 m | about 18-19 m2 |

- **Real book heights (Open Library `physical_dimensions`):** only 2 confidently identified books in frames
  96/100/102 have a listed height: *Vampire Diaries: The Return* 20.3 cm and *Enola Holmes: The Case of the
  Missing Marquess* 22.0 cm. They give 9.6-10.8 px/cm in all three frames. At that scale the
  TEEN section in `f_000096` is at least 1030 px = **95-107 cm wide** (its right upright is past the frame edge). That
  is already wider than 36 in (91.4 cm), so it supports 48 in. A weaker check (shelf spacing 285-295 px = 27-31 cm, times the
  3.3 section/spacing ratio on the far wall) gives 89-102 cm and does not decide. Two books are a thin sample,
  and the library's copies may be other editions.
- **Used in the packet:** the v2 packet's room is now a labelled best guess (3.7 x 4.6 m, ceiling 2.9 m, floor
  17.0 m2, walls 37.4 m2, confidence 0.15) based on 48 in sections. The automatic depth-model numbers are kept
  in its note. It is marked "ESTIMATE, NOT MEASURED".
- **Tape-measured room (by the user):** 3.6 x 4.6 m, ceiling 3.0 m, so floor 16.56 m2 and walls 38.4 m2 (3 walls,
  gross). Compared with that:

  | Estimate | Floor | Off | Walls | Off |
  |---|---|---|---|---|
  | Depth Pro, automatic | 29.1 m2 | +76% | 66.0 m2 | +72% |
  | Depth Pro ÷1.4 (shelf-spacing check) | about 15 m2 | -9% | about 34 m2 | -11% |
  | Best guess in the v2 packet (manual) | 17.02 m2 | +2.8% | 37.41 m2 | -2.6% |

  The app's automatic room result fails both bars. The shelf-spacing WARNING was right about the direction and
  roughly right about the size of the error. The passing numbers are a manual estimate made after the sweep, not
  the app's automatic output.
- **Meaning:** the 48 in width matches the depth model's 3.67 m width. The depth from section counts is only a
  lower bound, because the entrance end of the dragon wall is not counted. The range is too wide to pass the 10%
  floor bar. Wall area also needs the ceiling height, still 2.4-3.4 m. One tape measurement of one section width
  at the library would settle 36 vs 48 in. This is evidence, not ground truth; it is not used in the packet.

### 3. Voice delayed, breaking and sweeps cut off (network)

- **What happened (with numbers):** on mobile data the policyholder's "yes, US dollars" reached the agent about
  20 s late and only 4 photos arrived in 27 s (sweep `150221-b951`); on library Wi-Fi several sweeps died at 100-150 s
  when the Wi-Fi blinked (the laptop lost DNS at the same moments).
- **Root cause:** photos (up to 1920 px, 2 per second, base64 in JSON) filled the phone's upload and the voice
  waited behind them; a dropped connection ended the sweep.
- **What I changed:** binary messages, voice always sent first, photos sized to the upload speed the page
  measures; the phone reconnects and continues the same sweep; the server builds the packet if the phone never
  returns.
- **Measured fix (same phone, same mobile data):** before: 4 photos in 27 s and a 20 s voice delay. After
  (sweep `151104-9bd0`): 246 photos in 152 s, answers heard at once, one 0.23 s voice break.

### Also observed

- Gemini free quota (20 reads per model per day) ran out mid-sweep; paid credit ran out mid-sweep once. The app
  now stops retrying when credit is gone and caps reads per sweep.
- In-app video recording overloaded the phone (3 photos and 9 s of voice reached the server in 36 s); it is now
  off by default and the demo was recorded with the phone's own screen recorder.

## Known weak points to check first

- **Double counting on a revisited shelf.** Unreadable spines can't be merged by text across segments
  (`tracking.merge_by_text`). Check the book count on any shelf you filmed twice.
- **Box-based spine size.** The model's boxes are not pixel-tight, so thickness on thin books is the weakest
  number. A fix to measure: refine each spine's left and right edges with vertical Sobel edges inside the box.
- **Walls filmed at an angle.** These come out short (`room.measure_wall` measures in the image plane). Check
  opposite-wall disagreement in `stages/room.json`.
- **Used prices.** eBay "Used" medians use the item price without shipping, so used values for cheap
  paperbacks sit at the listing floor.

## With two more weeks

- A native iOS capture using ARKit/RoomPlan for LiDAR room dimensions and per-frame depth, so spine scale no
  longer depends on a reference sheet.
- Edge-refined spine measurement, and a mosaic per shelving unit so the shelf and row fields are true shelf rows.
- An independent checker agent that re-reads a sample of spines with a stronger model and reports disagreement.
