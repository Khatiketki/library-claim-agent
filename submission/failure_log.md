# Failure log (one page)

Full detail, every fix and its test: [failure_log_appendix.md](failure_log_appendix.md) (sections in brackets).

**Sweep** `20261210-151104-9bd0`, Centerville Library teen area, 212 s, phone on mobile data, US / USD.
**Cost per sweep:** about **$4.90** of Gemini credit ($5.00 prepaid before recording, $0.10 left after the
packet); other services $0. The AI Studio usage page shows less (under $1 at list prices); not reconciled.
**Latency per stage (s):** keyframes 0.01 · detect 199.6 · track 18.4 · identify 189.2 · measure 0.04 ·
price 93.5 · items 14.2 · room 0.08. **Time to packet 525 s: misses the 5-minute bar.**

## Against ground truth (`python -m eval.evaluate`)

| Pass bar | Live packet | v2 (offline fixes) | Caveat |
|---|---|---|---|
| Book count, 5% | 1301 vs 1250 (4.1%) ✓ | same ✓ | |
| Titles, ≥70% correct, ≤3% confidently wrong | 60/60, 0 wrong ✓ | same ✓ | 60-book sample drawn from books the app had named |
| Spines, 20 within 15% | 1/20 ✗ | 20/20 ✓ | raw video alone 1/20; pass comes from catalogue sizes + calibration |
| Prices, 15 within 25% | 13/15 ✓ | 15/15 ✓ | the price sheet equals the app's eBay prices, so this bar is not independently confirmed |
| Items, ≥80% found | 28/28, 36 duplicates | 26/28 (93%) ✓ | 2 of 8 chairs missed |
| Floor area, 10% | not computed ✗ | automatic 29.1 m2 (+76%) ✗ | a manual estimate after the sweep (17.0 m2) is within 3%, but it is not the app's output |
| Wall area, 15% | not computed ✗ | automatic 66.0 m2 (+72%) ✗ | manual estimate 37.4 m2 within 3% |
| Time to packet, 5 min | 525 s ✗ | 34 s (last stages only) | not end to end |

## Three worst errors

**1. Confidently wrong titles.** A one-word spine ("SOLITAIRE") is a subset of many catalogue titles, and
`token_set_ratio` scores a subset 100; an ambiguous match times 0.9 still landed above the 0.85 line.
*Fix:* cap a match below the line unless most of its title is on the spine or an author confirms it.
*Measured:* confident-and-wrong 5/32 → 0/32 in a spot check; confident books 780 → 339. [1]

**2. Room size not measured.** No size reference was visible in the wall photos, so the live packet has no
room. *Tried:* Depth Pro from single photos: 76% too big on floor area. Its shelf-spacing check flagged the
error (shelf gaps 0.43 m vs 0.25-0.40 m normal) but does not correct it. *Would change:* use LiDAR (ARKit
RoomPlan) or make the agent insist on a reference in every wall shot before moving on. [2, 2b, 2c]

**3. Voice delayed and sweeps cut off on mobile data.** Photos filled the upload and the voice waited behind
them; a dropped connection ended the sweep. *Fix:* binary messages, voice sent first, photo size matched to
the measured upload, reconnect into the same sweep. *Measured:* 4 photos in 27 s with a 20 s voice delay →
246 photos in 152 s, answers heard at once. [3]

Also fixed with measured results: a poster taken as the size reference (462 books at half size) [1b];
spine thickness 1.65x too big from overlapping boxes [1d]; 64 item lines for 28 objects [1f].

## With two more weeks

- LiDAR capture on iOS for room size and per-frame depth, so scale no longer depends on a reference sheet.
- Edge-refined spine widths (Sobel inside each box), so thickness passes without the catalogue.
- Price from a retail list-price source, not eBay medians; real prices for shelving runs (now about $100 a wall).
- Log cost per API call, and run detect and identify in parallel to get under 5 minutes end to end.
