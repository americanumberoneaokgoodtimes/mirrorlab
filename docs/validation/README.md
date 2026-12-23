# Real-footage validation scripts (2026-12-23)

Data: **S2R-Bench**, S2R-Ref subset, on Hugging Face (`XeditMaster/S2R-Bench`, card licence CC-BY-4.0; one search result described it as
CC BY-NC, so treat it as research use and do not redistribute). Real 4K clips (about 50 frames, 10 fps) filmed through glass, each with a
reflection-free ground-truth video. The data is **not** stored in this repository. Six pairs were used: `DSC_0006`, `0082`, `0087`, `0091`,
`0098`, `0100`.

- `s2r_run_job.py CLIP.mp4 BRANCHES OUTDIR`: analyses a clip and runs branches through the real API (TestClient, throw-away runs dir).
- `s2r_score.py OUTDIR GT.mp4`: registers the outputs to the ground-truth frame and reports ZNCC / PSNR.
- `s2r_ghost_negative_control.py`: runs `estimate_ghost` on every clip (blended and ground truth); no ghost is expected.

The paths inside the scripts point at the audit session's scratch directory; edit them before reuse.

## What was found (see audit tracker V-01 to V-04)

- The clips are a hand-held camera panning through a 3D room, not a fixed glass pane. B1 aligns on one plane, so it cannot stabilise them.
  The first clip had ORB register 8 of 47 frames; B1 then used the other 39 unaligned and said nothing. Fixed (warning added).
- In this clip the reflection is very weak: a single raw frame already correlates 0.997 with the ground truth. These clips cannot show
  whether B1, B4 or B11 remove a reflection.
- B8 automatic detection on 12 real clips (6 blended, 6 ground truth): no usable offset in 11, one ambiguous candidate (no output written).
  No false confident detection. This is a negative control only: no clip contained a real ghost.
