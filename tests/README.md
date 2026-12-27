# Tests

Run both from the repository root. `OPENBLAS_CORETYPE=ARMV8` (ARM only) and `MIRRORLAB_GPU=off`
are set by `conftest.py`.

```bash
uv run --with pytest --with httpx --with fastapi --with uvicorn --with python-multipart \
  --with opencv-python-headless --with numpy --with scipy --with pillow --with pydantic pytest tests -q
node --test tests/js/
```

On Android/Termux `uv run` cannot build Pillow (no `aarch64-linux-android-clang`). Use an interpreter that
already has the dependencies, for example `OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -q`.

## Python (`conftest.py`)

- `M`: the imported `MirrorLab` module (imported from a scratch directory, so `./runs` is not the repo's).
- `client`: a `TestClient` whose `M.RUNS_DIR` is `tmp_path / "runs"`.
- `write_video(M, path, n, fps, w=160, h=120)`: a small synthetic `.avi` or `.mp4`.
- `run_job(client, video, branches, **run_fields)`: analyze, run, poll; returns the manifest of a
  completed job. `run_fields` are extra `/api/run` fields such as `params`.

Import the helpers with `from conftest import run_job, write_video`.

## Page (`js/harness.mjs`)

- `loadWorker()`: evaluates the worker script from `<template id="cv-worker-template">`; its functions are properties of the returned context.
- `loadPage(...names)`: cuts the named `function` / `const` declarations out of the page script and
  returns a context holding them. Set stubs such as `state` or `$` on the context before calling.

Arrays and objects returned from a context belong to another realm, so `assert.deepStrictEqual`
rejects them against local literals. Compare `JSON.stringify` output or spread into a local value.

The full Python suite takes about 6 minutes on a phone and the JS suite about 3; run the one file you touched first (`pytest tests/test_x.py -q`, `node --test tests/js/x.test.mjs`) and the full suites before a commit. Do not add a second `-q`: it hides the pass count. The three tests that run the Node engine next to Python are marked `slow` (about 48 s of the run); `-m 'not slow'` skips them for a quick pass, but run them before a commit that touches B8.
