# Room size: three methods and the tape-measure check

Final sweep `20261210-151104-9bd0`: Centerville Library teen area (Alameda County Library, Fremont CA).
The room has three walls: wall 1 is the dragon-mural wall, wall 2 is the poster wall, and wall 3 is the tall shelves on the left. The fourth side is an
open entrance.
Wall area = height × (width + 2 × depth). That is gross area for the 3 walls, with no openings subtracted.

**Why three methods.** The sweep had no usable size reference. The letter sheet the agent asks for was not in
the wall photos, and the vision model mistook a poster for it. So the app's normal measurement (sheet →
pixels per cm → wall lengths) could not run. Three other ways were tried, all from the same video, at $0 extra.

---

## Method 1: Depth Pro (automatic, in the app)

- **What it is:** Apple's Depth Pro model (`apple/DepthPro-hf`, run on the CPU). From one photo it gives the distance to every
  pixel in metres, plus the camera's focal length.
- **How:** `pipeline/depth_room.py` takes the 7 sharpest wide photos of the far wall in which all four room lines
  are visible.
  - For each photo, the wall distance Z is the median depth over the middle half of the wall.
  - Wall width and height in metres = pixels × Z ÷ focal length (pinhole camera).
  - The camera-to-wall distance is taken as the room depth, because the sweep started at the open side.
  - The median over the 7 photos is used.
- **Result:** width 3.67 m, depth 7.93 m, height 3.38 m. **Floor 29.1 m², walls 66.0 m².**
- **Its own warning:** the app converts the gap between shelf boards on the far wall to metres at the same scale. It gets 0.43 m, while
  real shelf gaps are 0.25–0.40 m. So the packet carried a WARNING ("about 1.3× too big, areas about 1.8×") and
  confidence 0.15.

## Method 2: Depth Pro scaled down by known shelf sizes (partly automatic)

- **What it is:** use objects of standard size in the photo to measure how wrong Depth Pro's scale is, then divide.
- **Checks on `f_000032`** (Depth Pro distance 8.57 m, focal length 1144 px):

  | Object | Depth Pro says | Typical real size | Too big by |
  |---|---|---|---|
  | shelving section (205 px between uprights) | 1.54 m | 0.91 m (36 in) or 1.22 m (48 in) | 1.3–1.7× |
  | top-row teen book (54 px tall) | 0.41 m | about 0.22 m | about 1.85× |
  | shelf spacing (62 px) | 0.47 m | 0.30–0.35 m | about 1.4× |

- **Factor used:** ÷1.4. It is in the middle of the checks and matches the 2.48 m ceiling from the earlier 11:57 sweep.
- **Result:** width about 2.6 m, depth about 5.7 m, height about 2.4 m. **Floor about 15 m², walls about 34 m².**
- **Automatic part:** the shelf-gap check (0.43 m) runs in the app. The ÷1.4 was applied by hand.

## Method 3: counting shelf sections (by hand from the video)

- **What it is:** library wall shelving comes in standard section widths, 36 in (0.914 m) or 48 in (1.22 m).
  Count sections along each wall, then multiply by the width.
- **Counting:** done by eye in the wide frames `f_000022`, `f_000040`, `f_000060` and `f_000064`, plus an OpenCV panorama of
  the dragon wall stitched from frames 64–104.
  - Poster wall (width): **3 sections** (uprights at about x = 70, 270, 480, 685 px in `f_000040`), plus up to about 0.3 m
    in the corners.
  - Dragon wall (depth): **at least 4 sections**. The end near the entrance is never seen clearly, so this is a minimum.
  - Left wall: only about 10 s of close footage, so it cannot be counted.
- **36 or 48 in?** Real book heights from Open Library were used as a ruler: *Vampire Diaries: The Return* 20.3 cm and
  *Enola Holmes: The Case of the Missing Marquess* 22.0 cm. They give 9.6–10.8 px/cm in frames 96, 100 and 102.
  At that scale the section in `f_000096` is at least 1030 px wide, which is **95–107 cm**. That is wider than 36 in, so the sections are **48 in**.
- **Result (48 in):** width 3.7–4.0 m, depth at least 4.9 m. **Floor at least 18–19 m².** Walls 32–45 m² for a 2.4–3.4 m ceiling.

---

