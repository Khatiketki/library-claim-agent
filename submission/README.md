# Submission: Library Contents Claim Agent

| Deliverable | File | Status |
|---|---|---|
| Repo | this repository | done |
| Demo video (unedited, 3 min 3 s, phone screen recording with sound) | `demo_video.mp4` | recorded; see notes |
| Claim packet with frames | `final_sweep/claim_packet.json`, `final_sweep/report.html`, `final_sweep/frames/` | done |
| Claim packet v2 (offline re-run, $0: stricter title confidence a rejected false size reference, and price fallbacks/outlier checks, a depth-model room estimate; see failure log #1, #1b, #1c, #2) | `final_sweep/claim_packet_v2.json`, `final_sweep/report_v2.html` | done |
| Ground truth sheet | `eval/ground_truth/` | **missing: to be filled in** |
| One-page architecture note | `architecture.md` | done |
| Failure log | `failure_log.md` | done |

Final sweep: `20261210-151104-9bd0`, Centerville Library teen area, 2026-12-10 15:11, US / USD.
Open `final_sweep/report.html` in a browser for the report (frames are linked next to it).

## Known gaps (honest)

- The video ends when the connection dropped at about 2.5 min, before the claim packet appeared; the packet was
  built afterwards (525 s after the start). The live inventory panel sits below the camera view and is mostly
  off-screen in the recording.
- Room dimensions were not computed in the original packet (no size reference visible in the wall photos).
  The v2 packet estimates them with a monocular depth model (Apple Depth Pro): floor 29.1 m2, wall area
  66.0 m2, confidence 0.35, unverified until the room is tape-measured (failure log #2).
- The book count (1,301) is not yet verified. It matches the 39 m shelf run (about 3 cm per book), but shelves
  filmed twice could be double-counted; per-wall hand counts will settle it.
- No ground truth was collected, so the pass bars (count, titles, dimensions, prices, areas) are not scored.
