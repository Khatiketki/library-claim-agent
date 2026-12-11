# Failure log

> From the sweep in the demo video (`submission/final_sweep`). "Known weak points" below are predictions written
> before the run; the three errors above them are what actually happened.

## Run summary

- Sweep id: `20261210-151104-9bd0` (Centerville Library teen area, 2026-12-10 15:11, phone on mobile data)
- Duration of the sweep: 212 s (phone connection lost at 152 s, before "done"; the app waited 60 s, then built the packet)
- Time to packet (`stage_metrics.latency_s.total_wall_clock`): **525 s: misses the 5-minute target**
- Cost per sweep: not computed by the app (prices not configured). Tokens: vision 33 calls, 45.6k in / 103k out;
  live 159k in / 2.4k out. Photo reads were capped at 60 for the whole sweep (live + after).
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

## Three worst errors

### 1. Book count unverified; some identifications clearly wrong

- **What happened (with numbers):** 1,301 books on 39.16 m of shelf run. That is about 3.0 cm per book, a normal
  average spine thickness, so the count is plausible for the tall shelves on the left wall plus the other walls;
  it has not been checked against a hand count. The review queue has 1,925 lines, and some identifications are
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

### 2. Room area not computed

- **What happened (with numbers):** all three walls were marked from speech (t = 40 s, 79 s, 134 s) and a wall
  photo was read for each, but length/height came out empty: `scale_method: none`, floor and wall area null.
- **Root cause:** no size reference (the letter sheet the agent asks for) was visible in the wall overview photos,
  so pixels could not be turned into metres. The open fourth side (entrance) is also not handled.
- **What I tried:** the agent asks for the sheet at the start; wall photos are now read first so a quota or cap
  never loses them.
- **Measured fix:** none yet. Needs a sweep with the reference sheet in each wall overview.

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
