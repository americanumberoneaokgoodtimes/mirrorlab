# Capturing your own validation set (fixed camera, real glass, ground truth)

No public video set with a fixed camera, real glass and a ground-truth transmission video was found (searched 2026-12-23: S2R-Bench, DRR,
SIR2, EvReflection; see the tracker, section 4a). Every one of the 60 S2R-Ref clips has camera motion of at least 83 px at 480 px wide;
SIR2 is still images; EvReflection's real data is event-camera data. B8's automatic mode and B9 therefore stay unvalidated on video until you
record a set like this with the equipment the tool is meant for.

## What to record (one scene = four short clips, same tripod position, same exposure and white balance locked)

1. **Mixture**: the glass in place, the reflection you want to study present (a person walking, a lamp switched on and off, a phone screen).
   10 to 20 s. This is the clip the tool analyses.
2. **Transmission ground truth**: the same shot with the glass removed (or the reflection source off/covered, if the glass cannot be removed
   without moving the camera). Same length; the scene behind the glass should move the same way (or be static).
3. **Reflection only** (for ghosts): a black sheet or dark cloth directly behind the glass, reflection source as in 1. This shows the ghost
   (double image from the two glass surfaces) without the scene behind. Measure its offset in pixels (`docs/validation/sir2_independent_offset.py`
   does this from the autocorrelation of the image) and write it down: that is the ground truth for B8.
4. **Glints (for B9)**: a small bright source (an LED, a torch) at a known position behind or beside the camera, with a lens or filter in
   place that makes a glint; note its pixel position in the first frame. Record with and without it.

Record the glass thickness, the camera, lens, resolution and frame rate, and whether the camera rested on a tripod throughout.

## How to score

- B8: the true offset from clip 3 against the offset MirrorLab reports (auto mode) and against what the manual slider needs to cancel the ghost.
- B1/B11: run on clip 1, register the result to a frame of clip 2 (`docs/validation/s2r_score.py` shows the method) and compare ZNCC / PSNR with the
  raw frame of clip 1. A tool that works must beat the raw frame.
- B9: the reported `source_xy` of each candidate against the noted glint position (tolerance a few pixels).
- Run the tool twice on each clip and compare `video_sha256` values (reproducibility), and keep the sealed bundle of each run.

Keep the clips and the notes together with the run bundles; they are the evidence that the thresholds hold on your equipment.
