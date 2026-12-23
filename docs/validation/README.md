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


# SIR2 Postcard "Thick" subset (2026-12-23, second dataset)

Data: **SIR2** (Wan et al., ICCV 2017), Postcard subset, folder `Thick`: 20 postcard pairs photographed through glass of 3, 5 and 10 mm
(59 triplets of mixture `m`, ground-truth background `g`, reflection-only `r`; 540x400 px). Downloaded from the authors' page
(<https://sir2data.github.io>); terms: academic use, cite the paper, acknowledge the ROSE Lab at NTU; do not redistribute. Not stored in the repo.
Thicker glass gives a larger ghost of the reflection, which makes it a real, graded test of B8.

- `sir2_independent_offset.py`: ghost offset of each reflection-only image from the autocorrelation of its Laplacian (independent of MirrorLab).
  Result: 3 mm about (14, 0) px (15 of 19 images), 5 mm about (20, 5) (12 of 20), 10 mm 44 px or more (the search limit; 10 of 20). Offsets grow with
  thickness, so the ghosts are real. Sign is not recoverable from an autocorrelation.
- `sir2_ghost_autodetect.py`: `estimate_ghost` on every mixture and on every ground-truth background. **0 of 59 mixtures got an offset** (44
  `periodic_structure`, 15 `no_peak`), and the ghost-free backgrounds got the identical verdicts, so the verdict follows the scene, not the ghost.
  No false detections either.
- `sir2_deconvolution.py`: `_deconvolve_ghost_wiener` at the true 3 mm offset, both signs, alpha 0.1 to 0.5, on the reflection-only images.
  The ghost's autocorrelation peak fell in **19 of 19** (mean 0.43 to 0.11). The sign that works differs between sequences.
  Caveat: the filter is built to remove that peak, so this shows the shifted-copy model fits real glass, not that the picture is "better".
