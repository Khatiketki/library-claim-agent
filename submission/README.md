# Submission: Library Contents Claim Agent

| Deliverable | File | Status |
|---|---|---|
| Repo | this repository | done |
| Demo video (unedited, 3 min 3 s, phone screen recording with sound) | `demo_video.mp4` | recorded; see notes |
| Claim packet with frames | `final_sweep/claim_packet.json`, `final_sweep/report.html`, `final_sweep/frames/` | done |
| Claim packet v2 (offline re-run, $0: stricter title confidence a rejected false size reference, and price fallbacks/outlier checks, a depth-model room estimate; see failure log appendix 1, 1b, 1c, 2) | `final_sweep/claim_packet_v2.json`, `final_sweep/report_v2.html` | done |
| Same 10 books priced for a second country (UK, GBP) | `final_sweep/second_country_GB.md`, `final_sweep/claim_packet_GB.json`, `final_sweep/report_GB.html` | done |
| Ground truth sheet | `eval/ground_truth/` (hand count, 60 titles, 20 spines, 15 prices, 28 items, tape-measured room); scores in `failure_log.md` | done |
| One-page architecture note | `architecture.md` (detail in `architecture_appendix.md`) | done |
| Failure log (one page) | `failure_log.md` (detail in `failure_log_appendix.md`) | done |

Final sweep: `20261210-151104-9bd0`, Centerville Library teen area, 2026-12-10 15:11, US / USD.
Open `final_sweep/report.html` in a browser for the report (frames are linked next to it).

## Known gaps (honest)

- The video ends when the connection dropped at about 2.5 min, before the claim packet appeared; the packet was
  built afterwards (525 s after the start). The live inventory panel sits below the camera view and is mostly
  off-screen in the recording.
- Room dimensions were not computed in the original packet (no size reference visible in the wall photos).
  The v2 packet's room (floor 17.02 m2, walls 37.41 m2) is a manual best guess made after the sweep, not an automatic
  measurement; the depth model alone gave 29.1 / 66.0 m2 (failure log appendix 2, 2c). Tape measure: 16.56 / 38.4 m2.
- Scored with `python -m eval.evaluate` (table at the top of `failure_log.md`):
  - original packet: count, titles, prices and items pass; spines (1/20), room areas and time (525 s) fail.
  - v2 packet: count, titles, spines, prices and items pass; floor and wall area fail on the app's automatic
    room (+76% / +72%); the passing room numbers are a manual estimate, not the app's output.
  - Other caveats. Titles: the 60-book sample was drawn from books the app had already named. Prices: the price sheet equals the app's eBay prices, so the price bar is not independently
    confirmed. Spines: the raw video alone is 1/20; the pass comes from catalogue sizes and calibration. Time: 34 s
    is an offline re-run of the last stages, not end to end.