## Choosing the best estimate (before the tape measure)

| | Width | Depth | Height | Floor | Walls |
|---|---|---|---|---|---|
| Method 1, Depth Pro | 3.67 | 7.93 | 3.38 | 29.1 | 66.0 |
| Method 2, Depth Pro ÷1.4 | ~2.6 | ~5.7 | ~2.4 | ~15 | ~34 |
| Method 3, shelf sections (48 in) | 3.7–4.0 | ≥4.9 | – | ≥18–19 | 32–45 |
| **Best estimate** | **3.7** | **4.6** | **2.9** | **17.02** | **37.41** |

How each number was chosen:
- **Width 3.7 m:** methods 1 and 3 agree (3.67 m and 3 × 48 in), two independent methods.
- **Depth 4.6 m:** chosen so the floor lands in the middle of the range where methods 2 and 3 overlap (about 15–19 m²). Depth Pro's
  7.93 m was rejected because its own shelf check said it was too big.
- **Height 2.9 m:** between method 2 (about 2.4 m) and Depth Pro (3.38 m).
- **Sanity check:** the library's website gives about 6,000 sq ft (about 557 m²) for the whole building. 17 m² is about 3%,
  plausible for a small teen corner.

The estimate was written into the v2 packet labelled "ESTIMATE, NOT MEASURED", confidence 0.15. The automatic Depth
Pro numbers were kept in its note. **This was done before the tape measurement.**

## Comparing with the tape measure (ground truth)

The user measured the room with a tape at the library (`eval/ground_truth/room.json`):
- width 3.6 m, depth 4.6 m, ceiling 3.0 m
- **floor = 3.6 × 4.6 = 16.56 m²**
- **walls = 3.0 × (3.6 + 2 × 4.6) = 38.4 m²**

Error = (estimate − tape) ÷ tape:

| Method | Width | Depth | Height | Floor | Floor error | Walls | Wall error | Floor bar ≤10% | Wall bar ≤15% |
|---|---|---|---|---|---|---|---|---|---|
| 1. Depth Pro | 3.67 (+2%) | 7.93 (+72%) | 3.38 (+13%) | 29.1 | **+76%** | 66.0 | **+72%** | FAIL | FAIL |
| 2. Depth Pro ÷1.4 | 2.6 (−28%) | 5.7 (+24%) | 2.4 (−20%) | ~15 | **−9%** | ~34 | **−11%** | pass (just) | pass |
| 3. Shelf sections, 48 in | 3.7–4.0 (+3 to +11%) | ≥4.9 (+7%) | – | ≥18–19 | **+9 to +15%** | 32–45 | **−17 to +17%** | borderline | borderline |
| **Best estimate** | 3.7 (+3%) | 4.6 (0%) | 2.9 (−3%) | **17.02** | **+2.8%** | **37.41** | **−2.6%** | **PASS** | **PASS** |

Scored by `python -m eval.evaluate sweeps/20261210-151104-9bd0-v2/claim_packet.json eval/ground_truth`.

## What this shows

- **Depth Pro measured the width well (2% off) but the depth very badly (72% off).** Its depth is the camera-to-wall
  distance. That includes open floor beyond the shelving, and the model's scale was also too large indoors, which
  matches published results (metric depth models are 35–71% off indoors).
- **The app's own shelf-gap warning was right.** It said "about 1.3× too big"; in reality the floor was 1.76× too big.
- **Standard-size objects worked best.** Shelf sections and book heights got the width within 3%.
- **Combining methods beat any single one.** Each method alone was 9–76% off on floor area; the combination was 2.8%.

## Limits (honest)

- **The best estimate was combined by hand**, not by the app. Counting sections, choosing 48 in and choosing the depth were
  judgements made after the sweep. The app's automatic result is method 1, which fails both bars. Strictly, the
  agent itself does not pass the room bars yet.
- **Depth 4.6 m matching the tape exactly is partly luck.** The best estimate's range was 15–19 m².
- **There is only one room**, so there is no second test. To make this the app's own result, the combining rule (shelf-gap factor,
  section count, catalogue book heights) would have to be coded into the app as a fixed rule and tried on a new sweep.
- **Next sweep:** a letter sheet in every wall photo, or one tape-measured reference length, would make the app's normal
  measurement work, and none of this would be needed.
