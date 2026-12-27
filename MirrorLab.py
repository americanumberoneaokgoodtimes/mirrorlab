#!/usr/bin/env python3
"""
MirrorLab.py — Single-File Linux Forensic Optical Analysis Backend (v0.9.3)
====================================================================================================
Provides a local FastAPI backend for the MirrorLab Forensic Optical Workbench.

Changes in v0.9.3 (details in CHANGELOG.md):
  * Streaming pipeline: memory is bounded by frame size, not clip length.
  * Release review fixes: evidence integrity, framerate provenance, engine parity,
    upload cap and run-directory safety.

Key Fixes & Optimizations in v0.9.2:
  - Raised preview frame budget ceiling from 600 to 2000 frames (eliminating the ~241-256 frame
    ceiling caused by 10s @ 24fps probes and 600-frame backend preview clamps).
  - Eliminated OpenCV CAP_PROP_POS_FRAMES backward-seek bugs and expanded sequential grab/retrieve
    threshold to 2500 frames for bit-accurate, zero-stall H.264/HEVC decoding.
  - Linux Python API mode probes media metadata in the browser (HTML5 <video>) for the Import
    Modal; exact width, height, FPS, duration and frame count come from /api/analyze after upload.
    (There is no /api/probe endpoint.)
  - Unified sampling_mode='step' across /api/analyze and /api/reimport_range so "All in Range"
    imports every frame without silent autofit subsampling.
  - Added streaming SHA-256 hashing during upload (eliminates double disk read), cached FFmpeg
    availability checks, and cooperative cancellation inside B6 & B1 RPCA loops.
"""
from __future__ import annotations

import argparse
import atexit
import bisect
import collections
import base64
import concurrent.futures
import contextlib
import functools
import hashlib
import hmac
import importlib.metadata
import importlib.util
import inspect
import json
import logging
import math
import gc
import mmap
import os
import select
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, Callable

# Some 64-bit ARM Linux CPUs (e.g. Android phones under Termux/proot) crash the pip OpenBLAS
# build with "Illegal instruction" on mixed-dtype matmul (seen in B1). Pinning the generic
# ARMV8 kernel avoids it. Must be set before numpy/cv2 load; an explicit user value wins.
_OPENBLAS_FORCED = False
if (
    sys.platform.startswith("linux")
    and platform.machine().lower() in ("aarch64", "arm64")
    and "OPENBLAS_CORETYPE" not in os.environ
):
    os.environ["OPENBLAS_CORETYPE"] = "ARMV8"
    _OPENBLAS_FORCED = True

# ------------------------------------------------------------------------------
# Dependency bootstrap. Run as a script (`python MirrorLab.py`), a missing core package is installed
# from PyPI instead of failing with ImportError. Imports of this file as a module (tests, `uvicorn
# MirrorLab:app`) never install anything. Opt out with --no-auto-install or MIRRORLAB_AUTO_INSTALL=0.
# Heavy GPU extras (torch, torchvision, einops, huggingface-hub) are never installed automatically.
# ------------------------------------------------------------------------------
# (importable module name(s), pip requirement)
_CORE_DEPS = (
    (("cv2",), "opencv-python-headless"),
    (("numpy",), "numpy"),
    (("PIL",), "pillow"),
    (("pydantic",), "pydantic"),
    (("fastapi",), "fastapi"),
    (("uvicorn",), "uvicorn"),
    (("python_multipart", "multipart"), "python-multipart"),
)
# scipy: faster FFT for B8. threadpoolctl: stops the matrix library from oversubscribing the CPU under our own
# thread pool (B1's refit runs about 2x faster). The code falls back to NumPy / the default threading without them.
_OPTIONAL_DEPS = ((("scipy",), "scipy"), (("threadpoolctl",), "threadpoolctl"))
_VENV_ENV = "MIRRORLAB_BOOTSTRAPPED"


def _missing_deps(deps: tuple, python: str | None = None) -> list[str]:
    """Pip requirements whose module cannot be found, in this interpreter or (with `python`) in another one."""
    if python is None:
        return [req for mods, req in deps if not any(importlib.util.find_spec(m) for m in mods)]
    probe = (
        "import importlib.util,sys\n"
        "for mods, req in %r:\n"
        "    if not any(importlib.util.find_spec(m) for m in mods): print(req)\n" % (tuple(deps),)
    )
    try:
        res = subprocess.run([python, "-c", probe], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return [req for _, req in deps]
    return res.stdout.split() if res.returncode == 0 else [req for _, req in deps]


def _auto_install_enabled() -> bool:
    if "--no-auto-install" in sys.argv[1:]:
        return False
    return os.environ.get("MIRRORLAB_AUTO_INSTALL", "1").strip().lower() not in ("0", "false", "no", "off")


def _pip_install(python: str, reqs: list[str]) -> tuple[bool, str]:
    cmd = [python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", *reqs]
    print("MirrorLab: installing " + ", ".join(reqs) + " with: " + " ".join(cmd), file=sys.stderr, flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True)
    return res.returncode == 0, (res.stdout + res.stderr)[-1500:]


def _bootstrap_dependencies() -> None:
    missing = _missing_deps(_CORE_DEPS)
    missing_opt = _missing_deps(_OPTIONAL_DEPS)
    if not missing and not missing_opt:
        return
    manual = "pip install " + " ".join(missing + missing_opt)
    if not missing:
        # Only the optional package is absent: try quietly in this interpreter, never block startup on it.
        if _auto_install_enabled() and os.environ.get(_VENV_ENV) != "1":
            ok, _ = _pip_install(sys.executable, missing_opt)
            if not ok:
                print("MirrorLab: optional " + ", ".join(missing_opt) + " not installed; continuing without it.", file=sys.stderr)
        return
    if not _auto_install_enabled():
        sys.exit("MirrorLab: missing packages: " + ", ".join(missing) + "\nInstall them with:  " + manual + "\n(auto-install is off)")
    if os.environ.get(_VENV_ENV) == "1":
        sys.exit("MirrorLab: still missing after the automatic install: " + ", ".join(missing) + "\nInstall them with:  " + manual)
    print("MirrorLab: missing packages: " + ", ".join(missing) + ". Installing from PyPI (use --no-auto-install to refuse).", file=sys.stderr, flush=True)
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    if in_venv:
        ok, tail = _pip_install(sys.executable, missing + missing_opt)
        if not ok:  # the optional package may be the one that failed: retry without it
            ok, tail = _pip_install(sys.executable, missing)
        if not ok:
            sys.exit("MirrorLab: automatic install failed:\n" + tail + "\nInstall them yourself:  " + manual)
        os.environ[_VENV_ENV] = "1"
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]])
    # A system interpreter is usually "externally managed" (PEP 668): install into a private venv that can still
    # see the system packages, then restart inside it. The venv is reused on the next start.
    here = Path(__file__).resolve().parent
    candidates = [here / ".mirrorlab-venv", Path.home() / ".cache" / "mirrorlab" / "venv"]
    venv_dir = None
    for cand in candidates:
        try:
            cand.parent.mkdir(parents=True, exist_ok=True)
            if os.access(cand.parent, os.W_OK):
                venv_dir = cand
                break
        except OSError:
            continue
    if venv_dir is None:
        sys.exit("MirrorLab: no writable place for a virtual environment.\nInstall them yourself:  " + manual)
    vpy = str(venv_dir / "bin" / "python")
    if not os.path.exists(vpy):
        print("MirrorLab: creating a virtual environment in " + str(venv_dir), file=sys.stderr, flush=True)
        res = subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(venv_dir)], capture_output=True, text=True)
        if res.returncode != 0:
            sys.exit("MirrorLab: could not create a virtual environment:\n" + (res.stdout + res.stderr)[-800:] + "\nInstall them yourself:  " + manual)
    need = _missing_deps(_CORE_DEPS, vpy)
    need_opt = _missing_deps(_OPTIONAL_DEPS, vpy)
    if need or need_opt:
        ok, tail = _pip_install(vpy, need + need_opt)
        if not ok and need_opt:
            ok, tail = _pip_install(vpy, need) if need else (True, "")
        if not ok:
            sys.exit("MirrorLab: automatic install failed:\n" + tail + "\nInstall them yourself:  " + manual)
    os.environ[_VENV_ENV] = "1"
    print("MirrorLab: restarting inside " + str(venv_dir), file=sys.stderr, flush=True)
    os.execv(vpy, [vpy, os.path.abspath(__file__), *sys.argv[1:]])


if __name__ == "__main__":
    _bootstrap_dependencies()

import cv2
import numpy as np
import PIL
import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from urllib.parse import urlsplit
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field, field_validator, model_validator

try:  # SciPy's inverse FFT is much faster than NumPy's for the B8 spectra
    from scipy.fft import irfft2 as _irfft2
except ImportError:
    _irfft2 = np.fft.irfft2

# ==============================================================================
# Global Configuration, Security State & Logging
# ==============================================================================
APP_VERSION = "0.9.3"
# Version of the manifest layout shared with the browser engine (index.html MANIFEST_SCHEMA); bump on a key change.
MANIFEST_SCHEMA = 2
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
MJPEG_EXTENSIONS = {".mjpg", ".mjpeg"}
KNOWN_BRANCHES = {
    "B1_HOMOGRAPHY_RPCA",
    "B2_OPTICAL_FLOW",
    "B3_RETINEXFORMER",
    "B4_MULTIFRAME_SR",
    "B5_WINDOWSEAT",
    "B6_UNCERTAINTY_MAP",
    "B7_SPECTRAL_CHROMA",
    "B8_GHOST_DECONV",
    "B9_LENS_GLINT",
    "B10_TEMPORAL_AMP",
    "B11_DARK_ENVELOPE",
    "B12_IR_CHANNEL_ISO",
    "OUT_CONTACT_SHEET",
    "OUT_COMPOSITE_VID",
}
ALLOWED_RETINEX_CKPTS = {
    "SDSD_indoor.pth",
    "SDSD_outdoor.pth",
    "SID.pth",
    "LOL_v1.pth",
    "LOL_v2_real.pth",
    "LOL_v2_synthetic.pth",
}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB safety cap
# No cap on how many frames an import or run may hold (0 = every frame in the selected range). What limits a
# job is memory: `estimate_decode_bytes` + `ram_gate` refuse an import that would not fit. The name is kept for
# the many clamps that use it; the value is simply "larger than any clip".
MAX_ANALYSIS_FRAMES = 1_000_000
# Only a guess at the length of a clip whose decoder reports none (raw MJPEG without an index).
UNKNOWN_CLIP_FRAMES = 2000
MAX_UNREPORTED_STREAM_FRAMES = 10000
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}\Z")  # \Z: "$" would also accept a trailing newline
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_ASSUMED_FPS = 15.0
FPS_ORIGINS = {"container", "measured", "user", "assumed_default"}


# Which algorithm produced each branch in this engine. The browser engine stamps its own
# equivalent table (BRANCH_METHODS_BROWSER in index.html); B4 and B8 share one method.
BRANCH_METHODS_PYTHON: dict[str, str] = {
    "B1_HOMOGRAPHY_RPCA": (
        "ORB+RANSAC homography + ECC sub-pixel refinement; sketch-and-lift Robust PCA "
        "(IALM on a low-res sketch, streamed full-res robust low-rank fit)"
    ),
    "B2_OPTICAL_FLOW": "RAFT optical flow when torch is available, else Farneback",
    "B3_RETINEXFORMER": "Retinexformer model when installed, else float32 luminance multi-scale Retinex",
    "B4_MULTIFRAME_SR": "shared: temporal medians, bilinear 2x, bilateral 5, unsharp sigma 1.4",
    "B5_WINDOWSEAT": "WindowSeat model subprocess (exploratory)",
    "B6_UNCERTAINTY_MAP": "normalised-Sobel edge disagreement with the reference, per-frame SSIM/PSNR/edge recall (area resize)",
    "B7_SPECTRAL_CHROMA": "per-frame colour transform: dstretch, rb_skew or lab_chroma (see mode and method_note)",
    "B8_GHOST_DECONV": "shared: Laplacian-autocorrelation signed 2-D offset with sparsity sign test, Wiener deconvolution (reg 0.015)",
    "B9_LENS_GLINT": "multi-radius centre/ring contrast on the time-mean luma and chroma, gated on robust z, contrast and texture floor",
    "B10_TEMPORAL_AMP": "temporal band filter (EMA difference for low and mid, three-tap high-pass) with tanh-limited gain",
    "B11_DARK_ENVELOPE": "shared: per-pixel, per-channel nearest-rank low percentile over the stabilised 8-bit frames",
    "B12_IR_CHANNEL_ISO": "shared: (R+B)/2-G magenta excess, raw R/G/B planes, BT.601 Cr/Cb, temporal std heat-map of the excess",
}
ENGINE_NOTES = [
    "B4 and B8 use the same method in the browser and Python engines (parity-tested within 3/255).",
    "B12 uses the same per-pixel formulas in both engines (half rounds up); only the stabilised input differs.",
    "B11 uses the same nearest-rank percentile in both engines, so equal stabilised frames give identical output (the engines still stabilise differently).",
    "B1, B2, B3 and B5 use different algorithms per engine; compare outputs only within one engine.",
    "B1 b1_rpca is the pure low-rank frame (no enhancement); b1_display is an EXPLORATORY contrast enhancement that no branch reads. B3, B4 and B5 read the low-rank frames; B2, B7, B8, B9 and B10 read the stabilised frames; B6 compares against the low-rank frames. The b1_sparse video is a sparse residual (reflections and moving objects), not a reflection layer.",
    "The pre-analysis ghost check is the same estimator in both engines but sees different pixels: the Python engine estimates on the rectified ROI (warped grayscale frames), the browser crops the ROI bounding box and masks it with the ROI quad, so its readout can differ. B8 uses the rectified frames in both. No evidence is not the same as no ghost: a faint or soft ghost can go undetected.",
]


def _resolve_client_fps(source_fps: float | None, origin: str | None) -> tuple[float, str]:
    """Framerate to use when the decoder found none in the file, plus where it came from."""
    if source_fps is not None and math.isfinite(source_fps) and 1.0 <= source_fps <= 240.0:
        tag = origin if origin in FPS_ORIGINS else "user"
        return float(source_fps), f"client_{tag}"
    return DEFAULT_ASSUMED_FPS, "assumed_default"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("mirrorlab")

BASE_SCRIPT_DIR = Path(__file__).resolve().parent
RUNS_DIR = Path("./runs").resolve()
RUNS_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CORS_ORIGINS = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
]  # "null" (file:// pages, sandboxed iframes) only with --allow-file-origin
API_TOKEN: str | None = os.environ.get("MIRRORLAB_API_TOKEN") or None
MAX_RUNS_GB: float | None = (
    float(os.environ["MIRRORLAB_MAX_RUNS_GB"])
    if os.environ.get("MIRRORLAB_MAX_RUNS_GB")
    else None
)
QUOTA_ACTION: str = (os.environ.get("MIRRORLAB_QUOTA_ACTION") or "refuse").strip().lower()
if QUOTA_ACTION not in {"refuse", "prune"}:
    raise SystemExit(f"MIRRORLAB_QUOTA_ACTION must be 'refuse' or 'prune', not {QUOTA_ACTION!r}")

JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()
JOB_SEMAPHORE = threading.Semaphore(1)
JOB_SLOTS = 1  # worker threads of the job executor (= --max-concurrent-jobs); queued jobs wait in its queue
_JOB_EXECUTOR: concurrent.futures.ThreadPoolExecutor | None = None
_JOB_EXECUTOR_LOCK = threading.Lock()


def _job_executor() -> concurrent.futures.ThreadPoolExecutor:
    """Dedicated job threads. Queued jobs used to park on the web server's shared request threadpool, polling the
    semaphore, so enough of them starved /api/health and /api/jobs/{id}; here they sit in an executor queue."""
    global _JOB_EXECUTOR
    with _JOB_EXECUTOR_LOCK:
        if _JOB_EXECUTOR is None:
            _JOB_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
                max_workers=max(1, JOB_SLOTS), thread_name_prefix="mirrorlab-job"
            )
        return _JOB_EXECUTOR
_CACHED_FFMPEG_VERSION: str | None = None
_HAS_FFMPEG: bool = shutil.which("ffmpeg") is not None
_HAS_FFPROBE: bool = shutil.which("ffprobe") is not None


class JobCancelledError(RuntimeError):
    """Raised when a queued or running job is cancelled cooperatively."""


# ==============================================================================
# Geometry & Request Validation Helpers
# ==============================================================================
def order_quad_clockwise(pts_in: list[list[int]] | np.ndarray) -> list[list[int]]:
    """Order 4 distinct 2D points clockwise starting from top-left (min x+y)."""
    pts = np.asarray(pts_in, dtype=np.float64).reshape(4, 2)
    centroid = np.mean(pts, axis=0)
    angles = np.arctan2(pts[:, 1] - centroid[1], pts[:, 0] - centroid[0])
    order = np.argsort(angles)
    pts_cw = pts[order]
    tl_idx = int(np.argmin(pts_cw[:, 0] + pts_cw[:, 1]))
    pts_cw = np.roll(pts_cw, -tl_idx, axis=0)
    return [[int(round(p[0])), int(round(p[1]))] for p in pts_cw]


def _validate_quad(v: list[list[int]]) -> list[list[int]]:
    cleaned: list[list[int]] = []
    for pt in v:
        if len(pt) != 2:
            raise ValueError("Each ROI point must be [x, y].")
        x, y = int(pt[0]), int(pt[1])
        if x < -100000 or x > 100000 or y < -100000 or y > 100000:
            raise ValueError("ROI coordinates out of reasonable bounds.")
        cleaned.append([x, y])
    ordered = order_quad_clockwise(cleaned)
    poly = np.asarray(ordered, dtype=np.float32).reshape(4, 1, 2)
    area = float(cv2.contourArea(poly))
    if area < 16.0:
        raise ValueError("ROI quadrilateral area is too small or degenerate.")
    if not cv2.isContourConvex(poly):
        raise ValueError("ROI quadrilateral must be convex (non-self-intersecting).")
    return ordered


# Run-parameter limits (inclusive). Wide enough for every control in the page, narrow enough that a stale preset or a
# scripted client cannot ask for a value the engine would silently clamp or that makes no sense.
PARAM_INTEGER_KEYS = {"frame_step", "b1_frames", "b5_max_frames", "b8_dx", "b8_dy"}
PARAM_RANGES: dict[str, tuple[float, float]] = {
    "frame_step": (1, 30),
    "b1_frames": (0, 100000),
    "b5_max_frames": (1, 120),
    "b8_dx": (-512, 512),
    "b8_dy": (-512, 512),
    "b1_clahe": (0, 40),
    "b1_lambda": (0.001, 100),
    "b2_gain": (0, 100),
    "b2_plane_thresh": (0.01, 100),
    "b3_gamma": (0.1, 10),
    "b4_sharp": (0, 5),
    "b5_strength": (0, 2),
    "b7_boost": (0, 20),
    "b8_alpha": (0, 1),
    "b9_sensitivity": (0.1, 20),
    "b10_gain": (0, 200),
    "b11_percentile": (0, 50),
    "b12_boost": (0, 50),
}
PARAM_CHOICES: dict[str, Any] = {
    "sampling_mode": {"step", "autofit"},
    "b1_anchor": lambda: {"auto", *B1_ANCHORS},
    "analysis_res": lambda: set(ANALYSIS_RES_CAPS),
    "b6_candidate": lambda: set(B6_CANDIDATES),
    "b7_mode": {"dstretch", "rb_skew", "lab_chroma"},
    "b10_band": {"low", "mid", "high"},
    "b12_view": lambda: set(B12_VIEWS),
    "b3_ckpt": lambda: set(ALLOWED_RETINEX_CKPTS),
}


CASE_FIELD_MAX = 120


def clean_case_field(v: str | None) -> str | None:
    """Case number / examiner text: control characters and line breaks become spaces, ends trimmed, empty means none."""
    if v is None:
        return None
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in v).split())
    return text or None


class _SourceWindowRequest(BaseModel):
    """What every request on a stored run shares: the run id and an optional time/frame window.

    The roi_quad and sampling_mode rules apply to the subclasses that declare those fields."""

    run_id: str
    start_sec: float | None = Field(default=None, ge=0.0)
    end_sec: float | None = Field(default=None, ge=0.0)
    start_frame: int | None = Field(default=None, ge=0)
    end_frame: int | None = Field(default=None, ge=0)

    @field_validator("run_id")
    @classmethod
    def validate_run_id(cls, v: str) -> str:
        if not RUN_ID_RE.match(v):
            raise ValueError("Invalid run_id format.")
        return v

    @field_validator("roi_quad", check_fields=False)
    @classmethod
    def validate_roi_quad(cls, v: list[list[int]] | None) -> list[list[int]] | None:
        return _validate_quad(v) if v is not None else None

    @field_validator("sampling_mode", check_fields=False)
    @classmethod
    def validate_sampling_mode(cls, v: str) -> str:
        if v not in {"step", "autofit"}:
            raise ValueError("sampling_mode must be 'step' or 'autofit'.")
        return v

    @model_validator(mode="after")
    def validate_range(self) -> "_SourceWindowRequest":
        if self.start_sec is not None and self.end_sec is not None and self.end_sec < self.start_sec:
            raise ValueError("end_sec must be >= start_sec.")
        if self.start_frame is not None and self.end_frame is not None and self.end_frame < self.start_frame:
            raise ValueError("end_frame must be >= start_frame.")
        return self


class RunRequest(_SourceWindowRequest):
    """Payload submitted by the Web UI or CLI to start selected processing branches."""

    roi_quad: list[list[int]] = Field(min_length=4, max_length=4)
    branches: list[str] = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    mask_outside_roi: bool = True
    # Who and what this run is for. Free text typed by the examiner; recorded in the manifest and on the contact sheet,
    # never used by an analysis.
    case_id: str | None = Field(default=None, max_length=CASE_FIELD_MAX)
    examiner: str | None = Field(default=None, max_length=CASE_FIELD_MAX)

    @field_validator("case_id", "examiner")
    @classmethod
    def clean_case_text(cls, v: str | None) -> str | None:
        return clean_case_field(v)

    @field_validator("branches")
    @classmethod
    def validate_branches(cls, v: list[str]) -> list[str]:
        unknown = [b for b in v if b not in KNOWN_BRANCHES]
        if unknown:
            raise ValueError(f"Unknown branch names: {unknown}")
        return list(dict.fromkeys(v))

    @field_validator("params")
    @classmethod
    def validate_params(cls, v: dict[str, Any]) -> dict[str, Any]:
        # Reject bad numbers now rather than after the branches have run. null means "default".
        # Every numeric key has a range and every enumerated key a set of allowed values, so a value the
        # engine would clamp, ignore or misread is refused instead of being recorded in the manifest as if used.
        out: dict[str, Any] = {}
        for key, val in v.items():
            if key in PARAM_RANGES:
                if val is None:
                    continue
                if isinstance(val, bool):
                    raise ValueError(f"params.{key} must be a number.")
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    raise ValueError(f"params.{key} must be a number.") from None
                is_int = key in PARAM_INTEGER_KEYS
                if not math.isfinite(num) or (is_int and not num.is_integer()):
                    kind = "a whole number" if is_int else "finite"
                    raise ValueError(f"params.{key} must be {kind}.")
                lo, hi = PARAM_RANGES[key]
                if not lo <= num <= hi:
                    raise ValueError(f"params.{key} must be between {lo:g} and {hi:g} (got {num:g}).")
                val = int(num) if is_int else num
            elif key in PARAM_CHOICES and val is not None:
                allowed = PARAM_CHOICES[key]() if callable(PARAM_CHOICES[key]) else PARAM_CHOICES[key]
                probe = str(val).lower() if key == "b6_candidate" else str(val)
                if probe not in allowed:
                    raise ValueError(f"params.{key} must be one of {sorted(allowed)} (got {val!r}).")
            out[key] = val
        return out


class WindowExportRequest(_SourceWindowRequest):
    """Export the selected time-range and ROI window directly as a video clip."""

    roi_quad: list[list[int]] = Field(min_length=4, max_length=4)
    rectify: bool = True
    mask_outside_roi: bool = True
    max_frames: int = Field(default=300, ge=0, le=MAX_ANALYSIS_FRAMES)
    frame_step: int = Field(default=1, ge=1, le=30)
    sampling_mode: str = Field(default="step")
    adjust_fps: bool = True
    source_fps: float | None = Field(default=None, ge=1.0, le=240.0)
    source_fps_origin: str | None = None


class ReanalyzeRoiRequest(_SourceWindowRequest):
    """Re-run optical diagnostics strictly inside an updated ROI window quad."""

    roi_quad: list[list[int]] = Field(min_length=4, max_length=4)
    source_fps: float | None = Field(default=None, ge=1.0, le=240.0)
    source_fps_origin: str | None = None


class ReimportRangeRequest(_SourceWindowRequest):
    """Re-extract preview frames for a chosen frame/time range on an existing run_id (zero re-upload)."""

    max_preview_frames: int = Field(default=300, ge=0, le=MAX_ANALYSIS_FRAMES)
    frame_step: int = Field(default=1, ge=1, le=30)
    sampling_mode: str = Field(default="step")
    max_preview_width: int = Field(default=560, ge=240, le=1280)
    roi_quad: list[list[int]] | None = Field(default=None, min_length=4, max_length=4)
    source_fps: float | None = Field(default=None, ge=1.0, le=240.0)
    source_fps_origin: str | None = None


# ==============================================================================
# Cryptographic, Path, Environment & Hardware Probing Utilities
# ==============================================================================
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def safe_run_dir(run_id: str) -> Path:
    if not RUN_ID_RE.match(run_id):
        raise HTTPException(status_code=400, detail="Invalid run_id.")
    base = RUNS_DIR.resolve()
    target = (base / run_id).resolve()
    if not target.is_relative_to(base) or target == base:
        raise HTTPException(status_code=400, detail="Invalid run workspace path.")
    return target


def _pkg_version(dist_name: str) -> str | None:
    try:
        return importlib.metadata.version(dist_name)
    except importlib.metadata.PackageNotFoundError:
        return None
    except Exception:
        return None


def _probe_ffmpeg_version() -> str | None:
    global _CACHED_FFMPEG_VERSION
    if _CACHED_FFMPEG_VERSION is not None:
        return _CACHED_FFMPEG_VERSION or None
    if not _HAS_FFMPEG:
        _CACHED_FFMPEG_VERSION = ""
        return None
    try:
        res = subprocess.run(
            ["ffmpeg", "-version"], capture_output=True, text=True, check=False, timeout=5
        )
        first_line = (res.stdout.splitlines() or [""])[0].strip()
        _CACHED_FFMPEG_VERSION = first_line
        return first_line or None
    except Exception:
        _CACHED_FFMPEG_VERSION = ""
        return None


def collect_environment_info() -> dict[str, Any]:
    """Collect exact runtime & library versions for SWGDE manifest provenance."""
    return {
        "runtime": "linux_python_backend",
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "opencv_version": getattr(cv2, "__version__", "unknown"),
        "numpy_version": getattr(np, "__version__", "unknown"),
        "pillow_version": getattr(PIL, "__version__", "unknown"),
        "scipy_version": _pkg_version("scipy"),
        "torch_version": _pkg_version("torch"),
        "torchvision_version": _pkg_version("torchvision"),
        "ffmpeg_version": _probe_ffmpeg_version(),
    }


def read_system_memory_gb() -> tuple[float | None, float | None]:
    """(available_gb, total_gb) from /proc/meminfo MemAvailable/MemTotal; (None, None) if unknown."""
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                key, _, rest = line.partition(":")
                if key in ("MemAvailable", "MemTotal"):
                    info[key] = int(rest.strip().split()[0])  # kB
        avail = info.get("MemAvailable")
        total = info.get("MemTotal")
        return (
            round(avail / (1024**2), 2) if avail else None,
            round(total / (1024**2), 2) if total else None,
        )
    except (OSError, ValueError):
        return None, None


RAM_SAFETY_FRACTION = 0.8


def ram_gate(need_bytes: float, what: str, suggestion: str) -> None:
    """Refuse work that would not fit in available RAM, with a user-facing reason."""
    avail_gb, _ = read_system_memory_gb()
    if avail_gb is None:
        return
    budget = avail_gb * RAM_SAFETY_FRACTION * (1024**3)
    if need_bytes > budget:
        raise MemoryError(
            f"Refused: {what} needs ~{need_bytes / 1024**3:.2f} GB RAM but only "
            f"{avail_gb:.2f} GB is free on the server ({int(RAM_SAFETY_FRACTION * 100)}% usable = "
            f"{budget / 1024**3:.2f} GB). {suggestion}"
        )


def _probe_dims_fallback(path: Path) -> tuple[int, int, int, float | None]:
    """(width, height, frame count, fps) for media OpenCV cannot open (raw MJPEG, HEVC...); zeros when unknown.
    Raw MJPEG: decode the first JPEG of the file's head and extrapolate the count from the mean slice size.
    Everything else: ffprobe."""
    try:
        if path.suffix.lower() in MJPEG_EXTENSIONS:
            with open(path, "rb") as fh:
                head = fh.read(16 << 20)
            spans = index_mjpeg_slices(head, max_index=64)
            if not spans:
                return 0, 0, 0, None
            im = cv2.imdecode(np.frombuffer(head[spans[0][0]:spans[0][1]], np.uint8), cv2.IMREAD_COLOR)
            if im is None:
                return 0, 0, 0, None
            mean_slice = sum(e - s for s, e in spans) / len(spans)
            total = int(path.stat().st_size / max(1.0, mean_slice))
            return int(im.shape[1]), int(im.shape[0]), max(1, total), None
        if not _HAS_FFPROBE:
            return 0, 0, 0, None
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,r_frame_rate,nb_frames,duration", "-of", "json", str(path)],
            capture_output=True, text=True, check=False, timeout=20,
        )
        st = (json.loads(res.stdout).get("streams") or [{}])[0] if res.returncode == 0 else {}
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        num, _, den = str(st.get("r_frame_rate") or "").partition("/")
        fps = float(num) / float(den or 1) if num and float(den or 1) > 0 else None
        total = int(st.get("nb_frames") or 0)
        if total <= 0 and fps and st.get("duration"):
            total = int(float(st["duration"]) * fps)
        return w, h, total, fps
    except Exception as exc:
        logger.info("RAM estimate probe failed for %s: %s", path.name, exc)
        return 0, 0, 0, None


def estimate_decode_bytes(
    path: Path,
    max_frames: int,
    frame_step: int,
    start_frame: int | None,
    end_frame: int | None,
    start_sec: float | None = None,
    end_sec: float | None = None,
    source_fps: float | None = None,
) -> tuple[float, int, int, int]:
    """Cheap pre-decode RAM estimate: (bytes, width, height, frames). Uses container metadata, then a probe
    (ffprobe / first MJPEG slice) when OpenCV cannot open the file; a time range is converted to frames."""
    cap = cv2.VideoCapture(str(path))
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    finally:
        cap.release()
    fps: float | None = cap_fps if cap_fps > 0 else None
    if w <= 0 or h <= 0 or (total <= 0 and path.suffix.lower() in MJPEG_EXTENSIONS):
        # OpenCV could not open the file, or opened a raw MJPEG stream without a frame count (it would be
        # assumed to be UNKNOWN_CLIP_FRAMES long): probe instead.
        pw, ph, ptotal, probe_fps = _probe_dims_fallback(path)
        if pw > 0 and ph > 0:
            w, h, total = pw, ph, ptotal
        fps = probe_fps or fps
        if w <= 0 or h <= 0:
            return 0.0, 0, 0, 0
    fps = fps or (float(source_fps) if source_fps else None) or DEFAULT_ASSUMED_FPS
    if start_frame is None and start_sec is not None:
        start_frame = max(0, int(round(float(start_sec) * fps)))
    if end_frame is None and end_sec is not None:
        end_frame = max(0, int(round(float(end_sec) * fps)))
    s_f = start_frame or 0
    e_f = end_frame if end_frame is not None else (total - 1 if total > 0 else s_f + MAX_UNREPORTED_STREAM_FRAMES - 1)
    if total > 0:
        e_f = min(e_f, total - 1)
    n = max(1, (max(0, e_f - s_f) // max(1, frame_step)) + 1)
    n = min(n, max_frames if max_frames > 0 else MAX_ANALYSIS_FRAMES, MAX_ANALYSIS_FRAMES)
    # Streaming decode: frames in flight (prefetch queue + decoder + consumer), <=48 grayscale
    # copies for the motion profile, and the preview JPEGs (~40 KB of base64 each).
    frame_b = w * h * 3
    working = frame_b * (PREFETCH_DEPTH + 3) + min(n, 48) * w * h + n * 40_000
    return float(working), w, h, n


# ==============================================================================
# Streaming frame pipeline: memory bounded by frame size, not by clip length
# ==============================================================================
# Whole clips are never collected into Python lists of full-resolution frames:
#   decode_media_frames(..., sink=...)  pushes each decoded frame to a consumer as it is decoded;
#   PrefetchSink                        runs that consumer on a worker thread behind a small bounded
#                                       queue, so decoding (FFmpeg/OpenCV release the GIL) overlaps
#                                       processing and backpressure caps the frames in flight;
#   FrameStore / FrameStoreWriter       per-job uint8 frame sequences, in RAM or as a disk-backed
#                                       memmap in the job's scratch dir (MemoryPlanner decides from
#                                       MemAvailable and reports the decision);
#   H264Writer / StreamedOutput         stream every output frame straight into one libx264 encode;
#   MemoryMonitor                       samples private RSS so each stage reports its real peak.
PREFETCH_DEPTH = 4
STORE_RAM_FRACTION = 0.10  # frame stores stay in RAM only while small: <= 10% of MemAvailable
STORE_RAM_MAX_BYTES = 256 * 1024 * 1024  # ...and <= 256 MB in total; larger ones are memmapped
# (measured: a page-cache-backed memmap is as fast as RAM for these sequential passes)
CHUNK_BYTES = 48 * 1024 * 1024  # working-set target for one batched / banded numeric block
FRAME_STORE_MODE = (os.environ.get("MIRRORLAB_FRAME_STORE") or "auto").strip().lower()  # auto|ram|disk
ANALYSIS_RES_CAPS = {"native": (1920, 1080), "1280": (1280, 960), "960": (960, 720)}
DEFAULT_ANALYSIS_RES = "native"  # rectified ROI keeps source resolution up to 1920x1080
B4_MAX_W, B4_MAX_H = 2560, 1440  # B4 output cap; same constants in the browser engine
B4_GPU_PERIOD, B4_GPU_SLOTS = 5, (0, 2)  # frames whose index mod 5 is 0 or 2 (40%) go to the GPU when it is enabled

# Preview mode (params["preview"] = true): a faster, NON-FORENSIC profile. The rectified ROI is capped at 960x720 and the
# B1 ECC sub-pixel refinement is skipped. Every artifact is labelled EXPLORATORY and the job never replaces the run
# manifest, so a preview can neither be bundled as evidence nor take the place of a sealed forensic result.
PREVIEW_PROFILE = {"analysis_res": "960", "b1_subpixel": False}
PREVIEW_NOTE = (
    "NON-FORENSIC PREVIEW: rectified ROI capped at 960x720, B1 ECC sub-pixel refinement skipped. Not for evidence; "
    "run again in Forensic mode before relying on any result."
)


def is_preview_manifest(path: Path) -> bool:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("mode") == "preview"
    except (OSError, ValueError, AttributeError):
        return False


CPU_WORKERS = max(2, min(6, (os.cpu_count() or 4) - 1))  # OpenCV/numpy/BLAS release the GIL
FRAME_WORKERS = max(2, min(4, CPU_WORKERS))  # per-frame pools: each task holds several frame buffers
_NUMERIC_POOL: Any = None
_NUMERIC_POOL_LOCK = threading.Lock()


def numeric_pool() -> Any:
    """Shared thread pool for band/channel-parallel numeric work (GIL-free inner loops)."""
    global _NUMERIC_POOL
    with _NUMERIC_POOL_LOCK:
        if _NUMERIC_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _NUMERIC_POOL = ThreadPoolExecutor(max_workers=CPU_WORKERS, thread_name_prefix="mirrorlab-num")
        return _NUMERIC_POOL


def numeric_map(fn: Callable[[Any], Any], items: Any) -> list[Any]:
    """Run fn over items on the numeric pool. Each task calls into a threaded BLAS, so with the pool's own threads on
    top the CPU was oversubscribed several times over (B1's robust refit took 60 s instead of ~27 s); the matrix
    library is held to one thread per task while the pool provides the parallelism. Results are unchanged."""
    if _blas_limits is None:
        return list(numeric_pool().map(fn, items))
    with _blas_limits(limits=1):
        return list(numeric_pool().map(fn, items))


try:
    from threadpoolctl import threadpool_limits as _blas_limits
except ImportError:  # optional
    _blas_limits = None

_FRAME_POOL: concurrent.futures.ThreadPoolExecutor | None = None
_FRAME_POOL_LOCK = threading.Lock()


def frame_pool() -> concurrent.futures.ThreadPoolExecutor:
    """One process-wide thread pool for per-frame work. Every branch used to build and tear down its own executor
    (and a job runs a dozen branches), spawning and joining OS threads each time. Work submitted here must not
    itself wait on this pool (no nested OrderedPool use inside a frame function)."""
    global _FRAME_POOL
    with _FRAME_POOL_LOCK:
        if _FRAME_POOL is None:
            _FRAME_POOL = concurrent.futures.ThreadPoolExecutor(
                max_workers=max(1, FRAME_WORKERS), thread_name_prefix="mirrorlab-frame"
            )
        return _FRAME_POOL


class OrderedPool:
    """Runs per-frame work on the shared frame pool but hands results back in submission order, with at
    most workers+2 frames in flight per OrderedPool (bounded memory, ordered output for encoders/stores)."""

    def __init__(self, workers: int = FRAME_WORKERS) -> None:
        from collections import deque

        self._ex = frame_pool()
        self._pending: Any = deque()
        self._limit = max(2, workers + 2)

    def submit(self, fn: Callable[..., Any], *args: Any) -> list[Any]:
        """Queue fn(*args); return the (in-order) results that had to be collected to stay
        within the in-flight limit."""
        self._pending.append(self._ex.submit(fn, *args))
        out = []
        while len(self._pending) > self._limit:
            out.append(self._pending.popleft().result())
        return out

    def drain(self) -> list[Any]:
        out = []
        while self._pending:
            out.append(self._pending.popleft().result())
        return out

    def shutdown(self) -> None:
        # the pool is shared and stays up: drop what has not started, and wait for what has, so nothing of
        # this branch is still running when its stores are closed
        started = [f for f in self._pending if not f.cancel()]
        self._pending.clear()
        concurrent.futures.wait(started)


def release_heap_to_os() -> None:
    """After a job, hand freed heap pages back to the OS (glibc keeps them in its arenas otherwise,
    so an idle server would keep showing the job's peak RSS)."""
    import gc

    gc.collect()
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass  # non-glibc platform: nothing to do


SOURCE_INTEGRITY_FILE = "source_integrity.json"
# Optional seal: with MIRRORLAB_SEAL_KEY set, every sealed manifest gets a manifest.hmac (HMAC-SHA256 of its bytes).
# The key stays with the operator, outside the archive, so a rewritten bundle cannot be re-sealed without it.
SEAL_KEY: bytes | None = (os.environ.get("MIRRORLAB_SEAL_KEY") or "").strip().encode("utf-8") or None


def write_manifest_seal(manifest_path: Path) -> None:
    """Write manifest.hmac beside manifest.json, or remove a stale one when no key is configured."""
    seal = manifest_path.with_name("manifest.hmac")
    if SEAL_KEY is None:
        seal.unlink(missing_ok=True)
        return
    tag = hmac.new(SEAL_KEY, manifest_path.read_bytes(), hashlib.sha256).hexdigest()
    seal.write_text(tag + "\n", encoding="utf-8")


def write_source_integrity_record(run_dir: Path, src: Path, sha256: str, size: int) -> None:
    """Record the SHA-256 computed while the upload streamed in, so every later job can prove it
    processed exactly the uploaded bytes."""
    record = {
        "file": src.name,
        "sha256": sha256,
        "bytes": int(size),
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "method": "SHA-256 over the full upload stream, computed while writing 00_source/",
    }
    (run_dir / SOURCE_INTEGRITY_FILE).write_text(json.dumps(record, indent=2))


def check_source_integrity(run_dir: Path, src: Path) -> dict[str, Any]:
    """Re-hash the stored source and compare with the upload record.
    status: verified | MISMATCH | unverified (no record, e.g. a run created before records existed)."""
    current = sha256_file(src)
    out: dict[str, Any] = {"sha256_at_job_start": current, "checked_utc": datetime.now(timezone.utc).isoformat()}
    rec_path = run_dir / SOURCE_INTEGRITY_FILE
    state = "ok"
    try:
        record = json.loads(rec_path.read_text())
    except FileNotFoundError:
        record, state = None, "record_missing"
    except (OSError, ValueError):
        record, state = None, "record_unreadable"
    if record is not None and not (isinstance(record, dict) and record.get("sha256")):
        record, state = None, "record_unreadable"
    if record is None:
        out["record_state"] = state
        if state == "record_unreadable":
            # A damaged record is not the same as no record: it may be what is left of a verified run.
            out.update(
                status="RECORD_DAMAGED",
                summary=(
                    f"Source integrity: RECORD DAMAGED - {SOURCE_INTEGRITY_FILE} exists but cannot be read, so the "
                    f"source cannot be checked against its upload hash. Job refused. Current SHA-256 {current}."
                ),
            )
        else:
            out.update(
                status="unverified",
                summary=(
                    f"Source integrity: unverified - this run has no upload hash record ({SOURCE_INTEGRITY_FILE}); "
                    f"current SHA-256 {current} is recorded in the manifest."
                ),
            )
        return out
    out["sha256_at_upload"] = record["sha256"]
    out["upload_recorded_utc"] = record.get("recorded_utc")
    if record.get("file") and record["file"] != src.name:
        out.update(
            status="MISMATCH",
            summary=f"Source integrity: MISMATCH - expected source '{record['file']}', found '{src.name}'. Job refused.",
        )
    elif record["sha256"] != current:
        out.update(
            status="MISMATCH",
            summary=(
                f"Source integrity: MISMATCH - the stored source no longer matches the upload "
                f"(upload {record['sha256']}, now {current}). Job refused; re-upload the original evidence."
            ),
        )
    else:
        out.update(
            status="verified",
            summary=f"Source integrity: verified - SHA-256 {current} matches the hash recorded at upload.",
        )
    return out


_SOURCE_VERIFIED: dict[tuple[str, int, int], dict[str, Any]] = {}
_SOURCE_VERIFIED_LOCK = threading.Lock()


def verify_source_for_route(run_dir: Path, src: Path, *, fresh: bool = False) -> dict[str, Any]:
    """Check the stored source against its upload hash before a route reads it; HTTP 409 on a mismatch.
    Preview routes (re-import, ROI re-analysis) reuse a result while the file's size and mtime are unchanged, since
    they can run on every ROI drag; anything that writes a record (window export) passes fresh=True and re-hashes."""
    st = src.stat()
    key = (str(src), st.st_size, st.st_mtime_ns)
    if not fresh:
        with _SOURCE_VERIFIED_LOCK:
            hit = _SOURCE_VERIFIED.get(key)
        if hit is not None:
            return hit
    result = check_source_integrity(run_dir, src)
    if result["status"] in ("MISMATCH", "RECORD_DAMAGED"):
        raise HTTPException(status_code=409, detail=result["summary"])
    with _SOURCE_VERIFIED_LOCK:
        if len(_SOURCE_VERIFIED) > 64:
            _SOURCE_VERIFIED.clear()
        _SOURCE_VERIFIED[key] = result
    return result


def _proc_status_kb() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                key, _, rest = line.partition(":")
                if key in ("VmRSS", "RssAnon", "RssFile"):
                    out[key] = int(rest.strip().split()[0])
    except (OSError, ValueError):
        pass
    return out


def private_rss_mb() -> float | None:
    """Private (anonymous) resident memory of this process in MB. File-backed pages (memmapped
    frame stores, page cache) are excluded: the kernel can reclaim those at any time."""
    kb = _proc_status_kb()
    v = kb.get("RssAnon", kb.get("VmRSS"))
    return round(v / 1024.0, 1) if v is not None else None


class MemoryMonitor:
    """Samples private RSS every `interval` seconds on a daemon thread and records per-stage
    wall time and peak. Process-wide: with concurrent jobs the numbers include the other jobs."""

    def __init__(self, interval: float = 0.1) -> None:
        self.interval = interval
        self.available = private_rss_mb() is not None
        self.stages: list[dict[str, Any]] = []
        self._peak = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        if self.available:
            threading.Thread(target=self._run, name="mirrorlab-memmon", daemon=True).start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            v = private_rss_mb()
            if v is not None:
                with self._lock:
                    self._peak = max(self._peak, v)

    def _reset(self) -> float | None:
        if not self.available:
            return None
        v = private_rss_mb() or 0.0
        with self._lock:
            self._peak = v
        return v

    def _peak_now(self) -> float | None:
        if not self.available:
            return None
        v = private_rss_mb() or 0.0
        with self._lock:
            self._peak = max(self._peak, v)
            return self._peak

    def stage(self, name: str) -> "MemStage":
        return MemStage(self, name)

    def stop(self) -> None:
        self._stop.set()

    def overall_peak_mb(self) -> float | None:
        peaks = [s["peak_private_mb"] for s in self.stages if s.get("peak_private_mb") is not None]
        return max(peaks) if peaks else None


class MemStage:
    def __init__(self, mon: MemoryMonitor, name: str) -> None:
        self.mon, self.name = mon, name
        self.record: dict[str, Any] = {}

    def __enter__(self) -> "MemStage":
        self.t0 = time.monotonic()
        self.start_mb = self.mon._reset()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.record = {
            "stage": self.name,
            "seconds": round(time.monotonic() - self.t0, 2),
            "start_private_mb": self.start_mb,
            "peak_private_mb": self.mon._peak_now(),
            "end_private_mb": private_rss_mb() if self.mon.available else None,
        }
        self.mon.stages.append(self.record)

    def summary(self) -> str:
        r = self.record
        if r.get("peak_private_mb") is None:
            return f"{self.name} finished in {r.get('seconds', 0):.1f} s."
        return (
            f"{self.name} finished in {r['seconds']:.1f} s · peak private RAM "
            f"{r['peak_private_mb']:.0f} MB (process-wide)."
        )


class FrameStore:
    """Read-only sequence of equally sized HxWx3 uint8 frames. Behaves like a list of frames
    (len, [i], [a:b], iteration) so branch code stays simple; frames are in RAM or memmapped
    from a scratch file, where the OS page cache decides residency."""

    def __init__(self, frames: list[np.ndarray] | None = None, mm: np.ndarray | None = None,
                 path: Path | None = None) -> None:
        self._list = frames
        self._mm = mm
        self.path = path

    @property
    def backend(self) -> str:
        return "disk" if self._mm is not None else "ram"

    def __len__(self) -> int:
        if self._mm is not None:
            return int(self._mm.shape[0])
        return len(self._list or [])

    def __bool__(self) -> bool:
        return len(self) > 0

    def __getitem__(self, i: Any) -> Any:
        if isinstance(i, slice):
            return [self[j] for j in range(*i.indices(len(self)))]
        if self._mm is not None:
            return np.asarray(self._mm[i])
        return self._list[i]  # type: ignore[index]

    def __iter__(self) -> Any:
        for i in range(len(self)):
            yield self[i]

    @property
    def frame_shape(self) -> tuple[int, int, int]:
        return tuple(self[0].shape)  # type: ignore[return-value]

    def slab(self, t0: int, t1: int) -> np.ndarray:
        """Frames t0..t1-1 as one (n,H,W,3) uint8 array (a view for disk stores)."""
        if self._mm is not None:
            return np.asarray(self._mm[t0:t1])
        return np.stack(self._list[t0:t1])  # type: ignore[index]

    def band(self, y0: int, y1: int, indices: list[int] | None = None) -> np.ndarray:
        """Rows y0..y1-1 of the selected frames as one (n,rows,W,3) uint8 array."""
        if indices is None and self._mm is not None:
            return np.array(self._mm[:, y0:y1])
        idx = range(len(self)) if indices is None else indices
        return np.stack([self[i][y0:y1] for i in idx])

    def close(self) -> bool:
        """Unmap a disk store and drop the frame list, so the scratch file's descriptor and its blocks are
        released now instead of when the last reference goes. The store is empty afterwards. Returns False when
        a frame view handed out earlier is still alive (the mapping then closes when that view is collected)."""
        mm, self._mm, self._list = self._mm, None, None
        if mm is None:
            return True
        try:
            mm._mmap.close()  # type: ignore[attr-defined]
        except BufferError:
            return False
        except Exception:
            pass
        return True

    def __enter__(self) -> "FrameStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class FrameStoreWriter:
    """Appends frames in order; finish() returns the FrameStore. Disk mode writes sequentially to
    a raw file (page cache absorbs the writes) and memmaps it read-only afterwards."""

    def __init__(self, label: str, path: Path | None, planner: "MemoryPlanner | None" = None) -> None:
        self.label = label
        self.path = path
        self.count = 0
        self.shape: tuple[int, ...] | None = None
        self._frames: list[np.ndarray] = []
        self._fh = open(path, "wb") if path is not None else None
        self._planner = planner
        self._finished = False

    def __enter__(self) -> "FrameStoreWriter":
        return self

    def __exit__(self, exc_type: Any, *_exc: Any) -> None:
        if exc_type is not None or not self._finished:
            self.abort()

    def append(self, frame: np.ndarray) -> None:
        f = np.ascontiguousarray(frame, dtype=np.uint8)
        if self.shape is None:
            self.shape = f.shape
        elif f.shape != self.shape:
            raise ValueError(f"frame store '{self.label}': frame {self.count} is {f.shape}, expected {self.shape}")
        if self._fh is not None:
            self._fh.write(memoryview(f.reshape(-1)))
        else:
            self._frames.append(f)
        self.count += 1

    def finish(self) -> FrameStore:
        self._finished = True
        store = self._finish()
        if self._planner is not None:
            self._planner.register(store)
        return store

    def _finish(self) -> FrameStore:
        if self._fh is None:
            return FrameStore(frames=self._frames)
        self._fh.close()
        self._fh = None
        if self.count == 0 or self.shape is None:
            return FrameStore(frames=[])
        mm = np.memmap(self.path, dtype=np.uint8, mode="r", shape=(self.count, *self.shape))
        return FrameStore(mm=mm, path=self.path)

    def abort(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        self._frames = []


class MemoryPlanner:
    """Decides, per job, where frame stores live (RAM vs disk-backed memmap) from MemAvailable and
    free scratch disk, refuses with a reason when neither fits, and logs every decision."""

    def __init__(self, scratch_dir: Path, log: Callable[[str], None] | None = None) -> None:
        self.scratch_dir = scratch_dir
        self.log = log or (lambda m: logger.info("%s", m))
        self.ram_committed = 0
        self.decisions: list[dict[str, Any]] = []
        self._stores: list[FrameStore] = []
        self._stores_lock = threading.Lock()

    def register(self, store: FrameStore) -> None:
        with self._stores_lock:
            self._stores.append(store)

    def open_store_count(self) -> int:
        with self._stores_lock:
            return sum(1 for s in self._stores if s._mm is not None)

    def new_store(self, label: str, n_frames: int, height: int, width: int) -> FrameStoreWriter:
        need = max(1, int(n_frames)) * int(height) * int(width) * 3
        avail_gb, _ = read_system_memory_gb()
        avail = (avail_gb or 0.0) * 1024**3
        mode = FRAME_STORE_MODE if FRAME_STORE_MODE in ("ram", "disk") else "auto"
        reason = "forced by MIRRORLAB_FRAME_STORE" if mode != "auto" else ""
        if mode == "auto":
            total = self.ram_committed + need
            if total <= STORE_RAM_MAX_BYTES and (avail_gb is None or total <= STORE_RAM_FRACTION * avail):
                mode, reason = "ram", "small enough to keep in RAM"
            else:
                mode, reason = "disk", "keeps RAM free; page cache makes it as fast as RAM"
        if mode == "disk":
            self.scratch_dir.mkdir(parents=True, exist_ok=True)
            free_disk = shutil.disk_usage(self.scratch_dir).free
            if free_disk < need * 1.1 + 256 * 1024**2:
                if avail_gb is None or self.ram_committed + need <= 0.6 * avail:
                    mode, reason = "ram", "not enough free disk for a scratch file"
                else:
                    raise MemoryError(
                        f"Refused: the {label} frame store needs {need / 1024**3:.2f} GB, but only "
                        f"{free_disk / 1024**3:.2f} GB disk and {avail / 1024**3:.2f} GB RAM are free. "
                        "Lower Max Frames, raise Frame Step, trim the range or pick a lower analysis resolution."
                    )
        path = self.scratch_dir / f"{label}.u8" if mode == "disk" else None
        if mode == "ram":
            self.ram_committed += need
        self.decisions.append({"store": label, "bytes": need, "backend": mode, "reason": reason})
        where = "in RAM" if mode == "ram" else "on disk (memmapped scratch file, page-cache backed)"
        self.log(
            f"Frame store '{label}': ~{max(1, int(n_frames))} x {width}x{height} = "
            f"{need / 1024**2:.0f} MB {where} ({reason})."
        )
        return FrameStoreWriter(label, path, planner=self)

    def cleanup(self) -> None:
        # unmap every store first: a mapping that outlives rmtree keeps a deleted file's blocks and descriptor
        with self._stores_lock:
            stores, self._stores = self._stores, []
        for s in stores:
            s.close()
        shutil.rmtree(self.scratch_dir, ignore_errors=True)


class _ModelRelease:
    """Context manager for GPU models kept in a dict: leaving it drops them and returns their VRAM to the driver,
    so B2 + B3 + B5 in one job do not stack three models on the card."""

    def __init__(self, holder: dict[str, Any]) -> None:
        self.holder = holder

    def __enter__(self) -> "_ModelRelease":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.holder.clear()
        gc.collect()
        torch_mod = sys.modules.get("torch")
        try:
            if torch_mod is not None and torch_mod.cuda.is_available():
                torch_mod.cuda.empty_cache()
        except Exception:
            pass


class _FrameEmitter:
    """Used inside the decoders: collects frames into a list, or forwards them to a sink.

    Every decode path calls begin(n, fps=..., eff_step=...) once its frame selection is known
    and before the first frame, so a sink learns the planned count and the output frame rate
    (e.g. to start a streaming encoder) up front. Inner emitters (adjust_fps=None) forward the raw
    values to the outer one, which applies the caller's adjust_fps rule exactly as the decoder's
    returned metadata does."""

    def __init__(self, sink: Callable[[np.ndarray], None] | None, adjust_fps: bool | None = True) -> None:
        self.sink = sink
        self.adjust_fps = adjust_fps
        self.frames: list[np.ndarray] = []
        self.count = 0
        self.shape: tuple[int, ...] | None = None
        self.out_fps: float | None = None

    def begin(self, n: int, fps: float | None = None, eff_step: float | None = None,
              out_fps: float | None = None) -> None:
        # A decoder that opened the file but produced no frames may hand over to a fallback decoder with
        # different n/fps, so begin() stays re-callable until the first frame has been emitted. Every sink's
        # begin() only records planning values, so repeating it is safe.
        if self.count:
            return
        if out_fps is None and fps is not None and self.adjust_fps is not None:
            step = max(1.0, float(eff_step or 1.0))
            out_fps = round(max(1.0, fps / step), 2) if self.adjust_fps else round(float(fps), 2)
        self.out_fps = out_fps
        fn = getattr(self.sink, "begin", None)
        if fn is None:
            return
        if isinstance(self.sink, _FrameEmitter):
            fn(int(n), fps=fps, eff_step=eff_step, out_fps=out_fps)
        else:
            fn(int(n), out_fps=out_fps)

    def __call__(self, frame: np.ndarray) -> None:
        if self.shape is None:
            self.shape = frame.shape
        self.count += 1
        if self.sink is None:
            self.frames.append(frame)
        else:
            self.sink(frame)


class PrefetchSink:
    """Decouples the decoder from frame processing with a bounded queue and one worker thread.
    The decoder keeps decoding while the previous frames are processed; once `depth` frames are
    waiting it blocks (backpressure), so memory stays bounded. A consumer exception stops the
    decoder at its next frame and is re-raised by close()."""

    _DONE = object()

    def __init__(self, consumer: Callable[[np.ndarray], None], depth: int = PREFETCH_DEPTH) -> None:
        import queue

        self._queue_mod = queue
        self._consumer = consumer
        self._q: Any = queue.Queue(maxsize=max(1, int(depth)))
        self._exc: BaseException | None = None
        self._raised = False
        self._thread = threading.Thread(target=self._run, name="mirrorlab-prefetch", daemon=True)
        self._thread.start()

    def begin(self, n: int, **info: Any) -> None:
        fn = getattr(self._consumer, "begin", None)
        if fn is not None:
            fn(n, **info)

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is self._DONE:
                return
            if self._exc is not None:
                continue  # keep draining so the producer never blocks forever
            try:
                self._consumer(item)
            except BaseException as exc:  # noqa: BLE001 - re-raised in the producer
                self._exc = exc

    def __call__(self, frame: np.ndarray) -> None:
        while True:
            if self._exc is not None:
                self._raised = True
                raise self._exc
            try:
                self._q.put(frame, timeout=0.2)
                return
            except self._queue_mod.Full:
                continue

    def close(self) -> None:
        self._q.put(self._DONE)
        self._thread.join()
        if self._exc is not None and not self._raised:
            self._raised = True
            raise self._exc


_LIBX264: bool | None = None


def _ffmpeg_has_libx264() -> bool:
    global _LIBX264
    if _LIBX264 is None:
        _LIBX264 = False
        if _HAS_FFMPEG:
            try:
                res = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20, check=False
                )
                _LIBX264 = "libx264" in res.stdout
            except (OSError, subprocess.TimeoutExpired):
                _LIBX264 = False
    return _LIBX264


MIN_WRITER_FPS = 0.1
MAX_WRITER_FPS = 1000.0


class H264Writer:
    """Streams BGR frames into a single libx264 encode (raw frames on ffmpeg's stdin, CRF 18);
    OpenCV's mp4v writer is used only when ffmpeg/libx264 is unavailable. Holds one frame."""

    def __init__(self, out_path: Path, fps: float = 15.0) -> None:
        self.out_path = out_path
        # Never substitute a rate: a wrong output rate silently changes the timing of the evidence.
        try:
            fps_f = float(fps)
        except (TypeError, ValueError):
            fps_f = float("nan")
        if not (math.isfinite(fps_f) and MIN_WRITER_FPS <= fps_f <= MAX_WRITER_FPS):
            raise ValueError(
                f"H264Writer fps must be a finite number in [{MIN_WRITER_FPS}, {MAX_WRITER_FPS}], got {fps!r}"
            )
        self.fps = fps_f
        self.count = 0
        self._size: tuple[int, int] | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._cv: Any = None
        self._tmp: Path | None = None
        self._last: np.ndarray | None = None
        out_path.parent.mkdir(parents=True, exist_ok=True)

    def __enter__(self) -> "H264Writer":
        return self

    def __exit__(self, exc_type: Any, *rest: Any) -> None:
        if exc_type is not None:
            self.abort()
        else:
            self.close()

    def _open(self, w: int, h: int) -> None:
        self._size = (w, h)
        if _ffmpeg_has_libx264():
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
                "-r", f"{self.fps:.6g}", "-i", "-",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(self.out_path),
            ]
            try:
                self._proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
                )
                return
            except OSError as exc:
                logger.warning("FFmpeg H.264 encoder could not start (%s); using OpenCV mp4v.", exc)
        self._tmp = self.out_path.with_name(f".{self.out_path.stem}_{uuid.uuid4().hex[:8]}.raw.mp4")
        self._cv = cv2.VideoWriter(str(self._tmp), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, (w, h))

    def _emit(self, frame: np.ndarray) -> None:
        if self._proc is not None:
            try:
                self._proc.stdin.write(memoryview(frame.reshape(-1)))  # type: ignore[union-attr]
            except (BrokenPipeError, OSError) as exc:
                err = self._finish_proc()
                raise RuntimeError(f"H.264 encoder stopped for {self.out_path.name}: {err or exc}") from exc
        elif self._cv is not None:
            self._cv.write(frame)

    def write(self, frame: np.ndarray) -> None:
        if self._size is None:
            h, w = frame.shape[:2]
            self._open(max(2, w - (w % 2)), max(2, h - (h % 2)))
        w, h = self._size  # type: ignore[misc]
        if frame.shape[0] != h or frame.shape[1] != w:
            frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        frame = np.ascontiguousarray(frame, dtype=np.uint8)
        self._emit(frame)
        self._last = frame
        self.count += 1

    def _finish_proc(self) -> str:
        proc, self._proc = self._proc, None
        if proc is None:
            return ""
        try:
            proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        err = ""
        try:
            err = (proc.stderr.read() or b"").decode("utf-8", "replace").strip()  # type: ignore[union-attr]
        finally:
            try:
                proc.stderr.close()  # type: ignore[union-attr]
            except OSError:
                pass
        try:
            proc.wait(timeout=300)
        except subprocess.TimeoutExpired:
            proc.kill()
            return "encoder timed out"
        return err if proc.returncode != 0 else ""

    def close(self) -> Path:
        if self.count == 0:
            self.abort()
            raise RuntimeError(f"No frames were written to {self.out_path.name}.")
        if self.count == 1 and self._last is not None:
            self._emit(self._last)  # players need at least two frames
        self._last = None
        if self._proc is not None:
            err = self._finish_proc()
            if err or not self.out_path.exists() or self.out_path.stat().st_size == 0:
                raise RuntimeError(f"H.264 encode failed for {self.out_path.name}: {err or 'empty output'}")
        elif self._cv is not None:
            self._cv.release()
            self._cv = None
            self._tmp.replace(self.out_path)  # type: ignore[union-attr]
        return self.out_path

    def abort(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=10)
            except Exception:
                pass
        if self._cv is not None:
            self._cv.release()
            self._cv = None
        if self._tmp is not None:
            self._tmp.unlink(missing_ok=True)
        self.out_path.unlink(missing_ok=True)
        self._last = None


class StreamedOutput:
    """One branch's per-frame output: streamed to H.264 (when there is more than one frame), the
    middle frame kept for the still PNG, and optionally every frame kept in a FrameStore for a
    downstream consumer (B6)."""

    def __init__(self, video_path: Path | None, fps: float, total: int,
                 store: FrameStoreWriter | None = None) -> None:
        self.writer = H264Writer(video_path, fps) if (video_path is not None and total > 1) else None
        self.mid_index = max(0, int(total) // 2)
        self.store = store
        self.mid: np.ndarray | None = None
        self.last: np.ndarray | None = None
        self.n = 0

    def __enter__(self) -> "StreamedOutput":
        return self

    def __exit__(self, exc_type: Any, *rest: Any) -> None:
        if exc_type is not None:
            self.abort()

    def add(self, frame: np.ndarray) -> None:
        if self.n == self.mid_index:
            self.mid = frame
        self.last = frame
        if self.writer is not None:
            self.writer.write(frame)
        if self.store is not None:
            self.store.append(frame)
        self.n += 1

    def finish(self) -> tuple[Path | None, np.ndarray | None, FrameStore | None]:
        video = self.writer.close() if (self.writer is not None and self.writer.count) else None
        if self.writer is not None and not self.writer.count:
            self.writer.abort()
        store = self.store.finish() if self.store is not None else None
        return video, (self.mid if self.mid is not None else self.last), store

    def abort(self) -> None:
        if self.writer is not None:
            self.writer.abort()
        if self.store is not None:
            self.store.abort()


def parallel_frames(fn: Callable[[int], Any], n: int, cancel_check: Callable[[], None] | None = None) -> Any:
    """Yield fn(0..n-1) in order, computed FRAME_WORKERS at a time (bounded in-flight frames)."""
    pool = OrderedPool()
    try:
        for i in range(n):
            if cancel_check is not None:
                cancel_check()
            yield from pool.submit(fn, i)
        yield from pool.drain()
    finally:
        pool.shutdown()


class IndexedFrames:
    """Read-only view of chosen frames of a list or FrameStore. Nothing is copied: a frame is read when it is indexed,
    so picking a subset of a long clip does not put that subset in RAM."""

    def __init__(self, base: Any, indices: Any) -> None:
        self._base = base
        self._ix = [int(i) for i in indices]

    def __len__(self) -> int:
        return len(self._ix)

    def __getitem__(self, i: int) -> Any:
        return self._base[self._ix[i]]

    def __iter__(self) -> Any:
        for i in self._ix:
            yield self._base[i]


def _large_sigma_blur(img: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur for large sigma via a pyramid: area-downsample by ~sigma/6, blur, upsample.
    For sigma 60/180 at 1460x850 this is ~100-180x faster than the direct kernel (1081 taps at
    sigma 180) with a mean log10 difference of ~1e-4, i.e. invisible after MSRCR normalisation."""
    f = int(sigma // 6)
    if sigma < 30 or f < 2:
        return cv2.GaussianBlur(img, (0, 0), sigma)
    h, w = img.shape[:2]
    small = cv2.resize(img, (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), sigma / f, borderType=cv2.BORDER_REFLECT)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)


def _as_frames(src: Any) -> Any:
    """Branch inputs may be a FrameStore, a list of frames, or (legacy) a video path."""
    if isinstance(src, (str, Path)):
        return _read_all_frames(Path(src))
    return src


def _temporal_median_banded(frames: Any, indices: list[int] | None = None) -> np.ndarray:
    """Exact per-pixel uint8 median over the selected frames (float32 result, same values as
    np.median), computed in row bands so the working set stays near CHUNK_BYTES."""
    idx = list(range(len(frames))) if indices is None else list(indices)
    h, w = frames[idx[0]].shape[:2]
    n = len(idx)
    rows = max(1, min(h, (CHUNK_BYTES // CPU_WORKERS) // max(1, n * w * 3)))
    out = np.empty((h, w, 3), dtype=np.float32)
    k = n // 2

    def do_band(y0: int) -> None:  # bands run in parallel; np.partition releases the GIL
        y1 = min(h, y0 + rows)
        if isinstance(frames, FrameStore):
            stack = frames.band(y0, y1, None if indices is None else idx)
        else:
            stack = np.stack([frames[i][y0:y1] for i in idx])
        if n % 2:
            out[y0:y1] = np.partition(stack, k, axis=0)[k]
        else:
            part = np.partition(stack, (k - 1, k), axis=0)
            out[y0:y1] = 0.5 * (part[k - 1].astype(np.float32) + part[k].astype(np.float32))

    numeric_map(do_band, range(0, h, rows))
    return out


B11_PCT_MIN, B11_PCT_MAX, B11_PCT_DEFAULT = 2.0, 30.0, 10.0


def b11_rank(n: int, pct: float) -> int:
    """Nearest-rank index (0-based, ascending) of the pct-th percentile among n values; half rounds up, like
    Math.floor(x + 0.5) in the browser engine, so both engines pick the same element."""
    return int(min(n - 1, max(0, math.floor(pct / 100.0 * (n - 1) + 0.5))))


def _temporal_percentile_banded(frames: Any, pct: float) -> np.ndarray:
    """Per-pixel, per-channel uint8 value at the nearest rank of the pct-th percentile over all frames, in row
    bands like _temporal_median_banded (the exact element, not an interpolation)."""
    n = len(frames)
    h, w = frames[0].shape[:2]
    k = b11_rank(n, pct)
    rows = max(1, min(h, (CHUNK_BYTES // CPU_WORKERS) // max(1, n * w * 3)))
    out = np.empty((h, w, 3), dtype=np.uint8)

    def do_band(y0: int) -> None:
        y1 = min(h, y0 + rows)
        if isinstance(frames, FrameStore):
            stack = frames.band(y0, y1, None)
        else:
            stack = np.stack([frames[i][y0:y1] for i in range(n)])
        out[y0:y1] = np.partition(stack, k, axis=0)[k]

    numeric_map(do_band, range(0, h, rows))
    return out


def run_b11_dark_envelope(
    source_frames: Any,
    out_dir: Path,
    params: dict[str, Any],
    cancel_check: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    """B11: low-percentile projection over the stabilised frames. A reflection only ever ADDS light
    (I = T + R with R >= 0), so a low percentile of each pixel over time keeps the transmitted scene wherever
    the glare moves away for at least that share of the frames. No model, no prior; a still image."""
    out_dir.mkdir(parents=True, exist_ok=True)
    n = len(source_frames) if source_frames else 0
    if n < 2:
        return []
    try:
        pct = float(params.get("b11_percentile", B11_PCT_DEFAULT))
    except (TypeError, ValueError):
        pct = B11_PCT_DEFAULT
    if not math.isfinite(pct):
        pct = B11_PCT_DEFAULT
    pct = max(B11_PCT_MIN, min(B11_PCT_MAX, pct))
    if cancel_check:
        cancel_check()
    env = _temporal_percentile_banded(source_frames, pct)
    if cancel_check:
        cancel_check()
    clip_mean = float(np.mean([float(np.mean(source_frames[i])) for i in range(n)]))
    env_mean = float(np.mean(env))
    name = f"dark_envelope_p{pct:g}"
    out_path = out_dir / f"{name}.png"
    cv2.imwrite(str(out_path), env)
    return [{
        "id": "b11_dark_envelope",
        "branch": "B11_DARK_ENVELOPE",
        "tier": "FORENSIC",
        "title": f"B11 · Dark Envelope (P{pct:g} of {n} frames)",
        "path": out_path,
        "metrics": {
            "percentile": pct,
            "rank": b11_rank(n, pct),
            "frames": n,
            "mean_level_clip": round(clip_mean, 3),
            "mean_level_envelope": round(env_mean, 3),
            "mean_level_drop": round(clip_mean - env_mean, 3),
            "method_note": (
                "Nearest-rank percentile per pixel and channel. Sensor noise is also pushed down, so absolute levels "
                "are biased low: compare structure, not brightness. A reflection that stays put for more than the "
                "chosen share of frames is NOT removed; a pixel that is never free of glare keeps the dimmest glare."
            ),
        },
    }]


# ==============================================================================
# Optional GPU compute: Vulkan helper running in native Termux (see GPU_PLAN.md, gpu/)
# ==============================================================================
GPU_MODE = (os.environ.get("MIRRORLAB_GPU") or "auto").strip().lower()  # auto | on | off
GPU_PARITY_MAX_DIFF = 3  # same tolerance as the browser/Python B4/B8 parity tests (of 255)
ANDROID_VULKAN_LOADER = Path("/system/lib64/libvulkan.so")
DESKTOP_VULKAN_LOADERS = (
    Path("/usr/lib/x86_64-linux-gnu/libvulkan.so.1"),
    Path("/usr/lib/aarch64-linux-gnu/libvulkan.so.1"),
    Path("/usr/lib64/libvulkan.so.1"),
    Path("/usr/lib/libvulkan.so.1"),
)


def find_vulkan_loader() -> tuple[Path | None, bool]:
    """(loader, is_android). Android's loader is preferred because it is the one that finds the vendor GPU
    driver there; on a desktop Linux the distribution's libvulkan.so.1 is used and the library path is left alone."""
    if ANDROID_VULKAN_LOADER.is_file():
        return ANDROID_VULKAN_LOADER, True
    for cand in DESKTOP_VULKAN_LOADERS:
        if cand.is_file():
            return cand, False
    try:
        import ctypes.util

        found = ctypes.util.find_library("vulkan")
    except Exception:
        found = None
    return (Path(found), False) if found else (None, False)


def _temporal_median(frames: list[np.ndarray]) -> np.ndarray:
    """Exact per-pixel median across uint8 frames (float32 result, same as np.median).

    Windows of 3, 4 or 5 frames (B4's sliding window) use a min/max selection network, which is
    40-55x faster than partitioning and gives the same values. Other sizes use np.partition."""
    n = len(frames)
    if n == 3:
        a, b, c = frames
        return cv2.max(cv2.min(a, b), cv2.min(cv2.max(a, b), c)).astype(np.float32)
    if n == 4:
        a, b, c, d = frames
        # The two middle values of four are max(of the minima) and min(of the maxima), in some order.
        lo = cv2.max(cv2.min(a, b), cv2.min(c, d))
        out = lo.astype(np.float32)
        out += cv2.min(cv2.max(a, b), cv2.max(c, d))
        out *= 0.5
        return out
    if n == 5:
        a, b, c, d, e = frames
        lo = cv2.max(cv2.min(a, b), cv2.min(c, d))
        hi = cv2.min(cv2.max(a, b), cv2.max(c, d))
        return cv2.max(cv2.min(lo, hi), cv2.min(cv2.max(lo, hi), e)).astype(np.float32)
    stack = np.stack(frames, axis=0)
    mid = n // 2
    if n % 2:
        return np.partition(stack, mid, axis=0)[mid].astype(np.float32)
    part = np.partition(stack, (mid - 1, mid), axis=0)
    return (part[mid - 1].astype(np.float32) + part[mid].astype(np.float32)) * 0.5


def _b4_post_cpu(blended: np.ndarray, dst_w: int, dst_h: int, sharp_amt: float) -> np.ndarray:
    """B4 per-frame post chain on the CPU: bilinear upscale, bilateral 5, unsharp sigma 1.4."""
    # Float resize then round: matches the GPU shader and the browser engine (cv2's 8-bit
    # fixed-point resize differs by 1 level, which the unsharp mask then amplifies).
    up_f = cv2.resize(blended.astype(np.float32), (dst_w, dst_h), interpolation=cv2.INTER_LINEAR)
    up = np.clip(np.floor(up_f + 0.5), 0, 255).astype(np.uint8)
    denoised = cv2.bilateralFilter(up, d=5, sigmaColor=24, sigmaSpace=24)
    blur = cv2.GaussianBlur(denoised, (0, 0), 1.4)
    return cv2.addWeighted(denoised, 1.0 + sharp_amt, blur, -sharp_amt, 0)


class VulkanHelper:
    """Talks to gpu/mirrorlab-gpu over stdin/stdout. Every kernel is self-tested against the CPU
    reference and benchmarked before use; anything wrong or slower stays on the CPU, and the
    reason is reported to the user through /api/health and the manifest."""

    OP_INFO, OP_B4POST, OP_SHMOPEN, OP_B4POST_SHM, OP_QUIT = 1, 2, 3, 4, 0
    MAGIC = 0x31474C4D  # "MLG1"

    def __init__(self) -> None:
        self._lock = threading.RLock()  # re-entrant: a shm request holds it across write/request/read
        self._helper_dir: Path | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        # Startup: _init_lock serialises the whole start + self-test; _ready is set only once it has
        # finished, so a concurrent caller waits for the real answer instead of seeing "not enabled".
        # _state_lock guards _state, which status()/health read while the self-test writes it.
        self._init_lock = threading.RLock()
        self._ready = threading.Event()
        self._state_lock = threading.RLock()
        # Shared file both processes mmap, so frames don't have to be copied through the pipe.
        self._shm_path: Path | None = None
        self._shm_fd: int | None = None
        self._shm: mmap.mmap | None = None
        self._state: dict[str, Any] = {
            "backend": "none",
            "mode": GPU_MODE,
            "status": "not initialized",
            "device": None,
            "kernels": {},
        }

    # ---------- public ----------
    def status(self) -> dict[str, Any]:
        self.ensure_started()
        with self._state_lock:
            return json.loads(json.dumps(self._state))

    def kernel_enabled(self, name: str) -> bool:
        self.ensure_started()
        with self._state_lock:
            return bool(self._state["kernels"].get(name, {}).get("enabled"))

    def label(self) -> str:
        with self._state_lock:
            dev = self._state.get("device") or "GPU"
        return f"GPU: {dev} (Vulkan)"

    def b4post(self, blended: np.ndarray, dst_w: int, dst_h: int, sharp_amt: float) -> np.ndarray:
        h, w = blended.shape[:2]
        if self._shm_fd is not None:
            nin, nout = w * h * 4, dst_w * dst_h * 4
            hdr = struct.pack(
                "<IIIIIIfif", self.MAGIC, self.OP_B4POST_SHM, w, h, dst_w, dst_h, float(sharp_amt), 4, 1.4
            )
            with self._lock:  # one unit: no other request may touch the shared file in between
                mm = self._shm_reserve(max(nin, nout))
                view = np.frombuffer(mm, dtype=np.uint8, count=nin).reshape(h, w, 4)
                view[:, :, :3] = blended
                view[:, :, 3] = 255
                del view
                self._request(hdr, expect=0)
                out = np.frombuffer(mm, dtype=np.uint8, count=nout).reshape(dst_h, dst_w, 4)
                result = out[:, :, :3].copy()
                del out
                return result
        rgba = np.empty((h, w, 4), dtype=np.uint8)
        rgba[:, :, :3] = blended
        rgba[:, :, 3] = 255
        hdr = struct.pack(
            "<IIIIIIfif", self.MAGIC, self.OP_B4POST, w, h, dst_w, dst_h, float(sharp_amt), 4, 1.4
        )
        payload = self._request(hdr + rgba.tobytes(), expect=dst_w * dst_h * 4)
        out = np.frombuffer(payload, dtype=np.uint8).reshape(dst_h, dst_w, 4)
        return np.ascontiguousarray(out[:, :, :3])

    def disable_kernel(self, name: str, reason: str) -> None:
        with self._state_lock:
            k = self._state["kernels"].setdefault(name, {})
            k["enabled"] = False
            k["reason"] = reason

    def _shm_reserve(self, need: int) -> mmap.mmap:
        """Grow the shared file (and our mapping) to at least `need` bytes. Caller holds the lock."""
        if self._shm is None or len(self._shm) < need:
            size = ((need + (1 << 20) - 1) >> 20) << 20
            os.ftruncate(self._shm_fd, size)  # type: ignore[arg-type]
            if self._shm is not None:
                self._shm.close()
            self._shm = mmap.mmap(self._shm_fd, size)  # type: ignore[arg-type]
        return self._shm

    @staticmethod
    def _sweep_stale_shm(helper_dir: Path) -> None:
        """Remove shared files left by processes that no longer exist (killed before they could clean up)."""
        for stale in helper_dir.glob(".shm_*"):
            try:
                pid = int(stale.name.split("_")[1])
                if pid <= 0:
                    continue
                os.kill(pid, 0)
            except (ProcessLookupError, PermissionError):  # gone, or the number now belongs to another user
                stale.unlink(missing_ok=True)
            except (ValueError, IndexError, OSError):
                continue  # not one of ours, or the process exists

    def _shm_setup(self, helper_dir: Path) -> None:
        """Best effort: fall back to the pipe transport if the shared file can't be used."""
        self._sweep_stale_shm(helper_dir)
        path = helper_dir / f".shm_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        except OSError as exc:
            logger.info("GPU shared memory unavailable (%s); using pipe transport.", exc)
            return
        self._shm_path, self._shm_fd = path, fd
        try:
            enc = str(path).encode()
            self._request(struct.pack("<III", self.MAGIC, self.OP_SHMOPEN, len(enc)) + enc, expect=0)
            # Both sides hold the file open now, so the name can go: nothing is left behind if this process is killed.
            path.unlink(missing_ok=True)
            self._shm_path = None
            self._set(transport="shared-memory")
        except Exception as exc:
            logger.info("GPU shared memory rejected (%s); using pipe transport.", exc)
            self._shm_cleanup()
            self._set(transport="pipe")

    def _shm_cleanup(self) -> None:
        if self._shm is not None:
            try:
                self._shm.close()
            except BufferError:  # a numpy view is still alive; let GC handle it
                pass
            self._shm = None
        if self._shm_fd is not None:
            os.close(self._shm_fd)
            self._shm_fd = None
        if self._shm_path is not None:
            self._shm_path.unlink(missing_ok=True)
            self._shm_path = None

    def close(self) -> None:
        self._shm_cleanup()
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.write(struct.pack("<II", self.MAGIC, self.OP_QUIT))  # type: ignore[union-attr]
                proc.stdin.flush()  # type: ignore[union-attr]
                proc.wait(timeout=2)
            except Exception:
                proc.kill()

    # ---------- internals ----------
    def _set(self, **kw: Any) -> None:
        with self._state_lock:
            self._state.update(kw)

    def _helper_path(self) -> Path:
        env_bin = os.environ.get("MIRRORLAB_GPU_HELPER")
        return Path(env_bin).expanduser() if env_bin else BASE_SCRIPT_DIR / "gpu" / "mirrorlab-gpu"

    def _request(self, data: bytes, expect: int | None = None) -> bytes:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                raise RuntimeError("GPU helper is not running")
            try:
                proc.stdin.write(data)  # type: ignore[union-attr]
                proc.stdin.flush()  # type: ignore[union-attr]
                head = self._read_exact(proc, 8)
                status, length = struct.unpack("<II", head)
                body = self._read_exact(proc, length) if length else b""
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"GPU helper I/O failed: {exc}") from exc
        if status != 0:
            raise RuntimeError(body.decode("utf-8", "replace") or "GPU helper error")
        if expect is not None and len(body) != expect:
            raise RuntimeError(f"GPU helper returned {len(body)} bytes, expected {expect}")
        return body

    # A driver hang must not hold a job forever: a read that gets no byte for this long kills the helper, and the
    # caller's existing handler runs that frame (and the rest) on the CPU.
    REQUEST_TIMEOUT_S = float(os.environ.get("MIRRORLAB_GPU_TIMEOUT", "60") or 60)

    @classmethod
    def _read_exact(cls, proc: subprocess.Popen[bytes], n: int) -> bytes:
        fd = proc.stdout.fileno()  # type: ignore[union-attr]
        buf = bytearray()
        deadline = time.monotonic() + cls.REQUEST_TIMEOUT_S
        while len(buf) < n:
            left = deadline - time.monotonic()
            ready = select.select([fd], [], [], max(0.0, left))[0] if left > 0 else []
            if not ready:
                try:
                    proc.kill()
                except OSError:
                    pass
                raise RuntimeError(f"GPU helper gave no answer within {cls.REQUEST_TIMEOUT_S:.0f} s; it was stopped")
            chunk = os.read(fd, n - len(buf))
            if not chunk:
                raise RuntimeError("GPU helper exited unexpectedly")
            buf.extend(chunk)
            deadline = time.monotonic() + cls.REQUEST_TIMEOUT_S  # progress resets the clock
        return bytes(buf)

    def ensure_started(self) -> None:
        if self._ready.is_set():
            return
        with self._init_lock:  # other callers block here until the self-test has finished
            if self._ready.is_set():
                return
            try:
                run_test = False
                with self._lock:
                    try:
                        self._start_locked()
                        run_test = self._proc is not None and self._state.get("backend") == "vulkan-termux"
                    except Exception as exc:  # never let GPU problems break the server
                        self.close()
                        self._set(backend="none", status=f"GPU unavailable: {exc}")
                        logger.info("GPU compute unavailable: %s", exc)
                if run_test:  # kernels stay disabled until the self-test has passed
                    if self._helper_dir is not None:
                        self._shm_setup(self._helper_dir)
                    self._self_test()
            finally:
                self._ready.set()

    def _start_locked(self) -> None:
        if GPU_MODE == "off":
            self._set(status="disabled by MIRRORLAB_GPU=off")
            return
        loader, is_android = find_vulkan_loader()
        if loader is None:
            self._set(status="no Vulkan loader found (/system/lib64/libvulkan.so, libvulkan.so.1); CPU only")
            return
        helper = self._helper_path()
        if not helper.is_file():
            self._set(status=f"GPU helper not built ({helper}); run: sh gpu/build.sh")
            return
        if is_android:
            env = {"LD_LIBRARY_PATH": "/system/lib64", "PATH": "/system/bin", "HOME": str(Path.home())}
        else:  # desktop Linux: the distribution's own loader and driver search path
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LD_LIBRARY_PATH", "VK_ICD_FILENAMES", "XDG_RUNTIME_DIR", "DISPLAY")}
            self._set(loader=str(loader))
        self._proc = subprocess.Popen(
            [str(helper), str(helper.parent)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        proc = self._proc
        proc.stdin.write(struct.pack("<II", self.MAGIC, self.OP_INFO))  # type: ignore[union-attr]
        proc.stdin.flush()  # type: ignore[union-attr]
        status, length = struct.unpack("<II", self._read_exact(proc, 8))
        info = json.loads(self._read_exact(proc, length).decode("utf-8", "replace"))
        if status != 0 or not info.get("ok"):
            self.close()
            self._set(status=f"Vulkan init failed: {info.get('error', 'unknown error')}")
            return
        self._set(device=info.get("device"), vulkan_api=info.get("api"), helper=info.get("helper"))
        if info.get("type") == "cpu" and GPU_MODE != "on":
            self.close()
            self._set(status=f"only a CPU Vulkan device ({info.get('device')}) was found; CPU only")
            return
        self._helper_dir = helper.parent
        self._set(backend="vulkan-termux", status="self-testing", transport="pipe")

    def _self_test(self) -> None:
        """Parity (max abs diff vs OpenCV) and speed check for each kernel."""
        rng = np.random.default_rng(7)
        small = cv2.resize(rng.integers(0, 256, (12, 16, 3), dtype=np.uint8), (96, 72), interpolation=cv2.INTER_CUBIC)
        try:
            gpu_out = self.b4post(small, 192, 144, 0.55)
            cpu_out = _b4_post_cpu(small, 192, 144, 0.55)
            diff = int(np.max(np.abs(gpu_out.astype(np.int16) - cpu_out.astype(np.int16))))
            entry: dict[str, Any] = {"max_abs_diff": diff}
            if diff > GPU_PARITY_MAX_DIFF:
                entry.update(enabled=False, reason=f"parity check failed ({diff}/255 > {GPU_PARITY_MAX_DIFF})")
            else:
                bench = cv2.resize(rng.integers(0, 256, (45, 60, 3), dtype=np.uint8), (480, 360), interpolation=cv2.INTER_CUBIC)
                self.b4post(bench, 960, 720, 0.55)  # warm-up
                t0 = time.perf_counter()
                for _ in range(3):
                    self.b4post(bench, 960, 720, 0.55)
                gpu_ms = (time.perf_counter() - t0) / 3 * 1000
                t0 = time.perf_counter()
                for _ in range(3):
                    _b4_post_cpu(bench, 960, 720, 0.55)
                cpu_ms = (time.perf_counter() - t0) / 3 * 1000
                faster = gpu_ms < cpu_ms * 0.9  # 10% margin so timing noise doesn't flip the choice
                entry.update(
                    gpu_ms_960x720=round(gpu_ms, 1),
                    cpu_ms_960x720=round(cpu_ms, 1),
                    enabled=faster or GPU_MODE == "on",
                    reason=(
                        f"GPU {cpu_ms / max(gpu_ms, 1e-3):.1f}x faster than CPU"
                        if faster
                        else ("forced on by MIRRORLAB_GPU=on" if GPU_MODE == "on" else "CPU was faster; GPU not used")
                    ),
                )
            with self._state_lock:
                self._state["kernels"]["b4post"] = entry
            self._set(status="ready")
            logger.info("GPU %s: b4post %s", self._state.get("device"), entry)
        except Exception as exc:
            self.disable_kernel("b4post", f"self-test error: {exc}")
            self._set(status=f"self-test error: {exc}")
            logger.warning("GPU self-test failed: %s", exc)


GPU = VulkanHelper()


def probe_hardware() -> dict[str, Any]:
    mem_avail, mem_total = read_system_memory_gb()
    has_torch = importlib.util.find_spec("torch") is not None
    has_einops = importlib.util.find_spec("einops") is not None
    has_vision = has_torch and has_einops
    has_dit = (
        importlib.util.find_spec("diffusers") is not None
        and importlib.util.find_spec("peft") is not None
    )
    cuda_avail = False
    gpu_name = "CPU Only"
    total_gb = 0.0
    free_gb = 0.0

    if has_torch:
        try:
            import torch

            cuda_avail = bool(torch.cuda.is_available())
            if cuda_avail:
                gpu_name = torch.cuda.get_device_name(0)
                free_b, total_b = torch.cuda.mem_get_info(0)
                total_gb = round(total_b / (1024**3), 2)
                free_gb = round(free_b / (1024**3), 2)
        except Exception as exc:
            logger.warning("CUDA probe warning: %s", exc)

    return {
        "cuda_available": cuda_avail,
        "gpu_name": gpu_name,
        "total_vram_gb": total_gb,
        "free_vram_gb": free_gb,
        "has_vision_extra": has_vision,
        "has_dit_extra": has_dit,
        "ffmpeg_available": _HAS_FFMPEG,
        "ffprobe_available": _HAS_FFPROBE,
        "openblas_coretype": os.environ.get("OPENBLAS_CORETYPE"),
        "mem_available_gb": mem_avail,
        "mem_total_gb": mem_total,
        "gpu_compute": GPU.status(),
    }


def _resolve_retinexformer_arch() -> Path:
    env_dir = os.environ.get("MIRRORLAB_RETINEXFORMER_DIR")
    candidates: list[Path] = []
    if env_dir:
        base = Path(env_dir).expanduser().resolve()
        candidates.append(base / "basicsr/models/archs/RetinexFormer_arch.py")
        candidates.append(base / "RetinexFormer_arch.py")
    candidates.append(BASE_SCRIPT_DIR / "Retinexformer/basicsr/models/archs/RetinexFormer_arch.py")
    candidates.append(Path("./Retinexformer/basicsr/models/archs/RetinexFormer_arch.py"))
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]


def _resolve_windowseat_script() -> Path:
    env_dir = os.environ.get("MIRRORLAB_WINDOWSEAT_DIR")
    candidates: list[Path] = []
    if env_dir:
        base = Path(env_dir).expanduser().resolve()
        candidates.append(base / "windowseat_inference.py")
    candidates.append(BASE_SCRIPT_DIR / "windowseat-reflection-removal/windowseat_inference.py")
    candidates.append(Path("./windowseat-reflection-removal/windowseat_inference.py"))
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]


def _load_font(size: int = 13) -> ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


# ==============================================================================
# Workspace Disk Quota & Active-Job Safety Helpers
# ==============================================================================
# Runs an HTTP handler is currently working in (upload, reimport, export, bundle). JOBS_LOCK guards it.
RUN_USE_COUNTS: dict[str, int] = {}


INTERNAL_ARTIFACT_DIRS = frozenset({"_scratch", "raw_ws", "seq_in"})


def _acquire_run_use(run_id: str) -> None:
    with JOBS_LOCK:
        RUN_USE_COUNTS[run_id] = RUN_USE_COUNTS.get(run_id, 0) + 1


def _release_run_use(run_id: str) -> None:
    with JOBS_LOCK:
        RUN_USE_COUNTS[run_id] = RUN_USE_COUNTS.get(run_id, 1) - 1
        if RUN_USE_COUNTS[run_id] <= 0:
            del RUN_USE_COUNTS[run_id]


@contextlib.contextmanager
def run_in_use(run_id: str) -> Any:
    _acquire_run_use(run_id)
    try:
        yield
    finally:
        _release_run_use(run_id)


class HeldFileResponse(FileResponse):
    """A FileResponse that keeps its run workspace marked in use until the body has been streamed or the
    client has gone, so DELETE / quota pruning cannot remove the file mid-download. The caller acquires
    the use count; this releases it exactly once, even if the transfer is cancelled."""

    def __init__(self, *args: Any, run_id: str, **kwargs: Any) -> None:
        self._held_run_id: str | None = None
        try:
            super().__init__(*args, **kwargs)
        except BaseException:
            _release_run_use(run_id)
            raise
        self._held_run_id = run_id

    def _release(self) -> None:
        run_id, self._held_run_id = self._held_run_id, None
        if run_id is not None:
            _release_run_use(run_id)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()

    def __del__(self) -> None:  # the response was built but never sent
        try:
            self._release()
        except Exception:
            pass


class VideoFrameServer:
    """Single frames of result videos, decoded on demand, so the page holds a handful of frames instead of whole
    clips. Frames are addressed by number. Each open video keeps its position and its own lock (the two comparator
    panes decode in parallel): stepping and playback read on sequentially, and the frames leading up to a jump target
    are kept, unencoded, so stepping backwards does not seek again."""

    BACK = 48          # frames kept behind a jump target
    AHEAD = 120        # read forward rather than seek when the target is this close
    MAX_VIDEOS = 4
    MAX_CACHE_BYTES = 160 * 1024 * 1024

    class _Reader:
        def __init__(self) -> None:
            self.lock = threading.Lock()
            self.cap: Any = None
            self.next = 0
            self.mtime = 0

        def close(self) -> None:
            if self.cap is not None:
                self.cap.release()
                self.cap = None

    def __init__(self) -> None:
        self._lock = threading.Lock()  # guards the two tables below, never held while decoding
        self._readers: collections.OrderedDict[Path, VideoFrameServer._Reader] = collections.OrderedDict()
        self._frames: collections.OrderedDict[tuple[Path, int, int, int], np.ndarray] = collections.OrderedDict()
        self._bytes = 0

    def forget(self, root: Path) -> None:
        """Close and drop everything under `root` (a deleted run must not stay open and keep its disk space)."""
        with self._lock:
            readers = [self._readers.pop(p) for p in [p for p in self._readers if p.is_relative_to(root)]]
            for key in [k for k in self._frames if k[0].is_relative_to(root)]:
                self._bytes -= self._frames.pop(key).nbytes
        for reader in readers:
            with reader.lock:
                reader.close()

    def info(self, path: Path) -> dict[str, Any]:
        cap = cv2.VideoCapture(str(path))
        try:
            count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        finally:
            cap.release()
        if count <= 0 or width <= 0 or height <= 0:
            raise ValueError("not a readable video")
        return {"count": count, "width": width, "height": height, "fps": fps}

    def png(self, path: Path, index: int, max_w: int) -> bytes:
        ok, buf = cv2.imencode(".png", self._frame(path, index, max_w), [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise ValueError(f"frame {index} could not be encoded")
        return buf.tobytes()

    def _cached(self, key: tuple[Path, int, int, int]) -> np.ndarray | None:
        with self._lock:
            frame = self._frames.get(key)
            if frame is not None:
                self._frames.move_to_end(key)
            return frame

    def _frame(self, path: Path, index: int, max_w: int) -> np.ndarray:
        mtime = path.stat().st_mtime_ns
        key = (path, mtime, index, max_w)
        hit = self._cached(key)
        if hit is not None:
            return hit
        with self._lock:
            reader = self._readers.get(path)
            if reader is None:
                reader = self._readers[path] = self._Reader()
            self._readers.move_to_end(path)
            idle = [p for p in self._readers if p != path]
            evicted = [self._readers.pop(p) for p in idle[: max(0, len(self._readers) - self.MAX_VIDEOS)]]
        for old in evicted:
            with old.lock:
                old.close()
        with reader.lock:
            hit = self._cached(key)  # another request may have read past it while this one waited
            if hit is not None:
                return hit
            first = max(0, index - self.BACK)
            if reader.cap is None or reader.mtime != mtime or not (reader.next <= index <= reader.next + self.AHEAD):
                self._open_at(reader, path, first, mtime)
            frame = None
            while reader.next <= index:
                current = reader.next
                if not reader.cap.grab():
                    reader.close()
                    raise ValueError(f"the video has no frame {index}")
                reader.next += 1
                if current < first:
                    continue
                ok, frame = reader.cap.retrieve()
                if not ok:
                    reader.close()
                    raise ValueError(f"frame {current} could not be decoded")
                h, w = frame.shape[:2]
                if w > max_w:
                    frame = cv2.resize(frame, (max_w, max(1, round(h * max_w / w))), interpolation=cv2.INTER_AREA)
                self._store((path, mtime, current, max_w), frame)
            return frame

    def _open_at(self, reader: "VideoFrameServer._Reader", path: Path, first: int, mtime: int) -> None:
        reader.close()
        reader.cap, reader.next, reader.mtime = cv2.VideoCapture(str(path)), 0, mtime
        if first > 0:
            reader.cap.set(cv2.CAP_PROP_POS_FRAMES, first)
            if int(round(reader.cap.get(cv2.CAP_PROP_POS_FRAMES))) == first:
                reader.next = first
            else:  # the seek landed elsewhere: count from the start instead
                reader.cap.release()
                reader.cap = cv2.VideoCapture(str(path))

    def _store(self, key: tuple[Path, int, int, int], frame: np.ndarray) -> None:
        with self._lock:
            old = self._frames.pop(key, None)
            self._bytes += frame.nbytes - (0 if old is None else old.nbytes)
            self._frames[key] = frame
            while self._bytes > self.MAX_CACHE_BYTES and len(self._frames) > 1:
                self._bytes -= self._frames.popitem(last=False)[1].nbytes


VIDEO_FRAMES = VideoFrameServer()


def _holds_run(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Endpoint decorator: req.run_id cannot be deleted or pruned while the handler runs."""
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def async_wrapper(req: Any) -> Any:
            with run_in_use(req.run_id):
                return await fn(req)

        return async_wrapper

    @functools.wraps(fn)
    def wrapper(req: Any) -> Any:
        with run_in_use(req.run_id):
            return fn(req)

    return wrapper


def _run_active_locked(run_id: str) -> bool:
    return run_id in RUN_USE_COUNTS or any(
        j.get("run_id") == run_id and j.get("status") in {"queued", "running"}
        for j in JOBS.values()
    )


def _is_run_active(run_id: str) -> bool:
    with JOBS_LOCK:
        return _run_active_locked(run_id)


DELETIONS_LOG_LOCK = threading.Lock()


def _log_deletion(run_id: str, reason: str, nbytes: int) -> None:
    """Append one line (UTC time, run id, reason, bytes) to <runs-dir>/deletions.log."""
    line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}\t{run_id}\t{reason}\t{nbytes}\n"
    try:
        with DELETIONS_LOG_LOCK, open(RUNS_DIR / "deletions.log", "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError as exc:
        logger.warning("Could not write deletions.log (%s); record: %s", exc, line.rstrip("\n"))


def _remove_run_dir_if_idle(run_dir: Path, reason: str = "api_delete") -> bool:
    """Delete a run workspace unless it is in use. The check and the rename happen under one lock, so
    a job cannot be queued on a workspace that is being removed. Every deletion is logged."""
    with JOBS_LOCK:
        if _run_active_locked(run_dir.name):
            return False
        trash = run_dir.with_name(f".deleting-{run_dir.name}-{uuid.uuid4().hex[:6]}")
        run_dir.rename(trash)
    VIDEO_FRAMES.forget(run_dir)
    nbytes = _dir_size_bytes(trash)  # outside JOBS_LOCK: a large walk must not stall the API
    try:
        shutil.rmtree(trash)
    except OSError as exc:
        # Half-deleted evidence must not look deleted: the log says it failed, the directory keeps its
        # .deleting- name, and _sweep_deleting_dirs() finishes the job at the next start.
        _log_deletion(run_dir.name, f"{reason}_FAILED ({exc}); remains as {trash.name}", nbytes)
        raise
    _log_deletion(run_dir.name, reason, nbytes)
    return True


def _sweep_deleting_dirs() -> list[str]:
    """Finish deletions that were interrupted (a crash, or an rmtree that failed): remove `.deleting-*` leftovers."""
    done: list[str] = []
    try:
        leftovers = [c for c in RUNS_DIR.glob(".deleting-*") if c.is_dir()]
    except OSError:
        return done
    for child in leftovers:
        nbytes = _dir_size_bytes(child)
        try:
            shutil.rmtree(child)
        except OSError as exc:
            logger.warning("Could not finish deleting %s: %s", child.name, exc)
            _log_deletion(child.name, f"sweep_FAILED ({exc})", nbytes)
            continue
        _log_deletion(child.name, "sweep_completed_interrupted_delete", nbytes)
        done.append(child.name)
    return done


def _dir_size_bytes(root: Path) -> int:
    total = 0
    for dirpath, _, filenames in os.walk(root):
        for fname in filenames:
            try:
                total += (Path(dirpath) / fname).stat().st_size
            except OSError:
                pass
    return total


def _quota_limit_bytes() -> int | None:
    if MAX_RUNS_GB is None or MAX_RUNS_GB <= 0:
        return None
    return int(MAX_RUNS_GB * (1024**3))


def _runs_usage_bytes() -> int:
    total = 0
    for child in RUNS_DIR.iterdir():
        is_run = RUN_ID_RE.match(child.name) and (child / "00_source").is_dir()
        if is_run or child.name.startswith(".deleting-"):  # a half-deleted run still occupies the disk
            total += _dir_size_bytes(child)
    return total


DISK_RESERVE_BYTES = int(float(os.environ.get("MIRRORLAB_DISK_RESERVE_GB") or 2.0) * (1024**3))


def disk_free_bytes() -> int | None:
    """Free space on the volume that holds runs/, or None when it cannot be read."""
    try:
        return shutil.disk_usage(RUNS_DIR).free
    except OSError:
        return None


def _disk_refusal(incoming_bytes: int, what: str) -> HTTPException | None:
    """HTTP 507 when writing `incoming_bytes` would leave less than the reserve free on the runs volume."""
    free = disk_free_bytes()
    if free is None or free - max(0, incoming_bytes) >= DISK_RESERVE_BYTES:
        return None
    gb = 1024**3
    return HTTPException(
        status_code=507,
        detail=(
            f"Not enough disk space for {what}: {free / gb:.2f} GB free on the volume holding {RUNS_DIR}, "
            f"about {max(0, incoming_bytes) / gb:.2f} GB needed, and {DISK_RESERVE_BYTES / gb:.2f} GB is kept in reserve. "
            "Delete runs you no longer need, or lower MIRRORLAB_DISK_RESERVE_GB."
        ),
    )


def _quota_refusal(incoming_bytes: int = 0) -> HTTPException | None:
    """HTTP 507 when quota action is 'refuse' and usage plus incoming bytes would exceed the limit."""
    limit = _quota_limit_bytes()
    if limit is None or QUOTA_ACTION != "refuse":
        return None
    used = _runs_usage_bytes()
    if used + incoming_bytes <= limit:
        return None
    gb = 1024**3
    return HTTPException(
        status_code=507,
        detail=(
            f"Disk quota reached: runs/ uses {used / gb:.2f} GB"
            + (f" and this upload adds {incoming_bytes / gb:.2f} GB" if incoming_bytes else "")
            + f", the limit is {limit / gb:.2f} GB (--max-runs-gb). Nothing was deleted and the upload was refused. "
            "Raise the limit with --max-runs-gb, free space by deleting runs yourself, "
            "or start with --quota-action prune to let the server delete the oldest runs."
        ),
    )


def _enforce_runs_disk_quota(exclude_run_id: str | None = None) -> list[str]:
    limit_bytes = _quota_limit_bytes()
    if limit_bytes is None or QUOTA_ACTION != "prune":
        return []
    run_entries: list[tuple[float, int, Path]] = []
    total_bytes = 0

    for child in RUNS_DIR.iterdir():
        # Only run workspaces (they all have 00_source/) are counted or pruned.
        if not RUN_ID_RE.match(child.name) or not (child / "00_source").is_dir():
            continue
        try:
            mtime = child.stat().st_mtime
            sz = _dir_size_bytes(child)
        except OSError:
            continue
        total_bytes += sz
        run_entries.append((mtime, sz, child))

    if total_bytes <= limit_bytes:
        return []

    # Prune only if pruning can succeed. When the new run plus the runs that cannot be removed already exceed
    # the limit, deleting every older run would destroy evidence and still not fit.
    idle_bytes = sum(sz for _, sz, c in run_entries if c.name != exclude_run_id and not _is_run_active(c.name))
    if total_bytes - idle_bytes > limit_bytes:
        gb = 1024**3
        raise HTTPException(
            status_code=507,
            detail=(
                f"Disk quota cannot be met: this upload plus the runs in use need {(total_bytes - idle_bytes) / gb:.2f} GB "
                f"and the limit is {limit_bytes / gb:.2f} GB (--max-runs-gb). Nothing was pruned and the upload was refused."
            ),
        )
    run_entries.sort(key=lambda item: item[0])
    pruned: list[str] = []
    for _, sz, child in run_entries:
        if total_bytes <= limit_bytes:
            break
        rid = child.name
        if rid == exclude_run_id:
            continue
        try:
            if not _remove_run_dir_if_idle(child, "quota_prune"):
                continue
            total_bytes -= sz
            pruned.append(rid)
            logger.info("Quota cleanup pruned workspace %s (%.2f MB)", rid, sz / (1024**2))
        except OSError as exc:
            logger.warning("Quota cleanup failed for %s: %s", rid, exc)
    return pruned


# ==============================================================================
# ROI Window Masking & Perspective Helpers
# ==============================================================================
def clamp_quad_to_frame(roi_quad: list[list[int]], width: int, height: int) -> list[list[int]]:
    max_x = max(0, width - 1)
    max_y = max(0, height - 1)
    clamped = [[max(0, min(max_x, int(p[0]))), max(0, min(max_y, int(p[1])))] for p in roi_quad]
    return order_quad_clockwise(clamped)


def build_quad_mask(
    height: int,
    width: int,
    roi_quad: list[list[int]],
    erode_px: int = 0,
) -> np.ndarray:
    mask = np.zeros((height, width), dtype=np.uint8)
    pts = np.array(clamp_quad_to_frame(roi_quad, width, height), dtype=np.int32).reshape((-1, 1, 2))
    if cv2.contourArea(pts) > 4.0:
        cv2.fillPoly(mask, [pts], 255)
    else:
        mask[:, :] = 255
    if erode_px > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * erode_px + 1, 2 * erode_px + 1))
        eroded = cv2.erode(mask, k)
        if np.any(eroded):
            return eroded
    return mask


def apply_window_mask_bgr(
    frame_bgr: np.ndarray,
    roi_quad: list[list[int]],
    mask_outside: bool = True,
) -> np.ndarray:
    if not mask_outside:
        return frame_bgr
    h, w = frame_bgr.shape[:2]
    m = build_quad_mask(h, w, roi_quad)
    return cv2.bitwise_and(frame_bgr, frame_bgr, mask=m)


def compute_rectified_size(
    roi_quad: list[list[int]], max_w: int = 960, max_h: int = 720
) -> tuple[int, int]:
    src = np.array(roi_quad, dtype=np.float32)
    w_top = float(np.linalg.norm(src[1] - src[0]))
    w_bot = float(np.linalg.norm(src[2] - src[3]))
    h_left = float(np.linalg.norm(src[3] - src[0]))
    h_right = float(np.linalg.norm(src[2] - src[1]))
    raw_w = max(64.0, max(w_top, w_bot))
    raw_h = max(64.0, max(h_left, h_right))
    scale = min(1.0, float(max_w) / raw_w, float(max_h) / raw_h)
    rect_w = max(64, int(round((raw_w * scale) / 2.0) * 2))
    rect_h = max(64, int(round((raw_h * scale) / 2.0) * 2))
    return rect_w, rect_h


def _is_homography_sane(H: np.ndarray, width: int, height: int) -> bool:
    if H is None or H.shape != (3, 3) or not np.all(np.isfinite(H)):
        return False
    if abs(float(H[2, 2])) < 1e-6:
        return False
    Hn = H / H[2, 2]
    det_upper = float(Hn[0, 0] * Hn[1, 1] - Hn[0, 1] * Hn[1, 0])
    if det_upper < 0.25 or det_upper > 4.0:
        return False
    if abs(float(Hn[2, 0])) > 2e-3 or abs(float(Hn[2, 1])) > 2e-3:
        return False
    corners = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]]).reshape(-1, 1, 2)
    warped = cv2.perspectiveTransform(corners, Hn.astype(np.float32)).reshape(4, 2)
    max_disp = float(np.max(np.linalg.norm(warped - corners.reshape(4, 2), axis=1)))
    if max_disp > 0.65 * math.hypot(width, height):
        return False
    return True


# ==============================================================================
# Multi-Tier Media Decoding (Images, MP4/MOV/MKV, AVI-MJPEG, Raw .mjpg/.mjpeg)
# ==============================================================================
MAX_MJPEG_SLICES = 50000  # frames indexed from one MJPEG buffer; more are reported, never dropped silently
MAX_MISSING_INDICES_LISTED = 10000  # missing_indices is capped here; missing_count is always exact
DECODE_COMPLETENESS_KEYS = (
    "planned_count", "missing_indices", "missing_count", "decode_complete", "decode_warning", "decode_notes",
    "container_count_mismatch",
)


def _decode_completeness(
    planned: list[int],
    decoded: list[int],
    reasons: dict[int, str] | None = None,
    notes: list[str] | None = None,
    container_frames: int | None = None,
    unidentified_missing: int = 0,
    unidentified_reason: str = "",
    tolerated: set[int] | None = None,
    info_notes: list[str] | None = None,
    count_mismatch: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Compare the frames a decoder planned with the ones it delivered. A shortfall is never silent:
    the result says how many frames are missing, which ones (capped list, exact count), why, and
    sets decode_complete False. `notes` are completeness problems that are not frame indices
    (index cap reached, truncated tail); `unidentified_missing` counts frames known to be absent
    whose indices a decoder cannot name (FFmpeg). `tolerated` indices are not counted as missing
    (a container that claims a few more frames than it holds); `info_notes` and `count_mismatch`
    record that without affecting decode_complete."""
    done = set(decoded)
    missing = sorted({int(i) for i in planned} - done - set(tolerated or ()))
    missing_count = len(missing) + max(0, int(unidentified_missing))
    notes = list(notes or [])
    reasons = reasons or {}
    complete = missing_count == 0 and not notes
    warning = ""
    if not complete:
        parts: list[str] = []
        if missing_count:
            tally: dict[str, int] = {}
            for i in missing:
                why = reasons.get(i, "not decoded")
                tally[why] = tally.get(why, 0) + 1
            if unidentified_missing:
                tally[unidentified_reason or "not delivered by the decoder"] = int(unidentified_missing)
            detail = ", ".join(f"{n} {why}" for why, n in tally.items())
            parts.append(
                f"Decode incomplete: {missing_count} of {len(planned) + int(unidentified_missing)} planned "
                f"frames were not decoded ({detail})"
                + (f"; first missing frame index {missing[0]}" if missing else "")
            )
        for note in notes:
            parts.append(note if parts else f"Decode incomplete: {note}")
        warning = "; ".join(parts) + "."
        if container_frames:
            warning += (
                f" The output covers only the decoded frames; the container still reports "
                f"{int(container_frames)} frames."
            )
    return {
        "planned_count": len(planned) + max(0, int(unidentified_missing)),
        "missing_indices": missing[:MAX_MISSING_INDICES_LISTED],
        "missing_count": missing_count,
        "decode_complete": complete,
        "decode_warning": warning,
        "decode_notes": notes + list(info_notes or []),
        "container_count_mismatch": count_mismatch,
    }


def index_mjpeg_slices(
    data: bytes, max_index: int | None = None, info: dict[str, Any] | None = None
) -> list[tuple[int, int]]:
    """Fast phase-1 SOI/EOI scanner that indexes all JPEG frame byte spans without decoding pixels.

    `info`, when given, receives cap_hit (more frames follow the max_index-th) and partial_tail
    (the file ends inside a JPEG whose end marker is missing)."""
    if max_index is None:
        max_index = MAX_MJPEG_SLICES
    n = len(data)
    spans: list[tuple[int, int]] = []
    pos = 0
    unterminated_at = -1

    while pos < n - 4 and len(spans) < max_index:
        soi = data.find(b"\xff\xd8", pos)
        if soi == -1:
            break

        cur = soi + 2
        eoi = -1
        in_scan = False

        while cur < n - 1:
            if not in_scan:
                if data[cur] != 0xFF:
                    break
                while cur < n and data[cur] == 0xFF:
                    cur += 1
                if cur >= n:
                    break
                marker = data[cur]
                cur += 1

                if marker == 0xD9:
                    eoi = cur
                    break
                if marker == 0xDA:
                    if cur + 2 > n:
                        break
                    seg_len = int.from_bytes(data[cur : cur + 2], "big")
                    if seg_len < 2 or cur + seg_len > n:
                        break
                    cur += seg_len
                    in_scan = True
                    continue
                if marker == 0x01 or (0xD0 <= marker <= 0xD7):
                    continue
                if cur + 2 > n:
                    break
                seg_len = int.from_bytes(data[cur : cur + 2], "big")
                if seg_len < 2 or cur + seg_len > n:
                    break
                cur += seg_len
            else:
                idx = data.find(b"\xff", cur)
                if idx == -1 or idx + 1 >= n:
                    break
                nxt = data[idx + 1]
                if nxt == 0x00 or (0xD0 <= nxt <= 0xD7):
                    cur = idx + 2
                    continue
                if nxt == 0xD9:
                    eoi = idx + 2
                    break
                if nxt == 0xFF:
                    cur = idx + 1
                    continue
                in_scan = False
                cur = idx

        if eoi > soi + 128:
            spans.append((soi, eoi))
            pos = eoi
        else:
            if eoi == -1:
                unterminated_at = soi
            pos = soi + 2

    if info is not None:
        info["cap_hit"] = len(spans) >= max_index and data.find(b"\xff\xd8", pos) != -1
        info["partial_tail"] = unterminated_at != -1 and (not spans or unterminated_at >= spans[-1][1])
    return spans


def extract_mjpeg_frames_pure_python(
    path: Path,
    max_frames: int = 300,
    start_frame: int | None = None,
    end_frame: int | None = None,
    start_sec: float | None = None,
    end_sec: float | None = None,
    fps: float = 15.0,
    frame_step: int = 1,
    sampling_mode: str = "step",
    sink: Callable[[np.ndarray], None] | None = None,
    report: dict[str, Any] | None = None,
) -> tuple[list[np.ndarray], int, list[int], float, bool]:
    # Memory-map instead of read_bytes(): a 2 GB .mjpg no longer needs 2 GB of RAM to index.
    with open(path, "rb") as fh:
        try:
            data = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:  # empty file
            return [], 0, [], 1.0, False
    try:
        return _extract_mjpeg_from_buffer(
            data, max_frames, start_frame, end_frame, start_sec, end_sec, fps, frame_step, sampling_mode, sink,
            report,
        )
    finally:
        data.close()


def _extract_mjpeg_from_buffer(
    data: Any,
    max_frames: int,
    start_frame: int | None,
    end_frame: int | None,
    start_sec: float | None,
    end_sec: float | None,
    fps: float,
    frame_step: int,
    sampling_mode: str,
    sink: Callable[[np.ndarray], None] | None = None,
    report: dict[str, Any] | None = None,
) -> tuple[list[np.ndarray], int, list[int], float, bool]:
    """`report`, when given, receives planned (indices), reasons (index -> why it was skipped) and
    notes (index cap reached, truncated last frame)."""
    index_info: dict[str, Any] = {}
    spans = index_mjpeg_slices(data, info=index_info)
    total = len(spans)
    notes: list[str] = []
    if index_info.get("cap_hit"):
        notes.append(
            f"MJPEG index limit of {MAX_MJPEG_SLICES} frames reached: frames after the limit were not "
            "indexed or decoded"
        )
    if index_info.get("partial_tail"):
        notes.append("the last JPEG frame is incomplete (file truncated) and was not decoded")
    if report is not None:
        report.update(planned=[], reasons={}, notes=notes)
    if total == 0:
        return [], 0, [], 1.0, False
    _refuse_range_past_end(total, fps, start_frame, start_sec)

    if start_frame is not None:
        s_f = max(0, min(total - 1, int(start_frame)))
    else:
        s_f = max(0, min(total - 1, int(round((start_sec or 0.0) * fps))))

    if end_frame is not None:
        e_f = max(s_f, min(total - 1, int(end_frame)))
    elif end_sec is not None:
        e_f = max(s_f, min(total - 1, int(round(end_sec * fps))))
    else:
        e_f = total - 1

    eff_max = total if max_frames <= 0 else max_frames
    indices, eff_step, truncated = _select_frame_indices(
        s_f, e_f, max_frames=eff_max, frame_step=frame_step, sampling_mode=sampling_mode
    )

    emit = _FrameEmitter(sink, adjust_fps=None)
    emit.begin(len(indices), fps=fps, eff_step=eff_step)
    decoded_indices: list[int] = []
    reasons: dict[int, str] = {}
    for idx in indices:
        soi, eoi = spans[idx]
        buf = np.frombuffer(memoryview(data)[soi:eoi], dtype=np.uint8)  # a view of the mapping, not a bytes copy
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        del buf  # drop the exported buffer so the mmap can be closed
        if img is None:
            reasons[idx] = "undecodable"
        elif img.shape[0] < 32 or img.shape[1] < 32:
            reasons[idx] = "under 32 px"
        else:
            emit(img)
            decoded_indices.append(idx)
    if report is not None:
        report.update(planned=list(indices), reasons=reasons)

    return emit.frames, total, decoded_indices, eff_step, truncated


def _ffprobe_video(path: Path) -> tuple[float | None, float]:
    """(frame rate stored in the file, or None; duration in seconds, or 0).

    Raw MJPEG has no frame rate field: ffprobe would report a demuxer default, so it is not probed.
    """
    if not _HAS_FFPROBE or path.suffix.lower() in MJPEG_EXTENSIONS:
        return None, 0.0
    p_cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "format=duration:stream=r_frame_rate,duration",
        "-of", "json", str(path),
    ]
    fps: float | None = None
    duration = 0.0
    try:
        p_res = subprocess.run(p_cmd, capture_output=True, text=True, check=False, timeout=20)
        if p_res.returncode != 0:
            return None, 0.0
        info = json.loads(p_res.stdout)
        streams = info.get("streams") or []
        if streams:
            num, _, den = str(streams[0].get("r_frame_rate") or "").partition("/")
            if num and float(den or 1) > 0:
                cand_fps = float(num) / float(den or 1)
                if math.isfinite(cand_fps) and 0 < cand_fps <= 240:
                    fps = cand_fps
            duration = float(streams[0].get("duration") or 0.0)
        duration = max(duration, float(info.get("format", {}).get("duration") or 0.0))
    except Exception as exc:
        logger.info("ffprobe could not read %s: %s", path.name, exc)
    return fps, duration


def _variable_rate_timestamps(path: Path) -> list[float] | None:
    """Presentation time of every video frame, from 0, for a variable-frame-rate file; None for a constant-rate
    file (index / fps is exact there) or when the timestamps cannot be read. Packets are listed, not decoded."""
    if not _HAS_FFPROBE or path.suffix.lower() in MJPEG_EXTENSIONS:
        return None
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, check=False, timeout=120,
        )
        if res.returncode != 0:
            return None
        times = sorted(float(line.split(",")[0]) for line in res.stdout.splitlines() if line.strip(", "))
    except (OSError, ValueError, subprocess.SubprocessError):  # "N/A" timestamps end up here
        return None
    if len(times) < 3:
        return None
    times = [t - times[0] for t in times]
    mean_step = times[-1] / (len(times) - 1)
    if mean_step <= 0:
        return None
    # Constant rate (including the timestamp rounding of 29.97 fps and millisecond containers) never strays
    # half a frame from index * mean step.
    if max(abs(t - i * mean_step) for i, t in enumerate(times)) <= 0.5 * mean_step:
        return None
    return times


def _ffprobe_display_dims(path: Path) -> tuple[int, int] | None:
    """Width and height of the frames ffmpeg will output (after its automatic rotation), or None."""
    if not _HAS_FFPROBE:
        return None
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height:stream_tags=rotate:stream_side_data=rotation", "-of", "json", str(path)],
            capture_output=True, text=True, check=False, timeout=20,
        )
        st = (json.loads(res.stdout).get("streams") or [{}])[0] if res.returncode == 0 else {}
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        rot = st.get("tags", {}).get("rotate")
        for sd in st.get("side_data_list") or []:
            if "rotation" in sd:
                rot = sd["rotation"]
        if rot is not None and int(round(float(rot))) % 180 != 0:
            w, h = h, w
        return (w, h) if w > 0 and h > 0 else None
    except Exception as exc:
        logger.info("ffprobe size probe failed for %s: %s", path.name, exc)
        return None


def extract_frames_via_ffmpeg(
    path: Path,
    max_frames: int = 300,
    start_sec: float | None = None,
    end_sec: float | None = None,
    frame_step: int = 1,
    sampling_mode: str = "step",
    sink: Callable[[np.ndarray], None] | None = None,
    fps: float = 15.0,
    duration: float = 0.0,
    input_rate: float | None = None,
    report: dict[str, Any] | None = None,
) -> tuple[list[np.ndarray], float]:
    """Returns (frames, effective_step). `fps` is the rate the caller resolved; `input_rate` forces
    ffmpeg to read an input that stores no rate at that rate, so seek times match it.
    `report`, when given, receives png_count, decoded_ordinals (output positions that were readable)
    and expected (frames the container's duration implies, or None when it cannot be known)."""
    if report is not None:
        report.update(png_count=0, decoded_ordinals=[], expected=None)
    if not _HAS_FFMPEG:
        return [], 1.0

    frame_step = max(1, min(30, int(frame_step)))
    eff_step = float(frame_step) if sampling_mode == "step" else 1.0
    emit = _FrameEmitter(sink, adjust_fps=None)
    dims = _ffprobe_display_dims(path)
    if dims is None:
        logger.warning("FFmpeg frame extraction: could not probe the frame size of %s", path.name)
        return [], eff_step
    fw, fh = dims
    frame_bytes = fw * fh * 3
    if True:  # raw BGR frames are piped from ffmpeg's stdout: no temporary files at all
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        eff_start = max(0.0, float(start_sec or 0.0))
        if input_rate is not None:
            cmd.extend(["-r", f"{input_rate:.6g}"])

        if eff_start > 5.0:
            fast_ss = eff_start - 3.0
            fine_ss = 3.0
            cmd.extend(["-ss", f"{fast_ss:.3f}", "-i", str(path), "-ss", f"{fine_ss:.3f}"])
        elif eff_start > 0.0:
            cmd.extend(["-i", str(path), "-ss", f"{eff_start:.3f}"])
        else:
            cmd.extend(["-i", str(path)])

        eff_dur: float | None = None
        if end_sec is not None:
            eff_dur = max(0.05, float(end_sec) - eff_start)
            cmd.extend(["-t", f"{eff_dur:.3f}"])
        elif duration > eff_start:
            eff_dur = duration - eff_start

        if sampling_mode == "autofit":
            if eff_dur is not None and eff_dur > 0.2 and max_frames > 1:
                sample_fps = min(fps, max_frames / eff_dur)
                eff_step = max(1.0, fps / sample_fps)
                cmd.extend(["-vf", f"fps={sample_fps:.4f}"])
        elif frame_step > 1:
            cmd.extend(["-vf", f"select='not(mod(n\\,{frame_step}))'", "-fps_mode", "vfr"])

        expected: int | None = None
        if eff_dur is not None:
            span = eff_dur if duration <= 0 else min(eff_dur, max(0.0, duration - eff_start))
            expected = min(int(max_frames), int(round(span * fps / max(1.0, eff_step))))
        # the sink is told the plan before the first frame; never read past it (a store was sized for it)
        plan = max(1, min(int(max_frames), expected + 2 if expected is not None else int(max_frames)))
        cmd.extend(["-frames:v", str(plan), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"])
        emit.begin(plan, fps=round(fps, 2), eff_step=eff_step)

        got = 0
        deadline = time.monotonic() + 180.0
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # A stalled ffmpeg never returns from the blocking read below, so the deadline test after each frame is not
        # enough: this timer kills the process, which ends the read.
        timed_out = threading.Event()

        def _watchdog() -> None:
            timed_out.set()
            try:
                proc.kill()
            except OSError:
                pass

        watchdog = threading.Timer(max(1.0, deadline - time.monotonic()), _watchdog)
        watchdog.daemon = True
        watchdog.start()
        try:
            assert proc.stdout is not None
            while got < plan:
                buf = bytearray(frame_bytes)
                view, filled = memoryview(buf), 0
                while filled < frame_bytes:
                    n = proc.stdout.readinto(view[filled:])
                    if not n:
                        break
                    filled += n
                if filled < frame_bytes:  # end of stream (a partial last frame is dropped)
                    break
                emit(np.frombuffer(buf, dtype=np.uint8).reshape(fh, fw, 3))
                got += 1
                if time.monotonic() > deadline:
                    logger.warning("FFmpeg frame extraction timed out after %d frames", got)
                    break
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                proc.kill()
            err = proc.stderr.read().decode("utf-8", "replace").strip() if proc.stderr else ""
            proc.wait()
            for stream in (proc.stdout, proc.stderr):
                if stream:
                    stream.close()
        if timed_out.is_set():
            logger.warning("FFmpeg frame extraction stalled and was stopped after %d frames", got)
        if err and got == 0:
            logger.warning("FFmpeg frame extraction failed: %s", err)
            return [], eff_step
        if report is not None:
            report.update(png_count=got, decoded_ordinals=list(range(got)), expected=expected)
    return emit.frames, eff_step


def _refuse_range_past_end(total: int, fps: float, start_frame: int | None, start_sec: float | None) -> None:
    """A range that starts after the last frame must fail. Clamping it analysed the final frame and let the
    manifest report the requested (non-existent) time range."""
    if total <= 0:
        return
    if start_frame is not None:
        requested = int(start_frame)
    elif start_sec is not None:
        requested = int(round(float(start_sec) * fps))
    else:
        return
    if requested >= total:
        raise ValueError(
            f"The requested range starts past the end of the source (frame {requested}; the source has "
            f"{total} frames, {total / max(fps, 1e-6):.2f} s)."
        )


def _select_frame_indices(
    start_f: int,
    end_f: int,
    max_frames: int,
    frame_step: int = 1,
    sampling_mode: str = "step",
) -> tuple[list[int], float, bool]:
    frame_step = max(1, min(30, int(frame_step)))
    max_frames = max(1, int(max_frames))
    if end_f < start_f:
        return [start_f], 1.0, False

    if sampling_mode == "autofit":
        span = max(1, end_f - start_f + 1)
        count = min(span, max_frames)
        # Round half up, exactly like Math.round in the page's selectFrameIndices,
        # pickWorkerFrameIndices and the worker, so both engines analyse the same source frames.
        indices = list(
            dict.fromkeys(
                start_f + (math.floor((i / (count - 1)) * (span - 1) + 0.5) if count > 1 else 0)
                for i in range(count)
            )
        )
        eff_step = span / max(1, len(indices))
        return indices, float(eff_step), False

    all_stepped = list(range(start_f, end_f + 1, frame_step))
    truncated = len(all_stepped) > max_frames
    return all_stepped[:max_frames], float(frame_step), truncated


def decode_media_frames(
    path: Path,
    max_frames: int = 300,
    start_sec: float | None = None,
    end_sec: float | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    frame_step: int = 1,
    sampling_mode: str = "step",
    adjust_fps: bool = True,
    source_fps: float | None = None,
    source_fps_origin: str | None = None,
    sink: Callable[[np.ndarray], None] | None = None,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """Decode the selected frames. Without `sink` they are returned as a list; with `sink` each
    frame is passed to it as soon as it is decoded and the returned list is empty, so memory does
    not grow with the clip length. A sink may define begin(n) to learn the planned frame count."""
    max_frames = (
        MAX_ANALYSIS_FRAMES
        if int(max_frames) <= 0
        else max(1, min(MAX_ANALYSIS_FRAMES, int(max_frames)))
    )
    frame_step = max(1, min(30, int(frame_step)))
    sampling_mode = "autofit" if sampling_mode == "autofit" else "step"
    suffix = path.suffix.lower()

    if suffix in IMAGE_EXTENSIONS:
        return _decode_still_image(path, sink, sampling_mode)

    # One emitter for all three video decoders: a fallback delivers to the same sink.
    emit = _FrameEmitter(sink, adjust_fps=adjust_fps)
    request: dict[str, Any] = {
        "max_frames": max_frames, "start_sec": start_sec, "end_sec": end_sec, "start_frame": start_frame,
        "end_frame": end_frame, "frame_step": frame_step, "sampling_mode": sampling_mode, "adjust_fps": adjust_fps,
        "source_fps": source_fps, "source_fps_origin": source_fps_origin,
    }
    # Tried in this order; a decoder that delivers no frame returns None. FFmpeg, the last one, raises instead.
    return (
        _decode_with_opencv(path, emit, **request)
        or _decode_with_mjpeg_parser(path, emit, **request)
        or _decode_with_ffmpeg(path, emit, **request)
    )


def _decode_still_image(
    path: Path, sink: Callable[[np.ndarray], None] | None, sampling_mode: str
) -> tuple[list[np.ndarray], dict[str, Any]]:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"Could not decode image file: {path.name}")
    h, w = img.shape[:2]
    img_emit = _FrameEmitter(sink)
    img_emit.begin(1, out_fps=1.0)
    img_emit(img)
    return img_emit.frames, {
        "width": w,
        "height": h,
        "fps": 1.0,
        "output_fps": 1.0,
        "frame_step": 1,
        "effective_step": 1.0,
        "sampling_mode": sampling_mode,
        "frame_count": 1,
        "duration_sec": 0.0,
        "range_start_sec": 0.0,
        "range_end_sec": 0.0,
        "range_start_frame": 0,
        "range_end_frame": 0,
        "selected_frame_indices": [0],
        "active_range_sec": 0.0,
        "sampled_count": 1,
        "frame_cap_reached": False,
        "truncated_by_max_frames": False,
        "decoder": "opencv_image",
        "fps_source": "not_applicable_still_image",
        **_decode_completeness([0], [0]),
    }


def _decode_with_opencv(
    path: Path, emit: _FrameEmitter, *, max_frames: int, start_sec: float | None, end_sec: float | None,
    start_frame: int | None, end_frame: int | None, frame_step: int, sampling_mode: str, adjust_fps: bool,
    source_fps: float | None, source_fps_origin: str | None,
) -> tuple[list[np.ndarray], dict[str, Any]] | None:
    suffix = path.suffix.lower()
    decoded_indices: list[int] = []
    frame_cap_reached = False
    truncated_by_max = False
    seek_fallback = False
    eff_step = float(frame_step)
    planned_indices: list[int] = []
    stopped_at: int | None = None  # first frame index the sequential pass could not grab
    completeness_notes: list[str] = []
    cap = cv2.VideoCapture(str(path))
    if cap.isOpened():
        raw_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        total_reported = (
            int(raw_count)
            if (raw_count is not None and math.isfinite(raw_count) and raw_count > 0)
            else 0
        )
        raw_fps = cap.get(cv2.CAP_PROP_FPS)
        # Raw .mjpg/.mjpeg has no container: OpenCV/FFmpeg report a demuxer default (25 fps),
        # not a value stored in the file, so never label that as "container".
        if (
            suffix not in MJPEG_EXTENSIONS
            and raw_fps is not None
            and math.isfinite(raw_fps)
            and 0 < raw_fps <= 240
        ):
            fps, fps_source = float(raw_fps), "container"
        else:
            fps, fps_source = _resolve_client_fps(source_fps, source_fps_origin)

        pts = _variable_rate_timestamps(path) if suffix not in MJPEG_EXTENSIONS else None
        if pts is not None:
            # A container's frame count is duration x rate, which is meaningless for variable rate: use the packets.
            total_reported = len(pts)
            fps = (len(pts) - 1) / pts[-1]  # average rate, for output timing only
            step = 1.0 / fps
            if start_frame is None and start_sec is not None:
                if start_sec > pts[-1] + step:
                    raise ValueError(
                        f"The requested range starts past the end of the source ({start_sec:.2f} s; the source "
                        f"lasts {pts[-1]:.2f} s)."
                    )
                # first frame shown at or after the requested time (1 ms of rounding allowed)
                start_frame = min(len(pts) - 1, bisect.bisect_left(pts, start_sec - 0.001))
            if end_frame is None and end_sec is not None:
                end_frame = max(0, bisect.bisect_right(pts, end_sec + 0.001) - 1)
            start_sec = end_sec = None  # now expressed as frame indices

        if total_reported > 0:
            _refuse_range_past_end(total_reported, fps, start_frame, start_sec)
            if start_frame is not None:
                start_f = max(0, min(total_reported - 1, int(start_frame)))
            else:
                start_f = max(0, min(total_reported - 1, int(round((start_sec or 0.0) * fps))))
            if end_frame is not None:
                end_f = max(start_f, min(total_reported - 1, int(end_frame)))
            elif end_sec is not None:
                end_f = max(start_f, min(total_reported - 1, int(round(end_sec * fps))))
            else:
                end_f = total_reported - 1

            unique_indices, eff_step, truncated_by_max = _select_frame_indices(
                start_f, end_f, max_frames=max_frames, frame_step=frame_step, sampling_mode=sampling_mode
            )
            planned_indices = list(dict.fromkeys(unique_indices))
            last_idx = unique_indices[-1] if unique_indices else start_f
            emit.begin(len(unique_indices), fps=fps, eff_step=eff_step)

            # One sequential grab/retrieve loop for every span: it avoids B-frame / open-GOP seek
            # drift. A seek is used only to skip to start_f, and only when it is verified.
            begin_at = 0
            if start_f > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)
                pos = cap.get(cv2.CAP_PROP_POS_FRAMES)
                # Verify the seek: some containers/codecs land on a nearby keyframe instead.
                if pos is not None and math.isfinite(pos) and int(round(pos)) == start_f:
                    begin_at = start_f
                else:
                    logger.info(
                        "Seek to frame %d landed at %s; decoding sequentially from frame 0.", start_f, pos
                    )
                    cap.release()
                    cap = cv2.VideoCapture(str(path))
            target_set = set(unique_indices)
            for cur_f in range(begin_at, last_idx + 1):
                if not cap.grab():
                    stopped_at = cur_f
                    break
                if cur_f in target_set:
                    ok, frame = cap.retrieve()
                    if ok and frame is not None:
                        emit(frame)
                        decoded_indices.append(cur_f)

            # Last resort, only after the sequential pass produced nothing: per-index seek, which
            # may drift on B-frame streams. It is recorded in the decode metadata.
            if emit.count == 0:
                seek_fallback = True
                stopped_at = None
                logger.warning("Sequential decode of %s produced no frames; seeking per index.", path.name)
                for idx in unique_indices:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        emit(frame)
                        decoded_indices.append(idx)
            actual_total = total_reported
        else:
            start_f = (
                max(0, int(start_frame))
                if start_frame is not None
                else max(0, int(round((start_sec or 0.0) * fps)))
            )
            end_f = (
                max(start_f, int(end_frame))
                if end_frame is not None
                else (int(round(end_sec * fps)) if end_sec is not None else None)
            )
            # The container does not report a frame count. Pass 1 only counts (grab, no colour
            # conversion, nothing kept); pass 2 decodes just the selected frames. The old single
            # pass buffered every in-range frame, which could be thousands of full frames.
            cur_idx = 0
            while cur_idx < MAX_UNREPORTED_STREAM_FRAMES:
                if end_f is not None and cur_idx > end_f:
                    break
                if not cap.grab():
                    break
                cur_idx += 1

            if cur_idx >= MAX_UNREPORTED_STREAM_FRAMES and cap.grab():
                frame_cap_reached = True
                logger.warning(
                    "Stream '%s' has unreported frame count and hit %d-frame safety cap.",
                    path.name,
                    MAX_UNREPORTED_STREAM_FRAMES,
                )

            if frame_cap_reached:
                completeness_notes.append(
                    f"the stream is longer than the {MAX_UNREPORTED_STREAM_FRAMES}-frame safety cap: "
                    "frames after the cap were not decoded"
                )
            actual_total = cur_idx
            last_in_range = cur_idx - 1
            _refuse_range_past_end(actual_total, fps, start_frame, start_sec)
            if last_in_range >= start_f:
                pick, eff_step, truncated_by_max = _select_frame_indices(
                    start_f, last_in_range, max_frames=max_frames, frame_step=frame_step, sampling_mode=sampling_mode
                )
                planned_indices = list(dict.fromkeys(pick))
                emit.begin(len(pick), fps=fps, eff_step=eff_step)
                target_set = set(pick)
                cap.release()
                cap = cv2.VideoCapture(str(path))
                for cur_f in range(0, pick[-1] + 1):
                    if not cap.grab():
                        stopped_at = cur_f
                        break
                    if cur_f in target_set:
                        ok, frame = cap.retrieve()
                        if ok and frame is not None:
                            emit(frame)
                            decoded_indices.append(cur_f)
        cap.release()

        if emit.count:
            h, w = emit.shape[:2]
            total_dur = max(0.0, (actual_total - 1) / fps) if actual_total > 1 else 0.0
            first_f = decoded_indices[0] if decoded_indices else 0
            last_f = decoded_indices[-1] if decoded_indices else first_f
            def time_of(i: int) -> float:
                return pts[min(i, len(pts) - 1)] if pts is not None else i / max(fps, 1.0)

            if pts is not None:
                total_dur = pts[-1]
                info_time = ["variable frame rate: times are the file's own timestamps"]
            else:
                info_time = []
            eff_start = round(time_of(first_f), 3)
            eff_end = round(time_of(last_f), 3)
            span_sec = max(0.0, eff_end - eff_start)
            out_fps = round(max(1.0, fps / max(1.0, eff_step)), 2) if adjust_fps else round(fps, 2)
            # A clean end of stream within 2 frames of the container's claimed count, after every
            # earlier planned frame was delivered, is an overstated container count (OpenCV's counts
            # are approximate for MP4/MOV/VFR), not lost frames. Anything else stays missing.
            tolerated: set[int] = set()
            info_notes: list[str] = []
            mismatch: dict[str, int] | None = None
            if stopped_at is not None and 0 < actual_total - stopped_at <= 2 and not seek_fallback:
                tail = {i for i in planned_indices if i >= stopped_at}
                if tail and all(i in set(decoded_indices) for i in planned_indices if i < stopped_at):
                    tolerated = tail
                    mismatch = {"claimed": int(actual_total), "delivered": int(stopped_at)}
                    info_notes.append(
                        f"the container claims {actual_total} frames but the decoder delivered {stopped_at}"
                    )
            cv_reasons = {
                i: (f"not reached (decoder stopped at frame {stopped_at})"
                    if stopped_at is not None and i >= stopped_at else "could not be retrieved")
                for i in planned_indices
            }
            return emit.frames, {
                "width": w,
                "height": h,
                "fps": round(fps, 2),
                "output_fps": out_fps,
                "frame_step": frame_step,
                "effective_step": round(eff_step, 3),
                "sampling_mode": sampling_mode,
                "frame_count": actual_total,
                "duration_sec": round(total_dur, 3),
                "range_start_sec": eff_start,
                "range_end_sec": eff_end,
                "range_start_frame": first_f,
                "range_end_frame": last_f,
                "selected_frame_indices": decoded_indices,
                "selected_frame_times": [round(time_of(i), 3) for i in decoded_indices],
                "timing_basis": "pts" if pts is not None else "constant_rate",
                "active_range_sec": round(float(span_sec), 3),
                "sampled_count": emit.count,
                "frame_cap_reached": frame_cap_reached,
                "truncated_by_max_frames": truncated_by_max,
                "decoder": "opencv_videocapture",
                "seek_fallback": seek_fallback,
                "fps_source": fps_source,
                **_decode_completeness(
                    planned_indices, decoded_indices, cv_reasons, completeness_notes, container_frames=actual_total,
                    tolerated=tolerated, info_notes=info_notes + info_time, count_mismatch=mismatch,
                ),
            }

    return None


def _decode_with_mjpeg_parser(
    path: Path, emit: _FrameEmitter, *, max_frames: int, start_sec: float | None, end_sec: float | None,
    start_frame: int | None, end_frame: int | None, frame_step: int, sampling_mode: str, adjust_fps: bool,
    source_fps: float | None, source_fps_origin: str | None,
) -> tuple[list[np.ndarray], dict[str, Any]] | None:
    suffix = path.suffix.lower()
    if suffix in MJPEG_EXTENSIONS or suffix in {".avi", ".mov", ".stream", ".raw"}:
        logger.info("Trying fast two-phase pure-Python MJPEG marker parser on %s", path.name)
        fps, fps_source = _resolve_client_fps(source_fps, source_fps_origin)
        mjpeg_report: dict[str, Any] = {}
        sampled, total_mjpeg, dec_indices, eff_step, truncated_by_max = extract_mjpeg_frames_pure_python(
            path,
            max_frames=max_frames,
            start_frame=start_frame,
            end_frame=end_frame,
            start_sec=start_sec,
            end_sec=end_sec,
            fps=fps,
            frame_step=frame_step,
            sampling_mode=sampling_mode,
            sink=emit,
            report=mjpeg_report,
        )
        if emit.count:
            h, w = emit.shape[:2]
            total_dur = max(0.0, (total_mjpeg - 1) / fps) if total_mjpeg > 1 else 0.0
            first_f = dec_indices[0] if dec_indices else 0
            last_f = dec_indices[-1] if dec_indices else first_f
            eff_start = round(first_f / fps, 3)
            eff_end = round(last_f / fps, 3)
            out_fps = round(max(1.0, fps / max(1.0, eff_step)), 2) if adjust_fps else round(fps, 2)
            return emit.frames, {
                "width": w,
                "height": h,
                "fps": fps,
                "output_fps": out_fps,
                "frame_step": frame_step,
                "effective_step": round(eff_step, 3),
                "sampling_mode": sampling_mode,
                "frame_count": total_mjpeg,
                "duration_sec": round(total_dur, 3),
                "range_start_sec": eff_start,
                "range_end_sec": eff_end,
                "range_start_frame": first_f,
                "range_end_frame": last_f,
                "selected_frame_indices": dec_indices,
                "active_range_sec": round(max(0.0, eff_end - eff_start), 3),
                "sampled_count": emit.count,
                "frame_cap_reached": False,
                "truncated_by_max_frames": truncated_by_max,
                "decoder": "mjpeg_segment_parser",
                "fps_source": fps_source,
                **_decode_completeness(
                    mjpeg_report.get("planned", []), dec_indices, mjpeg_report.get("reasons"),
                    mjpeg_report.get("notes"), container_frames=total_mjpeg,
                ),
            }

    return None


def _decode_with_ffmpeg(
    path: Path, emit: _FrameEmitter, *, max_frames: int, start_sec: float | None, end_sec: float | None,
    start_frame: int | None, end_frame: int | None, frame_step: int, sampling_mode: str, adjust_fps: bool,
    source_fps: float | None, source_fps_origin: str | None,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    logger.info("Trying FFmpeg subprocess fallback on %s", path.name)
    probed_fps, probed_dur = _ffprobe_video(path)
    if probed_fps is not None:
        raw_ff_fps, fps_source = probed_fps, "container"
    else:
        raw_ff_fps, fps_source = _resolve_client_fps(source_fps, source_fps_origin)
    ff_start = start_sec if start_sec is not None else (start_frame / raw_ff_fps if start_frame is not None else None)
    ff_end = end_sec if end_sec is not None else (end_frame / raw_ff_fps if end_frame is not None else None)
    ff_report: dict[str, Any] = {}
    _, eff_step_ff = extract_frames_via_ffmpeg(
        path,
        max_frames=max_frames,
        start_sec=ff_start,
        end_sec=ff_end,
        frame_step=frame_step,
        sampling_mode=sampling_mode,
        sink=emit,
        fps=raw_ff_fps,
        duration=probed_dur,
        input_rate=None if probed_fps is not None else raw_ff_fps,
        report=ff_report,
    )
    if emit.count:
        ff_count = emit.count
        h, w = emit.shape[:2]
        ff_fps = round(raw_ff_fps, 2)
        out_fps = round(max(1.0, raw_ff_fps / max(1.0, eff_step_ff)), 2) if adjust_fps else ff_fps
        first_idx = int(round(float(ff_start or 0.0) * raw_ff_fps))
        def _ff_index(k: int) -> int:
            return first_idx + math.floor(k * eff_step_ff + 0.5)

        ff_ok = ff_report.get("decoded_ordinals") or list(range(ff_count))
        ff_indices = [_ff_index(k) for k in ff_ok]
        r_start = round(float(ff_start or 0.0), 3)
        r_end = round(ff_indices[-1] / raw_ff_fps, 3)
        total_frames = max(ff_indices[-1] + 1, int(round(probed_dur * raw_ff_fps)))
        png_count = int(ff_report.get("png_count", ff_count))
        expected = ff_report.get("expected")
        shortfall = 0
        if expected is not None and png_count < expected - max(2, int(0.02 * expected)):
            shortfall = expected - png_count
        ff_completeness = _decode_completeness(
            [_ff_index(k) for k in range(png_count)],
            ff_indices,
            {_ff_index(k): "unreadable" for k in sorted(set(range(png_count)) - set(ff_ok))},
            container_frames=total_frames if shortfall else None,
            unidentified_missing=shortfall,
            unidentified_reason=(
                "short of what the container's duration implies (estimate; FFmpeg does not say which frames)"
            ),
        )
        return emit.frames, {
            "width": w,
            "height": h,
            "fps": ff_fps,
            "output_fps": out_fps,
            "frame_step": frame_step,
            "effective_step": round(eff_step_ff, 3),
            "sampling_mode": sampling_mode,
            "frame_count": total_frames,
            "duration_sec": round(max(probed_dur, r_end), 3),
            "range_start_sec": r_start,
            "range_end_sec": r_end,
            "range_start_frame": first_idx,
            "range_end_frame": ff_indices[-1],
            "selected_frame_indices": ff_indices,
            "active_range_sec": round(max(0.0, r_end - r_start), 3),
            "sampled_count": ff_count,
            "frame_cap_reached": False,
            "truncated_by_max_frames": False,
            "decoder": "ffmpeg_fallback",
            "fps_source": fps_source,
            **ff_completeness,
        }

    raise RuntimeError(
        f"Failed to decode media '{path.name}' via OpenCV, MJPEG parser, and FFmpeg."
    )


def encode_h264_mp4(frames_bgr: Any, out_path: Path, fps: float = 15.0) -> Path:
    """Encode a sequence of frames (list or FrameStore) with one streaming libx264 pass."""
    if len(frames_bgr) == 0:
        raise RuntimeError("No frames provided to encode_h264_mp4.")
    with H264Writer(out_path, fps) as writer:
        for f in frames_bgr:
            writer.write(f)
    return out_path


_STREAM_FACT_KEYS = ("codec_name", "pix_fmt", "color_range", "color_space", "color_transfer", "color_primaries",
                     "bits_per_raw_sample", "field_order")


def _ffprobe_stream_facts(path: Path) -> dict[str, Any]:
    """What the file says about how its pixels are encoded (all of it changes decoded values or orientation).
    Keys ffprobe does not report are left out; without ffprobe, or for raw MJPEG, the dict says why."""
    if not _HAS_FFPROBE:
        return {"unavailable": "ffprobe not installed"}
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             f"stream={','.join(_STREAM_FACT_KEYS)}:stream_tags=rotate:stream_side_data=rotation", "-of", "json", str(path)],
            capture_output=True, text=True, check=False, timeout=20,
        )
        stream = json.loads(res.stdout)["streams"][0] if res.returncode == 0 else {}
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
        return {"unavailable": f"ffprobe failed: {exc}"}
    facts = {k: stream[k] for k in _STREAM_FACT_KEYS if stream.get(k) not in (None, "", "unknown")}
    rotation = stream.get("tags", {}).get("rotate")
    for side in stream.get("side_data_list") or []:
        rotation = side.get("rotation", rotation)
    if rotation is not None:
        facts["rotation_deg"] = int(round(float(rotation)))
    return facts


def _source_decode_summary(meta: dict[str, Any]) -> dict[str, Any]:
    """Provenance of one source decode, for the job manifest."""
    return {
        "decoder": meta.get("decoder"),
        "fps": meta.get("fps"),
        "fps_source": meta.get("fps_source"),
        "container_frame_count": meta.get("frame_count"),
        "timing_basis": meta.get("timing_basis", "constant_rate"),
        "sampled_count": meta.get("sampled_count"),
        "seek_fallback": bool(meta.get("seek_fallback", False)),
        # The frames really decoded; time_range_sec holds what was asked for, which may run past the end.
        "analyzed_start_frame": meta.get("range_start_frame"),
        "analyzed_end_frame": meta.get("range_end_frame"),
        "analyzed_start_sec": meta.get("range_start_sec"),
        "analyzed_end_sec": meta.get("range_end_sec"),
        **_completeness_view(meta),
    }


def _completeness_view(meta: dict[str, Any]) -> dict[str, Any]:
    """The decode-completeness keys of a decoder's meta (a decoder that predates them reports complete)."""
    view = {k: meta[k] for k in DECODE_COMPLETENESS_KEYS if k in meta}
    view.setdefault("planned_count", int(meta.get("sampled_count", 0)))
    view.setdefault("missing_indices", [])
    view.setdefault("missing_count", 0)
    view.setdefault("decode_complete", True)
    view.setdefault("decode_warning", "")
    view.setdefault("decode_notes", [])
    view.setdefault("container_count_mismatch", None)
    return view


def probe_media(
    path: Path, decoded_meta: dict[str, Any], precomputed_sha256: str | None = None
) -> dict[str, Any]:
    digest = precomputed_sha256 or sha256_file(path)
    codec = "unknown"
    pix_fmt = "yuv420p"
    bit_rate = 0
    frame_count = int(decoded_meta.get("frame_count", 1))

    # Raw MJPEG and stills were decoded by us with an exact frame count: ffprobe adds nothing and its
    # nb_frames (absent or a guess for raw streams) must not override that count.
    own_decoder = decoded_meta.get("decoder") in ("mjpeg_segment_parser", "opencv_image")
    if decoded_meta.get("decoder") == "mjpeg_segment_parser":
        codec = "mjpeg"
    if _HAS_FFPROBE and not own_decoder:
        cmd = [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,pix_fmt,bit_rate,nb_frames",
            "-of", "json", str(path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
        if res.returncode == 0:
            try:
                streams = json.loads(res.stdout).get("streams", [])
                if streams:
                    s = streams[0]
                    codec = s.get("codec_name", codec)
                    pix_fmt = s.get("pix_fmt", pix_fmt)
                    bit_rate = int(s.get("bit_rate") or 0)
                    if s.get("nb_frames") and str(s["nb_frames"]).isdigit():
                        frame_count = max(frame_count, int(s["nb_frames"]))
            except Exception:
                pass

    fps = float(decoded_meta["fps"])
    return {
        "filename": path.name,
        "size_bytes": path.stat().st_size,
        "sha256": digest,
        "width": decoded_meta["width"],
        "height": decoded_meta["height"],
        "fps": fps,
        "frame_count": frame_count,
        "sampled_count": int(decoded_meta.get("sampled_count", 1)),
        "duration_sec": decoded_meta.get(
            "duration_sec", round(max(0, frame_count - 1) / max(fps, 1.0), 3)
        ),
        "range_start_sec": float(decoded_meta.get("range_start_sec", 0.0)),
        "range_end_sec": float(
            decoded_meta.get("range_end_sec", decoded_meta.get("duration_sec", 0.0))
        ),
        "range_start_frame": int(decoded_meta.get("range_start_frame", 0)),
        "range_end_frame": int(decoded_meta.get("range_end_frame", max(0, frame_count - 1))),
        "selected_frame_indices": decoded_meta.get("selected_frame_indices"),
        "selected_frame_times": decoded_meta.get("selected_frame_times"),
        "timing_basis": decoded_meta.get("timing_basis", "constant_rate"),
        "active_range_sec": float(
            decoded_meta.get("active_range_sec", decoded_meta.get("duration_sec", 0.0))
        ),
        "frame_cap_reached": bool(decoded_meta.get("frame_cap_reached", False)),
        "truncated_by_max_frames": bool(decoded_meta.get("truncated_by_max_frames", False)),
        "codec_name": codec,
        "pix_fmt": pix_fmt,
        "bit_rate": bit_rate,
        "decoder": decoded_meta["decoder"],
        "seek_fallback": bool(decoded_meta.get("seek_fallback", False)),
        "fps_source": decoded_meta.get("fps_source", "assumed_default"),
        **_completeness_view(decoded_meta),
    }


# ==============================================================================
# Optical Pre-Analysis (Mirror ROI, Parallax, Ghosting, Spectral Skew)
# ==============================================================================
def canny_thresholds(gray: np.ndarray) -> tuple[int, int]:
    """Median-adaptive Canny thresholds (lo = max(15, 0.66 med), hi = min(220, 1.33 med), at least 10 apart).
    The old fixed (40, 140) found no edge on a dark bezel against a dark wall (a step of 15-20 levels)."""
    med = float(np.median(gray))
    lo = max(15.0, 0.66 * med)
    hi = min(220.0, max(1.33 * med, lo + 10.0))
    return int(round(lo)), int(round(hi))


def detect_mirror_quad(frame_bgr: np.ndarray, info: dict[str, Any] | None = None) -> list[list[int]]:
    """The largest convex four-sided outline in the frame (the mirror bezel), or the 8% inset default when none
    is found. `info`, when given, receives `found`, `canny` and `clahe` so callers can say which it was."""
    h, w = frame_bgr.shape[:2]
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    # CLAHE lifts the local contrast of a dim scene so a bezel a few levels brighter than the wall has a gradient
    gray = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    lo_t, hi_t = canny_thresholds(blur)
    edges = cv2.Canny(blur, lo_t, hi_t)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_area = 0.15 * w * h
    best_quad = None
    best_score = 0.0

    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < min_area:
            continue
        peri = cv2.arcLength(cnt, True)
        if peri <= 0:
            continue
        for eps in (0.03, 0.05):  # a noisy outline needs a looser polygon to come down to four corners
            approx = cv2.approxPolyDP(cnt, eps * peri, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                rect_area = max(1.0, cv2.boundingRect(approx)[2] * cv2.boundingRect(approx)[3])
                rectangularity = area / rect_area
                score = area * (0.5 + 0.5 * rectangularity)
                if score > best_score:
                    best_score = score
                    best_quad = approx.reshape(4, 2)
                break

    if info is not None:
        info.update({"found": best_quad is not None, "canny": [lo_t, hi_t], "clahe": True})
    if best_quad is None:
        px, py = int(w * 0.08), int(h * 0.08)
        return [[px, py], [w - px, py], [w - px, h - py], [px, h - py]]

    return clamp_quad_to_frame(order_quad_clockwise(best_quad), w, h)


def blockiness_ratio(lum: np.ndarray, mask: np.ndarray | None = None) -> float | None:
    """Block-codec artefact index: the mean absolute luminance step across 8-pixel block boundaries divided by the mean
    step between all other neighbouring pixels. About 1.0 for a picture with no block structure; clearly above 1 when
    8x8 blocks show. Measured on the decoded frame as it is (a warp or a resize moves the grid), inside `mask`.
    None when there is no grid to measure (too small, or no pixel inside the mask); 1.0 for a perfectly flat area."""
    lum = np.asarray(lum, dtype=np.float32)
    h, w = lum.shape[:2]
    if h < 16 or w < 16:
        return None
    m = np.ones((h, w), bool) if mask is None else np.asarray(mask).astype(bool)
    on_sum = on_n = off_sum = off_n = 0.0
    for d, mm, axis_len in ((np.abs(np.diff(lum, axis=1)), m[:, 1:] & m[:, :-1], w), (np.abs(np.diff(lum, axis=0)), m[1:, :] & m[:-1, :], h)):
        # a step between pixel i and i+1 crosses a block boundary when (i + 1) % 8 == 0
        boundary = ((np.arange(axis_len - 1) + 1) % 8) == 0
        if axis_len == w:
            on, off = d[:, boundary][mm[:, boundary]], d[:, ~boundary][mm[:, ~boundary]]
        else:
            on, off = d[boundary, :][mm[boundary, :]], d[~boundary, :][mm[~boundary, :]]
        on_sum += float(on.sum()); on_n += on.size
        off_sum += float(off.sum()); off_n += off.size
    if on_n == 0 or off_n == 0:
        return None
    on_mean, off_mean = on_sum / on_n, off_sum / off_n
    if off_mean < 1e-6:
        return 1.0 if on_mean < 1e-6 else None
    return float(on_mean / off_mean)


def compute_ghosting_metrics(roi_bgr: np.ndarray, roi_frames: Any = None) -> dict[str, Any]:
    """Pre-analysis ghost check: estimate_ghost over the rectified ROI frames (the mid frame alone when
    roi_frames is empty), plus the red/blue skew of the mid frame's dark pixels."""
    details: dict[str, Any] = {}
    est = estimate_ghost(roi_frames if roi_frames is not None and len(roi_frames) else roi_bgr, details=details)
    lum = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2YCrCb)[:, :, 0]
    dark_mask = lum <= np.percentile(lum, 25)
    if np.any(dark_mask):
        r_mean = float(np.mean(roi_bgr[:, :, 2][dark_mask])) + 1.0
        b_mean = float(np.mean(roi_bgr[:, :, 0][dark_mask])) + 1.0
        rb_skew = round(r_mean / b_mean, 3)
    else:
        rb_skew = 1.0

    return {
        "detected": est is not None,
        "dx": est["dx"] if est else None,
        "dy": est["dy"] if est else None,
        "confidence": est["confidence"] if est else None,
        "direction_ambiguous": bool(est["direction_ambiguous"]) if est else False,
        "candidates": est["candidates"] if est else [],
        "reason": None if est else details.get("reason", "no_peak"),
        "frames_used": est["frames_used"] if est else None,
        "peak_offset_px": round(math.hypot(est["dx"], est["dy"]), 2) if est else 0.0,
        "peak_ratio": est["peak"] if est else 0.0,
        "red_blue_transmission_skew": rb_skew,
    }


class AnalysisCollector:
    """Streaming consumer for the pre-analysis: encodes each preview JPEG as its frame arrives and
    keeps only what the analysis needs (grayscale copies of <=48 evenly spaced frames for the ORB
    motion profile, and the middle frame in colour). Memory no longer grows with the frame count."""

    ORB_SAMPLES = 48

    def __init__(self, include_previews: bool = True, max_preview_width: int = 560) -> None:
        self.include_previews = include_previews
        self.max_preview_w = max(240, min(1280, int(max_preview_width)))
        self.preview_b64: list[str] = []
        self.count = 0
        self.planned: int | None = None
        self._orb_set: set[int] = set()
        self._mid_index = 0
        self.orb_gray: list[np.ndarray] = []
        self.mid_frame: np.ndarray | None = None
        self.last_frame: np.ndarray | None = None
        self.preview_size: tuple[int, int] | None = None

    def begin(self, n: int, **_info: Any) -> None:
        self.planned = max(1, int(n))
        if self.planned > self.ORB_SAMPLES:
            self._orb_set = set(int(i) for i in np.linspace(0, self.planned - 1, self.ORB_SAMPLES, dtype=int))
        else:
            self._orb_set = set(range(self.planned))
        self._mid_index = self.planned // 2

    def __call__(self, frame: np.ndarray) -> None:
        if self.planned is None:  # every decoder calls begin(); stay correct if one does not
            self.begin(UNKNOWN_CLIP_FRAMES)
        i = self.count
        self.count += 1
        h, w = frame.shape[:2]
        if self.preview_size is None:
            scale = min(1.0, self.max_preview_w / max(1, w))
            self.preview_size = (max(2, int(round(w * scale))), max(2, int(round(h * scale))))
        if self.include_previews:
            pw, ph = self.preview_size
            rf = cv2.resize(frame, (pw, ph), interpolation=cv2.INTER_AREA) if pw < w else frame
            ok, enc = cv2.imencode(".jpg", rf, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
            if ok:
                self.preview_b64.append("data:image/jpeg;base64," + base64.b64encode(enc.tobytes()).decode("ascii"))
        if i in self._orb_set:
            self.orb_gray.append(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        if i == self._mid_index:
            self.mid_frame = frame.copy()
        self.last_frame = frame


def analyze_frames(
    frames: list[np.ndarray],
    media_meta: dict[str, Any],
    hw: dict[str, Any],
    roi_override: list[list[int]] | None = None,
    include_previews: bool = True,
    max_preview_width: int = 560,
) -> dict[str, Any]:
    """List-based entry point (kept for callers that already hold frames)."""
    col = AnalysisCollector(include_previews=include_previews, max_preview_width=max_preview_width)
    col.begin(len(frames))
    for f in frames:
        col(f)
    return finish_analysis(col, media_meta, hw, roi_override=roi_override)


def finish_analysis(
    col: AnalysisCollector,
    media_meta: dict[str, Any],
    hw: dict[str, Any],
    roi_override: list[list[int]] | None = None,
) -> dict[str, Any]:
    if col.count == 0:
        raise RuntimeError("No frames were decoded for analysis.")
    mid_frame = col.mid_frame if col.mid_frame is not None else col.last_frame
    fh, fw = mid_frame.shape[:2]  # type: ignore[union-attr]
    detect_info: dict[str, Any] = {}
    roi_quad = (
        clamp_quad_to_frame(roi_override, fw, fh)
        if roi_override is not None
        else detect_mirror_quad(mid_frame, detect_info)  # type: ignore[arg-type]
    )
    # Where the ROI came from. A failed detection returns the 8% inset: it must not be presented as a found mirror.
    roi_source = "user_override" if roi_override is not None else ("detected" if detect_info.get("found") else "default_inset")
    roi_mask = build_quad_mask(fh, fw, roi_quad, erode_px=4)

    # ORB motion profile over <=48 evenly spaced frames (kept as grayscale by the collector)
    orb = cv2.ORB_create(nfeatures=600)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    prev_kp, prev_des = orb.detectAndCompute(col.orb_gray[0], roi_mask) if col.orb_gray else ([], None)

    shifts: list[float] = []
    inlier_ratios: list[float] = []
    for g in col.orb_gray[1:]:
        kp, des = orb.detectAndCompute(g, roi_mask)
        if prev_des is not None and des is not None and len(prev_kp) >= 8 and len(kp) >= 8:
            matches = bf.match(prev_des, des)
            if len(matches) >= 8:
                src_pts = np.float32([prev_kp[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2)
                dst_pts = np.float32([kp[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2)
                H, mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 3.0)
                if H is not None and mask is not None:
                    inlier_ratios.append(float(np.mean(mask.ravel().astype(bool))))
                    disp = np.linalg.norm((dst_pts - src_pts).reshape(-1, 2), axis=1)
                    shifts.append(float(np.median(disp)))
        prev_kp, prev_des = kp, des

    # Median per-pair displacement (was a sum over all pairs, which grew with the number of
    # sampled frames and pushed long, near-static clips into the parallax/pan profiles).
    median_shift = float(np.median(shifts)) if shifts else 0.0
    mean_inlier = float(np.mean(inlier_ratios)) if inlier_ratios else 1.0

    if median_shift < 2.5:
        motion_profile = "STATIC"
    elif mean_inlier < 0.72 and median_shift >= 5.0:
        motion_profile = "LATERAL_PARALLAX"
    else:
        motion_profile = "ROTATIONAL_PAN"

    rect_w, rect_h = compute_rectified_size(roi_quad)
    src_quad = np.array(roi_quad, dtype=np.float32)
    dst_quad = np.array(
        [[0, 0], [rect_w - 1, 0], [rect_w - 1, rect_h - 1], [0, rect_h - 1]],
        dtype=np.float32,
    )
    H_roi = cv2.getPerspectiveTransform(src_quad, dst_quad)
    roi_crop = cv2.warpPerspective(mid_frame, H_roi, (rect_w, rect_h), flags=cv2.INTER_LINEAR)

    lum = cv2.cvtColor(roi_crop, cv2.COLOR_BGR2YCrCb)[:, :, 0].astype(np.float32)
    dark_p10 = float(np.percentile(lum, 10))
    # Blockiness is measured on the decoded frame, not on the warped crop: the warp resamples the 8x8 grid away.
    blockiness = blockiness_ratio(cv2.cvtColor(mid_frame, cv2.COLOR_BGR2YCrCb)[:, :, 0], roi_mask > 0)

    roi_frames: list[np.ndarray] = []
    if col.orb_gray:
        for i in _sample_indices(len(col.orb_gray), min(len(col.orb_gray), GHOST_MAX_FRAMES)):
            roi_frames.append(cv2.warpPerspective(col.orb_gray[i], H_roi, (rect_w, rect_h), flags=cv2.INTER_LINEAR))
    ghosting = compute_ghosting_metrics(roi_crop, roi_frames)

    pw, ph = col.preview_size or (fw, fh)
    n_t = len(col.preview_b64) if col.include_previews else col.count
    fps_val = max(1.0, float(media_meta.get("fps", 15.0)))
    sel_indices = media_meta.get("selected_frame_indices")
    range_start = float(media_meta.get("range_start_sec", 0.0))
    range_end = float(
        media_meta.get("range_end_sec", range_start + float(media_meta.get("active_range_sec", 0.0)))
    )
    sel_times = media_meta.get("selected_frame_times")
    if isinstance(sel_times, list) and len(sel_times) == n_t:
        frame_times = sel_times
    elif isinstance(sel_indices, list) and len(sel_indices) == n_t:
        frame_times = [round(idx / fps_val, 3) for idx in sel_indices]
    elif n_t > 1:
        frame_times = [
            round(range_start + (i / max(1, n_t - 1)) * max(0.0, range_end - range_start), 3)
            for i in range(n_t)
        ]
    else:
        frame_times = [round(range_start, 3)]

    result: dict[str, Any] = {
        "motion_profile": motion_profile,
        "median_parallax_px": round(median_shift, 2),
        "inlier_ratio": round(mean_inlier, 3),
        "roi_quad": roi_quad,
        "roi_source": roi_source,
        "dark_floor_p10": round(dark_p10, 2),
        "blockiness_index": None if blockiness is None else round(blockiness, 3),
        "blockiness_note": "on-grid / off-grid step ratio on the decoded frame inside the ROI: about 1.0 is clean, well above 1 means 8x8 block artefacts",
        "ghosting": ghosting,
        "hardware": hw,
        "preview_width": pw,
        "preview_height": ph,
        "frame_times": frame_times,
    }
    if col.include_previews:
        result["preview_frames"] = col.preview_b64
    return result


def decode_and_analyze(
    path: Path,
    hw: dict[str, Any],
    roi_override: list[list[int]] | None = None,
    include_previews: bool = True,
    max_preview_width: int = 560,
    precomputed_sha256: str | None = None,
    **decode_kwargs: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Streaming decode + pre-analysis: frames flow decoder -> collector (on a prefetch thread)
    and are dropped right after their preview JPEG is made. Returns (media_meta, analysis)."""
    col = AnalysisCollector(include_previews=include_previews, max_preview_width=max_preview_width)
    sink = PrefetchSink(col)
    try:
        _, decoded_meta = decode_media_frames(path, sink=sink, **decode_kwargs)
    finally:
        sink.close()
    media_meta = probe_media(path, decoded_meta, precomputed_sha256=precomputed_sha256)
    return media_meta, finish_analysis(col, media_meta, hw, roi_override=roi_override)


# ==============================================================================
# Selected Window Video Export Helper
# ==============================================================================
class _ExportConsumer:
    """Streams decoded frames through rectify/mask straight into the H.264 writer."""

    def __init__(self, roi_quad: list[list[int]], out_mp4: Path, rectify: bool, mask_outside: bool) -> None:
        self.roi_quad, self.out_mp4, self.rectify, self.mask_outside = roi_quad, out_mp4, rectify, mask_outside
        self.out_fps = 15.0
        self.writer: H264Writer | None = None
        self.out_shape: tuple[int, ...] = (0, 0, 3)
        self._quad: list[list[int]] | None = None

    def begin(self, n: int, out_fps: float | None = None, **_info: Any) -> None:
        if out_fps:
            self.out_fps = float(out_fps)

    def __call__(self, f: np.ndarray) -> None:
        if self._quad is None:
            fh, fw = f.shape[:2]
            self._quad = clamp_quad_to_frame(self.roi_quad, fw, fh)
            if self.rectify:
                rect_w, rect_h = compute_rectified_size(self._quad, *ANALYSIS_RES_CAPS[DEFAULT_ANALYSIS_RES])
                dst_quad = np.array(
                    [[0, 0], [rect_w - 1, 0], [rect_w - 1, rect_h - 1], [0, rect_h - 1]], dtype=np.float32
                )
                self._H = cv2.getPerspectiveTransform(np.array(self._quad, dtype=np.float32), dst_quad)
                self._size = (rect_w, rect_h)
            self.writer = H264Writer(self.out_mp4, self.out_fps)
        if self.rectify:
            out = cv2.warpPerspective(
                f, self._H, self._size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
            )
        else:
            out = apply_window_mask_bgr(f, self._quad, mask_outside=self.mask_outside)
        self.out_shape = out.shape
        self.writer.write(out)  # type: ignore[union-attr]


def export_selected_window_video(
    video_path: Path,
    roi_quad: list[list[int]],
    out_mp4: Path,
    start_sec: float | None = None,
    end_sec: float | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    rectify: bool = True,
    mask_outside: bool = True,
    max_frames: int = 300,
    frame_step: int = 1,
    sampling_mode: str = "step",
    adjust_fps: bool = True,
    source_fps: float | None = None,
    source_fps_origin: str | None = None,
) -> dict[str, Any]:
    need, est_w, est_h, est_n = estimate_decode_bytes(
        video_path,
        max_frames if max_frames > 0 else MAX_ANALYSIS_FRAMES,
        frame_step,
        start_frame,
        end_frame,
        start_sec,
        end_sec,
        source_fps,
    )
    ram_gate(
        need,
        f"exporting {est_n} frames at {est_w}x{est_h} (streamed)",
        "Close other apps or lower the source resolution.",
    )
    consumer = _ExportConsumer(roi_quad, out_mp4, rectify, mask_outside)
    sink = PrefetchSink(consumer)
    try:
        try:
            _, meta = decode_media_frames(
                video_path,
                max_frames=max_frames,
                start_sec=start_sec,
                end_sec=end_sec,
                start_frame=start_frame,
                end_frame=end_frame,
                frame_step=frame_step,
                sampling_mode=sampling_mode,
                adjust_fps=adjust_fps,
                source_fps=source_fps,
                source_fps_origin=source_fps_origin,
                sink=sink,
            )
        finally:
            sink.close()
    except BaseException:
        if consumer.writer is not None:
            consumer.writer.abort()
        raise
    writer = consumer.writer
    if writer is None or writer.count == 0:
        raise RuntimeError("No frames decoded in selected time range.")
    out_fps = float(meta.get("output_fps", meta.get("fps", 15.0)))
    n_out = writer.count
    writer.close()
    state = {"out_shape": consumer.out_shape}
    oh, ow = state["out_shape"][:2]
    return {
        "frames_exported": n_out,
        "fps": out_fps,
        "source_fps": float(meta.get("fps", 15.0)),
        "frame_step": int(meta.get("frame_step", frame_step)),
        "effective_step": float(meta.get("effective_step", frame_step)),
        "width": ow - (ow % 2),
        "height": oh - (oh % 2),
        "sha256": sha256_file(out_mp4),
        **_completeness_view(meta),
    }


# ==============================================================================
# Branch B1: Planar Homography Stabilization + Fast 32-bit Float IALM RPCA
# ==============================================================================
def _param_float_or_none(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def rpca_ialm(
    M: np.ndarray,
    lmbda: float | None = None,
    max_iter: int = 24,
    tol: float = 1e-4,
    cancel_check: Callable[[], None] | None = None,
    info: dict[str, Any] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Inexact-ALM Robust PCA. `info`, when given, receives what the solver did: `iterations` run,
    `final_residual` (||M - L - S||_F / ||M||_F after the last iteration), `tolerance`, `max_iter`
    and `converged` (the residual fell below `tolerance` before the iteration cap)."""
    M_f32 = np.asarray(M, dtype=np.float32)
    m, n = M_f32.shape
    if lmbda is None:
        lmbda = 1.0 / np.sqrt(max(m, n))
    if info is not None:
        info.update({"iterations": 0, "final_residual": None, "tolerance": tol, "max_iter": max_iter, "converged": False})

    d_norm = float(np.linalg.norm(M_f32, "fro"))
    if not math.isfinite(d_norm) or d_norm < 1e-3:
        if info is not None:
            info.update({"final_residual": 0.0, "converged": True})  # an all-zero matrix: L = M exactly
        return M_f32.copy(), np.zeros_like(M_f32, dtype=np.float32)

    G0 = (M_f32.T @ M_f32).astype(np.float64)
    norm_two = float(np.sqrt(max(0.0, float(np.linalg.eigvalsh(G0)[-1]))))
    norm_inf = float(np.max(np.abs(M_f32)) / max(lmbda, 1e-8))
    dual_norm = max(norm_two, norm_inf, 1e-6)
    Y = (M_f32 / dual_norm).astype(np.float32)

    L = np.zeros_like(M_f32, dtype=np.float32)
    S = np.zeros_like(M_f32, dtype=np.float32)
    scratch = np.empty_like(M_f32)
    scratch2 = np.empty_like(M_f32)
    mu = 1.25 / max(norm_two, 1e-6)
    mu_bar = mu * 1e7
    rho = 1.5

    for it in range(max_iter):
        if cancel_check is not None:
            cancel_check()
        inv_mu = np.float32(1.0 / mu)
        temp_L = M_f32 - S  # in-place updates below keep the operation order, so the result is identical
        np.multiply(Y, inv_mu, out=scratch)
        temp_L += scratch
        G = (temp_L.T @ temp_L).astype(np.float64)
        eigvals, V = np.linalg.eigh(G)
        sigma = np.sqrt(np.maximum(eigvals, 0.0))
        keep = sigma > (1.0 / mu)
        if np.any(keep):
            w = (sigma[keep] - (1.0 / mu)) / sigma[keep]
            Vm = V[:, keep]
            F = ((Vm * w) @ Vm.T).astype(np.float32)
            L = temp_L @ F
        else:
            L.fill(0.0)

        np.subtract(M_f32, L, out=scratch2)
        np.multiply(Y, inv_mu, out=scratch)
        scratch2 += scratch
        S = _shrink(scratch2, lmbda / mu, inplace=True)

        Z = M_f32 - L
        Z -= S
        np.multiply(Z, np.float32(mu), out=scratch)
        Y += scratch
        mu = min(mu * rho, mu_bar)
        rel = float(np.linalg.norm(Z, "fro")) / d_norm
        if info is not None:
            info.update({"iterations": it + 1, "final_residual": rel})
        if rel < tol:
            if info is not None:
                info["converged"] = True
            break

    return L, S


def _packed_index(k: int) -> list[list[int]]:
    """Position of entry (i, j), i <= j, in the row-major packed upper triangle of a k x k matrix."""
    idx = [[0] * k for _ in range(k)]
    n = 0
    for i in range(k):
        for j in range(i, k):
            idx[i][j] = n
            n += 1
    return idx


def _spd_solve_packed(gram: np.ndarray, reg: np.ndarray, rhs: np.ndarray, k: int) -> np.ndarray:
    """Solve G x = rhs for a batch of small symmetric positive-definite matrices.

    `gram` is (n, k(k+1)/2): each row the packed upper triangle of one G (see _packed_index); `reg` (n,)
    is added to its diagonal; `rhs` is (n, k). Cholesky, vectorised over the batch (k is at most 6), which
    is several times faster than n separate LAPACK calls. Returns (n, k) float32."""
    pi = _packed_index(k)
    cols = np.ascontiguousarray(gram.T)  # packed x n
    floor = np.float32(1e-9)
    L: list[list[np.ndarray | None]] = [[None] * k for _ in range(k)]
    inv_d: list[np.ndarray] = []
    for j in range(k):
        s = cols[pi[j][j]] + reg
        for m in range(j):
            s -= L[j][m] * L[j][m]
        d = np.sqrt(np.maximum(s, floor))
        L[j][j] = d
        inv = np.float32(1.0) / d
        inv_d.append(inv)
        for i in range(j + 1, k):
            t = cols[pi[j][i]].copy()  # G[i][j] == G[j][i]
            for m in range(j):
                t -= L[i][m] * L[j][m]
            L[i][j] = t * inv
    b = np.ascontiguousarray(rhs.T)  # k x n
    y: list[np.ndarray] = []
    for i in range(k):
        t = b[i].copy()
        for m in range(i):
            t -= L[i][m] * y[m]
        y.append(t * inv_d[i])
    x: list[np.ndarray | None] = [None] * k
    for i in range(k - 1, -1, -1):
        t = y[i].copy()
        for m in range(i + 1, k):
            t -= L[m][i] * x[m]
        x[i] = t * inv_d[i]
    return np.ascontiguousarray(np.stack(x, axis=1), dtype=np.float32)


B1_MAX_RANK = 6
B1_IRLS_ITERS = 8  # robust refit iterations (Huber weights) of the full-resolution spatial basis
B1_REG_WARN_FRACTION = 0.9  # B1 warns when more than 1 - this share of frames failed to register and have moved (audit V-01)
B1_REG_CHANGED_LEVELS = 8  # an unregistered frame is 'displaced' when more than B1_REG_CHANGED_FRACTION of its blurred
B1_REG_CHANGED_FRACTION = 0.35  # pixels differ from the reference's by more than this many levels (camera motion, not an overlay)
B1_MIN_SEPARATION_FRAMES = 8  # below this a low-rank / sparse split is not meaningful
B1_RESIDUAL_LABEL = "sparse residual (reflections and moving objects)"
B1_MAX_ANCHORS = 160
B1_TRANSMISSION_ANCHORS = 64  # frames used for the per-pixel "darkest 45%" transmission estimate
B1_SKETCH_MAX_PIXELS = 65536
B1_SKETCH_IALM_BUDGET = 6_000_000  # sketch pixels x anchor frames per IALM matrix (~24 MB float32)
B1_SKETCH_STORE_BUDGET = 12_000_000  # sketch pixels x all frames kept for the coefficient fit
ORB_MAX_SIDE = 1920  # ORB keypoints at <= this size (4K is downscaled); homographies stay full-res
ECC_MAX_SIDE = 512  # ECC sub-pixel refinement runs on the rectified ROI at <= this size


def _analysis_caps(params: dict[str, Any]) -> tuple[int, int]:
    res = str(params.get("analysis_res", DEFAULT_ANALYSIS_RES))
    return ANALYSIS_RES_CAPS.get(res, ANALYSIS_RES_CAPS[DEFAULT_ANALYSIS_RES])


def _sketch_size(rect_w: int, rect_h: int, n_frames: int) -> tuple[int, int]:
    """Low-resolution RPCA sketch size: as large as the IALM/coefficient budgets allow."""
    n = max(1, int(n_frames))
    p = min(B1_SKETCH_MAX_PIXELS, B1_SKETCH_IALM_BUDGET // min(n, B1_MAX_ANCHORS), B1_SKETCH_STORE_BUDGET // n)
    p = max(1024, min(p, rect_w * rect_h))
    s = math.sqrt(p / float(rect_w * rect_h))
    return max(8, int(rect_w * s)), max(8, int(rect_h * s))


def estimate_b1_bytes(src_w: int, src_h: int, rect_w: int, rect_h: int, n: int, need_rpca: bool) -> float:
    """Projected B1 working set of the streaming pipeline. Independent of n except for the small
    RPCA sketch; frame stores are planned separately (RAM only when they fit, else disk)."""
    frame = src_w * src_h * 3
    P = rect_w * rect_h
    work = frame * (PREFETCH_DEPTH + 3) + P * 3 * 4 * 4  # in-flight frames, warp/ECC temporaries
    if not need_rpca:
        return float(work)
    stats = P * 3 * 8 * 2  # float64 sum and sum of squares
    model = P * 3 * B1_MAX_RANK * 4 * 2  # spatial bases + their accumulator
    sw, sh = _sketch_size(rect_w, rect_h, n)
    sketch = n * sw * sh * 3 * 4 + 9 * min(n, B1_MAX_ANCHORS) * sw * sh * 4
    return float(work + stats + model + max(CHUNK_BYTES * 5, sketch))


B1_ANCHORS = ("interior", "bezel_ring", "exterior")
B1_BEZEL_RING_PX = 28  # how far the ring reaches outside the glass edge (native pixels)


def build_anchor_mask(height: int, width: int, roi_quad: list[list[int]], mode: str) -> np.ndarray:
    """Where ORB may look for stabilisation anchors. The glass interior is mostly the moving reflection, so a
    homography fitted there locks onto the reflection plane and RPCA then inverts the separation. 'bezel_ring'
    is a band around the glass edge (4 px inside to 28 px outside: the mirror frame and the wall at its plane);
    'exterior' is everything outside the glass (4 px margin). Falls back to the whole frame if the band is empty."""
    glass = build_quad_mask(height, width, roi_quad)
    inner = cv2.erode(glass, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))  # 4 px inside the edge
    if mode == "exterior":
        grown = cv2.dilate(glass, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
        mask = cv2.bitwise_and(cv2.bitwise_not(grown), np.full_like(glass, 255))
    else:
        r = B1_BEZEL_RING_PX
        outer = cv2.dilate(glass, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
        mask = cv2.bitwise_and(outer, cv2.bitwise_not(inner))
    return mask if int(np.count_nonzero(mask)) >= 2000 else np.full_like(glass, 255)


def b1_resolve_anchor(requested: Any, roi_quad: list[list[int]], width: int, height: int) -> str:
    """The anchor mode to use. Unset/'auto' picks 'bezel_ring' when the glass sits clear of the frame border
    (there is a bezel to lock onto) and 'interior' when it touches it (there is nothing outside)."""
    req = str(requested or "auto").lower()
    if req in B1_ANCHORS:
        return req
    q = np.array(clamp_quad_to_frame(roi_quad, width, height), dtype=np.float64)
    margin = 2 * B1_BEZEL_RING_PX // 3
    clear = (q[:, 0].min() >= margin and q[:, 1].min() >= margin
             and q[:, 0].max() <= width - 1 - margin and q[:, 1].max() <= height - 1 - margin)
    return "bezel_ring" if clear else "interior"


class _B1Aligner:
    """B1 pass A, fed frame by frame by the decoder: ORB+RANSAC homography (keypoints at <= 1280
    px), ECC sub-pixel refinement in rectified space, one warp from the source into the ROI, then
    fan-out to the stabilized frame store, the H.264 writer, streaming statistics and the
    low-resolution RPCA sketch. Nothing here grows with the clip except the small sketch."""

    def __init__(self, roi_quad: list[list[int]], rect_caps: tuple[int, int], mask_outside: bool,
                 subpixel: bool, need_sketch: bool, need_stats: bool, planner: "MemoryPlanner",
                 out_dir: Path, n_hint: int, cancel_check: Callable[[], None] | None,
                 anchor: str = "interior") -> None:
        self.roi_quad, self.rect_caps, self.mask_outside = roi_quad, rect_caps, mask_outside
        self.anchor = anchor if anchor in B1_ANCHORS else "interior"
        # ECC refines on the rectified interior, i.e. back onto the moving reflection the bezel/exterior
        # anchor was chosen to avoid, so it is not used with those anchors.
        self._subpixel_requested = subpixel
        self.anchor_fallback: str | None = None
        subpixel = subpixel and self.anchor == "interior"
        self.subpixel, self.need_sketch, self.need_stats = subpixel, need_sketch, need_stats
        self.planner, self.out_dir, self.cancel_check = planner, out_dir, cancel_check
        self.n_planned = max(1, int(n_hint))
        self.out_fps = 15.0
        self.count = 0
        self.stab_writer: FrameStoreWriter | None = None
        self.h264: H264Writer | None = None
        self.sketch: np.ndarray | None = None
        self.sharpness: list[tuple[float, int]] = []
        self.orb_ok = 0
        self.orb_failed: list[int] = []  # frames (in clip order) that fell back to the identity transform
        self.orb_failed_moved: list[int] = []  # of those, the ones that measurably differ in position from the reference
        self.ecc_ok = 0
        self.ecc_corr_px = 0.0
        self._tls = threading.local()  # ORB/BFMatcher are not shared between worker threads
        self.pool = OrderedPool()

    def begin(self, n: int, out_fps: float | None = None, **_info: Any) -> None:
        self.n_planned = max(1, int(n))
        if out_fps:
            self.out_fps = float(out_fps)

    def _setup(self, frame: np.ndarray) -> None:
        fh, fw = frame.shape[:2]
        self.fw, self.fh = fw, fh
        quad = clamp_quad_to_frame(self.roi_quad, fw, fh)
        rw, rh = compute_rectified_size(quad, *self.rect_caps)
        self.rect = (rw, rh)
        dst = np.array([[0, 0], [rw - 1, 0], [rw - 1, rh - 1], [0, rh - 1]], dtype=np.float32)
        self.H_init = cv2.getPerspectiveTransform(np.array(quad, dtype=np.float32), dst).astype(np.float64)
        self.orb_scale = min(1.0, ORB_MAX_SIDE / float(max(fw, fh)))
        self.orb = cv2.ORB_create(nfeatures=800)
        self.bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
        gray = self._orb_gray(frame)
        if self.anchor != "interior":
            mask = build_anchor_mask(fh, fw, quad, self.anchor)
        else:
            mask = build_quad_mask(fh, fw, quad, erode_px=4) if self.mask_outside else None
        if mask is not None and mask.shape[:2] != gray.shape[:2]:
            mask = cv2.resize(mask, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_NEAREST)
        self.ref_gray = gray
        self.ref_kp, self.ref_des = self.orb.detectAndCompute(gray, mask)
        if self.anchor != "interior" and len(self.ref_kp) < 10:
            # Nothing to hold on to around the glass (a flat wall): fall back to the glass interior, as before.
            self.anchor_fallback = f"{self.anchor}: only {len(self.ref_kp)} keypoints"
            self.anchor = "interior"
            self.subpixel = self._subpixel_requested
            mask = build_quad_mask(fh, fw, quad, erode_px=4) if self.mask_outside else None
            if mask is not None and mask.shape[:2] != gray.shape[:2]:
                mask = cv2.resize(mask, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_NEAREST)
            self.ref_kp, self.ref_des = self.orb.detectAndCompute(gray, mask)
        es = min(1.0, ECC_MAX_SIDE / float(max(rw, rh)))
        self.ecc_size = (max(16, int(round(rw * es))), max(16, int(round(rh * es))))
        self.stab_writer = self.planner.new_store("stabilized", self.n_planned, rh, rw)
        self.h264 = H264Writer(self.out_dir / "stabilized_mirror.mp4", self.out_fps)
        if self.need_stats:
            self.sum = np.zeros((rh, rw, 3), dtype=np.float64)
            self.sumsq = np.zeros((rh, rw, 3), dtype=np.float64)
        if self.need_sketch:
            self.sketch_size = _sketch_size(rw, rh, self.n_planned)
            sw, sh = self.sketch_size
            self.sketch = np.empty((self.n_planned, sw * sh, 3), dtype=np.float32)

    def _orb_gray(self, frame: np.ndarray) -> np.ndarray:
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self.orb_scale < 1.0:
            size = (max(16, int(round(self.fw * self.orb_scale))), max(16, int(round(self.fh * self.orb_scale))))
            g = cv2.resize(g, size, interpolation=cv2.INTER_AREA)
        return g

    def _orb_homography(self, frame: np.ndarray) -> tuple[np.ndarray, bool]:
        tls = self._tls
        if not hasattr(tls, "orb"):
            tls.orb = cv2.ORB_create(nfeatures=800)
            tls.bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
        kp, des = tls.orb.detectAndCompute(self._orb_gray(frame), None)
        if self.ref_des is None or des is None or len(self.ref_kp) < 10 or len(kp) < 10:
            return np.eye(3), False
        matches = tls.bf.match(des, self.ref_des)
        if len(matches) < 10:
            return np.eye(3), False
        inv = 1.0 / self.orb_scale
        pts_c = np.float32([kp[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2) * inv
        pts_r = np.float32([self.ref_kp[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2) * inv
        H_est, mask = cv2.findHomography(pts_c, pts_r, cv2.RANSAC, 3.0)
        if H_est is not None and mask is not None and int(np.sum(mask)) >= 8 and _is_homography_sane(H_est, self.fw, self.fh):
            return H_est, True
        return np.eye(3), False

    def _ecc_small(self, warped: np.ndarray) -> np.ndarray:
        # Blurred once here (not inside findTransformECC) so the before/after correlations
        # below are measured on identical images and can be compared.
        g = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
        g = cv2.resize(g, self.ecc_size, interpolation=cv2.INTER_AREA).astype(np.float32)
        return cv2.GaussianBlur(g, (5, 5), 0)

    def _ecc_correction(self, warped: np.ndarray) -> tuple[np.ndarray, float] | None:
        """Residual homography W (rectified full-res coords) such that cur(W x) ~ ref(x), or None
        when ECC does not converge, does not improve the correlation, or moves a corner > 3%."""
        cur = self._ecc_small(warped)
        try:
            cc0 = float(cv2.computeECC(self.ref_small, cur))
            warp = np.eye(3, dtype=np.float32)
            cc, warp = cv2.findTransformECC(
                self.ref_small, cur, warp, cv2.MOTION_HOMOGRAPHY,
                (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-5), None, 1,
            )
        except cv2.error:
            return None
        if not np.all(np.isfinite(warp)) or not (float(cc) > cc0 + 1e-4):
            return None
        ew, eh = self.ecc_size
        corners = np.float32([[0, 0], [ew - 1, 0], [ew - 1, eh - 1], [0, eh - 1]]).reshape(-1, 1, 2)
        moved = cv2.perspectiveTransform(corners, warp)
        disp = float(np.max(np.linalg.norm((moved - corners).reshape(-1, 2), axis=1)))
        if disp > 0.03 * max(ew, eh):
            return None
        rw, rh = self.rect
        sx, sy = ew / float(rw), eh / float(rh)
        # pixel-centre-exact mapping full -> small: x_s = sx*(x+0.5)-0.5
        S = np.array([[sx, 0.0, 0.5 * sx - 0.5], [0.0, sy, 0.5 * sy - 0.5], [0.0, 0.0, 1.0]])
        return np.linalg.inv(S) @ warp.astype(np.float64) @ S, disp / sx

    def __call__(self, frame: np.ndarray) -> None:
        if self.cancel_check is not None:
            self.cancel_check()
        if not hasattr(self, "rect"):  # first frame: reference, synchronous
            self._setup(frame)
            warped = cv2.warpPerspective(
                frame, self.H_init, self.rect, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
            )
            if self.subpixel:
                self.ref_small = self._ecc_small(warped)
            self._fanout((warped, False, None, False))
            return
        # Later frames are aligned on the worker pool (independent given the reference) and
        # fanned out in their original order.
        for res in self.pool.submit(self._align_one, frame):
            self._fanout(res)

    def _moved_without_registration(self, frame: np.ndarray) -> bool:
        """For a frame ORB could not register: has most of the picture changed against the reference at zero shift?
        A static camera and a featureless window fail ORB too, and for them the identity transform is right; a
        moving reflection or object changes only part of the frame. Camera motion (or unrelated content) changes
        most of it, and using such a frame unaligned is what smears the mean, median and RPCA outputs."""
        try:
            a = cv2.GaussianBlur(self.ref_gray.astype(np.float32), (0, 0), 2.0)
            b = cv2.GaussianBlur(self._orb_gray(frame).astype(np.float32), (0, 0), 2.0)
        except cv2.error:
            return False
        return float(np.mean(np.abs(a - b) > B1_REG_CHANGED_LEVELS)) > B1_REG_CHANGED_FRACTION

    def _align_one(self, frame: np.ndarray) -> tuple[np.ndarray, bool, float | None, bool]:
        H_f2r, orb_ok = self._orb_homography(frame)
        moved = (not orb_ok) and self._moved_without_registration(frame)
        H = self.H_init @ H_f2r
        size = self.rect
        warped = cv2.warpPerspective(frame, H, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        ecc_px: float | None = None
        if self.subpixel:
            res = self._ecc_correction(warped)
            if res is not None:  # re-warp from the source: still a single interpolation
                W, ecc_px = res
                warped = cv2.warpPerspective(
                    frame, np.linalg.inv(W) @ H, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
                )
        return warped, orb_ok, ecc_px, moved

    def _fanout(self, res: tuple[np.ndarray, bool, float | None, bool]) -> None:
        warped, orb_ok, ecc_px, moved = res
        self.orb_ok += int(orb_ok)
        if not orb_ok and self.count > 0:  # frame 0 is the reference itself
            self.orb_failed.append(self.count)
            if moved:
                self.orb_failed_moved.append(self.count)
        if ecc_px is not None:
            self.ecc_ok += 1
            self.ecc_corr_px += ecc_px
        self.stab_writer.append(warped)  # type: ignore[union-attr]
        self.h264.write(warped)  # type: ignore[union-attr]
        if self.need_stats:
            self.sum += warped
            wf = warped.astype(np.float32)
            self.sumsq += wf * wf
        if self.need_sketch:
            if self.count >= self.sketch.shape[0]:  # type: ignore[union-attr]
                self.sketch = np.concatenate([self.sketch, np.empty_like(self.sketch)])  # type: ignore[list-item]
            sw, sh = self.sketch_size
            self.sketch[self.count] = cv2.resize(warped, (sw, sh), interpolation=cv2.INTER_AREA).reshape(-1, 3)  # type: ignore[index]
        gray = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
        self.sharpness.append((float(cv2.Laplacian(gray, cv2.CV_32F).var()), self.count))
        self.count += 1

    def finish(self) -> FrameStore:
        for res in self.pool.drain():
            self._fanout(res)
        self.pool.shutdown()
        store = self.stab_writer.finish()  # type: ignore[union-attr]
        self.h264.close()  # type: ignore[union-attr]
        if self.sketch is not None:
            self.sketch = self.sketch[: self.count]
        return store

    def abort(self) -> None:
        self.pool.shutdown()
        if self.stab_writer is not None:
            self.stab_writer.abort()
        if self.h264 is not None:
            self.h264.abort()


def _shrink(x: np.ndarray, tau: float, inplace: bool = False) -> np.ndarray:
    """Soft threshold sign(x)*max(|x|-tau, 0), computed as x - clip(x, -tau, tau)."""
    t = np.float32(tau)
    c = np.clip(x, -t, t)
    if inplace:
        np.subtract(x, c, out=x)
        return x
    return x - c


def sketch_lift_rpca(
    stab: FrameStore,
    sketch: np.ndarray,
    lambda_scale: float,
    cancel_check: Callable[[], None] | None = None,
    want_display: bool = True,
) -> dict[str, Any]:
    """Sketch-and-lift Robust PCA with memory O(P*k) instead of O(P*T).

    1. Exact IALM RPCA on a low-resolution sketch of <= 240 anchor frames gives the low-rank
       spatial subspace U (rank <= 6 per channel) of the transmitted scene.
    2. Every frame's temporal coefficients are fitted robustly against U (residual shrinkage), then
       orthonormalised (QR) into a temporal basis Q (T x k).
    3. Lift to full resolution in streamed batches: the spatial bases A = sum_t F_t Q_t^T (a BLAS
       matmul per batch), then one robust refit A = sum_t (F_t - S_t) Q_t^T, where S_t is the
       soft-thresholded residual (the sparse reflection). L_t = A Q_t is never stored."""
    T = len(stab)
    h, w = stab.frame_shape[:2]
    P = h * w
    anchors = list(dict.fromkeys(int(i) for i in np.linspace(0, T - 1, min(T, B1_MAX_ANCHORS), dtype=int)))
    p = sketch.shape[1]
    lmbda = (1.0 / math.sqrt(max(p, len(anchors)))) * lambda_scale
    Q: list[np.ndarray] = []
    ranks: list[int] = []
    ialm_runs: list[dict[str, Any]] = []
    tm: dict[str, float] = {}
    t_s = time.monotonic()
    for c in range(3):
        if cancel_check is not None:
            cancel_check()
        Xc = np.ascontiguousarray(sketch[:, :, c])  # T x p
        run_info: dict[str, Any] = {}
        L_a, _ = rpca_ialm(Xc[anchors].T, lmbda=lmbda, max_iter=24, cancel_check=cancel_check, info=run_info)
        ialm_runs.append(run_info)
        G = (L_a.T @ L_a).astype(np.float64)
        ev, vec = np.linalg.eigh(G)
        order = np.argsort(ev)[::-1]
        ev, vec = ev[order], vec[:, order]
        k = min(B1_MAX_RANK, len(anchors), int(np.sum(ev > (ev[0] * 1e-4 + 1e-6))) or 1)
        sig = np.sqrt(np.maximum(ev[:k], 1e-8))
        U = (L_a @ (vec[:, :k] / sig)).astype(np.float32)  # p x k, orthonormal columns
        C = Xc @ U
        for _ in range(2):  # robust coefficients: ignore the sparse (reflection) part
            R = Xc - C @ U.T
            tau = 2.5 * 1.4826 * float(np.median(np.abs(R))) * lambda_scale + 1e-3
            C = (Xc - _shrink(R, tau)) @ U
        Qc, Rq = np.linalg.qr(C.astype(np.float64))
        # QR of a rank-deficient C (a static clip is rank 1) returns arbitrary unit columns for the
        # near-zero directions; keep only columns whose R diagonal is real signal.
        diag = np.abs(np.diag(Rq))[:k]
        keep_cols = np.flatnonzero(diag >= 1e-4 * max(float(diag[0]), 1e-12)) if diag.size else np.array([0])
        if keep_cols.size == 0:
            keep_cols = np.array([0])
        Q.append(np.ascontiguousarray(Qc[:, keep_cols], dtype=np.float32))
        ranks.append(int(keep_cols.size))

    tb = max(1, min(T, CHUNK_BYTES // max(1, P * 3 * 4)))

    def batches() -> Any:
        for t0 in range(0, T, tb):
            if cancel_check is not None:
                cancel_check()
            t1 = min(T, t0 + tb)
            # Raw uint8 slab: each channel task converts only its own plane, in parallel.
            yield t0, t1, stab.slab(t0, t1).reshape(t1 - t0, P, 3)

    tm["sketch_ialm_s"] = round(time.monotonic() - t_s, 2)
    t_s = time.monotonic()
    A = [np.zeros((P, Q[c].shape[1]), dtype=np.float32) for c in range(3)]
    for t0, t1, F in batches():
        def lift_c(c: int, F: np.ndarray = F, t0: int = t0, t1: int = t1) -> None:
            A[c] += F[:, :, c].astype(np.float32, order="C").T @ Q[c][t0:t1]

        numeric_map(lift_c, range(3))

    tm["lift_s"] = round(time.monotonic() - t_s, 2)
    t_s = time.monotonic()
    # The robust threshold comes from the median over several evenly spaced frames, so one atypical
    # frame (a flash, strong glare) in the middle cannot skew it for the whole clip.
    tau_frames = list(dict.fromkeys(int(i) for i in np.linspace(0, T - 1, min(T, 7), dtype=int)))
    med_by_c: list[list[float]] = [[], [], []]
    for ti in tau_frames:
        Ft = stab[ti].reshape(P, 3).astype(np.float32)
        for c in range(3):
            R = Ft[:, c] - A[c] @ Q[c][ti]
            med_by_c[c].append(float(np.median(np.abs(R))))
    tau_full = [
        2.5 * 1.4826 * float(np.median(med_by_c[c])) * lambda_scale + 0.5 for c in range(3)
    ]
    # Robust refit, banded: Huber-weighted least squares (IRLS) of every pixel's time series on the
    # temporal basis Q, started from the lifted A. A soft-threshold refit alone never moves away from
    # a contaminated start (everything beyond the threshold is declared sparse, so the fit keeps its
    # bias); the weights shrink the influence of the moving content on A itself.
    hists = [np.zeros(2048, dtype=np.int64) for _ in range(3)]  # |S| in quarter-level bins (display p99)
    hist_lock = threading.Lock()
    A2 = [np.empty_like(a) for a in A]
    Wd = stab.frame_shape[1]
    # Per pixel: the T-long work arrays plus the k x k Gram matrix (and its solve copy) of every channel.
    k_max = max(q.shape[1] for q in Q)
    rows = max(1, min(h, (CHUNK_BYTES // CPU_WORKERS) // max(1, Wd * (T * 24 + k_max * k_max * 8))))
    # Only the upper triangle of the symmetric Gram matrix is accumulated (k(k+1)/2 columns, not k*k).
    tri = [[(i, j) for i in range(Q[c].shape[1]) for j in range(i, Q[c].shape[1])] for c in range(3)]
    diag_cols = [[n for n, (i, j) in enumerate(tri[c]) if i == j] for c in range(3)]
    Q2 = [
        np.ascontiguousarray(np.stack([Q[c][:, i] * Q[c][:, j] for i, j in tri[c]], axis=1), dtype=np.float32)
        for c in range(3)
    ]

    def refit_band(y0: int) -> None:
        y1 = min(h, y0 + rows)
        p0, p1 = y0 * Wd, y1 * Wd
        stack = stab.band(y0, y1)  # (T, rows, W, 3) uint8
        for c in range(3):
            k = Q[c].shape[1]
            Fb = np.ascontiguousarray(stack[..., c].reshape(T, p1 - p0).T, dtype=np.float32)  # pixels x T
            Ab = A[c][p0:p1].copy()
            QT = np.ascontiguousarray(Q[c].T)
            R = np.empty_like(Fb)  # one pixels x T work array reused by every pass (same arithmetic, same order)
            for _ in range(B1_IRLS_ITERS):
                np.matmul(Ab, QT, out=R)
                np.subtract(Fb, R, out=R)
                np.abs(R, out=R)
                np.maximum(R, np.float32(1e-3), out=R)
                np.divide(np.float32(tau_full[c]), R, out=R)
                np.minimum(R, np.float32(1.0), out=R)
                Wt = R  # Huber weights
                G = Wt @ Q2[c]  # pixels x packed upper triangle
                reg = (1e-4 * G[:, diag_cols[c]].sum(axis=1) + 1e-6).astype(np.float32)
                np.multiply(Wt, Fb, out=Wt)  # Wt is not needed again
                rhs = Wt @ Q[c]
                Ab = _spd_solve_packed(G, reg, rhs, k)
            A2[c][p0:p1] = Ab
            S = _shrink(Fb - Ab @ Q[c].T, tau_full[c], inplace=True)
            h_c = np.bincount(np.minimum((np.abs(S) * 4.0).astype(np.int32).ravel(), 2047), minlength=2048)
            with hist_lock:
                hists[c] += h_c

    numeric_map(refit_band, range(0, h, rows))
    hist = hists[0] + hists[1] + hists[2]
    A = A2
    cum = np.cumsum(hist)
    p99 = max(float(np.searchsorted(cum, 0.99 * cum[-1])) / 4.0, 1.0)

    tm["robust_refit_s"] = round(time.monotonic() - t_s, 2)
    t_s = time.monotonic()
    # DISPLAY ONLY (b1_display): mean of the darkest 45% of low-rank values over the anchors, evaluated
    # in pixel bands straight from the factorisation (no frame reads). It is a rendering aid mixed
    # into the enhanced display frames; no analysis branch reads it.
    rpca = None
    if want_display:
        t_anchor = list(
            dict.fromkeys(int(i) for i in np.linspace(0, T - 1, min(T, B1_TRANSMISSION_ANCHORS), dtype=int))
        )
        k_keep = max(1, int(round(len(t_anchor) * 0.45)))
        rpca = np.empty((P, 3), dtype=np.float32)
        band = max(1, (CHUNK_BYTES // CPU_WORKERS) // max(1, len(t_anchor) * 4))

        def transmission_band(job: tuple[int, int]) -> None:
            c, p0 = job
            Lb = A[c][p0 : p0 + band] @ Q[c][t_anchor].T
            rpca[p0 : p0 + band, c] = np.partition(Lb, k_keep - 1, axis=1)[:, :k_keep].mean(axis=1)

        numeric_map(transmission_band, [(c, p0) for c in range(3) for p0 in range(0, P, band)])
    ialm_iters = [int(r["iterations"]) for r in ialm_runs]
    ialm_res = [r["final_residual"] for r in ialm_runs]
    return {
        "Q": Q,
        "A": A,
        "tau": tau_full,
        "p99": p99,
        "rpca_u8": None if rpca is None else np.clip(rpca.reshape(h, w, 3), 0, 255).astype(np.uint8),
        "info": {
            "method": "sketch-and-lift RPCA",
            "sketch_px": [0, 0],
            "anchors": len(anchors),
            "rank_per_channel": ranks,
            "lambda": round(lmbda, 6),
            "sparse_threshold": [round(t, 2) for t in tau_full],
            "batch_frames": tb,
            # The IALM runs on the low-resolution sketch (one run per channel, B/G/R); the lift and the
            # robust refit that follow are single passes, not iterations.
            "ialm": {
                "iterations_per_channel": ialm_iters,
                "final_residual_per_channel": [None if r is None else round(float(r), 6) for r in ialm_res],
                "tolerance": ialm_runs[0]["tolerance"],
                "max_iter": ialm_runs[0]["max_iter"],
                "converged_per_channel": [bool(r["converged"]) for r in ialm_runs],
            },
            "timing": {**tm, "transmission_s": round(time.monotonic() - t_s, 2)},
        },
    }


def run_b1_homography_rpca(
    video_path: Path,
    roi_quad: list[list[int]],
    out_dir: Path,
    params: dict[str, Any],
    start_sec: float | None = None,
    end_sec: float | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    mask_outside: bool = True,
    emit_rpca_artifacts: bool = True,
    need_rpca: bool = True,
    cancel_check: Callable[[], None] | None = None,
    planner: MemoryPlanner | None = None,
    keep_rpca_frames: bool = True,
    log: Callable[[str], None] | None = None,
    decode_report: dict[str, Any] | None = None,
    geometry: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> tuple[list[dict[str, Any]], Path, FrameStore, float, FrameStore]:
    """Returns (artifacts, keyframe_dir, rpca_frames, out_fps, stabilized_frames).

    Both frame sequences are FrameStores (list-like, RAM or disk-backed). stabilized_frames are
    the exact uint8 frames encoded to stabilized_mirror.mp4; downstream branches read them
    instead of re-decoding the lossy H.264 file. rpca_frames holds the PURE low-rank frames L_t
    (no transmission mix, no contrast enhancement; the same pixels as `b1_rpca`) and is empty unless
    need_rpca and keep_rpca_frames. The enhanced display version (`b1_display`, EXPLORATORY) is
    written as its own artifact and is never returned or consumed. `decode_report`, when given,
    receives the source decode summary (decoder, frame counts, decode_complete, missing frames,
    warning); an incomplete decode is also logged. `warnings`, when given, receives separation
    warnings (fewer than B1_MIN_SEPARATION_FRAMES frames)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    kf_dir = out_dir / "keyframes"
    kf_dir.mkdir(exist_ok=True)
    say = log or (lambda m: logger.info("%s", m))
    planner = planner or MemoryPlanner(out_dir / "_scratch", say)

    raw_b1_frames = int(params.get("b1_frames", 0))
    max_frames = MAX_ANALYSIS_FRAMES if raw_b1_frames <= 0 else max(1, min(MAX_ANALYSIS_FRAMES, raw_b1_frames))
    frame_step = max(1, min(30, int(params.get("frame_step", 1))))
    sampling_mode = str(params.get("sampling_mode", "step"))
    adjust_fps = bool(params.get("adjust_fps", True))
    clahe_clip = max(0.5, min(10.0, float(params.get("b1_clahe", 3.2))))
    lambda_scale = max(0.1, min(5.0, float(params.get("b1_lambda", 1.0))))
    subpixel = bool(params.get("b1_subpixel", True))
    rect_caps = _analysis_caps(params)

    _, est_w, est_h, est_n = estimate_decode_bytes(
        video_path, max_frames, frame_step, start_frame, end_frame, start_sec, end_sec
    )
    if est_n:
        rw0, rh0 = compute_rectified_size(clamp_quad_to_frame(roi_quad, est_w, est_h), *rect_caps)
        need = estimate_b1_bytes(est_w, est_h, rw0, rh0, est_n, need_rpca)
        ram_gate(
            need,
            f"B1 streaming processing of {est_n} frames ({est_w}x{est_h} -> ROI {rw0}x{rh0})",
            "Close other apps, choose a lower Analysis Resolution, or raise Frame Step.",
        )
        say(
            f"B1 memory plan: {est_n} frames streamed through a {PREFETCH_DEPTH}-frame prefetch queue; "
            f"ROI {rw0}x{rh0}; projected working set ~{need / 1024**2:.0f} MB "
            "(does not grow with clip length; frame stores planned below)."
        )

    t_phase = time.monotonic()
    req_anchor = params.get("b1_anchor")
    if est_w and est_h:
        anchor = b1_resolve_anchor(req_anchor, roi_quad, est_w, est_h)
    else:  # frame size unknown before decoding: only an explicit choice can be honoured
        anchor = str(req_anchor) if str(req_anchor) in B1_ANCHORS else "interior"
    aligner = _B1Aligner(
        roi_quad, rect_caps, mask_outside, subpixel, need_rpca, need_rpca and emit_rpca_artifacts,
        planner, out_dir, est_n or 1, cancel_check, anchor=anchor,
    )
    sink = PrefetchSink(aligner)
    try:
        try:
            _, meta = decode_media_frames(
                video_path,
                max_frames=max_frames,
                start_sec=start_sec,
                end_sec=end_sec,
                start_frame=start_frame,
                end_frame=end_frame,
                frame_step=frame_step,
                sampling_mode=sampling_mode,
                adjust_fps=adjust_fps,
                source_fps=_param_float_or_none(params.get("source_fps")),
                source_fps_origin=str(params.get("source_fps_origin") or "user"),
                sink=sink,
            )
        finally:
            sink.close()
        if aligner.count == 0:
            raise RuntimeError("No frames decoded for B1 branch.")
        out_fps = float(meta.get("output_fps", meta.get("fps", 15.0)))
        summary = _source_decode_summary(meta)
        summary["stream"] = _ffprobe_stream_facts(video_path)
        if decode_report is not None:
            decode_report.update(summary)
        if not summary["decode_complete"]:
            say(f"WARNING: {summary['decode_warning']}")
        stab = aligner.finish()
    except BaseException:
        aligner.abort()
        raise
    if geometry is not None:  # rectified -> source pixels (reference frame), for B9's source_xy
        geometry["rect_to_source"] = np.linalg.inv(aligner.H_init)
    T_n = len(stab)
    timings = {"decode_align_encode_s": round(time.monotonic() - t_phase, 1)}
    t_phase = time.monotonic()
    rect_w, rect_h = aligner.rect
    align_metrics: dict[str, Any] = {
        "frames": T_n,
        "rectified_size": [rect_w, rect_h],
        "orb_registered_frames": aligner.orb_ok,
        "anchor": aligner.anchor,
        "anchor_fallback": aligner.anchor_fallback,
        "subpixel_refined_frames": aligner.ecc_ok,
        "mean_subpixel_correction_px": round(aligner.ecc_corr_px / max(1, aligner.ecc_ok), 3),
        "frame_store": stab.backend,
        "registration_fraction": round(aligner.orb_ok / max(1, T_n - 1), 4),
        "unregistered_frame_count": len(aligner.orb_failed),
        "unregistered_frame_indices": aligner.orb_failed[:500],
        "unregistered_displaced_count": len(aligner.orb_failed_moved),
        "unregistered_displaced_indices": aligner.orb_failed_moved[:500],
    }
    reg_warning: str | None = None
    if T_n > 1 and len(aligner.orb_failed_moved) > (1.0 - B1_REG_WARN_FRACTION) * (T_n - 1):
        reg_warning = (
            f"B1 could not register {len(aligner.orb_failed)} of {T_n - 1} frames to the reference (ORB found too few "
            f"consistent matches), and {len(aligner.orb_failed_moved)} of them are displaced from it. They were used as "
            "they are, with no alignment, in the mean, median and RPCA outputs, so those outputs are smeared or ghosted "
            "and must not be read as evidence. B1 aligns on one plane: a moving camera in a scene with depth cannot be "
            "stabilised this way."
        )
        align_metrics["registration_warning"] = reg_warning
        say(f"WARNING: {reg_warning}")
        if warnings is not None:
            warnings.append(reg_warning)
    say(
        f"B1 aligned {T_n} frames into a {rect_w}x{rect_h} ROI: ORB registered {aligner.orb_ok}/{max(0, T_n - 1)}, "
        + (
            f"ECC sub-pixel refinement accepted for {aligner.ecc_ok} (mean correction "
            f"{align_metrics['mean_subpixel_correction_px']:.2f} px)."
            if aligner.subpixel else "sub-pixel refinement off."
        )
        + f" Anchor: {aligner.anchor}."
    )

    return _b1_separate_and_write(
        out_dir, kf_dir, aligner, stab, align_metrics, out_fps, timings, t_phase=t_phase,
        clahe_clip=clahe_clip, lambda_scale=lambda_scale, emit_rpca_artifacts=emit_rpca_artifacts, need_rpca=need_rpca,
        keep_rpca_frames=keep_rpca_frames, planner=planner, cancel_check=cancel_check, say=say, warnings=warnings,
    )


def _b1_separate_and_write(
    out_dir: Path, kf_dir: Path, aligner: _B1Aligner, stab: FrameStore, align_metrics: dict[str, Any],
    out_fps: float, timings: dict[str, float], *, t_phase: float, clahe_clip: float, lambda_scale: float,
    emit_rpca_artifacts: bool, need_rpca: bool, keep_rpca_frames: bool, planner: MemoryPlanner,
    cancel_check: Callable[[], None] | None, say: Callable[[str], None], warnings: list[str] | None,
) -> tuple[list[dict[str, Any]], Path, FrameStore, float, FrameStore]:
    """B1 after alignment: the median, the low-rank / sparse model and the output videos and keyframes."""
    T_n = len(stab)
    rect_w, rect_h = aligner.rect
    stab_vid = out_dir / "stabilized_mirror.mp4"
    artifacts: list[dict[str, Any]] = []
    raw_ref_path = out_dir / "raw_reference.png"
    cv2.imwrite(str(raw_ref_path), stab[0])
    artifacts.append(
        {
            "id": "raw_baseline",
            "branch": "SOURCE",
            "tier": "FORENSIC",
            "title": "Raw Rectified Window Clip",
            "path": raw_ref_path,
            "video_path": stab_vid,
            "metrics": {"alignment": align_metrics},
        }
    )

    if not need_rpca:
        cv2.imwrite(str(kf_dir / "kf_00_rpca_lowrank.png"), stab[T_n // 2])
        return artifacts, kf_dir, FrameStore(frames=[]), out_fps, stab

    sep_warning: str | None = None
    if T_n < B1_MIN_SEPARATION_FRAMES:
        sep_warning = (
            f"B1 has only {T_n} frame(s) (fewer than {B1_MIN_SEPARATION_FRAMES}): the low-rank / sparse "
            "separation is not meaningful. A short clip cannot distinguish a static scene from a "
            "slowly changing one, so b1_rpca and b1_sparse must not be read as separated layers."
        )
        say(f"WARNING: {sep_warning}")
        if warnings is not None:
            warnings.append(sep_warning)

    median_img = None
    if emit_rpca_artifacts or T_n < 3:
        t_med = time.monotonic()
        median_img = np.clip(_temporal_median_banded(stab), 0, 255).astype(np.uint8)
        timings["median_s"] = round(time.monotonic() - t_med, 1)

    model: dict[str, Any] | None = None
    if T_n >= 3:
        model = sketch_lift_rpca(
            stab, aligner.sketch, lambda_scale, cancel_check, want_display=emit_rpca_artifacts  # type: ignore[arg-type]
        )
        sw, sh = aligner.sketch_size
        model["info"]["sketch_px"] = [sw, sh]
        rpca_u8 = model["rpca_u8"]
        say(
            f"B1 RPCA: sketch {sw}x{sh} over {model['info']['anchors']} anchor frames, rank "
            f"{'/'.join(str(k) for k in model['info']['rank_per_channel'])} (B/G/R), lifted to "
            f"{rect_w}x{rect_h} in batches of {model['info']['batch_frames']} frames."
        )
    else:
        rpca_u8 = median_img  # type: ignore[assignment]
    aligner.sketch = None  # free the sketch before the output pass
    timings["median_rpca_s"] = round(time.monotonic() - t_phase, 1)
    t_phase = time.monotonic()

    # b1_display only: 0.55 * (darkest-45% mean) + 0.45 * L, then CLAHE on lightness.
    rpca_part = (0.55 * rpca_u8.astype(np.float32)).reshape(-1, 3) if emit_rpca_artifacts else None  # type: ignore[union-attr]
    rpca_out = StreamedOutput(
        out_dir / "rpca_lowrank.mp4" if emit_rpca_artifacts else None,
        out_fps,
        T_n,
        store=planner.new_store("rpca", T_n, rect_h, rect_w) if keep_rpca_frames else None,
    )
    display_out = StreamedOutput(out_dir / "rpca_display_enhanced.mp4", out_fps, T_n) if emit_rpca_artifacts else None
    sparse_out = (
        StreamedOutput(out_dir / "rpca_reflection_residual.mp4", out_fps, T_n) if emit_rpca_artifacts else None
    )
    P = rect_w * rect_h
    tls = threading.local()

    def render(t: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        """(pure low-rank frame L_t, enhanced display frame or None, sparse residual or None), straight
        from the factorised model. L_t is only rounded to uint8: nothing is mixed in or stretched."""
        if not hasattr(tls, "clahe"):
            tls.clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
        # In-place arithmetic keeps each task at ~3 float frames.
        F = stab[t].reshape(P, 3).astype(np.float32)
        if model is not None:
            Lt = np.empty((P, 3), dtype=np.float32)
            for c in range(3):
                Lt[:, c] = model["A"][c] @ model["Q"][c][t]
        else:
            Lt = F.copy()
        lifted = None
        if display_out is not None:
            blend = Lt * np.float32(0.45)
            blend += rpca_part
            np.clip(blend, 0, 255, out=blend)
            f_lab = cv2.cvtColor(blend.astype(np.uint8).reshape(rect_h, rect_w, 3), cv2.COLOR_BGR2LAB)
            del blend
            f_lab[:, :, 0] = tls.clahe.apply(f_lab[:, :, 0])
            lifted = cv2.cvtColor(f_lab, cv2.COLOR_LAB2BGR)
        vis = None
        if sparse_out is not None:
            if model is not None:
                F -= Lt  # residual
                for c in range(3):
                    F[:, c] = _shrink(F[:, c], model["tau"][c])
                np.abs(F, out=F)
                F *= np.float32(255.0 / model["p99"])
                np.clip(F, 0, 255, out=F)
                vis = F.astype(np.uint8).reshape(rect_h, rect_w, 3)
            else:
                vis = np.zeros((rect_h, rect_w, 3), dtype=np.uint8)
        Lt += np.float32(0.5)  # round to nearest
        np.clip(Lt, 0, 255, out=Lt)
        return Lt.astype(np.uint8).reshape(rect_h, rect_w, 3), lifted, vis

    def emit(res: tuple[np.ndarray, np.ndarray | None, np.ndarray | None]) -> None:
        rpca_out.add(res[0])
        if display_out is not None:
            display_out.add(res[1])  # type: ignore[arg-type]
        if sparse_out is not None:
            sparse_out.add(res[2])  # type: ignore[arg-type]

    out_pool = OrderedPool()
    try:
        for t in range(T_n):
            if cancel_check is not None:
                cancel_check()
            for res in out_pool.submit(render, t):
                emit(res)
        for res in out_pool.drain():
            emit(res)
        rpca_vid, rpca_low, rpca_store = rpca_out.finish()
        display_vid, display_mid, _ = display_out.finish() if display_out is not None else (None, None, None)
        sparse_vid, sparse_mid, _ = sparse_out.finish() if sparse_out is not None else (None, None, None)
    except BaseException:
        rpca_out.abort()
        if display_out is not None:
            display_out.abort()
        if sparse_out is not None:
            sparse_out.abort()
        raise
    finally:
        out_pool.shutdown()

    timings["output_videos_s"] = round(time.monotonic() - t_phase, 1)
    say(
        f"B1 timing: decode+align+encode {timings['decode_align_encode_s']} s, median+RPCA "
        f"{timings['median_rpca_s']} s, output videos {timings['output_videos_s']} s."
    )
    # kf_00 is what B3 and B5 take as their still: the pure low-rank frame, not the display version.
    cv2.imwrite(str(kf_dir / "kf_00_rpca_lowrank.png"), rpca_low)
    for rank, (_, fi) in enumerate(sorted(aligner.sharpness, reverse=True)[:4], start=1):
        cv2.imwrite(str(kf_dir / f"kf_{rank:02d}_frame{fi:04d}.png"), stab[fi])

    rpca_low_path = out_dir / "rpca_lowrank.png"
    cv2.imwrite(str(rpca_low_path), rpca_low)
    artifacts.extend(_b1_rpca_artifacts(
        out_dir, aligner, T_n, model, align_metrics, timings, sep_warning, clahe_clip, median_img,
        {"b1_rpca": (rpca_low, rpca_vid), "b1_sparse": (sparse_mid, sparse_vid),
         "b1_display": (display_mid, display_vid)},
        emit_rpca_artifacts=emit_rpca_artifacts,
    ))

    return artifacts, kf_dir, rpca_store if rpca_store is not None else FrameStore(frames=[]), out_fps, stab


def _b1_rpca_artifacts(
    out_dir: Path, aligner: _B1Aligner, T_n: int, model: dict[str, Any] | None, align_metrics: dict[str, Any],
    timings: dict[str, float], sep_warning: str | None, clahe_clip: float, median_img: np.ndarray | None,
    videos: dict[str, tuple[Any, Path | None]], *, emit_rpca_artifacts: bool,
) -> list[dict[str, Any]]:
    """B1's still images and their manifest metrics. `videos` maps an artifact id to (still image, video path)."""
    artifacts: list[dict[str, Any]] = []
    rpca_low, rpca_vid = videos["b1_rpca"]
    sparse_mid, sparse_vid = videos["b1_sparse"]
    display_mid, display_vid = videos["b1_display"]
    ialm = model["info"]["ialm"] if model is not None else None
    rpca_metrics = {
        "alignment": align_metrics,
        "rpca": model["info"] if model is not None else {"method": "median (fewer than 3 frames)"},
        "timing": timings,
        # Gray level that maps to 255 in the sparse-residual video (99th percentile of |S|).
        "residual_scale": round(float(model["p99"]), 3) if model is not None else None,
        # Convergence of the IALM solve on the low-resolution sketch (worst channel). The full-resolution
        # lift and robust refit are single passes and have no convergence criterion.
        "iterations": max(ialm["iterations_per_channel"]) if ialm else 0,
        "converged": all(ialm["converged_per_channel"]) if ialm else False,
        "final_residual": (
            max(r for r in ialm["final_residual_per_channel"] if r is not None) if ialm and any(
                r is not None for r in ialm["final_residual_per_channel"]) else None
        ),
        "tolerance": ialm["tolerance"] if ialm else None,
        "max_iter": ialm["max_iter"] if ialm else None,
        "low_rank_frame": "pure L_t = A Q_t: no transmission mix, no CLAHE or contrast stretch",
        "residual_label": B1_RESIDUAL_LABEL,
        "separation_meaningful": sep_warning is None and model is not None,
    }
    if sep_warning is not None:
        rpca_metrics["warning"] = sep_warning
    display_metrics = {
        "enhancement": (
            "EXPLORATORY display enhancement of the low-rank frame: 0.45*L + 0.55*mean of the darkest 45% of "
            f"L over the anchor frames, then CLAHE on lightness (clip {clahe_clip}). Contrast and colour are "
            "altered; not evidence of separation."
        ),
        "consumed_by": "no analysis branch",
        "alignment": align_metrics,
    }

    if emit_rpca_artifacts:
        mean_img = np.clip(aligner.sum / T_n, 0, 255).astype(np.uint8)
        var_map = np.maximum(aligner.sumsq / T_n - (aligner.sum / T_n) ** 2, 0.0).mean(axis=2).astype(np.float32)
        aligner.sum = aligner.sumsq = None  # type: ignore[assignment]
        var_norm = cv2.normalize(var_map, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
        var_heat = cv2.applyColorMap(var_norm, cv2.COLORMAP_INFERNO)
        for art_id, fname, arr, title, vid_path, tier in [
            ("b1_mean", "temporal_mean.png", mean_img, "B1 · Temporal Mean Stack (float64 accumulation)", None, "FORENSIC"),
            ("b1_median", "temporal_median.png", median_img, "B1 · Exact Temporal Median Stack", None, "FORENSIC"),
            ("b1_rpca", "rpca_lowrank.png", rpca_low, "B1 · RPCA Low-Rank Frame L (Video, no enhancement)", rpca_vid, "FORENSIC"),
            ("b1_sparse", "rpca_sparse_residual.png", sparse_mid, f"B1 · {B1_RESIDUAL_LABEL} (Video)", sparse_vid, "FORENSIC"),
            ("b1_display", "rpca_display_enhanced.png", display_mid, "B1 · Enhanced display [EXPLORATORY enhancement, not separation] (Video)", display_vid, "EXPLORATORY"),
            ("b1_var", "residual_variance_heatmap.png", var_heat, "B1 · Temporal Reflection Variance Heatmap", None, "FORENSIC"),
        ]:
            p = out_dir / fname
            cv2.imwrite(str(p), arr)
            item: dict[str, Any] = {
                "id": art_id,
                "branch": "B1_HOMOGRAPHY_RPCA",
                "tier": tier,
                "title": title,
                "path": p,
            }
            if art_id in ("b1_rpca", "b1_sparse"):
                item["metrics"] = rpca_metrics
            elif art_id == "b1_display":
                item["metrics"] = display_metrics
            if vid_path is not None:
                item["video_path"] = vid_path
            artifacts.append(item)

    return artifacts


# ==============================================================================
# Branch B2: Dense Optical Flow & Parallax Shear Divergence
# ==============================================================================
def _read_all_frames(vid_path: Path) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(vid_path))
    out: list[np.ndarray] = []
    while True:
        ok, f = cap.read()
        if not ok or f is None:
            break
        out.append(f)
    cap.release()
    return out


def flow_strain_magnitude(flow: np.ndarray) -> np.ndarray:
    """Frobenius norm of the flow's Jacobian: sqrt((du/dx)^2 + (dv/dy)^2 + (du/dy)^2 + (dv/dx)^2).
    The cross terms matter: horizontal parallax changing across a horizontal boundary is pure du/dy shear,
    which hypot(du/dx, dv/dy) does not see at all."""
    u, v = flow[:, :, 0], flow[:, :, 1]
    du_dx = cv2.Sobel(u, cv2.CV_32F, 1, 0, ksize=3)
    du_dy = cv2.Sobel(u, cv2.CV_32F, 0, 1, ksize=3)
    dv_dx = cv2.Sobel(v, cv2.CV_32F, 1, 0, ksize=3)
    dv_dy = cv2.Sobel(v, cv2.CV_32F, 0, 1, ksize=3)
    return np.sqrt(du_dx * du_dx + dv_dy * dv_dy + du_dy * du_dy + dv_dx * dv_dx)


# B2 divergence map display. Synthetic calibration (240x320, Farneback on stabilised frames): a static clip with sensor
# noise sigma 6 gives p99 0.63 and p99/mean 1.5; a clip with a moving patch gives p99 0.9 to 1.0 (threshold 0.7 sits between) and p99/mean 2 to 8.
B2_DIV_FULL_SCALE = 1.5
B2_LOW_SIGNAL_P99 = 0.7
B2_LOW_SIGNAL_CONTRAST = 1.8


# ---- B2 two-plane motion segmentation (sequential RANSAC over homographies of the flow field) ----
# The browser engine has the same algorithm (segmentPlanes in CV_WORKER_SOURCE): same grid, same seeded sampler, same
# normalised DLT, same thresholds. The flow fields themselves differ per engine, so the masks do too.
PLANE_GRID_MAX = 480  # the flow is sampled on a grid of at most this many px on the long side
PLANE_MAX_POINTS = 3000  # RANSAC works on a deterministic subset of the grid
PLANE_ITERS = 120
PLANE_MIN_FRAC = 0.10  # a plane needs this share of the points
PLANE_SEP_FACTOR = 2.0  # two planes must differ by at least this many thresholds, on average
PLANE_THRESH_MIN, PLANE_THRESH_MAX, PLANE_THRESH_DEFAULT = 0.25, 4.0, 1.0
PLANE_BORDER = 4  # the flow is not defined this close to the frame edge


class _Mulberry32:
    """The same 32-bit generator as the browser engine (mulberry32), so both draw the same samples from a seed."""

    M = 0xFFFFFFFF

    def __init__(self, seed: int) -> None:
        self.a = seed & self.M

    def next(self) -> float:
        M = self.M
        self.a = (self.a + 0x6D2B79F5) & M
        t = self.a
        t = ((t ^ (t >> 15)) * (t | 1)) & M
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & M)) & M
        return ((t ^ (t >> 14)) & M) / 4294967296.0


def _plane_h_from_points(P: np.ndarray, Q: np.ndarray) -> np.ndarray | None:
    """Homography Q ~ H P by the normalised direct linear transform, least squares over all given points
    (exact for four). None when the points are degenerate."""
    k = len(P)
    if k < 4:
        return None

    def norm_t(X: np.ndarray) -> np.ndarray:
        c = X.mean(axis=0)
        d = float(np.mean(np.hypot(X[:, 0] - c[0], X[:, 1] - c[1])))
        sc = math.sqrt(2.0) / max(d, 1e-9)
        return np.array([[sc, 0.0, -sc * c[0]], [0.0, sc, -sc * c[1]], [0.0, 0.0, 1.0]])

    Tp, Tq = norm_t(P), norm_t(Q)
    Pn = (P - np.array([-Tp[0, 2] / Tp[0, 0], -Tp[1, 2] / Tp[1, 1]])) * Tp[0, 0]
    Qn = (Q - np.array([-Tq[0, 2] / Tq[0, 0], -Tq[1, 2] / Tq[1, 1]])) * Tq[0, 0]
    x, y, u, v = Pn[:, 0], Pn[:, 1], Qn[:, 0], Qn[:, 1]
    z, o = np.zeros(k), np.ones(k)
    A = np.concatenate([np.stack([x, y, o, z, z, z, -u * x, -u * y], axis=1), np.stack([z, z, z, x, y, o, -v * x, -v * y], axis=1)])
    b = np.concatenate([u, v])
    try:
        h = np.linalg.solve(A.T @ A, A.T @ b)
    except np.linalg.LinAlgError:
        return None
    if not np.all(np.isfinite(h)):
        return None
    Hn = np.array([[h[0], h[1], h[2]], [h[3], h[4], h[5]], [h[6], h[7], 1.0]])
    H = np.linalg.inv(Tq) @ Hn @ Tp
    if abs(H[2, 2]) < 1e-12:
        return None
    return H / H[2, 2]


def _plane_apply(H: np.ndarray, X: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    w = H[2, 0] * X + H[2, 1] * Y + H[2, 2]
    w = np.where(np.abs(w) < 1e-9, 1e-9, w)
    return (H[0, 0] * X + H[0, 1] * Y + H[0, 2]) / w, (H[1, 0] * X + H[1, 1] * Y + H[1, 2]) / w


def _plane_ransac(P: np.ndarray, Q: np.ndarray, thresh: float, rng: _Mulberry32) -> tuple[np.ndarray, np.ndarray] | None:
    n = len(P)
    if n < 8:
        return None

    def residual(H: np.ndarray) -> np.ndarray:
        px, py = _plane_apply(H, P[:, 0], P[:, 1])
        return np.hypot(px - Q[:, 0], py - Q[:, 1])

    def cost(res: np.ndarray) -> float:  # truncated quadratic (MSAC): a model that merely threads between two clusters loses
        return float(np.minimum(res * res, thresh * thresh).sum())

    best_H, best_mask, best_n, best_cost = None, None, 0, math.inf
    for _ in range(PLANE_ITERS):
        pick: list[int] = []
        guard = 0
        while len(pick) < 4 and guard < 64:
            guard += 1
            i = min(n - 1, int(rng.next() * n))
            if i not in pick:
                pick.append(i)
        if len(pick) < 4:
            continue
        H = _plane_h_from_points(P[pick], Q[pick])
        if H is None:
            continue
        res = residual(H)
        c = cost(res)
        if c < best_cost:
            mask = res < thresh
            best_H, best_mask, best_n, best_cost = H, mask, int(mask.sum()), c
    if best_H is None or best_mask is None or best_n < 4:
        return None
    for _ in range(2):  # refit on the inliers, keep the refit only if its cost does not rise
        H = _plane_h_from_points(P[best_mask], Q[best_mask])
        if H is None:
            break
        res = residual(H)
        c = cost(res)
        if c > best_cost:
            break
        best_H, best_mask, best_n, best_cost = H, res < thresh, int((res < thresh).sum()), c
    return best_H, best_mask


def segment_planes(flow: np.ndarray, thresh: float, seed: int) -> dict[str, Any]:
    """Two competing homographies fitted to a dense flow field by sequential RANSAC.

    The flow is sampled on a coarse grid; plane 1 is the dominant motion, plane 2 is fitted to what plane 1 does not
    explain. Returns the soft inlier maps on that grid (exp(-r^2 / 2 sigma^2), sigma = thresh / 2, in 0..1) and the
    statistics. Plane 1 is simply the larger one: which plane is the glass is for the examiner to judge."""
    h, w = flow.shape[:2]
    d = max(1, math.ceil(max(w, h) / PLANE_GRID_MAX))
    xs = np.arange(PLANE_BORDER, w - PLANE_BORDER, d)
    ys = np.arange(PLANE_BORDER, h - PLANE_BORDER, d)
    out: dict[str, Any] = {"step": d, "xs": xs, "ys": ys, "p1": None, "p2": None, "H1": None, "H2": None}
    if len(xs) < 3 or len(ys) < 3:
        out.update(points=0, frac1=0.0, frac2=0.0, separation_px=0.0, two_planes=False)
        return out
    gx, gy = np.meshgrid(xs, ys)
    u = flow[gy, gx, 0].astype(np.float64)
    v = flow[gy, gx, 1].astype(np.float64)
    GX, GY = gx.astype(np.float64), gy.astype(np.float64)
    n_all = GX.size
    r = max(1, math.ceil(math.sqrt(n_all / PLANE_MAX_POINTS)))
    sub = np.zeros(GX.shape, dtype=bool)
    sub[::r, ::r] = True
    Px, Py = GX[sub], GY[sub]
    P = np.stack([Px, Py], axis=1)
    Q = np.stack([Px + u[sub], Py + v[sub]], axis=1)
    N = len(P)
    rng = _Mulberry32(seed)
    first = _plane_ransac(P, Q, thresh, rng)
    H1 = H2 = None
    frac1 = frac2 = 0.0
    sep = 0.0
    if first is not None and first[1].sum() >= PLANE_MIN_FRAC * N:
        H1, m1 = first
        frac1 = float(m1.sum()) / N
        rest = ~m1
        if rest.sum() >= max(8, PLANE_MIN_FRAC * N):
            second = _plane_ransac(P[rest], Q[rest], thresh, rng)
            if second is not None and second[1].sum() >= PLANE_MIN_FRAC * N:
                H2 = second[0]
                frac2 = float(second[1].sum()) / N
        if H2 is not None:
            a = _plane_apply(H1, Px, Py)
            b = _plane_apply(H2, Px, Py)
            sep = float(np.mean(np.hypot(a[0] - b[0], a[1] - b[1])))
            if sep < PLANE_SEP_FACTOR * thresh:
                H2, frac2 = None, 0.0  # the two fits predict the same motion: one plane
    two = H2 is not None
    sigma2 = 2.0 * (thresh / 2.0) ** 2
    tx, ty = GX + u, GY + v

    def prob(H: np.ndarray | None) -> np.ndarray:
        if H is None:
            return np.zeros(GX.shape, dtype=np.float32)
        px, py = _plane_apply(H, GX, GY)
        return np.exp(-((px - tx) ** 2 + (py - ty) ** 2) / sigma2).astype(np.float32)

    out.update(p1=prob(H1), p2=prob(H2), H1=H1, H2=H2, points=N, frac1=frac1, frac2=frac2,
               separation_px=sep, two_planes=two)
    return out


def _plane_frame(seg: dict[str, Any], w: int, h: int) -> np.ndarray:
    """BGR frame of one pair: blue = plane 1 probability, red = plane 2 probability (both = purple, neither = black),
    each grid sample replicated over its step x step block."""
    d = seg["step"]
    img = np.zeros((h, w, 3), dtype=np.uint8)
    if seg["p1"] is None:
        return img
    gh, gw = seg["p1"].shape
    small = np.zeros((gh, gw, 3), dtype=np.uint8)
    small[:, :, 0] = np.floor(seg["p1"] * 255.0 + 0.5).astype(np.uint8)
    small[:, :, 2] = np.floor(seg["p2"] * 255.0 + 0.5).astype(np.uint8)
    big = np.repeat(np.repeat(small, d, axis=0), d, axis=1)
    y0, x0 = int(seg["ys"][0]), int(seg["xs"][0])
    hh, ww = min(h - y0, big.shape[0]), min(w - x0, big.shape[1])
    img[y0:y0 + hh, x0:x0 + ww] = big[:hh, :ww]
    return img


def run_b2_optical_flow(
    stabilized: Any,
    out_dir: Path,
    hw: dict[str, Any],
    params: dict[str, Any],
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = _as_frames(stabilized)
    if len(frames) < 2:
        return []

    gain = max(0.1, min(6.0, float(params.get("b2_gain", 1.8))))
    want_planes = bool(params.get("b2_planes", False))
    try:
        plane_thresh = float(params.get("b2_plane_thresh", PLANE_THRESH_DEFAULT))
    except (TypeError, ValueError):
        plane_thresh = PLANE_THRESH_DEFAULT
    if not math.isfinite(plane_thresh):
        plane_thresh = PLANE_THRESH_DEFAULT
    plane_thresh = max(PLANE_THRESH_MIN, min(PLANE_THRESH_MAX, plane_thresh))
    h, w = frames[0].shape[:2]
    use_raft = False
    models: dict[str, Any] = {}  # released when B2 is done (see _ModelRelease)
    raft_note: list[str] = []

    if hw.get("cuda_available") and importlib.util.find_spec("torchvision") is not None:
        try:
            import torch
            from torchvision.models.optical_flow import Raft_Small_Weights, raft_small

            weights = Raft_Small_Weights.DEFAULT
            models["raft"] = raft_small(weights=weights).cuda().eval()
            use_raft = True
        except Exception as exc:
            logger.info("RAFT unavailable (%s); using Farneback dense optical flow.", exc)

    div_accum = np.zeros((h, w), dtype=np.float32)
    last_vis: np.ndarray | None = None
    def pair_flow(idx: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, Any]:
        """Flow from frame idx-1 to idx -> (magnitude, angle, divergence contribution, plane segmentation or None)."""
        flow = None
        if models.get("raft") is not None:
            import torch
            import torch.nn.functional as F

            def to_raft(bgr: np.ndarray) -> torch.Tensor:
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 127.5 - 1.0
                t = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).cuda()
                ph = (8 - t.shape[2] % 8) % 8
                pw = (8 - t.shape[3] % 8) % 8
                if ph or pw:
                    t = F.pad(t, (0, pw, 0, ph), mode="reflect")
                return t

            try:
                with torch.inference_mode():
                    flow_t = models["raft"](to_raft(frames[idx - 1]), to_raft(frames[idx]))[-1][0, :, :h, :w]
                    flow = flow_t.permute(1, 2, 0).cpu().numpy().astype(np.float32)
            except RuntimeError as exc:  # torch.cuda.OutOfMemoryError is a RuntimeError
                if "out of memory" not in str(exc).lower():
                    raise
                models.clear()
                gc.collect()
                torch.cuda.empty_cache()
                raft_note.append(f"RAFT ran out of GPU memory at pair {idx}; the rest used Farneback")
                logger.warning("%s", raft_note[-1])
        if flow is None:
            flow = cv2.calcOpticalFlowFarneback(
                cv2.cvtColor(frames[idx - 1], cv2.COLOR_BGR2GRAY), cv2.cvtColor(frames[idx], cv2.COLOR_BGR2GRAY),
                None, pyr_scale=0.5, levels=3, winsize=15, iterations=3, poly_n=5, poly_sigma=1.2, flags=0,
            )
        mag, ang = cv2.cartToPolar(flow[:, :, 0], flow[:, :, 1])
        plane = None
        if want_planes:
            seg = segment_planes(flow, plane_thresh, 1000 + idx)
            plane = (_plane_frame(seg, w, h), {k: seg[k] for k in ("points", "frac1", "frac2", "separation_px", "two_planes", "H1", "H2")})
        return mag, ang, flow_strain_magnitude(flow) + 0.25 * mag, plane

    n_pairs = len(frames) - 1
    # Farneback pairs are independent: compute them on the frame pool. RAFT stays sequential
    # (one GPU model). The display scale (EMA) and accumulation remain in order below.
    results = (
        (pair_flow(i + 1) for i in range(n_pairs))
        if use_raft
        else parallel_frames(lambda i: pair_flow(i + 1), n_pairs, cancel_check)
    )
    plane_out_cm: Any = (
        StreamedOutput(out_dir / "depth_plane_mask.mp4", fps, total=len(frames)) if want_planes else contextlib.nullcontext()
    )
    plane_stats: list[dict[str, Any]] = []
    plane_acc = np.zeros((h, w, 3), dtype=np.float64) if want_planes else None
    plane_last: np.ndarray | None = None
    plane_vid: Path | None = None
    with StreamedOutput(out_dir / "optical_flow_h264.mp4", fps, total=len(frames)) as flow_out, plane_out_cm as plane_out, _ModelRelease(models):
        mag_scale: float | None = None
        for mag, ang, div_c, plane in results:
            if cancel_check is not None:
                cancel_check()
            if plane is not None and plane_out is not None and plane_acc is not None:
                plane_out.add(plane[0])
                plane_acc += plane[0]
                plane_last = plane[0]
                plane_stats.append(plane[1])
            # Temporally smoothed robust scale (EMA of the 99th percentile) instead of per-frame
            # min-max: brightness then reflects real motion strength and the video does not flicker.
            p99 = max(float(np.percentile(mag, 99)), 1e-3)
            mag_scale = p99 if mag_scale is None else 0.8 * mag_scale + 0.2 * p99
            hsv = np.zeros((h, w, 3), dtype=np.uint8)
            hsv[:, :, 0] = (ang * 180.0 / np.pi / 2.0).astype(np.uint8)
            hsv[:, :, 1] = 255
            hsv[:, :, 2] = np.clip(mag / mag_scale * 255.0 * gain * 0.6, 0, 255).astype(np.uint8)
            last_vis = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
            flow_out.add(last_vis)
            div_accum += div_c

        if last_vis is not None:
            flow_out.add(last_vis)  # keep the input frame count
        h264_flow_vid, _, _ = flow_out.finish()
        if plane_out is not None:
            if plane_last is not None:
                plane_out.add(plane_last)  # keep the input frame count
            plane_vid, _, _ = plane_out.finish()

    # Fixed physical scale (strain units of the flow Jacobian), not min-max: a clip with no motion must look dark,
    # not be stretched to full range. Calibrated on synthetic clips only (see B2_DIV_FULL_SCALE).
    div_mean = div_accum / max(len(frames) - 1, 1)
    div_u8 = np.clip(div_mean / B2_DIV_FULL_SCALE * 255.0 * (gain / 1.8), 0, 255).astype(np.uint8)
    div_p99, div_avg, div_max = float(np.percentile(div_mean, 99)), float(div_mean.mean()), float(div_mean.max())
    div_contrast = div_p99 / max(div_avg, 1e-6)
    low_signal = div_p99 < B2_LOW_SIGNAL_P99 or div_contrast < B2_LOW_SIGNAL_CONTRAST
    div_img = cv2.applyColorMap(div_u8, cv2.COLORMAP_TURBO)
    if low_signal:
        cv2.putText(div_img, "LOW CONTRAST: motion not clearly above noise", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 3, cv2.LINE_AA)
        cv2.putText(div_img, "LOW CONTRAST: motion not clearly above noise", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1, cv2.LINE_AA)
    div_path = out_dir / "parallax_divergence_map.png"
    cv2.imwrite(str(div_path), div_img)

    solver_tag = "RAFT-GPU" if use_raft and not raft_note else ("RAFT-GPU/Farneback (GPU out of memory)" if use_raft else "Farneback")

    items: list[dict[str, Any]] = [
        {
            "id": "b2_flow",
            "branch": "B2_OPTICAL_FLOW",
            "tier": "FORENSIC",
            "title": f"B2 · Optical Flow & Parallax Divergence ({solver_tag})",
            "path": div_path,
            "video_path": h264_flow_vid,
            "metrics": {
                "divergence_mean": round(div_avg, 4),
                "divergence_p99": round(div_p99, 4),
                "divergence_max": round(div_max, 4),
                "divergence_contrast": round(div_contrast, 3),
                "display_full_scale": B2_DIV_FULL_SCALE,
                "low_signal": bool(low_signal),
                "method_note": (
                    "Colour is on a fixed scale (the same value is the same colour in every run), not stretched to the "
                    f"clip's own maximum. low_signal (a conservative contrast flag, not proof of no motion) is set when the 99th percentile is below {B2_LOW_SIGNAL_P99} or "
                    f"less than {B2_LOW_SIGNAL_CONTRAST}x the mean; thresholds come from synthetic clips, not real footage."
                ),
            },
        }
    ]
    if want_planes and plane_acc is not None and plane_stats:
        mean_img = np.clip(np.floor(plane_acc / len(plane_stats) + 0.5), 0, 255).astype(np.uint8)
        plane_path = out_dir / "depth_plane_mask.png"
        cv2.imwrite(str(plane_path), mean_img)
        two_count = sum(1 for st in plane_stats if st["two_planes"])

        def med(key: str) -> list[list[float]] | None:
            mats = [np.asarray(st[key]) for st in plane_stats if st[key] is not None]
            return np.round(np.median(np.stack(mats), axis=0), 6).tolist() if mats else None

        item: dict[str, Any] = {
            "id": "b2_planes",
            "branch": "B2_OPTICAL_FLOW",
            "tier": "FORENSIC",
            "title": "B2 · Two-plane motion segmentation (blue = plane 1, red = plane 2)",
            "path": plane_path,
            "metrics": {
                "threshold_px": plane_thresh,
                "pairs": len(plane_stats),
                "pairs_with_two_planes": two_count,
                "per_pair": {
                    "inlier_fraction_plane1": [round(float(st["frac1"]), 4) for st in plane_stats],
                    "inlier_fraction_plane2": [round(float(st["frac2"]), 4) for st in plane_stats],
                    "separation_px": [round(float(st["separation_px"]), 3) for st in plane_stats],
                    "two_planes": [bool(st["two_planes"]) for st in plane_stats],
                },
                "median_H1": med("H1"),
                "median_H2": med("H2"),
                "flow_solver": solver_tag,
                "method_note": (
                    "Sequential RANSAC over homographies of the dense flow (normalised DLT, seeded sampler, "
                    f"{PLANE_ITERS} draws, flow sampled on a grid of at most {PLANE_GRID_MAX} px). Plane 1 is the "
                    "dominant motion and plane 2 what it does not explain; a second plane is reported only if it holds "
                    f"at least {int(PLANE_MIN_FRAC * 100)}% of the points and differs from plane 1 by at least "
                    f"{PLANE_SEP_FACTOR:g} thresholds on average. Which plane is the glass is for the examiner to decide: "
                    "after stabilisation the plane whose flow is near zero is the surface the alignment locked onto. "
                    "Pixel colour = inlier probability exp(-r^2 / 2 sigma^2), sigma = threshold / 2."
                ),
            },
        }
        if plane_vid is not None:
            item["video_path"] = plane_vid
        items.append(item)
    return items


# ==============================================================================
# Branch B3: Retinexformer Low-Light Signal Lift
# ==============================================================================
B3_SIGMAS = (15, 60, 180)  # Retinex illumination scales (px); the browser engine uses the same ones
B3_ENV_KEEP = 0.85  # envelope = 0.85 * previous + 0.15 * current (per-frame percentile flicker)
B3_MAX_GAIN = 8.0  # largest per-pixel luminance gain: past this a black pixel is just amplified noise
# Retinexformer hyper-parameters per checkpoint, tried in order with strict loading; the first that fits wins
# and is reported (metrics.retinex_arch). The published SDSD/SID/LOL checkpoints use the first entry; the
# alternatives exist so a checkpoint trained with a deeper stack loads instead of silently dropping to MSR.
_RETINEX_ARCH_DEFAULT = {"n_feat": 40, "stage": 1, "num_blocks": [1, 2, 2]}
CKPT_ARCH_CONFIGS: dict[str, list[dict[str, Any]]] = {
    name: [_RETINEX_ARCH_DEFAULT,
           {"n_feat": 40, "stage": 3, "num_blocks": [1, 2, 2]},
           {"n_feat": 40, "stage": 2, "num_blocks": [1, 2, 2]}]
    for name in sorted(ALLOWED_RETINEX_CKPTS)
}


def build_retinexformer(rf_mod: Any, state_dict: dict[str, Any], ckpt_name: str) -> tuple[Any, dict[str, Any]]:
    """Instantiate RetinexFormer for `ckpt_name` with the first architecture in CKPT_ARCH_CONFIGS that loads
    the weights strictly. Raises RuntimeError naming every attempt when none does."""
    errors: list[str] = []
    for cfg in CKPT_ARCH_CONFIGS.get(ckpt_name, [_RETINEX_ARCH_DEFAULT]):
        try:
            model = rf_mod.RetinexFormer(in_channels=3, out_channels=3, **cfg)
            model.load_state_dict(state_dict, strict=True)
            return model, dict(cfg)
        except Exception as exc:  # shape/key mismatch
            errors.append(f"n_feat={cfg['n_feat']} stage={cfg['stage']}: {str(exc).splitlines()[0][:120]}")
    raise RuntimeError(f"no architecture fits {ckpt_name} ({'; '.join(errors)})")


def b3_luma_retinex(frame_bgr: np.ndarray) -> np.ndarray:
    """Multi-scale Retinex of the luminance only (float32, H x W). Working on Y and re-applying it as a gain
    keeps the scene's own chromaticity; per-channel Retinex shifts colour and, with per-frame percentile
    stretching, flickers."""
    y = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) + 1.0
    log_y = np.log10(y)
    ret = np.zeros_like(y)
    for sigma in B3_SIGMAS:
        ret += log_y - np.log10(_large_sigma_blur(y, sigma) + 1.0)
    return ret / float(len(B3_SIGMAS))


def b3_limits(ret: np.ndarray) -> tuple[float, float]:
    return float(np.percentile(ret, 1.0)), float(np.percentile(ret, 99.0))


def b3_smooth_limits(env: list[float] | None, lo: float, hi: float) -> list[float]:
    if env is None:
        return [lo, hi]
    return [B3_ENV_KEEP * env[0] + (1.0 - B3_ENV_KEEP) * lo, B3_ENV_KEEP * env[1] + (1.0 - B3_ENV_KEEP) * hi]


def b3_render(frame_bgr: np.ndarray, ret: np.ndarray, lo: float, hi: float, gamma: float) -> np.ndarray:
    norm = np.clip((ret - lo) / max(hi - lo, 1e-5), 0.0, 1.0) ** (1.0 / gamma)
    y_old = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) + 1.0
    gain = np.clip(norm * 255.0 / y_old, 0.0, B3_MAX_GAIN)
    return np.clip(frame_bgr.astype(np.float32) * gain[:, :, None] + 0.5, 0, 255).astype(np.uint8)


def run_b3_retinex(
    kf_dir: Path,
    out_dir: Path,
    hw: dict[str, Any],
    params: dict[str, Any],
    video_frames: Any = None,
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
    keep_store: Callable[[int, int, int], FrameStoreWriter] | None = None,
) -> tuple[list[dict[str, Any]], Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    src_frames: Any = video_frames if (video_frames is not None and len(video_frames)) else []
    if not src_frames:
        src = kf_dir / "kf_00_rpca_lowrank.png"
        if src.exists():
            bgr = cv2.imread(str(src), cv2.IMREAD_COLOR)
            if bgr is not None:
                src_frames = [bgr]
    if not src_frames:
        return [], []

    ckpt_name = str(params.get("b3_ckpt", "SDSD_indoor.pth"))
    if ckpt_name not in ALLOWED_RETINEX_CKPTS:
        ckpt_name = "SDSD_indoor.pth"
    gamma = max(0.2, min(4.0, float(params.get("b3_gamma", 1.35))))
    used_backend = "MSR-Luma-Float32"
    infer_rf: Callable[[np.ndarray], np.ndarray] | None = None
    models: dict[str, Any] = {}  # released when B3 is done (see _ModelRelease)
    rf_arch_cfg: dict[str, Any] | None = None
    rf_error: str | None = None
    gamma_applied = False

    rf_arch = _resolve_retinexformer_arch()
    if hw.get("has_vision_extra") and rf_arch.is_file():
        try:
            import torch
            import torch.nn.functional as F
            from huggingface_hub import hf_hub_download

            spec = importlib.util.spec_from_file_location("RetinexFormer_arch", str(rf_arch))
            if spec and spec.loader:
                rf_mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(rf_mod)
                ckpt_path = hf_hub_download(repo_id="CaiYuanhao/Retinexformer", filename=ckpt_name)
                state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
                sd = state["params"] if isinstance(state, dict) and "params" in state else state
                sd = {k.replace("module.", "", 1): v for k, v in sd.items()}
                model, rf_arch_cfg = build_retinexformer(rf_mod, sd, ckpt_name)
                device = "cuda" if hw.get("cuda_available") else "cpu"
                models["rf"] = model.to(device).eval()
                del model  # the dict is the only reference, so _ModelRelease can free it

                def _run_rf(img_bgr: np.ndarray) -> np.ndarray:
                    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
                    t = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).to(device)
                    _, _, h, w = t.shape
                    ph, pw = (16 - h % 16) % 16, (16 - w % 16) % 16
                    if ph or pw:
                        t = F.pad(t, (0, pw, 0, ph), mode="reflect")
                    with torch.inference_mode():
                        pred = models["rf"](t)[:, :, :h, :w].clamp(0.0, 1.0)
                    if abs(gamma - 1.0) > 1e-3:  # the slider is not model-only: it brightens the model output too
                        pred = pred ** (1.0 / gamma)
                    out_rgb = (
                        (pred.squeeze(0).permute(1, 2, 0).cpu().numpy() * 255.0)
                        .round()
                        .astype(np.uint8)
                    )
                    return cv2.cvtColor(out_rgb, cv2.COLOR_RGB2BGR)

                infer_rf = _run_rf
                gamma_applied = abs(gamma - 1.0) > 1e-3
                used_backend = f"Retinexformer-{ckpt_name}"
        except Exception as exc:
            rf_error = str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__
            logger.warning("PyTorch Retinexformer skipped (%s); using the luminance Retinex fallback.", rf_error)
            infer_rf = None
            rf_arch_cfg = None

    n_src = len(src_frames)
    sh, sw = src_frames[0].shape[:2]
    out_path = out_dir / "retinex_lifted.png"
    with StreamedOutput(
        out_dir / "retinex_lifted.mp4" if n_src > 1 else None,
        fps,
        n_src,
        store=keep_store(n_src, sh, sw) if keep_store is not None else None,
    ) as out, _ModelRelease(models):
        fell_back: list[int] = []  # frames the model failed on

        def lift_one(i: int) -> tuple[np.ndarray | None, tuple[np.ndarray, float, float] | None]:
            # (model image, None) or (None, (retinex map, lo, hi)): the map is normalised in order below so
            # the percentile envelope can be smoothed across frames.
            if infer_rf is not None:
                try:
                    return infer_rf(src_frames[i]), None
                except Exception as exc:
                    logger.warning("B3 lift failed on frame %d, using the luminance Retinex: %s", i, exc)
                    fell_back.append(i)
            ret = b3_luma_retinex(src_frames[i])
            lo, hi = b3_limits(ret)
            return None, (ret, lo, hi)

        lifted_iter = (
            (lift_one(i) for i in range(n_src)) if infer_rf is not None
            else parallel_frames(lift_one, n_src, cancel_check)
        )
        env: list[float] | None = None
        for i, (lifted, msr) in enumerate(lifted_iter):
            if cancel_check is not None:
                cancel_check()
            if lifted is None:
                assert msr is not None
                env = b3_smooth_limits(env, msr[1], msr[2])
                lifted = b3_render(src_frames[i], msr[0], env[0], env[1], gamma)
            out.add(lifted)
        fallback_frames = sorted(fell_back) if infer_rf is not None else []
        if fallback_frames and len(fallback_frames) == n_src:
            used_backend = "MSR-Luma-Float32"
        elif fallback_frames:
            used_backend += f"; luminance-Retinex fallback on {len(fallback_frames)}/{n_src} frames"
        vid_path, out_bgr, ret_store = out.finish()
    cv2.imwrite(str(out_path), out_bgr)

    item: dict[str, Any] = {
        "id": "b3_retinex",
        "branch": "B3_RETINEXFORMER",
        "tier": "FORENSIC",
        "title": f"B3 · Retinex Low-Light Lift ({used_backend})",
        "path": out_path,
        "metrics": {
            "retinex_backend": used_backend,
            "msrcr_fallback_frames": fallback_frames,
            "retinex_arch": rf_arch_cfg,
            "retinex_model_error": rf_error,
            "gamma": gamma,
            "gamma_applied_to_model": gamma_applied,
            "percentile_envelope": B3_ENV_KEEP,
        },
    }
    if vid_path is not None:
        item["video_path"] = vid_path
    return [item], (ret_store if ret_store is not None else [])


# ==============================================================================
# Branch B4: Multi-Frame 2x Temporal Super-Resolution & Denoising (Video + Still)
# ==============================================================================
def run_b4_multiframe_sr(
    source_frames: Any,
    out_dir: Path,
    params: dict[str, Any],
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
    keep_store: Callable[[int, int, int], FrameStoreWriter] | None = None,
) -> tuple[list[dict[str, Any]], Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = source_frames
    T_n = min(len(frames), MAX_ANALYSIS_FRAMES)
    if T_n == 0:
        return [], []

    sharp_amt = max(0.0, min(2.5, float(params.get("b4_sharp", 0.55))))
    src_h, src_w = frames[0].shape[:2]
    scale = min(2.0, B4_MAX_W / max(1, src_w), B4_MAX_H / max(1, src_h))
    dst_w = max(2, int(round((src_w * scale) / 2.0) * 2))
    dst_h = max(2, int(round((src_h * scale) / 2.0) * 2))

    # Same method in the browser engine (runB4MultiFrameSRVideoPy in index.html): temporal medians
    # at source resolution, bilinear upscale, 5x5 bilateral denoise, unsharp mask.
    bg_indices = list(
        dict.fromkeys(int(i) for i in np.linspace(0, T_n - 1, min(T_n, 45), dtype=int))
    )
    fused_bg = _temporal_median_banded(frames, bg_indices)

    win = max(1, min(2, T_n // 4))
    use_gpu = GPU.kernel_enabled("b4post")
    compute = GPU.label() if use_gpu else "CPU (OpenCV)"
    with StreamedOutput(
        out_dir / "multiframe_sr_2x.mp4",
        fps,
        T_n,
        store=keep_store(T_n, dst_h, dst_w) if keep_store is not None else None,
    ) as out:
        state = {"use_gpu": use_gpu, "compute": compute, "gpu_frames": 0, "cpu_frames": 0}
        gpu_gate = threading.Lock()  # one frame on the GPU at a time
        count_lock = threading.Lock()
        # Which device filters a frame depends only on its index, never on which worker happened to find the GPU
        # idle: the GPU result differs from the CPU one by up to 2/255, so a scheduling-dependent split made the
        # same input produce different video bytes on every run (reproduced: four runs, four SHA-256 values).
        gpu_share = lambda i: (i % B4_GPU_PERIOD) in B4_GPU_SLOTS

        def restore(idx: int) -> np.ndarray:
            w0, w1 = max(0, idx - win), min(T_n, idx + win + 1)
            if (w1 - w0) >= 3:
                local_med = _temporal_median(frames[w0:w1])
            else:
                local_med = frames[idx].astype(np.float32)
            blended = np.clip(np.rint(0.60 * local_med + 0.40 * fused_bg), 0, 255).astype(np.uint8)
            if state["use_gpu"] and gpu_share(idx) and gpu_gate.acquire():
                try:
                    if state["use_gpu"]:
                        res = GPU.b4post(blended, dst_w, dst_h, sharp_amt)
                        with count_lock:
                            state["gpu_frames"] += 1
                        return res
                except Exception as exc:
                    state["use_gpu"] = False
                    state["compute_error"] = f"GPU failed at frame {idx}: {exc}"
                    GPU.disable_kernel("b4post", f"runtime error: {exc}")
                    logger.warning("B4 GPU path failed, continuing on CPU: %s", exc)
                finally:
                    gpu_gate.release()
            res = _b4_post_cpu(blended, dst_w, dst_h, sharp_amt)
            with count_lock:
                state["cpu_frames"] += 1
            return res

        # All frames go through the CPU thread pool; frames whose index falls in the fixed GPU share hand their
        # post-filter to the GPU (GPU and CPU outputs are parity-tested within 3/255).
        for sharpened in parallel_frames(restore, T_n, cancel_check):
            out.add(sharpened)
        g, c = state["gpu_frames"], state["cpu_frames"]
        if g and c:
            compute = f"{GPU.label()} + CPU (OpenCV, {FRAME_WORKERS} threads): GPU {g} / CPU {c} frames"
        elif g:
            compute = GPU.label()
        else:
            compute = f"CPU (OpenCV, {FRAME_WORKERS} threads)"
        if state.get("compute_error"):
            compute += f"; {state['compute_error']}"
        vid_path, mid_sharpened, sr_store = out.finish()
    out_path = out_dir / "multiframe_sr_2x.png"
    cv2.imwrite(str(out_path), mid_sharpened)

    return [
        {
            "id": "b4_sr",
            "branch": "B4_MULTIFRAME_SR",
            "tier": "FORENSIC",
            "title": "B4 · Multi-Frame 2× Temporal Restoration (Video)",
            "path": out_path,
            "video_path": vid_path,
            "metrics": {
                "compute": compute,
                "method_note": B4_METHOD_NOTE,
                # Same input, parameters and hardware give the same bytes: the device per frame is a fixed function
                # of the frame index. False only if the GPU failed part-way (the fallback point is timing dependent).
                "reproducible": not state.get("compute_error"),
                "gpu_assignment": (
                    f"frame index mod {B4_GPU_PERIOD} in {sorted(B4_GPU_SLOTS)} on the GPU, the rest on the CPU"
                    if use_gpu else "all frames on the CPU"
                ),
            },
        }
    ], (sr_store if sr_store is not None else [])


# ==============================================================================
# Branch B5: VRAM-Gated WindowSeat DiT Reflection Removal
# ==============================================================================
def stamp_exploratory_banner(
    img_bgr: np.ndarray,
    label: str = "EXPLORATORY - GENERATIVE PRIOR (NOT PRIMARY EVIDENCE)",
) -> np.ndarray:
    h, w = img_bgr.shape[:2]
    banner_h = 34
    canvas = np.zeros((h + banner_h, w, 3), dtype=np.uint8)
    canvas[:banner_h, :] = (28, 24, 150)
    canvas[banner_h:, :] = img_bgr
    cv2.putText(
        canvas, label, (10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 1, cv2.LINE_AA
    )
    return canvas


def run_b5_windowseat(
    kf_dir: Path,
    out_dir: Path,
    hw: dict[str, Any],
    params: dict[str, Any],
    video_frames: list[np.ndarray] | None = None,
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
) -> tuple[list[dict[str, Any]], list[np.ndarray]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ws_script = _resolve_windowseat_script()

    if hw.get("free_vram_gb", 0.0) < 22.0:
        raise RuntimeError(
            f"WindowSeat requires >=22.0 GB free VRAM (detected {hw.get('free_vram_gb', 0.0):.1f} GB)."
        )

    if not ws_script.is_file():
        raise RuntimeError(
            f"windowseat-reflection-removal repository not found (checked {ws_script}). "
            "Clone https://github.com/huawei-bayerlab/windowseat-reflection-removal.git or set "
            "MIRRORLAB_WINDOWSEAT_DIR."
        )

    seq_in = out_dir / "seq_in"
    seq_in.mkdir(exist_ok=True)
    src_map: list[np.ndarray] = []
    # The model is slow, so at most b5_max_frames go through it; they are spread evenly over the whole clip
    # (not the first N) and the chosen indices are recorded so the output can be lined up with B1/B6.
    b5_cap = max(1, min(120, int(params.get("b5_max_frames") or 24)))
    source_total = len(video_frames) if video_frames else len(list(kf_dir.glob("*.png")))
    sampled_idx = _sample_indices(source_total, min(b5_cap, source_total)) if source_total else []
    if video_frames:
        for k, src_i in enumerate(sampled_idx):
            vf = video_frames[src_i]
            cv2.imwrite(str(seq_in / f"frame_{k:04d}.png"), vf)
            src_map.append(vf)
        input_dir = seq_in
    else:
        input_dir = kf_dir
        for p in sorted(kf_dir.glob("*.png")):
            im = cv2.imread(str(p), cv2.IMREAD_COLOR)
            if im is not None:
                src_map.append(im)
    subsampled = bool(video_frames) and len(sampled_idx) < source_total
    if subsampled:
        logger.warning(
            "B5: %d of %d frames sampled evenly (b5_max_frames=%d); the output video is shorter than the source.",
            len(sampled_idx), source_total, b5_cap,
        )

    raw_out = out_dir / "raw_ws"
    raw_out.mkdir(exist_ok=True)

    strength = max(0.05, min(1.0, float(params.get("b5_strength", 0.75))))
    cmd = [
        sys.executable,
        str(ws_script.resolve()),
        "--input-dir",
        str(input_dir.resolve()),
        "--output-dir",
        str(raw_out.resolve()),
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=str(ws_script.parent.resolve()),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    start_ts = time.monotonic()
    timeout_sec = 300.0
    try:
        while proc.poll() is None:
            if cancel_check is not None:
                cancel_check()
            if (time.monotonic() - start_ts) > timeout_sec:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise RuntimeError(f"WindowSeat inference timed out after {int(timeout_sec)}s.")
            time.sleep(0.25)
    except JobCancelledError:
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise

    _, stderr_txt = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            f"WindowSeat inference failed (rc={proc.returncode}): {(stderr_txt or '').strip()}"
        )

    ws_imgs = sorted(raw_out.glob("*.png"))
    if not ws_imgs:
        raise RuntimeError("WindowSeat inference produced no output images.")

    stamped_frames: list[np.ndarray] = []
    clean_frames: list[np.ndarray] = []
    for i, p in enumerate(ws_imgs):
        if cancel_check is not None:
            cancel_check()
        im = cv2.imread(str(p), cv2.IMREAD_COLOR)
        if im is None:
            # Skipping it would shift every later frame against its source frame.
            raise RuntimeError(f"WindowSeat output image could not be decoded: {p.name}")
        if i < len(src_map) and strength < 0.999:
            base = src_map[i]
            if base.shape[:2] != im.shape[:2]:
                base = cv2.resize(base, (im.shape[1], im.shape[0]), interpolation=cv2.INTER_AREA)
            im = cv2.addWeighted(im, strength, base, 1.0 - strength, 0)
        clean_frames.append(im)
        stamped_frames.append(stamp_exploratory_banner(im))

    if not stamped_frames:
        raise RuntimeError("Could not decode any WindowSeat output images.")

    mid_idx = len(stamped_frames) // 2
    out_path = out_dir / "windowseat_exploratory.png"
    cv2.imwrite(str(out_path), stamped_frames[mid_idx])

    clean_path = out_dir / "windowseat_clean_internal.png"
    cv2.imwrite(str(clean_path), clean_frames[mid_idx])

    vid_path: Path | None = None
    if len(stamped_frames) > 1:
        vid_path = encode_h264_mp4(stamped_frames, out_dir / "windowseat_exploratory.mp4", fps=fps)

    # The unstamped model outputs and the PNG copies fed to it are large and internal; the mid-frame
    # clean image (hashed in the manifest) is the record that stays.
    shutil.rmtree(seq_in, ignore_errors=True)
    shutil.rmtree(raw_out, ignore_errors=True)

    item: dict[str, Any] = {
        "id": "b5_windowseat",
        "branch": "B5_WINDOWSEAT",
        "tier": "EXPLORATORY",
        "title": "B5 · WindowSeat DiT Dereflection [EXPLORATORY]",
        "path": out_path,
        "clean_path": clean_path,
        "metrics": {
            "source_frames": source_total,
            "frames_processed": len(stamped_frames),
            "b5_max_frames": b5_cap,
            "subsampled": subsampled,
            "sampled_indices": sampled_idx if video_frames else None,
        },
    }
    if vid_path is not None:
        item["video_path"] = vid_path

    return [item], clean_frames


# ==============================================================================
# Branch B6: Cross-Branch Edge-Disagreement Heatmap (Video + Still). Edges that appear in a candidate but not in the
# stabilised reference are flagged; this is a heuristic and does not show that content was invented.
# ==============================================================================
def _normalized_sobel(img_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    p99 = float(np.percentile(mag, 99))
    return np.clip(mag / max(p99, 1e-5), 0.0, 1.0)


B6_SSIM_BLOCK = 8
B6_EDGE_LEVEL = 0.25  # normalised edge strength above which a pixel counts as an edge (same level as "invented")


def _block_ssim_psnr(ref_bgr: np.ndarray, cand_bgr: np.ndarray) -> tuple[float, float]:
    """Structural similarity and PSNR of the luminance of two same-size frames.

    SSIM is the standard formula evaluated on non-overlapping 8x8 blocks (mean of the block values) rather than a
    sliding Gaussian window: it is the same measure at a coarser window, cheap, and implemented identically in the
    browser worker. PSNR is on luminance, capped at 100 dB for identical frames."""
    a = cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2GRAY).astype(np.float64)
    b = cv2.cvtColor(cand_bgr, cv2.COLOR_BGR2GRAY).astype(np.float64)
    mse = float(np.mean((a - b) ** 2))
    psnr = 100.0 if mse < 1e-10 else min(100.0, 10.0 * math.log10(255.0 * 255.0 / mse))
    k = B6_SSIM_BLOCK
    h, w = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    if h == 0 or w == 0:
        return 1.0, psnr
    ba = a[:h, :w].reshape(h // k, k, w // k, k).transpose(0, 2, 1, 3).reshape(-1, k * k)
    bb = b[:h, :w].reshape(h // k, k, w // k, k).transpose(0, 2, 1, 3).reshape(-1, k * k)
    mx, my = ba.mean(axis=1), bb.mean(axis=1)
    vx, vy = ba.var(axis=1), bb.var(axis=1)
    cxy = ((ba - mx[:, None]) * (bb - my[:, None])).mean(axis=1)
    c1, c2 = (0.01 * 255.0) ** 2, (0.03 * 255.0) ** 2
    ssim = ((2 * mx * my + c1) * (2 * cxy + c2)) / ((mx * mx + my * my + c1) * (vx + vy + c2))
    return float(np.mean(ssim)), psnr


B6_CANDIDATES = ("auto", "b1_rpca", "b3", "b4", "b5")


def _coherence_frame(ref_bgr: np.ndarray, cand_bgr: np.ndarray) -> tuple[np.ndarray, float]:
    blended, ratio, _ = _coherence_frame_ex(ref_bgr, cand_bgr)
    return blended, ratio


def _coherence_frame_ex(ref_bgr: np.ndarray, cand_bgr: np.ndarray) -> tuple[np.ndarray, float, dict[str, float]]:
    """Coherence image and unverified-edge ratio, plus the frame's similarity numbers
    ({ssim, psnr_db, edge_recall}): edge_recall is the share of the reference's edge pixels that are also edges in
    the candidate (1.0 = nothing lost; a candidate that smooths or erases structure scores lower)."""
    if cand_bgr.shape[:2] != ref_bgr.shape[:2]:
        cand_bgr = cv2.resize(cand_bgr, (ref_bgr.shape[1], ref_bgr.shape[0]), interpolation=cv2.INTER_AREA)
    e_ref = _normalized_sobel(ref_bgr)
    e_cand = _normalized_sobel(cand_bgr)
    ref_edges = e_ref > B6_EDGE_LEVEL
    n_ref = int(ref_edges.sum())
    recall = float((ref_edges & (e_cand > B6_EDGE_LEVEL)).sum() / n_ref) if n_ref else 1.0
    ssim, psnr = _block_ssim_psnr(ref_bgr, cand_bgr)
    confirmed = np.sqrt(e_ref * e_cand)
    invented = np.clip(e_cand - 1.25 * e_ref, 0.0, 1.0)

    vis = np.zeros_like(ref_bgr)
    vis[:, :, 1] = (confirmed * 255.0).astype(np.uint8)
    vis[:, :, 2] = (invented * 255.0).astype(np.uint8)
    vis[:, :, 0] = (invented * 160.0).astype(np.uint8)

    blended = cv2.addWeighted(cand_bgr, 0.35, vis, 0.85, 0)
    ratio = float(np.mean(invented > 0.25))
    return blended, ratio, {"ssim": ssim, "psnr_db": psnr, "edge_recall": recall}


def run_b6_uncertainty(
    forensic_ref_path: Path,
    cand_path: Path,
    label: str,
    out_dir: Path,
    ref_frames: Any = None,
    cand_frames: Any = None,
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
) -> tuple[list[dict[str, Any]], float | None, list[float]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ref_bgr = cv2.imread(str(forensic_ref_path), cv2.IMREAD_COLOR)
    cand_bgr = cv2.imread(str(cand_path), cv2.IMREAD_COLOR)
    if ref_bgr is None or cand_bgr is None:
        # None, never 0.0: a zero would read as "no unverified edges found" for an input that was never compared.
        return [], None, []

    blended_still, hallucination_ratio = _coherence_frame(ref_bgr, cand_bgr)
    out_path = out_dir / f"coherence_vs_{label}.png"
    cv2.imwrite(str(out_path), blended_still)

    per_frame_ratios: list[float] = []
    sim_series: dict[str, list[float]] = {"ssim": [], "psnr_db": [], "edge_recall": []}
    vid_path: Path | None = None
    if ref_frames and cand_frames and len(ref_frames) > 1 and len(cand_frames) > 1:
        n = min(len(ref_frames), len(cand_frames))
        with StreamedOutput(out_dir / f"coherence_vs_{label}.mp4", fps, n) as out:
            for cf, r_i, sim in parallel_frames(lambda i: _coherence_frame_ex(ref_frames[i], cand_frames[i]), n, cancel_check):
                out.add(cf)
                per_frame_ratios.append(round(r_i, 4))
                for k in sim_series:
                    sim_series[k].append(round(float(sim[k]), 4))
            vid_path, _, _ = out.finish()
        hallucination_ratio = round(float(np.mean(per_frame_ratios)), 4)
    else:
        _, _, sim = _coherence_frame_ex(ref_bgr, cand_bgr)
        for k in sim_series:
            sim_series[k].append(round(float(sim[k]), 4))

    item: dict[str, Any] = {
        "id": "b6_uncertainty",
        "branch": "B6_UNCERTAINTY_MAP",
        "tier": "REPORT",
        "title": f"B6 · Edge Disagreement, heuristic ({label})",
        "path": out_path,
        "metrics": {
            "candidate": label,
            "per_frame": {"unverified_edge_fraction": per_frame_ratios, **sim_series},
            "similarity_method": (
                "luminance SSIM on non-overlapping 8x8 blocks, PSNR on luminance (capped at 100 dB), "
                "edge_recall = share of reference edge pixels (normalised Sobel > 0.25) that are also candidate edges; "
                "the candidate is resized to the reference size (area interpolation) when they differ"
            ),
        },
    }
    if vid_path is not None:
        item["video_path"] = vid_path

    return [item], round(hallucination_ratio, 4), per_frame_ratios


# ==============================================================================
# Branch B7: Spectral Chroma & Decorrelation Stretch (D-Stretch)
# ==============================================================================
def _spectral_chroma_frame(frame_bgr: np.ndarray, mode: str, boost: float) -> np.ndarray:
    if mode == "rb_skew":
        b = frame_bgr[:, :, 0].astype(np.float32)
        g = frame_bgr[:, :, 1].astype(np.float32)
        r = frame_bgr[:, :, 2].astype(np.float32)
        skew = ((r - b) / (r + b + 12.0)) * boost
        norm = np.clip(0.5 + skew * 0.65, 0.0, 1.0)
        heat = cv2.applyColorMap((norm * 255.0).astype(np.uint8), cv2.COLORMAP_TURBO)
        lum = (0.114 * b + 0.587 * g + 0.299 * r) / 255.0
        wgt = np.clip(0.25 + 0.75 * np.minimum(1.0, lum * 1.4), 0.0, 1.0)[:, :, None]
        return np.clip(heat.astype(np.float32) * wgt, 0, 255).astype(np.uint8)

    if mode == "lab_chroma":
        lab = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
        lab[:, :, 1] = np.clip(128.0 + (lab[:, :, 1] - 128.0) * boost * 1.4, 0, 255)
        lab[:, :, 2] = np.clip(128.0 + (lab[:, :, 2] - 128.0) * boost * 1.4, 0, 255)
        return cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR)

    h, w = frame_bgr.shape[:2]
    flat = frame_bgr.reshape(-1, 3).astype(np.float64)
    mean = np.mean(flat, axis=0)
    centered = flat - mean
    cov = (centered.T @ centered) / max(1, flat.shape[0] - 1)
    eigvals, V = np.linalg.eigh(cov)
    target_std = 36.0 * boost
    scales = np.minimum(10.0, target_std / np.sqrt(np.maximum(eigvals, 16.0)))
    T = (V * scales) @ V.T
    stretched = 128.0 + (centered @ T.T)
    return np.clip(stretched.reshape(h, w, 3), 0, 255).astype(np.uint8)


B7_METHOD_NOTES = {
    "dstretch": "Decorrelation stretch computed from each frame's own colour statistics: the same colour can map to different output colours in different frames, so frame-to-frame colour changes in the video are not evidence of change in the scene. The stretch also amplifies sensor and codec noise.",
    "rb_skew": "Per-pixel (R - B) / (R + B + 12) on a fixed scale, the same in every frame; noise in dark areas is damped by luminance weighting.",
    "lab_chroma": "Fixed multiplier on the Lab a and b channels, the same in every frame; it amplifies colour noise along with colour.",
}


def run_b7_spectral_chroma(
    source_frames: Any,
    out_dir: Path,
    params: dict[str, Any],
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    if not source_frames:
        return []
    mode = str(params.get("b7_mode", "dstretch"))
    if mode not in {"dstretch", "rb_skew", "lab_chroma"}:
        mode = "dstretch"
    boost = max(1.0, min(4.0, float(params.get("b7_boost", 2.2))))

    with StreamedOutput(out_dir / f"spectral_chroma_{mode}.mp4", fps, len(source_frames)) as out:
        for fr in parallel_frames(
            lambda i: _spectral_chroma_frame(source_frames[i], mode, boost), len(source_frames), cancel_check
        ):
            out.add(fr)
        vid_path, mid, _ = out.finish()

    out_path = out_dir / f"spectral_chroma_{mode}.png"
    cv2.imwrite(str(out_path), mid)
    item: dict[str, Any] = {
        "id": "b7_spectral",
        "branch": "B7_SPECTRAL_CHROMA",
        "tier": "FORENSIC",
        "title": f"B7 · Spectral Chroma ({mode})",
        "path": out_path,
        "metrics": {"mode": mode, "boost": boost, "method_note": B7_METHOD_NOTES[mode]},
    }
    if vid_path is not None:
        item["video_path"] = vid_path
    return [item]


# ==============================================================================
# Branch B12: Near-IR leakage / per-channel chromatic isolation
# ==============================================================================
B12_VIEWS = ("ir_magenta", "r", "g", "b", "cr", "cb", "flicker")
B12_BOOST_MIN, B12_BOOST_MAX, B12_BOOST_DEFAULT = 1.0, 8.0, 3.0
B12_FLICKER_SCALE = 8.0  # heat-map level per level of temporal standard deviation, times the boost
B12_NOTE = (
    "A screening view, not proof. Magenta excess also comes from ordinary red or blue scene content and from white "
    "balance; only a pulse over time (the flicker view and per_frame_mean_excess) or a source that vanishes with an "
    "IR-cut filter points at an infrared illuminator. Levels are 8-bit sensor values after in-camera processing."
)


def _b12_floor(x: np.ndarray) -> np.ndarray:
    return np.floor(x + 0.5)  # half rounds up, like Math.floor(x + 0.5) in the browser engine


def _b12_excess(frame_bgr: np.ndarray) -> np.ndarray:
    """(R + B) / 2 - G per pixel, float64 (like the browser engine), range -255..255."""
    f = frame_bgr.astype(np.float64)
    return (f[:, :, 2] + f[:, :, 0]) * 0.5 - f[:, :, 1]


def _b12_frame(frame_bgr: np.ndarray, view: str, boost: float) -> tuple[np.ndarray, float]:
    """One frame of a per-frame view (BGR uint8) and the frame's mean magenta excess."""
    e = _b12_excess(frame_bgr)
    mean_e = float(e.mean())
    f = frame_bgr.astype(np.float64)
    if view == "ir_magenta":
        g = _b12_floor(128.0 + boost * e)
    elif view == "r":
        g = f[:, :, 2]
    elif view == "g":
        g = f[:, :, 1]
    elif view == "b":
        g = f[:, :, 0]
    elif view == "cr":
        g = _b12_floor(128.0 + boost * (0.5 * f[:, :, 2] - 0.418688 * f[:, :, 1] - 0.081312 * f[:, :, 0]))
    else:  # cb
        g = _b12_floor(128.0 + boost * (-0.168736 * f[:, :, 2] - 0.331264 * f[:, :, 1] + 0.5 * f[:, :, 0]))
    g8 = np.clip(g, 0, 255).astype(np.uint8)
    return cv2.merge([g8, g8, g8]), mean_e


def _b12_heat(level: np.ndarray) -> np.ndarray:
    """Black -> red -> yellow -> white ramp on 0..255 levels (integer arithmetic, same in the browser engine)."""
    v = level.astype(np.int32) * 3
    r = np.clip(v, 0, 255)
    g = np.clip(v - 255, 0, 255)
    b = np.clip(v - 510, 0, 255)
    return cv2.merge([b.astype(np.uint8), g.astype(np.uint8), r.astype(np.uint8)])


def run_b12_ir_channel(
    source_frames: Any,
    out_dir: Path,
    params: dict[str, Any],
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    n = len(source_frames) if source_frames else 0
    if n < 1:
        return []
    view = str(params.get("b12_view", "ir_magenta"))
    if view not in B12_VIEWS:
        view = "ir_magenta"
    try:
        boost = float(params.get("b12_boost", B12_BOOST_DEFAULT))
    except (TypeError, ValueError):
        boost = B12_BOOST_DEFAULT
    if not math.isfinite(boost):
        boost = B12_BOOST_DEFAULT
    boost = max(B12_BOOST_MIN, min(B12_BOOST_MAX, boost))

    means: list[float] = []
    metrics: dict[str, Any] = {"view": view, "boost": boost, "frames": n, "note": B12_NOTE}
    item: dict[str, Any] = {"id": "b12_ir_channel", "branch": "B12_IR_CHANNEL_ISO", "tier": "FORENSIC"}
    if view == "flicker":
        if n < 2:
            return []
        s1: np.ndarray | None = None
        s2: np.ndarray | None = None
        for i in range(n):
            if cancel_check:
                cancel_check()
            e = _b12_excess(source_frames[i])
            means.append(float(e.mean()))
            s1 = e if s1 is None else s1 + e
            s2 = e * e if s2 is None else s2 + e * e
        mu = s1 / n
        std = np.sqrt(np.maximum(0.0, s2 / n - mu * mu))
        level = np.clip(_b12_floor(std * boost * B12_FLICKER_SCALE), 0, 255)
        img = _b12_heat(level)
        out_path = out_dir / "ir_flicker_heatmap.png"
        cv2.imwrite(str(out_path), img)
        metrics["max_pixel_flicker_std"] = round(float(std.max()), 3)
        metrics["mean_pixel_flicker_std"] = round(float(std.mean()), 3)
        item.update({"title": "B12 · Chroma flicker heat-map (std of magenta excess)", "path": out_path})
    else:
        with StreamedOutput(out_dir / f"ir_channel_{view}.mp4", fps, n) as out:
            for fr, mean_e in parallel_frames(lambda i: _b12_frame(source_frames[i], view, boost), n, cancel_check):
                out.add(fr)
                means.append(mean_e)
            vid_path, mid, _ = out.finish()
        out_path = out_dir / f"ir_channel_{view}.png"
        cv2.imwrite(str(out_path), mid)
        item.update({"title": f"B12 · IR / channel isolation ({view})", "path": out_path})
        if vid_path is not None:
            item["video_path"] = vid_path
    mean_arr = np.asarray(means, dtype=np.float64)
    metrics.update({
        "mean_excess": round(float(mean_arr.mean()), 3),
        "per_frame_mean_excess": [round(float(v), 3) for v in mean_arr],
        "excess_std_across_frames": round(float(mean_arr.std()), 4),
    })
    item["metrics"] = metrics
    return [item]


# ==============================================================================
# Branch B8: Secondary Glass Ghosting Auto-Detection & Wiener Deconvolution
# ==============================================================================
# One estimator serves the pre-analysis and B8 (the browser engine has the same function, estimateGhost).
GHOST_RING = (4, 24)  # search ring in analysed pixels; the outer radius grows with the frame (ghost_ring_hi)
GHOST_OFFSET_MAX = 48  # |dx|, |dy| limit of a manual offset (the sliders have the same range)


def ghost_ring_hi(cw: int) -> int:
    """Outer search radius: 24 px up to ~480 px wide, then 5% of the frame width, at most 48 px. A thick
    double pane photographed at 1080p puts the ghost well beyond 24 px. Half rounds up, like Math.round.
    Called with the width of the whole frame, not of the analysed crop (capped at 640 px, which held the ring
    at 32 px for every large frame; audit 2026-12-23)."""
    return int(min(GHOST_OFFSET_MAX, max(GHOST_RING[1], math.floor(cw * 0.05 + 0.5))))
GHOST_MAX_W, GHOST_MAX_H = 640, 384  # centred crop (not a resample, so pixel offsets stay exact)
GHOST_MAX_FRAMES = 12  # frames sampled evenly from the clip (all of them when fewer)
GHOST_SIGN_FRAMES = 4  # frames deconvolved for the +d / -d sparsity comparison
GHOST_PROM_MIN = 0.10  # peak minus the median at the same radius, in units of the zero-lag value
GHOST_Z_MIN = 8.0  # prominence over the robust spread (1.4826 MAD) of all ring prominences
GHOST_SIGN_MARGIN = 0.005  # relative mean L1/L2 difference below which the direction is ambiguous
GHOST_AMBIGUOUS_PROM_MIN = 0.25  # an ambiguous direction needs this much prominence, else it is not reported
GHOST_DOMINANCE = 0.6  # the runner-up peak (> 3 px away) must stay below this fraction of the best prominence
GHOST_HALF_MIN = 0.5  # the peak must reach this fraction of its full value in the even and the odd frames alone
GHOST_RESIDUAL_MAX = 0.10  # after deconvolution the lag-d correlation must fall below this fraction of the peak
GHOST_WORSE_MAX = 0.02  # the deconvolution may not make the gradient less sparse than the input by more than this
GHOST_TIE = 1e-4  # per-frame sparsity differences below this (relative) are ties, not votes
GHOST_OVERLAP_MIN = 0.25  # lags overlapping less than this fraction of the mask are not scored
GHOST_MARGIN = 12  # px ignored at the crop border when measuring gradient sparsity


def _next_pow2(v: int) -> int:
    p = 1
    while p < v:
        p <<= 1
    return p


def _sample_indices(n: int, m: int) -> list[int]:
    """m evenly spaced indices over 0..n-1 in integer arithmetic (the browser engine does the same)."""
    return [0] if m <= 1 else [(k * (n - 1)) // (m - 1) for k in range(m)]


def _ghost_luma(frame: Any) -> np.ndarray:
    a = np.asarray(frame)
    if a.ndim == 2:
        return a.astype(np.float64)
    return 0.114 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.299 * a[:, :, 2]  # BGR


def _median_low(values: np.ndarray) -> float:
    """sorted[n // 2]: the same median definition in both engines."""
    s = np.sort(values)
    return float(s[len(s) // 2])


def _ghost_wiener_plane(plane: np.ndarray, dx: int, dy: int, alpha: float) -> np.ndarray:
    """Wiener deconvolution of one float plane (not clipped); the same model as _deconvolve_ghost_wiener.
    Padded to a power of two with REFLECT101, exactly as the browser engine does, so both engines take
    the same sign decision."""
    h, w = plane.shape
    pad = max(24, abs(dx) * 2, abs(dy) * 2)
    ph, pw = _next_pow2(h + 2 * pad), _next_pow2(w + 2 * pad)
    padded = np.pad(plane, ((pad, ph - h - pad), (pad, pw - w - pad)), mode="reflect")
    W = _ghost_wiener_filter(ph, pw, dx, dy, alpha)
    out = _irfft2(np.fft.rfft2(padded) * W, s=(ph, pw))
    return out[pad : pad + h, pad : pad + w]


def _gradient_sparsity(plane: np.ndarray, weight: np.ndarray | None) -> tuple[float, float]:
    """(sum |grad|, sum grad^2) over the interior; the ratio L1/sqrt(L2) is lower for sparser gradients."""
    m = GHOST_MARGIN
    p = plane[m:-m, m:-m] if min(plane.shape) > 2 * m + 2 else plane
    gx = np.diff(p, axis=1)
    gy = np.diff(p, axis=0)
    if weight is not None:
        wt = weight[m:-m, m:-m] if weight.shape == plane.shape and min(plane.shape) > 2 * m + 2 else weight
        gx = gx * (wt[:, 1:] * wt[:, :-1])
        gy = gy * (wt[1:, :] * wt[:-1, :])
    return float(np.abs(gx).sum() + np.abs(gy).sum()), float((gx * gx).sum() + (gy * gy).sum())


def _ghost_note(details: dict[str, Any] | None, reason: str, **info: Any) -> None:
    if details is not None:
        details.clear()
        details.update({"reason": reason, **info})


def estimate_ghost(frames: Any, mask: np.ndarray | None = None, details: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Secondary-glass ghost offset of a clip, or None when there is no evidence.

    frames: one HxWx3 BGR (or HxW gray) frame, or a sequence of them (list, FrameStore); up to
    GHOST_MAX_FRAMES evenly spaced frames are used. mask: optional HxW bool, the region to analyse.
    The frames are Laplacian-whitened, the power spectra summed over frames and inverted to an
    autocorrelation normalised by the mask overlap and the zero-lag value. A candidate must be a strict
    local maximum inside the search ring (4 px to 5% of the width, 24-48 px) and exceed the median at its radius by GHOST_PROM_MIN and by
    GHOST_Z_MIN robust sigmas. Autocorrelation is symmetric, so +d and -d are both deconvolved and the
    one with the sparser gradient (lower L1/L2) is kept; if they differ by less than GHOST_SIGN_MARGIN
    the result is direction_ambiguous and carries both candidates.
    Returns {dx, dy, confidence, direction_ambiguous, alpha_est, prominence, z, peak, frames_used,
    candidates, sparsity}; `confidence` = z / (z + GHOST_Z_MIN) is an ordinal score, not a probability.
    The offset follows the deconvolution model out(x) = s(x) + a s(x - d). When it returns None and
    `details` is a dict, details["reason"] says why (and the best candidate, if any)."""
    if isinstance(frames, np.ndarray) and frames.ndim in (2, 3):
        seq: Any = [frames]
    else:
        seq = frames
    n = len(seq)
    if n == 0:
        _ghost_note(details, "no_frames")
        return None
    first = np.asarray(seq[0])
    fh, fw = first.shape[:2]
    ch, cw = min(fh, GHOST_MAX_H), min(fw, GHOST_MAX_W)
    y0, x0 = (fh - ch) // 2, (fw - cw) // 2
    if ch < 64 or cw < 64:
        _ghost_note(details, "frame_too_small")
        return None
    mk = None
    if mask is not None:
        m0 = (np.asarray(mask) > 0).astype(np.float64)[y0 : y0 + ch, x0 : x0 + cw]
        q = np.pad(m0, 1, mode="reflect")
        mk = m0 * q[:-2, 1:-1] * q[2:, 1:-1] * q[1:-1, :-2] * q[1:-1, 2:]  # 4-neighbour erosion
        if mk.sum() < 4096:
            _ghost_note(details, "mask_too_small")
            return None
    m = min(n, GHOST_MAX_FRAMES)
    picks = _sample_indices(n, m)
    planes = [_ghost_luma(seq[i])[y0 : y0 + ch, x0 : x0 + cw] for i in picks]

    ring_hi = ghost_ring_hi(fw)  # the FRAME width: the crop is a cut, not a resample, so a ghost keeps its source-pixel offset
    ph, pw = _next_pow2(ch + ring_hi + 1), _next_pow2(cw + ring_hi + 1)
    cnt = float(mk.sum()) if mk is not None else float(ch * cw)

    def power_of(group: list[np.ndarray]) -> np.ndarray:
        acc = np.zeros((ph, pw // 2 + 1))
        for pl in group:
            q = np.pad(pl, 1, mode="reflect")
            lap = q[:-2, 1:-1] + q[2:, 1:-1] + q[1:-1, :-2] + q[1:-1, 2:] - 4.0 * pl
            if mk is not None:
                lap = lap * mk
                lap = (lap - lap.sum() / cnt) * mk
            else:
                lap = lap - lap.mean()
            spec = np.fft.rfft2(lap, s=(ph, pw))
            acc += spec.real * spec.real + spec.imag * spec.imag
        return acc

    if mk is not None:
        mspec = np.fft.rfft2(mk, s=(ph, pw))
        Nn = np.fft.irfft2(mspec.real * mspec.real + mspec.imag * mspec.imag, s=(ph, pw))
    else:  # overlap count of two full rectangles: (ch - |dy|)(cw - |dx|), zero beyond the frame
        ay = np.abs(np.fft.fftfreq(ph, 1.0 / ph))[:, None]
        ax = np.abs(np.fft.fftfreq(pw, 1.0 / pw))[None, :]
        Nn = np.where((ay < ch) & (ax < cw), (ch - ay) * (cw - ax), 0.0)
    n0 = float(Nn[0, 0])
    L = ring_hi + 1
    lags = np.arange(-L, L + 1)
    subn = Nn[np.ix_(lags % ph, lags % pw)]
    valid = subn >= GHOST_OVERLAP_MIN * n0

    def rho_of(power: np.ndarray) -> np.ndarray | None:
        R = np.fft.irfft2(power, s=(ph, pw))
        r0 = float(R[0, 0])
        if not r0 > 1e-9 or not n0 > 0:
            return None
        sub = R[np.ix_(lags % ph, lags % pw)]
        return np.where(valid, sub * n0 / (r0 * np.where(valid, subn, 1.0)), -np.inf)

    # even and odd frames are accumulated apart so the peak can be checked in each half
    power_a = power_of(planes[0::2] if m >= 4 else planes)
    power_b = power_of(planes[1::2]) if m >= 4 else None
    rho = rho_of(power_a + power_b if power_b is not None else power_a)
    if rho is None:
        _ghost_note(details, "flat_frames")
        return None

    gy, gx = np.mgrid[-L : L + 1, -L : L + 1]
    d2 = gx * gx + gy * gy
    rad = np.sqrt(d2.astype(np.float64))
    ring = (d2 >= GHOST_RING[0] ** 2) & (d2 <= ring_hi**2) & valid
    half = ring & ((gy > 0) | ((gy == 0) & (gx > 0)))
    rb = np.floor(rad + 0.5).astype(int)
    med = np.zeros(2 * L + 2)
    for b in range(GHOST_RING[0] - 1, ring_hi + 2):
        sel = half & (rb == b)
        if sel.any():
            med[b] = _median_low(rho[sel])
    prom = rho - med[rb]
    pvals = prom[half]
    if pvals.size == 0:
        _ghost_note(details, "no_ring_data")
        return None
    pmed = _median_low(pvals)
    sigma = 1.4826 * _median_low(np.abs(pvals - pmed))

    c = rho[1:-1, 1:-1]
    is_max = np.ones_like(c, dtype=bool)
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            if oy or ox:
                is_max &= c > rho[1 + oy : rho.shape[0] - 1 + oy, 1 + ox : rho.shape[1] - 1 + ox]
    cand = np.zeros_like(half)
    cand[1:-1, 1:-1] = is_max
    cand &= half
    if not cand.any():
        _ghost_note(details, "no_local_maximum")
        return None
    cy_, cx_ = np.nonzero(cand)  # row-major scan order
    order = sorted(range(len(cy_)), key=lambda i: (-float(prom[cy_[i], cx_[i]]), i))
    by, bx = int(cy_[order[0]]), int(cx_[order[0]])
    best_prom = float(prom[by, bx])
    z = best_prom / max(sigma, 1e-9)
    if best_prom < GHOST_PROM_MIN or z < GHOST_Z_MIN:
        _ghost_note(details, "no_peak", prominence=round(best_prom, 4), z=round(z, 2), prominence_min=GHOST_PROM_MIN, z_min=GHOST_Z_MIN)
        return None
    dx, dy = int(gx[by, bx]), int(gy[by, bx])
    peak = float(rho[by, bx])

    # Evidence beyond the peak. A single ghost is THE dominant peak; hard-edged or periodic scenes have
    # several comparable ones (rectangle widths, lattice harmonics), and a lattice repeats along a line.
    rival = None
    for i in order[1:]:
        ry_, rx_ = int(cy_[i]), int(cx_[i])
        if max(abs(rx_ - bx), abs(ry_ - by)) <= 3:
            continue
        pr = float(prom[ry_, rx_])
        if pr < GHOST_DOMINANCE * best_prom:
            break
        collinear = abs((rx_ - L) * dy - (ry_ - L) * dx) <= 1.5 * math.hypot(dx, dy)
        if rival is None or collinear:
            rival = (int(gx[ry_, rx_]), int(gy[ry_, rx_]), pr, collinear)
        if collinear:
            break
    if rival is not None:
        reason = "periodic_structure" if rival[3] else "competing_peaks"
        _ghost_note(details, reason, dx=dx, dy=dy, prominence=round(best_prom, 4), rival_dx=rival[0], rival_dy=rival[1], rival_prominence=round(rival[2], 4))
        return None
    if power_b is not None:
        halves = []
        for pw_ in (power_a, power_b):
            rh = rho_of(pw_)
            halves.append(float(rh[by, bx]) if rh is not None else 0.0)
        if min(halves) < GHOST_HALF_MIN * peak:
            _ghost_note(details, "inconsistent_frames", dx=dx, dy=dy, prominence=round(best_prom, 4), half_peaks=[round(v, 4) for v in halves])
            return None

    # amplitude from peak = a / (1 + a^2), for the sign test only (B8 uses its own alpha)
    pk = min(max(peak, 0.02), 0.49)
    alpha_est = min(0.6, max(0.08, (1.0 - math.sqrt(1.0 - 4.0 * pk * pk)) / (2.0 * pk)))
    sign_idx = _sample_indices(m, min(m, GHOST_SIGN_FRAMES))
    per: list[list[float]] = [[], []]
    decs: list[list[np.ndarray]] = [[], []]
    for k, sgn in enumerate((1, -1)):
        for i in sign_idx:
            dec = _ghost_wiener_plane(planes[i], sgn * dx, sgn * dy, alpha_est)
            decs[k].append(dec)
            a, b2 = _gradient_sparsity(dec, mk)
            per[k].append(a / max(math.sqrt(b2), 1e-12))
    r_pos, r_neg = float(np.mean(per[0])), float(np.mean(per[1]))
    gap = abs(r_pos - r_neg) / max(r_pos, r_neg)
    votes_pos = sum(1 for a, b in zip(per[0], per[1]) if a < b and (b - a) / b >= GHOST_TIE)
    votes_neg = sum(1 for a, b in zip(per[0], per[1]) if b < a and (a - b) / a >= GHOST_TIE)
    unanimous = votes_pos == 0 or votes_neg == 0
    ambiguous = bool(gap < GHOST_SIGN_MARGIN or not unanimous)
    if ambiguous and best_prom < GHOST_AMBIGUOUS_PROM_MIN:
        _ghost_note(details, "ambiguous_weak", dx=dx, dy=dy, prominence=round(best_prom, 4), z=round(z, 2), relative_gap=round(gap, 5))
        return None
    residual = None
    if not ambiguous:
        win = 1 if r_neg < r_pos else 0
        if win == 1:
            dx, dy = -dx, -dy
        # residual test: deconvolving at the candidate must remove the lag-d correlation (a real ghost leaves ~0)
        rr = rho_of(power_of(decs[win]))
        residual = float(rr[L + dy, L + dx]) if rr is not None else peak
        if abs(residual) > GHOST_RESIDUAL_MAX * peak:
            _ghost_note(details, "residual_not_removed", dx=dx, dy=dy, prominence=round(best_prom, 4), peak=round(peak, 4), residual=round(residual, 4))
            return None
        # ... and must not make the gradient less sparse than the input (an intrinsic structure is not a ghost)
        inp = []
        for i in sign_idx:
            a, b2 = _gradient_sparsity(planes[i], mk)
            inp.append(a / max(math.sqrt(b2), 1e-12))
        r_in, r_win = float(np.mean(inp)), min(r_pos, r_neg)
        if r_win > r_in * (1.0 + GHOST_WORSE_MAX):
            _ghost_note(details, "sparsity_not_improved", dx=dx, dy=dy, prominence=round(best_prom, 4), input_ratio=round(r_in, 5), result_ratio=round(r_win, 5))
            return None
    conf = None if ambiguous else round(z / (z + GHOST_Z_MIN), 4)
    return {
        "dx": dx,
        "dy": dy,
        "confidence": conf,  # not given for an ambiguous result: it is not a verified ghost
        "direction_ambiguous": ambiguous,
        "alpha_est": round(alpha_est, 3),
        "prominence": round(best_prom, 4),
        "z": round(z, 2),
        "peak": round(peak, 4),
        "residual": None if residual is None else round(residual, 4),
        "frames_used": m,
        "candidates": [{"dx": dx, "dy": dy}, {"dx": -dx, "dy": -dy}] if ambiguous else [{"dx": dx, "dy": dy}],
        "sparsity": {
            "positive": round(r_pos, 5),
            "negative": round(r_neg, 5),
            "relative_gap": round(gap, 5),
            "frames_preferring_positive": votes_pos,
            "frames_preferring_negative": votes_neg,
            "frames_compared": len(sign_idx),
        },
    }


@functools.lru_cache(maxsize=4)
def _ghost_wiener_filter(ph: int, pw: int, dx: int, dy: int, alpha: float) -> np.ndarray:
    """Wiener filter for one ghost model. It is the same for every frame of a clip."""
    fy = np.fft.fftfreq(ph)[:, None]
    fx = np.fft.rfftfreq(pw)[None, :]
    H = 1.0 + alpha * np.exp(-2j * np.pi * (fx * dx + fy * dy))
    W = np.conj(H) / (np.abs(H) ** 2 + 0.015)
    W.flags.writeable = False  # shared between frame worker threads
    return W


def _deconvolve_ghost_wiener(frame_bgr: np.ndarray, dx: int, dy: int, alpha: float) -> np.ndarray:
    # Same padding (power of two, reflect, pad leading) and same rounding (half up) as the browser engine's
    # deconvolveGhostWienerPy, so the two engines agree to the level and not just to the 3/255 budget.
    out = np.empty(frame_bgr.shape[:3], dtype=np.float32)
    for c in range(3):
        out[:, :, c] = _ghost_wiener_plane(frame_bgr[:, :, c].astype(np.float32), dx, dy, alpha)
    return np.floor(np.clip(out, 0, 255) + 0.5).astype(np.uint8)


_GHOST_REASONS = {
    "no_frames": "there were no frames",
    "frame_too_small": "the frames are smaller than 64 px",
    "mask_too_small": "the analysed region is too small",
    "flat_frames": "the frames are flat (no structure to correlate)",
    "no_ring_data": "no lag in the search ring (4 px to 5% of the width, 24-48 px) could be scored",
    "no_local_maximum": "the autocorrelation has no local maximum in the search ring (4 px to 5% of the width, 24-48 px)",
    "no_peak": "no autocorrelation peak in the search ring (4 px to 5% of the width, 24-48 px) reached the evidence thresholds "
    f"(prominence >= {GHOST_PROM_MIN}, z >= {GHOST_Z_MIN:g})",
    "ambiguous_weak": "a weak peak was found but +d and -d deconvolve equally well, so neither a direction nor a ghost is supported",
    "direction_ambiguous": "possible ghost or periodic structure: a peak was found but +d and -d deconvolve equally well, "
    "so the direction is ambiguous and nothing is applied (give the offset manually)",
    "periodic_structure": "periodic structure: several comparable peaks repeat along one line (a lattice, tiles or a window grid), not a single ghost",
    "competing_peaks": "several comparable autocorrelation peaks (periodic or hard-edged scene structure), not a single ghost",
    "inconsistent_frames": "the peak is not present in both the even and the odd frames",
    "residual_not_removed": "deconvolving at the candidate did not remove its correlation, so it is scene structure, not a ghost",
    "sparsity_not_improved": "deconvolving at the candidate made the image less sparse, so it is scene structure, not a ghost",
}
B8_METHOD_NOTE = (
    "Model: the whole frame is the scene plus a faint copy of itself shifted by (dx, dy), removed with a Wiener inverse. "
    "On real glass only the reflected layer is doubled (front and back surface), so the transmitted scene is not ghosted and is "
    "distorted by this filter; the model fits best where the reflection dominates. The shift direction (+d or -d) is chosen from "
    "gradient sparsity and is reported as ambiguous when the evidence is weak. On real photographs the automatic offset search often "
    "finds nothing (scene structure outranks the ghost) and a ghost beyond about 5% of the frame width is outside its ring: use the "
    "manual offset (up to 48 px) when a ghost is visible."
)
_GHOST_CAVEAT = " A faint or soft ghost can go undetected: no evidence is not the same as no ghost."


def run_b8_ghost_deconv(
    source_frames: Any,
    out_dir: Path,
    params: dict[str, Any],
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
    skips: list[dict[str, Any]] | None = None,
    log: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """B8. A non-zero b8_dx/b8_dy is applied as given (source "manual"). Otherwise estimate_ghost decides:
    with no evidence, or an ambiguous direction, nothing is written; the reason is logged and appended to
    `skips` (the manifest's branch_skips) with auto_detected false and both candidates."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if not source_frames:
        return []

    dx = max(-GHOST_OFFSET_MAX, min(GHOST_OFFSET_MAX, int(params.get("b8_dx", 0))))  # same range as the UI sliders
    dy = max(-GHOST_OFFSET_MAX, min(GHOST_OFFSET_MAX, int(params.get("b8_dy", 0))))
    alpha = max(0.05, min(0.60, float(params.get("b8_alpha", 0.22))))
    alpha_source = "manual"
    # "Auto alpha" (default) uses the amplitude measured from the autocorrelation peak when the offset is also
    # detected automatically; unchecking it, or giving an offset by hand, keeps the slider value.
    alpha_auto = bool(params.get("b8_alpha_auto", True))
    est: dict[str, Any] | None = None
    if dx != 0 or dy != 0:
        source = "manual"
    else:
        source = "automatic"
        details: dict[str, Any] = {}
        est = estimate_ghost(source_frames, details=details)
        reason = None
        info: dict[str, Any] = {}
        if est is None:
            reason, info = str(details.get("reason", "no_peak")), {k: v for k, v in details.items() if k != "reason"}
        elif est["direction_ambiguous"]:
            reason, info = "direction_ambiguous", {"candidates": est["candidates"], "confidence": est["confidence"]}
        if reason is not None:
            text = _GHOST_REASONS.get(reason, reason)
            msg = f"B8 produced no output: automatic ghost detection found no usable offset ({text})." + _GHOST_CAVEAT
            if info.get("candidates"):
                msg += " Candidates: " + ", ".join(f"({c['dx']},{c['dy']})" for c in info["candidates"]) + "."
            logger.info(msg)
            if log is not None:
                log(msg)
            if skips is not None:
                skips.append(
                    {
                        "branch": "B8_GHOST_DECONV",
                        "auto_detected": False,
                        "source": "automatic",
                        "reason": reason,
                        "reason_text": text,
                        **info,
                    }
                )
            return []
        dx, dy = est["dx"], est["dy"]  # type: ignore[index]
        if alpha_auto:
            alpha = max(0.05, min(0.60, float(est["alpha_est"])))
            alpha_source = "estimated"

    in_sum = out_sum = 0.0
    with StreamedOutput(out_dir / "ghost_deconvolved.mp4", fps, len(source_frames)) as out:
        for i, fr in enumerate(
            parallel_frames(
                lambda i: _deconvolve_ghost_wiener(source_frames[i], dx, dy, alpha), len(source_frames), cancel_check
            )
        ):
            out.add(fr)
            in_sum += float(source_frames[i].mean())
            out_sum += float(fr.mean())
        vid_path, mid, _ = out.finish()

    out_path = out_dir / "ghost_deconvolved.png"
    cv2.imwrite(str(out_path), mid)
    metrics: dict[str, Any] = {
        "dx": dx,
        "dy": dy,
        "alpha": alpha,
        "alpha_source": alpha_source,
        "auto_detected": est is not None,
        "source": source,
        "confidence": est["confidence"] if est else None,
        "direction_ambiguous": False,
        "method_note": B8_METHOD_NOTE,
        # measured, not modelled: the filter divides the ghost's gain out, so flat levels drop by ~a / (1 + a)
        "mean_level_change": round(out_sum / in_sum - 1.0, 4) if in_sum > 0 else None,
    }
    if est is not None:
        metrics["estimate"] = {k: est[k] for k in ("alpha_est", "prominence", "z", "peak", "frames_used", "sparsity")}
    item: dict[str, Any] = {
        "id": "b8_ghost_deconv",
        "branch": "B8_GHOST_DECONV",
        "tier": "FORENSIC",
        "title": f"B8 · Glass Ghost Deconvolution (Δ{dx},{dy}px, {source})",
        "path": out_path,
        "metrics": metrics,
    }
    if vid_path is not None:
        item["video_path"] = vid_path
    return [item]


# ==============================================================================
# Branch B9: Multi-Scale Lens Glint & Dark-Cavity Anomaly Detector
# ==============================================================================
B9_Z_MIN = 8.0  # robust z of the raw score against the clip's own score map
B9_CONTRAST_MIN = 12.0  # symmetry-weighted luminance contrast in levels (colour alone never qualifies)
B9_TEXTURE_PCT = 99.0  # percentile of |signed contrast| over the interior = the clip's own texture floor
B9_TEXTURE_RATIO = 3.0  # a candidate's contrast must exceed this many texture floors (block/compression structure)
B9_REF_WIDTH = 440.0  # the radii below are defined at this rectified width
B9_RADII = (6, 12, 20)
B9_MIN_DIST = 28
B9_MAX_CANDIDATES = 8  # most candidates reported (the strongest); the rest are counted in candidates_omitted
B9_MAX_PEAKS = 64  # safety bound on significant peaks whose footprints are excluded from the texture floor
B9_FOOTPRINT = 2.0  # a candidate's footprint is a square of half-size B9_FOOTPRINT x its outer ring radius
B9_LIMITS = (
    "Candidates on strongly blocky or textured footage are suppressed by the z and texture gates "
    "(texture_rejected lists peaks with contrast >= the contrast floor that they removed), so zero candidates does "
    "not prove there is no lens. Oversize or hollow lenses can appear as several arc hits, so candidate_count is "
    "not a lens count. At most 8 candidates are reported (cap_reached / candidates_omitted say when more passed). "
    "Thresholds are tuned on synthetic clips only."
)


def run_b9_lens_glint(
    source_frames: Any,
    out_dir: Path,
    params: dict[str, Any],
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
    rect_to_source: Any = None,
) -> list[dict[str, Any]]:
    """Dark-cavity / glint detector on the rectified clip. `rect_to_source` is the 3x3 homography
    from rectified pixels to source-frame pixels (the inverse of the B1 rectification); without
    it `source_xy` is null. Scores are raw luminance contrast in levels, never normalised by the
    clip maximum; a candidate needs a robust z >= B9_Z_MIN and contrast >= B9_CONTRAST_MIN."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if not source_frames:
        return []

    sensitivity = max(0.5, min(2.5, float(params.get("b9_sensitivity", 1.3))))  # heat-map gain only
    h, w = source_frames[0].shape[:2]
    scale = w / B9_REF_WIDTH
    radii = [max(2, int(round(r * scale))) for r in B9_RADII]
    min_dist = max(4, int(round(B9_MIN_DIST * scale)))
    margin = int(round(max(radii) * 1.85))

    # Same definitions as the browser engine: mean of the per-frame luma and of the per-frame
    # chroma (max - min), both unquantised float.
    acc_lum = np.zeros((h, w), dtype=np.float64)  # streaming: one frame in memory at a time
    acc_chr = np.zeros((h, w), dtype=np.float64)
    for f in source_frames:
        if cancel_check is not None:
            cancel_check()
        ff = np.asarray(f, dtype=np.float64)
        acc_lum += 0.299 * ff[:, :, 2] + 0.587 * ff[:, :, 1] + 0.114 * ff[:, :, 0]
        acc_chr += ff.max(axis=2) - ff.min(axis=2)
    n_fr = max(1, len(source_frames))
    mean_lum = (acc_lum / n_fr).astype(np.float32)
    mean_chroma = (acc_chr / n_fr).astype(np.float32)
    del acc_lum, acc_chr

    score_map = np.zeros((h, w), dtype=np.float32)  # raw map: luminance contrast + local chroma excess
    signed_map = np.zeros((h, w), dtype=np.float32)  # signed weighted contrast of the winning scale (+ dark cavity, - glint)
    best_rad = np.full((h, w), radii[1], dtype=np.int32)
    best_lum = np.zeros((h, w), dtype=np.float32)  # |luminance contrast| of the winning radius
    valid = h > 2 * margin and w > 2 * margin

    for r_in in radii:
        if cancel_check is not None:
            cancel_check()
        k_in = 2 * r_in + 1
        r_out = int(round(r_in * 1.85))
        k_out = 2 * r_out + 1
        area_in = float(k_in * k_in)
        area_tot = float(k_out * k_out)

        def ring_mean(img: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            a_in = cv2.boxFilter(img, cv2.CV_32F, (k_in, k_in))
            a_out = cv2.boxFilter(img, cv2.CV_32F, (k_out, k_out))
            return a_in, (a_out * area_tot - a_in * area_in) / max(1.0, area_tot - area_in)

        avg_in, avg_ring = ring_mean(mean_lum)
        chr_in, chr_ring = ring_mean(mean_chroma)

        l_l = np.roll(mean_lum, r_in, axis=1)
        l_r = np.roll(mean_lum, -r_in, axis=1)
        l_t = np.roll(mean_lum, r_in, axis=0)
        l_b = np.roll(mean_lum, -r_in, axis=0)
        rim_std = np.std(np.stack([l_l, l_r, l_t, l_b], axis=0), axis=0)
        sym_w = 1.0 / (1.0 + rim_std / 28.0)

        diff = avg_ring - avg_in
        lum_signed = np.where(diff > 0, 1.25 * diff, 0.7 * diff) * sym_w
        lum_term = np.abs(lum_signed)
        chroma_term = np.maximum(0.0, chr_in - chr_ring) * 0.35 * sym_w
        sc = lum_term + chroma_term

        # Colour may raise the heat map but must never choose the radius or replace the signed luminance
        # contrast: the cavity detector gates and ranks on luminance alone (T1.3).
        score_map = np.maximum(score_map, sc)
        better = lum_term > best_lum
        best_lum = np.where(better, lum_term, best_lum)
        signed_map = np.where(better, lum_signed, signed_map)
        best_rad = np.where(better, r_in, best_rad)

    candidates: list[dict[str, Any]] = []
    texture_rejected: list[dict[str, Any]] = []
    omitted = 0
    peaks_total = 0
    peak_raw = 0.0
    peak_z = 0.0
    median = mad_sigma = texture_floor = 0.0
    if valid:
        score_map[:margin, :] = 0
        score_map[-margin:, :] = 0
        score_map[:, :margin] = 0
        score_map[:, -margin:] = 0
        signed_map[:margin, :] = 0
        signed_map[-margin:, :] = 0
        signed_map[:, :margin] = 0
        signed_map[:, -margin:] = 0
        # z is taken on the UNRECTIFIED signed contrast: zero-mean noise then has median ~0 and a real
        # spread, so z measures significance (the rectified map is mostly zeros and gives a tiny MAD).
        inner = signed_map[margin:-margin, margin:-margin]
        median = float(np.median(inner))
        mad_sigma = max(1.4826 * float(np.median(np.abs(inner - median))), 1e-3)
        peak_raw = float(np.max(np.abs(inner)))
        peak_z = float(np.max(np.abs(inner - median))) / mad_sigma
        # Pass 1: strongest significant peaks (z and contrast gates), each masking its footprint.
        work = np.abs(signed_map)  # ranked by luminance contrast; colour never ranks one
        keep = np.ones((h, w), dtype=bool)  # False inside a significant peak's footprint
        pre: list[tuple[int, int, float, float]] = []
        for _ in range(B9_MAX_PEAKS):
            py, px = np.unravel_index(np.argmax(work), work.shape)
            if float(work[py, px]) <= 0.0:
                break
            contrast = abs(float(signed_map[py, px]))
            z = abs(float(signed_map[py, px]) - median) / mad_sigma
            if z < B9_Z_MIN or contrast < B9_CONTRAST_MIN:
                break
            pre.append((int(px), int(py), contrast, z))
            half = max(min_dist, int(round(B9_FOOTPRINT * round(int(best_rad[py, px]) * 1.85))))
            y0, y1 = max(0, py - half), min(h, py + half)
            x0, x1 = max(0, px - half), min(w, px + half)
            keep[y0:y1, x0:x1] = False
            work[y0:y1, x0:x1] = 0.0
        # Disclosure: further peaks with contrast >= the floor that the z gate suppresses (they do not
        # shape the texture floor).
        suppressed: list[tuple[int, int, float, float]] = []
        for _ in range(B9_MAX_CANDIDATES):
            py, px = np.unravel_index(np.argmax(work), work.shape)
            contrast = abs(float(signed_map[py, px]))
            if contrast < B9_CONTRAST_MIN:
                break
            suppressed.append((int(px), int(py), contrast, abs(float(signed_map[py, px]) - median) / mad_sigma))
            half = max(min_dist, int(round(B9_FOOTPRINT * round(int(best_rad[py, px]) * 1.85))))
            work[max(0, py - half):min(h, py + half), max(0, px - half):min(w, px + half)] = 0.0
        peaks_total = len(pre)
        # Pass 2: the texture floor is the clip's own background, measured with those footprints
        # excluded so lenses cannot inflate it (and reject themselves).
        bg = np.abs(signed_map[margin:-margin, margin:-margin])[keep[margin:-margin, margin:-margin]]
        if bg.size < 100:
            bg = np.abs(inner).ravel()
        texture_floor = float(np.percentile(bg, B9_TEXTURE_PCT))
        for px, py, contrast, z in suppressed:
            texture_rejected.append({"x": px, "y": py, "score": round(contrast, 2), "z": round(z, 2),
                                     "texture_ratio": round(contrast / max(texture_floor, 1e-6), 2),
                                     "reason": "z below threshold"})
        for px, py, contrast, z in pre:
            ratio = contrast / max(texture_floor, 1e-6)
            if contrast < B9_TEXTURE_RATIO * texture_floor:
                texture_rejected.append({"x": px, "y": py, "score": round(contrast, 2), "z": round(z, 2),
                                         "texture_ratio": round(ratio, 2),
                                         "reason": "texture ratio below threshold"})
                continue
            src_xy = None
            if rect_to_source is not None:
                v = np.asarray(rect_to_source, dtype=np.float64) @ np.array([float(px), float(py), 1.0])
                if abs(v[2]) > 1e-12:
                    src_xy = [round(float(v[0] / v[2]), 2), round(float(v[1] / v[2]), 2)]
            if len(candidates) >= B9_MAX_CANDIDATES:
                omitted += 1
                continue
            candidates.append(
                {
                    "x": px, "y": py, "radius": int(best_rad[py, px]),
                    "score": round(contrast, 2), "z": round(float(z), 2), "source_xy": src_xy,
                    "texture_ratio": round(ratio, 2),
                }
            )

    # Heat map on a fixed scale (4x the contrast floor), not on the clip maximum.
    norm_map = np.clip(score_map / (4.0 * B9_CONTRAST_MIN), 0.0, 1.0)
    heat_u8 = np.clip(norm_map * sensitivity * 0.72 * 255.0, 0, 255).astype(np.uint8)
    heat_bgr = cv2.applyColorMap(heat_u8, cv2.COLORMAP_INFERNO).astype(np.float32)
    alpha_map = np.where(norm_map > 0.35, 0.52 * norm_map, 0.12 * norm_map)[:, :, None]

    keep_map, heat_part = 1.0 - alpha_map, heat_bgr * alpha_map  # identical for every frame
    with StreamedOutput(out_dir / "lens_glint_detector.mp4", fps, len(source_frames)) as out:
        def render(i: int) -> np.ndarray:
            vis = source_frames[i].astype(np.float32) * keep_map
            vis += heat_part
            vis = np.clip(vis, 0, 255, out=vis).astype(np.uint8)
            for idx, cand in enumerate(candidates):
                color = (238, 211, 34) if idx == 0 else (36, 191, 251)
                cx, cy, rad = cand["x"], cand["y"], cand["radius"] + 4
                cv2.circle(vis, (cx, cy), rad, color, 2, cv2.LINE_AA)
                cv2.line(vis, (cx - rad - 6, cy), (cx - max(3, rad - 3), cy), color, 1, cv2.LINE_AA)
                cv2.line(vis, (cx + max(3, rad - 3), cy), (cx + rad + 6, cy), color, 1, cv2.LINE_AA)
                cv2.line(vis, (cx, cy - rad - 6), (cx, cy - max(3, rad - 3)), color, 1, cv2.LINE_AA)
                cv2.line(vis, (cx, cy + max(3, rad - 3)), (cx, cy + rad + 6), color, 1, cv2.LINE_AA)
            return vis

        for vis in parallel_frames(render, len(source_frames), cancel_check):
            out.add(vis)
        vid_path, mid, _ = out.finish()

    out_path = out_dir / "lens_glint_detector.png"
    cv2.imwrite(str(out_path), mid)
    item: dict[str, Any] = {
        "id": "b9_lens_glint",
        "branch": "B9_LENS_GLINT",
        "tier": "FORENSIC",
        "title": f"B9 · Lens Glint & Cavity Detector ({len(candidates)} hits"
        + (f", {len(texture_rejected)} suppressed by texture/z gate)" if texture_rejected else ")"),
        "path": out_path,
        "metrics": {
            "candidate_count": len(candidates),
            "peak_score": round(peak_raw, 2),
            "peak_z": round(float(peak_z), 2),
            "candidates": candidates,
            "texture_rejected": texture_rejected,
            "texture_rejected_count": len(texture_rejected),
            "cap_reached": omitted > 0,
            "candidates_omitted": omitted,
            "significant_peaks": peaks_total,
            "peak_bound_reached": peaks_total >= B9_MAX_PEAKS,
            "limits": B9_LIMITS,
            "thresholds": {
                "z_min": B9_Z_MIN, "contrast_min": B9_CONTRAST_MIN,
                "texture_pct": B9_TEXTURE_PCT, "texture_ratio": B9_TEXTURE_RATIO,
                "max_candidates": B9_MAX_CANDIDATES, "max_peaks": B9_MAX_PEAKS, "footprint": B9_FOOTPRINT,
                "radii_scale": round(scale, 4), "radii": radii, "min_dist": min_dist,
                "reference_width": int(B9_REF_WIDTH),
            },
            "texture_floor": round(texture_floor, 3),
            "score_median": round(median, 3),
            "score_sigma": round(mad_sigma, 3),
            "score_units": (
                "symmetry-weighted luminance contrast in levels (x1.25 dark cavity, x0.7 glint; not normalised by the "
                "clip maximum); z = |signed contrast - median| / (1.4826 MAD) over the signed (unrectified) map; "
                "a candidate also needs contrast >= texture_ratio x the texture_pct percentile of |signed contrast|"
            ),
            "source_xy_mapping": (
                "inverse B1 rectification homography; decoded-frame pixels in the reference frame (depends on "
                "analysis_res / decode width)"
                if rect_to_source is not None else "unavailable"
            ),
            "sensitivity_affects": "heat-map gain only (detection thresholds are fixed)",
        },
    }
    if vid_path is not None:
        item["video_path"] = vid_path
    return [item]


# ==============================================================================
# Branch B10: Eulerian Temporal Micro-Motion & LED Flicker Amplifier
# ==============================================================================
B10_FAST_HZ = 1.4   # upper edge of the 'mid' band (EMA cutoff)
B10_SLOW_HZ = 0.35  # lower edge of the 'mid' band / the 'low' band smoother


def b10_ema_alpha(cutoff_hz: float, fps: float) -> float:
    """One-pole smoothing weight for a cutoff in Hz at the clip's frame rate."""
    return 1.0 - math.exp(-2.0 * math.pi * cutoff_hz / max(1e-3, float(fps)))


def b10_tap_span(fps: float) -> int:
    """Frames either side for the 'high' band difference: about 1/15 s, as the old +-1 frame was at 15 fps."""
    return max(1, int(round(float(fps) / 15.0)))


B10_METHOD_NOTE = (
    "Temporal band-pass of the stabilised frames, multiplied by the gain and added back (soft-limited). The gain is "
    "applied to sensor and codec noise as well as to real motion, so visible shimmer is not evidence of motion on its "
    "own. frame_difference_reference is the median mean absolute difference between neighbouring frames, an upper bound "
    "on the noise level; energy_over_reference near or below 1 means the amplified energy is not distinguishable from it."
)
B4_METHOD_NOTE = (
    "Not super-resolution: no detail is recovered. Each frame is 0.60 x the median of its neighbouring frames "
    "+ 0.40 x a clip-wide median of up to 45 frames spread over the whole clip, upscaled bilinearly, bilateral-filtered "
    "and unsharp-masked. Anything present in fewer than half of the sampled frames (a person crossing a reflection, "
    "a moving light) is pulled toward the background in every frame, and the sharpening adds edge contrast that is not "
    "in the source. Compare with the raw frames before drawing conclusions from what appears or disappears."
)


def frame_difference_reference(frames: Any, pairs: int = 16) -> float | None:
    """Median over up to `pairs` evenly spaced neighbouring-frame pairs of the mean absolute difference (levels).
    Sensor and codec noise is part of it, and so is any real motion: it is an upper bound on the noise, a scale to
    read the enhancement metrics against, not a measured noise floor."""
    n = len(frames)
    if n < 2:
        return None
    idx = sorted({int(i) for i in np.linspace(0, n - 2, min(pairs, n - 1))})
    vals = [float(np.mean(np.abs(frames[i + 1].astype(np.float32) - frames[i].astype(np.float32)))) for i in idx]
    return float(np.median(vals))


def run_b10_temporal_amp(
    stabilized: Any,
    out_dir: Path,
    params: dict[str, Any],
    fps: float = 15.0,
    cancel_check: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = _as_frames(stabilized)
    if len(frames) < 2:
        return []

    gain = max(2.0, min(20.0, float(params.get("b10_gain", 8.0))))
    band = str(params.get("b10_band", "mid"))
    if band not in {"low", "mid", "high"}:
        band = "mid"

    T_n = len(frames)
    mean_img: np.ndarray | None = None
    if band == "low":  # only the low band needs the clip mean: one streaming pass
        acc = np.zeros(frames[0].shape, dtype=np.float64)
        for f in frames:
            if cancel_check is not None:
                cancel_check()
            acc += f
        mean_img = (acc / T_n).astype(np.float32)
        del acc
    # Filter constants are in Hz, so the same flicker is amplified the same at any frame rate.
    # (1.4 Hz / 0.35 Hz reproduce the old fixed 0.45 / 0.14 weights at 15 fps.)
    a_fast = b10_ema_alpha(B10_FAST_HZ, fps)
    a_slow = b10_ema_alpha(B10_SLOW_HZ, fps)
    tap = b10_tap_span(fps)
    # Start from the mean of the first frames, not frame 0, so the low band has no start-up transient.
    n_init = min(5, T_n)
    init = np.zeros(frames[0].shape, dtype=np.float32)
    for k in range(n_init):
        init += frames[k].astype(np.float32)
    ema_fast = init / n_init
    ema_slow = ema_fast.copy()
    energy_acc = 0.0

    with StreamedOutput(out_dir / f"temporal_amp_{band}.mp4", fps, T_n) as out:
        for t in range(T_n):
            if cancel_check is not None:
                cancel_check()
            cur = frames[t].astype(np.float32)
            ema_fast = a_fast * cur + (1.0 - a_fast) * ema_fast
            ema_slow = a_slow * cur + (1.0 - a_slow) * ema_slow

            if band == "high":
                prev_f = frames[max(0, t - tap)].astype(np.float32)
                next_f = frames[min(T_n - 1, t + tap)].astype(np.float32)
                delta = cur - (prev_f + cur + next_f) / 3.0
            elif band == "low":
                delta = ema_slow - mean_img
            else:
                delta = ema_fast - ema_slow

            energy_acc += float(np.mean(np.abs(delta)))
            mag = np.tanh((delta * gain) / 36.0) * 64.0
            out.add(np.clip(cur + mag, 0, 255).astype(np.uint8))
        vid_path, mid, _ = out.finish()

    mean_energy = round(energy_acc / max(1, T_n), 3)
    ref = frame_difference_reference(frames)
    out_path = out_dir / f"temporal_amp_{band}.png"
    cv2.imwrite(str(out_path), mid)

    return [
        {
            "id": "b10_temporal_amp",
            "branch": "B10_TEMPORAL_AMP",
            "tier": "FORENSIC",
            "title": f"B10 · Micro-Motion & Flicker Amp ({band} {int(round(gain))}×)",
            "path": out_path,
            "video_path": vid_path,
            "metrics": {
                "band": band, "gain": gain, "mean_temporal_energy": mean_energy,
                "fps": round(float(fps), 3), "fast_hz": B10_FAST_HZ, "slow_hz": B10_SLOW_HZ,
                "frame_difference_reference": None if ref is None else round(ref, 4),
                "energy_over_reference": None if not ref else round(mean_energy / ref, 3),
                "method_note": B10_METHOD_NOTE,
            },
        }
    ]


# ==============================================================================
# Report Compositors (Contact Sheet PNG & Synchronized Comparison Video)
# ==============================================================================
def build_contact_sheet(
    artifacts: list[dict[str, Any]], out_path: Path, header: list[str] | None = None
) -> dict[str, Any] | None:
    """A grid of every still. `header` lines (run, job, source SHA-256, time, engine) are printed on a band above the
    grid, so a sheet that is printed or pasted into a report still says which evidence and which run it came from."""
    panels = [
        (a["title"], Path(a["path"]))
        for a in artifacts
        if a.get("path") and Path(a["path"]).exists() and Path(a["path"]).suffix.lower() == ".png"
    ]
    if not panels:
        return None

    # Every still goes on the sheet, in a 3-column grid. Panels keep their aspect ratio.
    cell_w, cell_h, banner_h = 640, 420, 36
    cols = min(3, len(panels))
    rows = math.ceil(len(panels) / cols)
    font = _load_font(13)
    head_lines = [str(line) for line in (header or []) if line]
    head_h = 12 + 20 * len(head_lines) if head_lines else 0
    sheet = Image.new("RGB", (cols * cell_w, head_h + rows * (cell_h + banner_h)), (16, 20, 28))
    draw = ImageDraw.Draw(sheet)
    if head_lines:
        draw.rectangle([0, 0, sheet.width, head_h - 2], fill=(24, 32, 46))
        for k, line in enumerate(head_lines):
            draw.text((10, 8 + 20 * k), line[:200], fill=(125, 211, 252) if k == 0 else (203, 213, 225), font=font)

    for i, (title, path) in enumerate(panels):
        x, y = (i % cols) * cell_w, head_h + (i // cols) * (cell_h + banner_h)
        with Image.open(path) as src:  # one source image in memory at a time
            im = src.convert("RGB")
        scale = min(cell_w / im.width, cell_h / im.height)
        size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
        im = im.resize(size, Image.Resampling.LANCZOS)
        sheet.paste(im, (x + (cell_w - size[0]) // 2, y + banner_h + (cell_h - size[1]) // 2))
        draw.text((x + 10, y + 10), title[:72], fill=(235, 240, 245), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return {
        "id": "out_contact_sheet",
        "branch": "OUT_CONTACT_SHEET",
        "tier": "REPORT",
        "title": "Report · Annotated Forensic Contact Sheet (PNG)",
        "path": out_path,
    }


def _fit_height_keep_aspect(frame: np.ndarray, target_h: int) -> np.ndarray:
    h, w = frame.shape[:2]
    if h == target_h:
        return frame
    new_w = max(2, int(round((w * target_h / max(1, h)) / 2.0) * 2))
    return cv2.resize(frame, (new_w, target_h), interpolation=cv2.INTER_AREA)


def build_comparison_video(
    left_vid: Path, right_vid: Path, out_path: Path, fps: float = 15.0
) -> dict[str, Any] | None:
    """Side-by-side video streamed frame by frame from both MP4s (the shorter one holds its last
    frame), so memory is two frames regardless of length."""
    if not left_vid.exists() or not right_vid.exists():
        return None
    cap_l, cap_r = cv2.VideoCapture(str(left_vid)), cv2.VideoCapture(str(right_vid))
    try:
        n_l = int(cap_l.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        n_r = int(cap_r.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        ok_l, lf = cap_l.read()
        ok_r, rf = cap_r.read()
        if not ok_l or not ok_r or lf is None or rf is None:
            return None
        h = max(lf.shape[0], rf.shape[0])
        h_even = max(2, h - (h % 2))
        mid = max(n_l, n_r, 1) // 2
        thumb: np.ndarray | None = None
        i = 0
        with H264Writer(out_path, fps) as writer:
            while True:
                combo = np.hstack([_fit_height_keep_aspect(lf, h_even), _fit_height_keep_aspect(rf, h_even)])
                writer.write(combo)
                if i <= mid:
                    thumb = combo
                i += 1
                nl_ok, nlf = cap_l.read()
                nr_ok, nrf = cap_r.read()
                if not nl_ok and not nr_ok:
                    break
                if nl_ok and nlf is not None:
                    lf = nlf
                if nr_ok and nrf is not None:
                    rf = nrf
    finally:
        cap_l.release()
        cap_r.release()

    if out_path.exists() and out_path.stat().st_size > 0 and thumb is not None:
        thumb_path = out_path.with_suffix(".png")
        cv2.imwrite(str(thumb_path), thumb)
        return {
            "id": "out_composite_vid",
            "branch": "OUT_COMPOSITE_VID",
            "tier": "REPORT",
            "title": "Report · Synchronized Side-by-Side Comparison (MP4)",
            "path": thumb_path,
            "video_path": out_path,
        }
    return None


# ==============================================================================
# Asynchronous Pipeline Worker with Concurrency Semaphore
# ==============================================================================
def _prune_old_jobs(max_jobs: int = 200) -> None:
    if len(JOBS) <= max_jobs:
        return
    removable = [
        jid for jid, j in JOBS.items() if j.get("status") in {"completed", "error", "cancelled"}
    ]
    for jid in removable[: max(0, len(JOBS) - max_jobs)]:
        JOBS.pop(jid, None)


def _check_cancelled(job_id: str) -> None:
    with JOBS_LOCK:
        if JOBS.get(job_id, {}).get("cancel_requested"):
            raise JobCancelledError("Job cancelled by user.")


def _artifact_manifest_entries(
    item: dict[str, Any], run_dir: Path, run_id: str, with_hash: bool = True
) -> list[dict[str, Any]]:
    """Manifest entries for one branch artifact: the artifact itself, plus B5's unstamped internal
    image as its own EXPLORATORY entry so its hash is on record. `with_hash=False` is for the provisional
    entries a running job shows: no SHA-256 (the sealed manifest at the end carries them) and `provisional: true`."""
    p = Path(item["path"])
    rel = p.relative_to(run_dir).as_posix()
    branch = item["branch"]
    metrics_extra = {
        "engine": "python",
        "method": BRANCH_METHODS_PYTHON.get(branch, "python implementation"),
    }
    entry: dict[str, Any] = {
        "id": item["id"],
        "branch": branch,
        "tier": item["tier"],
        "title": item["title"],
        "rel_path": rel,
        "url": f"/api/runs/{run_id}/{rel}",
        "metrics": {**item.get("metrics", {}), **metrics_extra},
    }
    if with_hash:
        entry["sha256"] = sha256_file(p)
    else:
        entry["provisional"] = True
    if item.get("video_path") and Path(item["video_path"]).exists():
        vp = Path(item["video_path"])
        vrel = vp.relative_to(run_dir).as_posix()
        entry["video_rel_path"] = vrel
        entry["video_url"] = f"/api/runs/{run_id}/{vrel}"
        if with_hash:
            entry["video_sha256"] = sha256_file(vp)
    out = [entry]
    cp = item.get("clean_path")
    if cp and Path(cp).exists():
        crel = Path(cp).relative_to(run_dir).as_posix()
        out.append({
            "id": f"{item['id']}_clean_internal",
            "branch": branch,
            "tier": "EXPLORATORY",
            "title": f"{item['title']} (internal, unstamped; not for presentation)",
            "internal": True,
            "rel_path": crel,
            "url": f"/api/runs/{run_id}/{crel}",
            **({"sha256": sha256_file(Path(cp))} if with_hash else {"provisional": True}),
            "metrics": {**item.get("metrics", {}), **metrics_extra, "unstamped": True},
        })
    return out


@dataclass(frozen=True)
class StabilisedBranch:
    """A branch that reads the stabilised frames and needs nothing from other optional branches."""

    branch: str
    progress: int
    message: str
    stage: str
    out_dir: str
    # (job context, output directory) -> artifacts. The run function is looked up when called, so tests can replace it.
    run: Callable[[SimpleNamespace, Path], list[dict[str, Any]]]
    writes_video: bool = True


def _fps_and_cancel(c: SimpleNamespace) -> dict[str, Any]:
    return {"fps": c.fps, "cancel_check": c.cancel}


B2_BRANCH = StabilisedBranch(
    "B2_OPTICAL_FLOW", 38, "Computing B2 Dense Optical Flow Video & Parallax Divergence...", "B2 optical flow",
    "B2_optical_flow", lambda c, out: run_b2_optical_flow(c.frames, out, c.hw, c.params, **_fps_and_cancel(c)),
)
# These run after B3-B5 and before B6, in this order (it is also the artifact order in the manifest).
STABILISED_BRANCHES = (
    StabilisedBranch(
        "B7_SPECTRAL_CHROMA", 81, "Computing B7 Spectral Chroma & Decorrelation Stretch...", "B7 spectral chroma",
        "B7_spectral_chroma", lambda c, out: run_b7_spectral_chroma(c.frames, out, c.params, **_fps_and_cancel(c)),
    ),
    StabilisedBranch(
        "B8_GHOST_DECONV", 83, "Computing B8 Glass Ghosting Wiener Deconvolution...", "B8 ghost deconvolution",
        "B8_ghost_deconv",
        lambda c, out: run_b8_ghost_deconv(c.frames, out, c.params, skips=c.skips, log=c.log, **_fps_and_cancel(c)),
    ),
    StabilisedBranch(
        "B9_LENS_GLINT", 85, "Running B9 Lens Glint & Dark-Cavity Anomaly Detector...", "B9 lens glint",
        "B9_lens_glint",
        lambda c, out: run_b9_lens_glint(c.frames, out, c.params, rect_to_source=c.rect_to_source, **_fps_and_cancel(c)),
    ),
    StabilisedBranch(
        "B10_TEMPORAL_AMP", 86, "Running B10 Eulerian Micro-Motion & Flicker Amplifier...",
        "B10 temporal amplification", "B10_temporal_amp",
        lambda c, out: run_b10_temporal_amp(c.frames, out, c.params, **_fps_and_cancel(c)),
    ),
    StabilisedBranch(
        "B11_DARK_ENVELOPE", 87, "Computing B11 low-percentile dark envelope...", "B11 dark envelope",
        "B11_dark_envelope", lambda c, out: run_b11_dark_envelope(c.frames, out, c.params, cancel_check=c.cancel),
        writes_video=False,
    ),
    StabilisedBranch(
        "B12_IR_CHANNEL_ISO", 88, "Computing B12 near-IR / channel isolation...", "B12 IR channel isolation",
        "B12_ir_channel", lambda c, out: run_b12_ir_channel(c.frames, out, c.params, **_fps_and_cancel(c)),
    ),
)
# Which branch supplies the right-hand side of the comparison video: the first of these that wrote a video.
# B5 is last (exploratory, keeps its own banner).
COMPARISON_PRIORITY: tuple[str, ...] = (
    "B1_HOMOGRAPHY_RPCA", "B3_RETINEXFORMER", "B4_MULTIFRAME_SR",
    *(b.branch for b in STABILISED_BRANCHES if b.writes_video),
    B2_BRANCH.branch, "B5_WINDOWSEAT",
)
COMPARISON_EXCLUDED: dict[str, str] = {
    "B6_UNCERTAINTY_MAP": "a coherence map, not a candidate image",
    "B11_DARK_ENVELOPE": "writes stills only",
}


def _build_job_manifest(
    req: RunRequest, job_id: str, *, preview: bool, source_name: str, integrity: dict[str, Any],
    source_decode: dict[str, Any], branch_errors: list, branch_skips: list, warnings: list[str], out_fps: float,
    hw: dict[str, Any], unverified_fraction: float | None, per_frame_fractions: list[float],
    monitor: MemoryMonitor, planner: MemoryPlanner, artifacts: list[dict[str, Any]],
) -> dict[str, Any]:
    """The provenance record of one job. Nothing is written here; execute_job writes and seals it."""
    manifest = {
        "run_id": req.run_id,
        "job_id": job_id,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "version": APP_VERSION,
        "environment": collect_environment_info(),
        "manifest_schema": MANIFEST_SCHEMA,
        "mode": "preview" if preview else "forensic",
        "source_mode": "upload",
        "source_file": source_name,
        # The bytes the job started from (equal to the upload hash when verified). A change during
        # the job is recorded in source_integrity and never replaces this value.
        "source_sha256": integrity["sha256_at_job_start"],
        "source_integrity": integrity,
        # How completely the source was decoded; decode_warning is set when frames are missing.
        "source_decode": source_decode,
        "branch_errors": branch_errors,
        "branch_skips": branch_skips,
        "warnings": warnings,
        "time_range_sec": {
            "start": req.start_sec,
            "end": req.end_sec,
            "frame_step": max(1, min(30, int(req.params.get("frame_step", 1)))),
            "sampling_mode": str(req.params.get("sampling_mode", "step")),
            "output_fps": round(float(out_fps), 2),
        },
        "output_fps": round(float(out_fps), 2),
        "source_fps_hint": req.params.get("source_fps"),
        "source_fps_origin": req.params.get("source_fps_origin"),
        "roi_quad": req.roi_quad,
        "mask_outside_roi": req.mask_outside_roi,
        "case": {"case_id": req.case_id, "examiner": req.examiner},
        "selected_branches": req.branches,
        "parameters": req.params,
        "hardware": hw,
        "metrics": {
            "unverified_edge_fraction": unverified_fraction,
            "per_frame_unverified_edge_fraction": per_frame_fractions,
        },
        "engine_notes": ENGINE_NOTES,
        "resource_usage": {
            "note": (
                "Private (anonymous) resident memory of the server process, sampled every 0.1 s; "
                "process-wide, so concurrent jobs are included. File-backed frame stores are "
                "page cache and not counted."
            ),
            "peak_private_mb": monitor.overall_peak_mb(),
            "stages": monitor.stages,
            "frame_stores": planner.decisions,
        },
        "bundle_layout": BUNDLE_LAYOUT,
        "artifacts": artifacts,
    }
    if preview:
        manifest["preview_note"] = PREVIEW_NOTE
        manifest["preview_profile"] = dict(PREVIEW_PROFILE)
        for art in manifest["artifacts"]:
            art["tier"] = "EXPLORATORY"
            art["metrics"] = {**art.get("metrics", {}), "preview": True}
    return manifest


def execute_job(job_id: str, req: RunRequest) -> None:
    acquired = False
    cancel_cb = lambda: _check_cancelled(job_id)
    monitor: MemoryMonitor | None = None
    planner: MemoryPlanner | None = None

    try:
        while not JOB_SEMAPHORE.acquire(timeout=0.25):
            cancel_cb()
        acquired = True
        cancel_cb()

        preview = bool(req.params.get("preview"))
        if preview:
            req = req.model_copy(update={"params": {**req.params, **PREVIEW_PROFILE}})

        with JOBS_LOCK:
            JOBS[job_id]["status"] = "running"
            JOBS[job_id]["progress"] = 5
            JOBS[job_id]["logs"].append(
                PREVIEW_NOTE if preview else "Worker slot acquired; starting forensic pipeline..."
            )

        run_dir = safe_run_dir(req.run_id)
        src_files = sorted(p for p in (run_dir / "00_source").glob("*") if p.is_file())
        if not src_files:
            raise RuntimeError("Source media file not found in run workspace.")

        video_path = src_files[0]
        hw = probe_hardware()
        job_root = run_dir / "02_jobs" / job_id
        branches_root = job_root / "branches"
        comp_dir = job_root / "composites"
        branches_root.mkdir(parents=True, exist_ok=True)
        comp_dir.mkdir(parents=True, exist_ok=True)

        artifacts: list[dict[str, Any]] = []  # rebound to B1's list below; read by announce_finished_branches
        announced = [0]

        def announce_finished_branches() -> None:
            """Show each finished branch's artifacts to a page that is polling, before the whole job ends. These are
            provisional (unhashed, unsealed); the sealed manifest at the end is the record. Never fails the job."""
            try:
                fresh = artifacts[announced[0]:]
                announced[0] = len(artifacts)
                entries: list[dict[str, Any]] = []
                for item in fresh:
                    if Path(item["path"]).exists():
                        entries.extend(_artifact_manifest_entries(item, run_dir, req.run_id, with_hash=False))
                if entries:
                    with JOBS_LOCK:
                        JOBS[job_id].setdefault("partial_artifacts", []).extend(entries)
            except Exception:  # noqa: BLE001 - a display aid must not stop an analysis
                logger.exception("Job %s: could not announce finished branches", job_id)

        def log_step(msg: str, pct: int) -> None:
            cancel_cb()
            announce_finished_branches()  # the stage that just ended is complete once the next one starts
            logger.info("[%s] (%d%%) %s", job_id, pct, msg)
            with JOBS_LOCK:
                JOBS[job_id]["logs"].append(msg)
                JOBS[job_id]["progress"] = pct

        def log_note(msg: str) -> None:
            logger.info("[%s] %s", job_id, msg)
            with JOBS_LOCK:
                JOBS[job_id]["logs"].append(msg)

        integrity = check_source_integrity(run_dir, video_path)
        log_note(integrity["summary"])
        if integrity["status"] in ("MISMATCH", "RECORD_DAMAGED"):
            raise RuntimeError(integrity["summary"])
        monitor = MemoryMonitor()
        planner = MemoryPlanner(job_root / "_scratch", log_note)
        avail_gb, total_gb = read_system_memory_gb()
        if avail_gb is not None:
            log_note(
                f"Memory: {avail_gb:.2f} GB free of {total_gb or 0:.2f} GB. Streaming pipeline: frames are "
                "decoded, processed and encoded one at a time; whole clips are never held in RAM."
            )

        def stage(name: str) -> Any:
            return monitor.stage(name)  # type: ignore[union-attr]

        s_lbl = f"{req.start_sec:.2f}s" if req.start_sec is not None else "0.00s"
        e_lbl = f"{req.end_sec:.2f}s" if req.end_sec is not None else "END"
        range_label = (
            f"[{s_lbl}–{e_lbl}]"
            if (req.start_sec is not None or req.end_sec is not None)
            else "[Full Clip]"
        )
        mask_label = "Masked ROI" if req.mask_outside_roi else "Unmasked ROI"

        emit_b1 = "B1_HOMOGRAPHY_RPCA" in req.branches
        need_rpca = any(
            b in req.branches
            for b in (
                "B1_HOMOGRAPHY_RPCA",
                "B3_RETINEXFORMER",
                "B4_MULTIFRAME_SR",
                "B5_WINDOWSEAT",
                "B6_UNCERTAINTY_MAP",
            )
        )  # B7 and B9 read the stabilised frames, not RPCA output
        keep_rpca = need_rpca and any(
            b in req.branches
            for b in ("B3_RETINEXFORMER", "B4_MULTIFRAME_SR", "B5_WINDOWSEAT", "B6_UNCERTAINTY_MAP")
        )
        want_b6 = "B6_UNCERTAINTY_MAP" in req.branches
        log_step(f"Executing B1 Stabilization & RPCA {range_label} ({mask_label})...", 15)
        b1_dir = branches_root / "B1_homography_rpca"
        source_decode: dict[str, Any] = {}
        b1_geometry: dict[str, Any] = {}
        b1_warnings: list[str] = []
        if integrity["status"] == "unverified":
            b1_warnings.append(integrity["summary"])  # the examiner must see this, not only the manifest field
        with stage("B1 stabilization + RPCA") as st:
            artifacts, kf_dir, rpca_vid_frames, out_fps, stab_frames = run_b1_homography_rpca(
                video_path,
                req.roi_quad,
                b1_dir,
                req.params,
                start_sec=req.start_sec,
                end_sec=req.end_sec,
                start_frame=req.start_frame,
                end_frame=req.end_frame,
                mask_outside=req.mask_outside_roi,
                emit_rpca_artifacts=emit_b1,
                need_rpca=need_rpca,
                cancel_check=cancel_cb,
                planner=planner,
                keep_rpca_frames=keep_rpca,
                log=log_note,
                decode_report=source_decode,
                geometry=b1_geometry,
                warnings=b1_warnings,
            )
        log_note(st.summary())
        announce_finished_branches()  # B1 is complete: a polling page can show it while the other branches run
        stab_vid = b1_dir / "stabilized_mirror.mp4"
        rpca_lifted = b1_dir / "rpca_lowrank.png"  # the pure low-rank frame (name kept for B6 below)
        raw_ref = b1_dir / "raw_reference.png"

        branch_errors: list[dict[str, str]] = []

        def guarded(branch: str, default: Any, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
            """Run one optional branch. A failure is recorded (manifest `branch_errors`, job log) and the
            job goes on, so the branches that did succeed are still hashed and sealed. Cancellation
            and B1 (everything depends on it) stay fatal."""
            try:
                return fn(*args, **kwargs)
            except JobCancelledError:
                raise
            except Exception as exc:
                logger.exception("Job %s: %s failed", job_id, branch)
                branch_errors.append({"branch": branch, "error": str(exc)})
                log_note(f"ERROR: {branch} failed and was skipped: {exc}")
                return default

        branch_skips: list[dict[str, Any]] = []  # a branch that ran but wrote nothing, with why
        ctx = SimpleNamespace(
            frames=stab_frames, hw=hw, params=req.params, fps=out_fps, cancel=cancel_cb,
            skips=branch_skips, log=log_note, rect_to_source=b1_geometry.get("rect_to_source"),
        )

        def run_stabilised(spec: StabilisedBranch) -> None:
            if spec.branch not in req.branches:
                return
            log_step(spec.message, spec.progress)
            with stage(spec.stage) as st:
                artifacts.extend(guarded(spec.branch, [], spec.run, ctx, branches_root / spec.out_dir))
            log_note(st.summary())

        run_stabilised(B2_BRANCH)

        cand_for_b6: Path | None = None
        cand_frames_for_b6: Any = None
        cand_label = "B1_RPCA"
        # Which branch B6 audits: "auto" keeps the chain B3 -> B4 -> B5 (the last one that ran wins), anything else
        # names that one branch (b1_rpca = the low-rank frames against the raw reference).
        b6_pick = str(req.params.get("b6_candidate", "auto")).lower()
        if b6_pick not in B6_CANDIDATES:
            b6_pick = "auto"

        if "B3_RETINEXFORMER" in req.branches:
            log_step("Running B3 Retinex Low-Light Video Lift...", 55)
            with stage("B3 retinex") as st:
                b3_res, ret_vid_frames = guarded("B3_RETINEXFORMER", ([], None), run_b3_retinex,
                    kf_dir,
                    branches_root / "B3_retinexformer",
                    hw,
                    req.params,
                    video_frames=rpca_vid_frames,
                    fps=out_fps,
                    cancel_check=cancel_cb,
                    keep_store=(lambda n, h, w: planner.new_store("b3_retinex", n, h, w)) if want_b6 and b6_pick in ("auto", "b3") else None,
                )
            log_note(st.summary())
            artifacts.extend(b3_res)
            if b3_res and b6_pick in ("auto", "b3"):
                cand_for_b6 = b3_res[0]["path"]
                cand_frames_for_b6 = ret_vid_frames or rpca_vid_frames
                cand_label = "B3_Retinex"

        if "B4_MULTIFRAME_SR" in req.branches:
            log_step("Running B4 Multi-Frame 2× Temporal Video Restoration...", 68)
            # B3 runs first: if it produced the B6 candidate, B4's store is not needed; if B3 was not
            # selected or failed (guarded), B4 is the candidate and must keep its frames for the coherence video.
            keep_b4 = want_b6 and (b6_pick == "b4" or (b6_pick == "auto" and cand_for_b6 is None))
            with stage("B4 multi-frame restoration") as st:
                b4_res, sr_vid_frames = guarded("B4_MULTIFRAME_SR", ([], None), run_b4_multiframe_sr,
                    rpca_vid_frames,
                    branches_root / "B4_multiframe_sr",
                    req.params,
                    fps=out_fps,
                    cancel_check=cancel_cb,
                    keep_store=(lambda n, h, w: planner.new_store("b4_sr", n, h, w)) if keep_b4 else None,
                )
            log_note(st.summary())
            artifacts.extend(b4_res)
            if b4_res:
                log_step(f"B4 computed on {b4_res[0]['metrics']['compute']}.", 72)
            if b4_res and (b6_pick == "b4" or (b6_pick == "auto" and cand_for_b6 is None)):
                cand_for_b6 = b4_res[0]["path"]
                cand_frames_for_b6 = sr_vid_frames
                cand_label = "B4_SR"

        b5_sampled_idx: list[int] | None = None  # source frames B5 actually processed (None = all/aligned)
        if "B5_WINDOWSEAT" in req.branches:
            log_step("Running B5 WindowSeat DiT Dereflection Video [EXPLORATORY]...", 78)
            # Exploratory and dependent on external hardware and code: a failure is recorded and the
            # forensic branches are still sealed.
            try:
                with stage("B5 WindowSeat") as st:
                    b5_res, ws_clean_frames = run_b5_windowseat(
                        kf_dir,
                        branches_root / "B5_windowseat",
                        hw,
                        req.params,
                        video_frames=rpca_vid_frames,
                        fps=out_fps,
                        cancel_check=cancel_cb,
                    )
                log_note(st.summary())
            except JobCancelledError:
                raise
            except Exception as exc:
                logger.exception("Job %s: B5 failed", job_id)
                branch_errors.append({"branch": "B5_WINDOWSEAT", "error": str(exc)})
                log_note(f"ERROR: B5 WindowSeat failed and was skipped: {exc}")
            else:
                artifacts.extend(b5_res)
                if b5_res and b6_pick in ("auto", "b5"):
                    cand_for_b6 = b5_res[0].get("clean_path", b5_res[0]["path"])
                    cand_frames_for_b6 = ws_clean_frames if len(ws_clean_frames) > 1 else None
                    cand_label = "B5_WindowSeat"
                    b5_sampled_idx = (b5_res[0].get("metrics") or {}).get("sampled_indices")

        for spec in STABILISED_BRANCHES:
            run_stabilised(spec)

        hallucination_ratio: float | None = None  # None = not computed (B6 not run or failed), never 0.0
        per_frame_ratios: list[float] = []
        if "B6_UNCERTAINTY_MAP" in req.branches:
            if cand_for_b6 is None and rpca_lifted.exists():
                b6_ref = raw_ref
                b6_cand = rpca_lifted
                b6_ref_frames = stab_frames
                b6_cand_frames = rpca_vid_frames
                cand_label = "B1_RPCA_vs_Raw"
            else:
                b6_ref = rpca_lifted if rpca_lifted.exists() else raw_ref
                b6_cand = cand_for_b6
                b6_ref_frames = rpca_vid_frames
                b6_cand_frames = cand_frames_for_b6
                if cand_label == "B5_WindowSeat" and b5_sampled_idx and b6_ref_frames and b6_cand_frames:
                    # B5 ran on an even subsample: pair each output with ITS source frame, not frame i.
                    b6_ref_frames = IndexedFrames(b6_ref_frames, [i for i in b5_sampled_idx if i < len(b6_ref_frames)])

            if b6_cand is not None and b6_ref.exists():
                log_step(f"Computing B6 Cross-Branch Coherence Map & Video ({cand_label})...", 88)
                with stage("B6 coherence") as st:
                    b6_res, hallucination_ratio, per_frame_ratios = guarded("B6_UNCERTAINTY_MAP", ([], None, []), run_b6_uncertainty,
                        b6_ref,
                        b6_cand,
                        cand_label,
                        branches_root / "B6_uncertainty",
                        ref_frames=b6_ref_frames,
                        cand_frames=b6_cand_frames,
                        fps=out_fps,
                        cancel_check=cancel_cb,
                    )
                log_note(st.summary())
                if not b6_res and not any(e["branch"] == "B6_UNCERTAINTY_MAP" for e in branch_errors):
                    branch_errors.append({"branch": "B6_UNCERTAINTY_MAP", "error": "B6 produced no output (an input image could not be read)"})
                if b6_res:
                    wanted = {"b1_rpca": "B1_RPCA_vs_Raw", "b3": "B3_Retinex", "b4": "B4_SR", "b5": "B5_WindowSeat"}.get(b6_pick)
                    fell_back = wanted is not None and cand_label != wanted
                    b6_res[0].setdefault("metrics", {}).update({"candidate_requested": b6_pick, "candidate_fallback": fell_back})
                    if fell_back:
                        note = (f"B6 was asked to audit {wanted} but that branch produced nothing (not selected or failed); "
                                f"it audited {cand_label} instead.")
                        b1_warnings.append(note)
                        log_note("WARNING: " + note)
                artifacts.extend(b6_res)

        if "OUT_CONTACT_SHEET" in req.branches:
            log_step("Rendering Annotated Forensic Contact Sheet...", 93)
            with stage("contact sheet") as st:
                sheet_art = guarded(
                    "OUT_CONTACT_SHEET", None, build_contact_sheet, artifacts, comp_dir / "forensic_contact_sheet.png",
                    header=[
                        f"MirrorLab {APP_VERSION} (Python engine) · contact sheet of run {req.run_id}, job {job_id}",
                        *([f"Case {req.case_id or 'not recorded'} · Examiner {req.examiner or 'not recorded'}"] if (req.case_id or req.examiner) else []),
                        f"Source {video_path.name} · SHA-256 {integrity.get('sha256_at_job_start') or 'not recorded'}",
                        f"Made {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC · {range_label} · {mask_label}"
                        + (f" · integrity {integrity['status']}" if integrity.get("status") else ""),
                    ],
                )
            log_note(st.summary())
            if sheet_art:
                artifacts.append(sheet_art)

        if "OUT_COMPOSITE_VID" in req.branches:
            rpca_vid = b1_dir / "rpca_lowrank.mp4"
            ret_vid = branches_root / "B3_retinexformer" / "retinex_lifted.mp4"
            flow_vid = branches_root / "B2_optical_flow" / "optical_flow_h264.mp4"
            def _vid_of(branches: set[str]) -> Path | None:
                return next(
                    (
                        Path(a["video_path"])
                        for a in artifacts
                        if a.get("branch") in branches
                        and a.get("video_path")
                        and Path(a["video_path"]).exists()
                    ),
                    None,
                )

            # B1, B3 and B2 write several files; these are the ones to compare. Others: the branch's own artifact.
            named = {"B1_HOMOGRAPHY_RPCA": rpca_vid, "B3_RETINEXFORMER": ret_vid, "B2_OPTICAL_FLOW": flow_vid}
            candidates = (named[b] if b in named else _vid_of({b}) for b in COMPARISON_PRIORITY)
            right_vid = next((v for v in candidates if v is not None and v.exists()), None)
            if right_vid is not None:
                log_step("Encoding Synchronized Comparison Video...", 97)
                with stage("comparison video") as st:
                    vid_art = guarded("OUT_COMPOSITE_VID", None, build_comparison_video,
                        stab_vid, right_vid, comp_dir / "synchronized_comparison.mp4", fps=out_fps
                    )
                log_note(st.summary())
                if vid_art:
                    artifacts.append(vid_art)
            else:
                text = "no selected branch wrote a video that can be compared with the stabilised mirror"
                log_note(f"OUT_COMPOSITE_VID produced no output: {text}.")
                branch_skips.append({"branch": "OUT_COMPOSITE_VID", "reason": "no_comparable_video", "reason_text": text})

        announce_finished_branches()
        manifest_artifacts = []
        for item in artifacts:
            manifest_artifacts.extend(_artifact_manifest_entries(item, run_dir, req.run_id))

        _final_source_sha = sha256_file(video_path)
        source_changed = _final_source_sha != integrity.get("sha256_at_job_start")
        if source_changed:
            integrity["status"] = "MISMATCH"
            integrity["summary"] = (
                "Source integrity: MISMATCH - the source file changed while this job was running "
                f"(start {integrity.get('sha256_at_job_start')}, end {_final_source_sha}). Outputs are not "
                "attributable to a single source state."
            )
            log_note(integrity["summary"])
        integrity["sha256_at_job_end"] = _final_source_sha
        manifest = _build_job_manifest(
            req, job_id, preview=preview, source_name=video_path.name, integrity=integrity,
            source_decode=source_decode, branch_errors=branch_errors, branch_skips=branch_skips,
            warnings=b1_warnings, out_fps=out_fps, hw=hw, unverified_fraction=hallucination_ratio,
            per_frame_fractions=per_frame_ratios, monitor=monitor, planner=planner, artifacts=manifest_artifacts,
        )
        write_json_atomic(job_root / "manifest.json", manifest)
        # The bundle proves its files match this manifest, but only a hash held outside the archive proves the
        # manifest itself was not rewritten; report it so the examiner can record it in their case notes.
        manifest_sha = sha256_file(job_root / "manifest.json")
        write_manifest_seal(job_root / "manifest.json")
        log_note(f"Manifest SHA-256 {manifest_sha}. Record it outside the evidence folder: it anchors every artifact hash.")
        if source_changed:
            # The job's own manifest keeps the record; the run manifest (and so bundle.zip) is left alone.
            raise RuntimeError(integrity["summary"] + " Job failed; the run manifest was not updated.")
        if not preview:  # a preview never replaces the sealed run manifest the evidence bundle is built from
            write_json_atomic(run_dir / "manifest.json", manifest)
            write_manifest_seal(run_dir / "manifest.json")

        with JOBS_LOCK:
            JOBS[job_id]["status"] = "completed"
            JOBS[job_id]["progress"] = 100
            JOBS[job_id]["manifest"] = manifest
            JOBS[job_id]["manifest_sha256"] = manifest_sha
            peak = monitor.overall_peak_mb()
            JOBS[job_id]["logs"].append(
                f"Pipeline complete. Manifest sealed ({len(manifest_artifacts)} artifacts)."
                + (f" Peak private RAM {peak:.0f} MB." if peak is not None else "")
            )

    except JobCancelledError as exc:
        logger.info("Job %s cancelled", job_id)
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "cancelled"
            JOBS[job_id]["error"] = str(exc)
            JOBS[job_id]["logs"].append("CANCELLED: Job aborted by user request.")
    except Exception as exc:
        logger.exception("Job %s failed", job_id)
        with JOBS_LOCK:
            msg = str(exc)
            if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
                msg = f"Out of disk space while writing results ({exc}). Free space and run again; branches written so far remain on disk unsealed."
            JOBS[job_id]["status"] = "error"
            JOBS[job_id]["error"] = msg
            JOBS[job_id]["logs"].append(f"ERROR: {msg}")
    finally:
        if monitor is not None:
            monitor.stop()
        if planner is not None:
            planner.cleanup()  # scratch frame stores are working data, not evidence
        release_heap_to_os()
        if acquired:
            JOB_SEMAPHORE.release()


# ==============================================================================
# FastAPI Application, Hardened CORS & Optional API Token Middleware
# ==============================================================================
def _initial_cors_origins() -> list[str]:
    env_val = os.environ.get("MIRRORLAB_CORS_ORIGINS")
    if env_val:
        parsed = [o.strip() for o in env_val.split(",") if o.strip()]
        if parsed:
            return parsed
    return list(DEFAULT_CORS_ORIGINS)


app = FastAPI(title="MirrorLab Forensic Optical Backend", version=APP_VERSION)

UPLOAD_FORM_OVERHEAD_BYTES = 1 << 20  # multipart boundaries and part headers


class _UploadTooLargeError(HTTPException):
    """Raised inside the ASGI receive wrapper. As an HTTPException, FastAPI's body parsing re-raises it
    to its handler (413); if it escapes the app instead, UploadSizeLimitMiddleware answers 413 itself."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="Uploaded media exceeds 2 GB size limit.")


class UploadSizeLimitMiddleware:
    """Refuse an oversize /api/analyze body before Starlette spools it to a temp file."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST" or scope.get("path") != "/api/analyze":
            await self.app(scope, receive, send)
            return
        limit = MAX_UPLOAD_BYTES + UPLOAD_FORM_OVERHEAD_BYTES
        detail = "Uploaded media exceeds 2 GB size limit."
        declared = dict(scope.get("headers") or []).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await JSONResponse(status_code=413, content={"detail": detail})(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Any:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:  # chunked, or a false Content-Length
                    raise _UploadTooLargeError()
            return message

        started = False

        async def tracking_send(message: Any) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _UploadTooLargeError:
            if started:
                raise
            await JSONResponse(status_code=413, content={"detail": detail})(scope, receive, send)


app.add_middleware(UploadSizeLimitMiddleware)


@app.middleware("http")
async def api_token_guard(request: Request, call_next: Any) -> Any:
    # The page at "/" stays open (the token is typed into it). The API and its generated documentation do not.
    path = request.url.path
    protected = path.startswith(("/api/", "/docs", "/redoc")) or path == "/openapi.json"
    if API_TOKEN and protected and request.method != "OPTIONS":
        provided = request.headers.get("X-MirrorLab-Token", "")
        if not provided:
            auth = request.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                provided = auth[7:].strip()
        # Compare bytes: compare_digest rejects non-ASCII str. Header text is latin-1 decoded bytes.
        if not provided or not hmac.compare_digest(
            provided.encode("latin-1", "replace"), API_TOKEN.encode("utf-8")
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Unauthorized: missing or invalid X-MirrorLab-Token."},
            )
    return await call_next(request)


ALLOWED_ORIGINS: list[str] = _initial_cors_origins()
LOOPBACK_HOST_HEADERS = {"127.0.0.1", "localhost", "[::1]"}
RESTRICT_HOST = True  # loopback bind: accept only loopback Host headers (DNS rebinding)


def _split_host_header(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):
        return value[: value.find("]") + 1] if "]" in value else value
    return value.split(":", 1)[0]


class HostGuardMiddleware:
    """Answer 400 to a Host header that is not loopback while the server is bound to loopback."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket") and RESTRICT_HOST:
            host = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1")
            if _split_host_header(host) not in LOOPBACK_HOST_HEADERS:
                await PlainTextResponse("Invalid host header", status_code=400)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class OriginGuardMiddleware:
    """Refuse requests from a foreign or null Origin, so a web page cannot use this server.

    An Origin equal to the request's own Host (the UI served by this backend) is same-origin and
    always passes. /api/health stays readable; any other /api route, and any state-changing
    request, needs an allowed Origin when an Origin header is present. Requests without an
    Origin header (curl, scripts, same-origin GET) are unaffected.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            origin = headers.get(b"origin", b"").decode("latin-1")
            method = scope.get("method", "GET")
            path = scope.get("path", "")
            if origin and method != "OPTIONS" and origin not in ALLOWED_ORIGINS:
                host = headers.get(b"host", b"").decode("latin-1").strip().lower()
                parsed_origin = urlsplit(origin)
                req_scheme = str(scope.get("scheme") or "http").lower()
                same_origin = (
                    origin != "null"
                    and bool(host)
                    and parsed_origin.netloc.lower() == host
                    and parsed_origin.scheme.lower() == req_scheme
                )
                guarded = (path.startswith("/api/") and path != "/api/health") or method not in ("GET", "HEAD")
                if guarded and not same_origin:
                    await JSONResponse(
                        status_code=403,
                        content={
                            "detail": f"Cross-origin request from {origin!r} refused. Allow it with "
                            "--cors-origins (or --allow-file-origin for file:// pages)."
                        },
                    )(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def configure_security(
    origins: list[str], allow_file_origin: bool = False, restrict_host: bool = True
) -> None:
    """Set the allowed origins and Host policy, and rebuild the stack with CORS outermost."""
    global ALLOWED_ORIGINS, RESTRICT_HOST
    origins = [o for o in origins if o != "null"]
    if allow_file_origin:
        origins.append("null")
    ALLOWED_ORIGINS = origins
    RESTRICT_HOST = restrict_host
    ours = (CORSMiddleware, HostGuardMiddleware, OriginGuardMiddleware)
    app.middleware_stack = None  # allow re-adding after the app has started
    app.user_middleware = [m for m in app.user_middleware if m.cls not in ours]
    app.add_middleware(OriginGuardMiddleware)
    app.add_middleware(HostGuardMiddleware)
    app.add_middleware(  # added last = outermost, so 400/401/403 answers carry CORS headers too
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-MirrorLab-Token"],
    )
    app.middleware_stack = None


def configure_cors_origins(origins: list[str]) -> None:
    configure_security(origins, allow_file_origin="null" in origins, restrict_host=RESTRICT_HOST)


configure_security(ALLOWED_ORIGINS)  # also applies under `uvicorn MirrorLab:app`


def _analyze_uploaded_media(
    dst_path: Path,
    start_sec: float | None,
    end_sec: float | None,
    max_preview_frames: int = 300,
    start_frame: int | None = None,
    end_frame: int | None = None,
    frame_step: int = 1,
    sampling_mode: str = "step",
    max_preview_width: int = 560,
    roi_override: list[list[int]] | None = None,
    precomputed_sha256: str | None = None,
    source_fps: float | None = None,
    source_fps_origin: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    clamped_preview = (
        MAX_ANALYSIS_FRAMES
        if int(max_preview_frames) <= 0
        else max(1, min(MAX_ANALYSIS_FRAMES, int(max_preview_frames)))
    )
    need, est_w, est_h, est_n = estimate_decode_bytes(
        dst_path, clamped_preview, frame_step, start_frame, end_frame, start_sec, end_sec, source_fps
    )
    ram_gate(
        need,
        f"decoding {est_n} frames at {est_w}x{est_h}",
        "Import fewer frames (set a Frame Budget), use a larger Import Step, or trim the time range.",
    )
    return decode_and_analyze(
        dst_path,
        probe_hardware(),
        roi_override=roi_override,
        include_previews=True,
        max_preview_width=max_preview_width,
        precomputed_sha256=precomputed_sha256,
        max_frames=clamped_preview,
        start_sec=start_sec,
        end_sec=end_sec,
        start_frame=start_frame,
        end_frame=end_frame,
        frame_step=max(1, min(30, int(frame_step))),
        sampling_mode="autofit" if sampling_mode == "autofit" else "step",
        source_fps=source_fps,
        source_fps_origin=source_fps_origin,
    )


@app.get("/")
def root() -> Any:
    exact_candidates = (
        "index.html",
        "mirrorlab_forensic_optical_workbench.html",
        "mirrorlab_workbench.html",
    )
    for name in exact_candidates:
        ui_path = BASE_SCRIPT_DIR / name
        if ui_path.is_file():
            return FileResponse(ui_path)
    html_matches = [
        p
        for p in BASE_SCRIPT_DIR.glob("*.html")
        if p.is_file() and "mirrorlab" in p.name.lower() and "workbench" in p.name.lower()
    ]
    if html_matches:
        html_matches.sort(key=lambda p: p.name.lower(), reverse=True)
        return FileResponse(html_matches[0])
    return {
        "service": "MirrorLab Forensic Optical Backend",
        "version": APP_VERSION,
        "status": "ok",
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    free = disk_free_bytes()
    return {
        "status": "ok",
        "version": APP_VERSION,
        "hardware": probe_hardware(),
        "disk_free_gb": round(free / (1024**3), 2) if free is not None else None,
        "disk_reserve_gb": round(DISK_RESERVE_BYTES / (1024**3), 2),
        "max_concurrent_jobs": JOB_SLOTS,
        "max_runs_gb": MAX_RUNS_GB,
    }


def sanitize_upload_name(filename: str) -> str:
    """A storage-safe file name: no path parts, control characters, spaces or leading dots (the extension is
    kept, the decoder is chosen by it). An empty result becomes upload.bin."""
    base = re.split(r"[\\/]", filename.replace("\x00", "_"))[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")[:120]
    return cleaned or "upload.bin"


def _store_upload(src_file: Any, dst_path: Path) -> tuple[int, str]:
    """Copy the spooled upload into the run, hashing every byte. Returns (size, SHA-256)."""
    total = 0
    hasher = hashlib.sha256()
    with open(dst_path, "wb") as out_f:
        while chunk := src_file.read(1 << 20):
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Uploaded media exceeds 2 GB size limit.")
            hasher.update(chunk)
            out_f.write(chunk)
    return total, hasher.hexdigest()


@app.post("/api/analyze")
async def api_analyze(
    request: Request,
    file: UploadFile = File(...),
    start_sec: float | None = None,
    end_sec: float | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    max_preview_frames: int = Query(default=300, ge=0, le=10000),
    frame_step: int = Query(default=1, ge=1, le=30),
    sampling_mode: str = Query(default="step", pattern="^(step|autofit)$"),
    max_preview_width: int = Query(default=560, ge=64, le=1920),
    source_fps: float | None = Query(default=None, ge=0.1, le=1000.0),
    source_fps_origin: str | None = Query(default=None, max_length=64),
) -> JSONResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    if start_sec is not None and start_sec < 0:
        raise HTTPException(status_code=400, detail="start_sec must be >= 0.")
    if end_sec is not None and end_sec < 0:
        raise HTTPException(status_code=400, detail="end_sec must be >= 0.")
    if start_sec is not None and end_sec is not None and end_sec < start_sec:
        raise HTTPException(status_code=400, detail="end_sec must be >= start_sec.")
    if start_frame is not None and start_frame < 0:
        raise HTTPException(status_code=400, detail="start_frame must be >= 0.")
    if end_frame is not None and end_frame < 0:
        raise HTTPException(status_code=400, detail="end_frame must be >= 0.")
    if start_frame is not None and end_frame is not None and end_frame < start_frame:
        raise HTTPException(status_code=400, detail="end_frame must be >= start_frame.")

    safe_name = sanitize_upload_name(file.filename)

    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    refusal = await run_in_threadpool(_quota_refusal, max(0, declared))
    if refusal is not None:
        raise refusal
    refusal = _disk_refusal(max(0, declared), "this upload")
    if refusal is not None:
        raise refusal

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_id = f"{ts}_{uuid.uuid4().hex[:8]}"
    run_dir = safe_run_dir(run_id)
    src_dir = run_dir / "00_source"

    hold = run_in_use(run_id)  # a concurrent upload's quota pass must not prune this one
    hold.__enter__()
    total_written, source_sha = 0, None
    try:
        src_dir.mkdir(parents=True, exist_ok=True)
    except BaseException:
        hold.__exit__(None, None, None)
        raise
    dst_path = src_dir / safe_name

    def discard(reason: str) -> str:
        """Remove this upload's workspace, leaving a record of what was removed; returns that record as text."""
        shutil.rmtree(run_dir, ignore_errors=True)
        if not source_sha or not total_written:
            return ""
        _log_deletion(run_id, f"{reason} sha256={source_sha}", total_written)
        return f" (Uploaded file: {total_written} bytes, SHA-256 {source_sha}; the stored copy was removed.)"

    try:
        await file.seek(0)
        total_written, source_sha = await run_in_threadpool(_store_upload, file.file, dst_path)
        if total_written == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        refusal = await run_in_threadpool(_quota_refusal, 0)  # the stored upload is now counted
        if refusal is not None:
            raise refusal  # the handler below removes only this run's own directory
        write_source_integrity_record(run_dir, dst_path, source_sha, total_written)

        media_meta, analysis = await run_in_threadpool(
            _analyze_uploaded_media,
            dst_path,
            start_sec,
            end_sec,
            max_preview_frames,
            start_frame,
            end_frame,
            frame_step,
            sampling_mode,
            max_preview_width,
            None,
            source_sha,
            source_fps,
            source_fps_origin,
        )
        pruned_runs = await run_in_threadpool(_enforce_runs_disk_quota, run_id)
    except HTTPException:
        shutil.rmtree(run_dir, ignore_errors=True)  # quota or empty upload: the response already says why
        raise
    except MemoryError as exc:
        raise HTTPException(status_code=413, detail=str(exc) + discard("analyze_refused_memory")) from exc
    except OSError as exc:
        if getattr(exc, "errno", None) == 28:  # ENOSPC
            raise HTTPException(
                status_code=507,
                detail="The disk filled up while storing the upload; nothing was kept. Free space and upload again."
                + discard("analyze_disk_full"),
            ) from exc
        raise HTTPException(status_code=422, detail=f"Media analysis failed: {exc}" + discard("analyze_failed")) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Media analysis failed: {exc}" + discard("analyze_failed")) from exc
    finally:
        hold.__exit__(None, None, None)

    return JSONResponse(
        {
            "run_id": run_id,
            "media": media_meta,
            "analysis": analysis,
            "pruned_runs": pruned_runs,
        }
    )


@app.post("/api/reimport_range")
@_holds_run
async def api_reimport_range(req: ReimportRangeRequest) -> JSONResponse:
    run_dir = safe_run_dir(req.run_id)
    src_files = sorted(p for p in (run_dir / "00_source").glob("*") if p.is_file())
    if not src_files:
        raise HTTPException(status_code=404, detail="Source media not found in run workspace.")

    await run_in_threadpool(verify_source_for_route, run_dir, src_files[0])
    try:
        media_meta, analysis = await run_in_threadpool(
            _analyze_uploaded_media,
            src_files[0],
            req.start_sec,
            req.end_sec,
            req.max_preview_frames,
            req.start_frame,
            req.end_frame,
            req.frame_step,
            req.sampling_mode,
            req.max_preview_width,
            req.roi_quad,
            None,
            req.source_fps,
            req.source_fps_origin,
        )
    except MemoryError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Range re-import failed: {exc}") from exc

    return JSONResponse({"run_id": req.run_id, "media": media_meta, "analysis": analysis})


@app.post("/api/reanalyze_roi")
@_holds_run
def api_reanalyze_roi(req: ReanalyzeRoiRequest) -> JSONResponse:
    run_dir = safe_run_dir(req.run_id)
    src_files = sorted(p for p in (run_dir / "00_source").glob("*") if p.is_file())
    if not src_files:
        raise HTTPException(status_code=404, detail="Source media not found in run workspace.")

    verify_source_for_route(run_dir, src_files[0])
    try:
        media_meta, analysis = decode_and_analyze(
            src_files[0],
            probe_hardware(),
            roi_override=req.roi_quad,
            include_previews=False,
            max_frames=36,
            start_sec=req.start_sec,
            end_sec=req.end_sec,
            start_frame=req.start_frame,
            end_frame=req.end_frame,
            sampling_mode="autofit",
            source_fps=req.source_fps,
            source_fps_origin=req.source_fps_origin,
        )
    except MemoryError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"ROI re-analysis failed: {exc}") from exc

    return JSONResponse(
        {
            "run_id": req.run_id,
            "analysis": analysis,
            "media": {k: media_meta[k] for k in DECODE_COMPLETENESS_KEYS},
        }
    )


@app.post("/api/export_window_video")
@_holds_run
def api_export_window_video(req: WindowExportRequest) -> JSONResponse:
    run_dir = safe_run_dir(req.run_id)
    src_files = sorted(p for p in (run_dir / "00_source").glob("*") if p.is_file())
    if not src_files:
        raise HTTPException(status_code=404, detail="Source media not found in run workspace.")

    src_check = verify_source_for_route(run_dir, src_files[0], fresh=True)
    refusal = _disk_refusal(src_files[0].stat().st_size, "this export")
    if refusal is not None:
        raise refusal
    exp_dir = run_dir / "01_exports"
    exp_dir.mkdir(parents=True, exist_ok=True)
    out_name = f"window_clip_{uuid.uuid4().hex[:8]}.mp4"
    out_mp4 = exp_dir / out_name

    try:
        meta = export_selected_window_video(
            src_files[0],
            req.roi_quad,
            out_mp4,
            start_sec=req.start_sec,
            end_sec=req.end_sec,
            start_frame=req.start_frame,
            end_frame=req.end_frame,
            rectify=req.rectify,
            mask_outside=req.mask_outside_roi,
            max_frames=req.max_frames,
            frame_step=req.frame_step,
            sampling_mode=req.sampling_mode,
            adjust_fps=req.adjust_fps,
            source_fps=req.source_fps,
            source_fps_origin=req.source_fps_origin,
        )
    except MemoryError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Window video export failed: {exc}") from exc

    rel = str(out_mp4.relative_to(run_dir))
    try:
        integrity = json.loads((run_dir / SOURCE_INTEGRITY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        integrity = {}
    record = {
        "schema": "mirrorlab_window_export/1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "run_id": req.run_id,
        "source_file": src_files[0].name,
        "source_sha256": integrity.get("sha256"),
        "source_sha256_at_export": src_check.get("sha256_at_job_start"),
        "source_integrity_status": src_check.get("status"),
        "request": req.model_dump(),
        "output": rel,
        "output_sha256": meta["sha256"],
        "result": meta,
        "note": "Viewing copy: a re-encoded (lossy) clip of the source window, not an analysis result.",
    }
    write_json_atomic(out_mp4.with_suffix(".json"), record)
    return JSONResponse(
        {
            "run_id": req.run_id,
            "rel_path": rel,
            "url": f"/api/runs/{req.run_id}/{rel}",
            **meta,
        }
    )


@app.post("/api/run")
def api_run(req: RunRequest) -> dict[str, str]:
    run_dir = safe_run_dir(req.run_id)
    try:
        src_bytes = sum(p.stat().st_size for p in (run_dir / "00_source").glob("*") if p.is_file())
    except OSError:
        src_bytes = 0
    refusal = _disk_refusal(src_bytes, "this job's results")  # results are the same order of size as the source
    if refusal is not None:
        raise refusal
    job_id = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        # Checked under the lock that deletion takes, so the workspace cannot vanish once queued.
        if not run_dir.exists():
            raise HTTPException(status_code=404, detail=f"Run workspace '{req.run_id}' not found.")
        _prune_old_jobs()
        JOBS[job_id] = {
            "job_id": job_id,
            "run_id": req.run_id,
            "status": "queued",
            "progress": 2,
            "cancel_requested": False,
            "logs": [f"Queued job {job_id} for branches: {', '.join(req.branches)}"],
            "manifest": None,
            "error": None,
        }

    _job_executor().submit(execute_job, job_id, req)  # execute_job handles its own errors and cancellation
    return {"job_id": job_id, "run_id": req.run_id}


def _job_from_disk(job_id: str) -> dict[str, Any] | None:
    """A finished job whose in-memory record is gone (server restart): its sealed manifest on disk is the record.
    Only completed jobs have one; running, failed and cancelled jobs are not recoverable."""
    try:
        for run in RUNS_DIR.iterdir():
            mf = run / "02_jobs" / job_id / "manifest.json"
            if run.is_dir() and RUN_ID_RE.match(run.name) and mf.is_file():
                manifest = json.loads(mf.read_text(encoding="utf-8"))
                return {
                    "job_id": job_id, "run_id": run.name, "status": "completed", "progress": 100,
                    "logs": ["Recovered from the sealed manifest on disk (the server was restarted since this job ran)."],
                    "manifest": manifest, "error": None,
                    "manifest_sha256": hashlib.sha256(mf.read_bytes()).hexdigest(),
                }
    except (OSError, ValueError):
        return None
    return None


@app.get("/api/jobs")
def api_list_jobs(active: int = 0) -> dict[str, Any]:
    """Jobs this server knows about (memory only). With active=1, only queued and running ones, so a page that lost
    its job id (reload, dropped connection) can find the job again and cancel or follow it."""
    with JOBS_LOCK:
        rows = [
            {
                "job_id": j["job_id"],
                "run_id": j["run_id"],
                "status": j["status"],
                "progress": j["progress"],
                "last_log": j["logs"][-1] if j["logs"] else None,
            }
            for j in JOBS.values()
            if not active or j["status"] in {"queued", "running"}
        ]
    return {"jobs": rows}


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str) -> dict[str, str]:
    if not RUN_ID_RE.match(job_id):
        raise HTTPException(status_code=400, detail="Invalid job_id.")
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job["status"] in {"queued", "running"}:
            job["cancel_requested"] = True
            job["logs"].append("Cancellation requested...")
        return {"job_id": job_id, "status": job["status"]}


@app.get("/api/jobs/{job_id}")
def api_job_status(job_id: str) -> dict[str, Any]:
    if not RUN_ID_RE.match(job_id):
        raise HTTPException(status_code=400, detail="Invalid job_id.")
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            return {
                "job_id": job["job_id"],
                "run_id": job["run_id"],
                "status": job["status"],
                "progress": job["progress"],
                "logs": list(job["logs"]),
                "manifest": job["manifest"],
                "manifest_sha256": job.get("manifest_sha256"),
                "error": job["error"],
                # finished branches of a job that is still running (provisional, unhashed); the manifest has the final set
                "partial_artifacts": list(job.get("partial_artifacts", [])) if job["status"] in {"queued", "running"} else [],
            }
    recovered = _job_from_disk(job_id)
    if recovered is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return recovered


BUNDLE_LAYOUT = (
    "Every archive path equals the run-root-relative path of the file (a manifest's rel_path / "
    "video_rel_path), e.g. 02_jobs/<job>/branches/x.png. manifest.json is the run manifest (latest "
    "job); every job's own manifest is at 02_jobs/<job>/manifest.json. source_integrity.json carries "
    "the upload hash; 00_source/ is included only with ?include_source=1. CHECKSUMS.sha256 lists the "
    "manifest-recorded hashes after each file was verified against them; manifest.sha256 is the hash "
    "of manifest.json as stored in the bundle. verify_bundle.py (standard library only) re-checks all of it offline."
)


VERIFY_BUNDLE_PY = r"""#!/usr/bin/env python3
# MirrorLab evidence bundle verifier. Standard library only; no MirrorLab, FastAPI or OpenCV needed.
# Usage: python verify_bundle.py [BUNDLE.zip | UNZIPPED_DIR]   (default: the folder this file is in)
# Exit code 0 = every check passed; 1 = something is altered, missing or unreadable; 2 = bad usage.
# It checks: manifest.sha256 against manifest.json, every line of CHECKSUMS.sha256 against the file, and
# source_integrity.json against 00_source/ when the source was bundled. Get this script from a copy you trust:
# a tampered bundle could carry a tampered verifier.
import hashlib, hmac, io, json, os, sys, zipfile

def main(argv):
    args = list(argv[1:])
    key = os.environ.get("MIRRORLAB_SEAL_KEY", "").strip().encode("utf-8") or None
    if "--key" in args:
        i = args.index("--key")
        if i + 1 >= len(args):
            print("--key needs a key file name"); return 2
        try:
            with open(args[i + 1], "rb") as kf:
                key = kf.read().strip() or None
        except OSError as exc:
            print("Cannot read key file %s: %s" % (args[i + 1], exc)); return 2
        del args[i:i + 2]
    target = args[0] if args else os.path.dirname(os.path.abspath(__file__))
    zf = None
    if os.path.isfile(target) and zipfile.is_zipfile(target):
        zf = zipfile.ZipFile(target)
    elif not os.path.isdir(target):
        print("Not a zip file or folder: " + target); return 2
    try:
        names = set(zf.namelist()) if zf else {os.path.relpath(os.path.join(d, f), target).replace(os.sep, "/")
                                              for d, _, fs in os.walk(target) for f in fs}
        def opener(rel):
            return zf.open(rel) if zf else open(os.path.join(target, rel), "rb")
        def sha(rel):
            h = hashlib.sha256()
            with opener(rel) as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            return h.hexdigest()
        def read(rel):
            with opener(rel) as fh:
                return fh.read()
        bad, ok = [], 0
        def check(rel, expect):
            nonlocal ok
            if rel.startswith("/") or ".." in rel.split("/"):
                bad.append((rel, "unsafe path")); return
            if rel not in names:
                bad.append((rel, "MISSING")); return
            got = sha(rel)
            if got != expect:
                bad.append((rel, "ALTERED (expected %s.. got %s..)" % (expect[:12], got[:12])))
            else:
                ok += 1
        for need in ("manifest.json", "manifest.sha256", "CHECKSUMS.sha256"):
            if need not in names:
                bad.append((need, "MISSING"))
        if not bad:
            want = read("manifest.sha256").decode("utf-8", "replace").split()
            if not want:
                bad.append(("manifest.sha256", "EMPTY"))
            else:
                check("manifest.json", want[0])
            if "manifest.hmac" in names:
                tag = read("manifest.hmac").decode("utf-8", "replace").strip()
                if key is None:
                    print("note: manifest.hmac is present; give --key KEYFILE (or set MIRRORLAB_SEAL_KEY) to verify the seal")
                elif not hmac.compare_digest(hmac.new(key, read("manifest.json"), hashlib.sha256).hexdigest(), tag):
                    bad.append(("manifest.hmac", "SEAL DOES NOT MATCH the manifest and key"))
                else:
                    ok += 1
            elif key is not None:
                bad.append(("manifest.hmac", "MISSING although a key was given"))
            listed = set()
            for line in read("CHECKSUMS.sha256").decode("utf-8", "replace").splitlines():
                if line.strip():
                    digest, _, rel = line.partition("  ")
                    listed.add(rel); check(rel, digest.strip())
            if "source_integrity.json" in names:
                try:
                    rec = json.loads(read("source_integrity.json").decode("utf-8"))
                    if not isinstance(rec, dict):
                        raise ValueError("not an object")
                    src = "00_source/" + str(rec.get("file"))
                    if src in names:
                        check(src, rec.get("sha256", ""))
                    else:
                        print("note: the original source file is not in this bundle (it was exported without it)")
                except ValueError:
                    bad.append(("source_integrity.json", "unreadable"))
            for extra in sorted(names - listed - {"manifest.sha256", "manifest.hmac", "CHECKSUMS.sha256", "verify_bundle.py"}):
                if not extra.endswith("/") and not extra.startswith("00_source/"):
                    print("note: not covered by CHECKSUMS.sha256: " + extra)
        for rel, why in bad:
            print("FAIL  %s  %s" % (rel, why))
        print("%d file(s) verified, %d problem(s)" % (ok, len(bad)))
        return 1 if bad else 0
    finally:
        if zf is not None:
            zf.close()

if __name__ == "__main__":
    sys.exit(main(sys.argv))
"""


class BundleIntegrityError(Exception):
    """A manifest-listed file is missing, altered, or outside the run root; nothing is bundled."""

    def __init__(self, problems: list[dict[str, Any]]) -> None:
        super().__init__(f"{len(problems)} evidence file(s) failed verification")
        self.problems = problems


def _bundle_rel(rel: Any) -> str | None:
    """A manifest rel_path as a clean run-root-relative POSIX path, or None if it could escape."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\x00" in rel:
        return None
    pp = PurePosixPath(rel)
    if pp.is_absolute() or any(part in ("..", "") for part in pp.parts):
        return None
    return pp.as_posix()


def _manifest_file_entries(manifest: dict[str, Any], run_id: str, origin: str,
                           problems: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    """(rel_path, expected_sha256) for every file a manifest vouches for."""
    out: list[tuple[str, str | None]] = []
    prefix = f"/api/runs/{run_id}/"

    def add(rel: Any, sha: Any) -> None:
        clean = _bundle_rel(rel)
        if clean is None:
            problems.append({"path": str(rel), "status": "escapes_run_root", "listed_in": origin})
            return
        out.append((clean, sha if isinstance(sha, str) and sha else None))

    for art in manifest.get("artifacts", []):
        if art.get("rel_path"):
            add(art["rel_path"], art.get("sha256"))
        vrel = art.get("video_rel_path")
        if not vrel:
            vurl = art.get("video_url") or ""
            vrel = vurl[len(prefix):] if vurl.startswith(prefix) else None
        if vrel:
            add(vrel, art.get("video_sha256"))
    return out


def _build_evidence_bundle_zip(
    run_root: Path, run_id: str, include_source: bool = False, scope: str = "latest"
) -> Path:
    if not (run_root / "manifest.json").is_file():
        raise FileNotFoundError("No sealed manifest.json found in this run workspace.")
    bundle_dir = run_root / "01_exports"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    suffix = ("_with_source" if include_source else "") + ("_all_jobs" if scope == "all" else "")
    zip_path = bundle_dir / f"mirrorlab_evidence_{run_id}{suffix}.zip"
    # Built under a unique name and renamed into place, so a second request cannot truncate or
    # interleave with a bundle that is still being written or downloaded.
    tmp_path = bundle_dir / f".{zip_path.name}.{uuid.uuid4().hex[:8]}.part"
    try:
        _write_bundle(tmp_path, run_root, run_id, include_source, scope)
        os.replace(tmp_path, zip_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return zip_path


def _write_bundle(
    zip_path: Path, run_root: Path, run_id: str, include_source: bool = False, scope: str = "latest"
) -> None:
    def method(p: Path) -> int:  # PNG and MP4 are already compressed; deflating them only costs time
        return zipfile.ZIP_STORED if p.suffix.lower() in {".png", ".mp4"} else zipfile.ZIP_DEFLATED

    problems: list[dict[str, Any]] = []
    checks: list[tuple[str, str]] = []  # (archive path, verified sha256)

    def confined(rel: str) -> Path | None:
        p = (run_root / rel).resolve()
        return p if p.is_relative_to(run_root) else None

    # Manifests: the run manifest plus every job's own, each read once and bundled from those bytes.
    manifest_blobs: list[tuple[str, bytes, dict[str, Any]]] = []
    # scope="latest" bundles only the job the sealed root manifest points at, so an older job that failed
    # mid-write cannot block the current evidence; scope="all" archives and verifies every job.
    job_dirs = [d.name for d in sorted((run_root / "02_jobs").glob("*")) if d.is_dir()]
    if scope != "all":
        try:
            latest = json.loads((run_root / "manifest.json").read_text(encoding="utf-8")).get("job_id")
        except (OSError, ValueError):
            latest = None
        if isinstance(latest, str) and latest in job_dirs:
            job_dirs = [latest]
    candidates = ["manifest.json"] + [f"02_jobs/{name}/manifest.json" for name in job_dirs]
    for rel in candidates:
        p = confined(rel)
        if p is None:
            problems.append({"path": rel, "status": "escapes_run_root"})
            continue
        if not p.is_file():
            if rel == "manifest.json":
                raise FileNotFoundError("No sealed manifest.json found in this run workspace.")
            continue
        raw = p.read_bytes()
        try:
            manifest_blobs.append((rel, raw, json.loads(raw.decode("utf-8"))))
        except (ValueError, UnicodeDecodeError):
            problems.append({"path": rel, "status": "unreadable_manifest"})

    # What the manifests vouch for; the same file listed twice must carry the same hash.
    expected: dict[str, str | None] = {}
    for origin, _raw, manifest in manifest_blobs:
        for rel, sha in _manifest_file_entries(manifest, run_id, origin, problems):
            if rel in expected and expected[rel] != sha:
                problems.append({"path": rel, "status": "conflicting_hashes", "listed_in": origin})
            expected.setdefault(rel, sha)

    integrity: dict[str, Any] = {}
    integrity_raw: bytes | None = None
    ip = run_root / SOURCE_INTEGRITY_FILE
    if ip.is_file():
        integrity_raw = ip.read_bytes()
        try:
            integrity = json.loads(integrity_raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            problems.append({"path": SOURCE_INTEGRITY_FILE, "status": "unreadable_manifest"})
    # Window exports with their records (scope of the run, not of one job): the record vouches for the clip.
    records: list[tuple[str, bytes]] = []
    for rp in sorted((run_root / "01_exports").glob("window_clip_*.json")):
        raw = rp.read_bytes()
        try:
            rec = json.loads(raw.decode("utf-8"))
            expected[str(rec["output"])] = str(rec["output_sha256"])
        except (ValueError, UnicodeDecodeError, KeyError, TypeError):
            problems.append({"path": f"01_exports/{rp.name}", "status": "unreadable_manifest"})
            continue
        records.append((f"01_exports/{rp.name}", raw))
    source_arcs: list[str] = []
    if include_source:
        src_dir = run_root / "00_source"
        for sp in sorted(src_dir.glob("*")) if src_dir.is_dir() else []:
            if sp.is_file():
                arc = f"00_source/{sp.name}"
                source_arcs.append(arc)
                rec = integrity.get("sha256") if integrity.get("file") == sp.name else None
                expected[arc] = rec if isinstance(rec, str) and rec else None

    plan: list[tuple[str, Path, str]] = []
    for rel, sha in sorted(expected.items()):
        p = confined(rel)
        if p is None:
            problems.append({"path": rel, "status": "escapes_run_root"})
        elif not p.is_file():
            problems.append({"path": rel, "status": "missing", "expected": (sha or "")[:12]})
        elif sha is None:
            problems.append({"path": rel, "status": "no_recorded_hash"})
        else:
            plan.append((rel, p, sha))
    if problems:
        raise BundleIntegrityError(problems)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, p, sha in plan:
            # Hash while copying, so the bytes that were verified are the bytes that are bundled.
            h = hashlib.sha256()
            zi = zipfile.ZipInfo.from_file(p, rel)
            zi.compress_type = method(p)
            with open(p, "rb") as src, zf.open(zi, "w", force_zip64=True) as dst:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    h.update(chunk)
                    dst.write(chunk)
            actual = h.hexdigest()
            if actual != sha:
                problems.append({"path": rel, "status": "mismatch", "expected": sha[:12], "actual": actual[:12]})
            else:
                checks.append((rel, sha))
        if problems:
            raise BundleIntegrityError(problems)

        for rel, raw, _m in manifest_blobs:
            zf.writestr(rel, raw)
            checks.append((rel, hashlib.sha256(raw).hexdigest()))
        for arc, raw in records:
            zf.writestr(arc, raw)
            checks.append((arc, hashlib.sha256(raw).hexdigest()))
        if integrity_raw is not None:
            zf.writestr(SOURCE_INTEGRITY_FILE, integrity_raw)
            checks.append((SOURCE_INTEGRITY_FILE, hashlib.sha256(integrity_raw).hexdigest()))
        root_raw = manifest_blobs[0][1]
        zf.writestr("manifest.sha256", f"{hashlib.sha256(root_raw).hexdigest()}  manifest.json\n")
        seal_file = run_root / "manifest.hmac"
        if seal_file.is_file():
            zf.writestr("manifest.hmac", seal_file.read_text(encoding="utf-8"))
        zf.writestr("CHECKSUMS.sha256", "".join(f"{sha}  {arc}\n" for arc, sha in sorted(checks)))
        # Deliberately not listed in CHECKSUMS.sha256: a hash list cannot vouch for the program that reads it.
        zf.writestr("verify_bundle.py", VERIFY_BUNDLE_PY)


@app.get("/api/runs")
def api_list_runs() -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    total_bytes = 0
    for child in sorted(RUNS_DIR.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
        if not child.is_dir() or not RUN_ID_RE.match(child.name):
            continue
        try:
            sz = _dir_size_bytes(child)
            mtime = datetime.fromtimestamp(child.stat().st_mtime, tz=timezone.utc).isoformat()
        except OSError:
            continue
        total_bytes += sz
        src_files = sorted(p.name for p in (child / "00_source").glob("*") if p.is_file())
        manifest_path = child / "manifest.json"
        has_manifest = manifest_path.is_file()
        run_mode: str | None = None
        case_id: str | None = None
        examiner: str | None = None
        if has_manifest:
            try:
                man_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(man_data, dict):
                    if isinstance(man_data.get("mode"), str):
                        run_mode = man_data["mode"]
                    case_obj = man_data.get("case")
                    if isinstance(case_obj, dict):
                        if isinstance(case_obj.get("case_id"), str):
                            case_id = case_obj["case_id"]
                        if isinstance(case_obj.get("examiner"), str):
                            examiner = case_obj["examiner"]
            except Exception:
                pass
        runs.append(
            {
                "run_id": child.name,
                "source_file": src_files[0] if src_files else None,
                "size_mb": round(sz / (1024**2), 2),
                "has_manifest": has_manifest,
                "mode": run_mode,
                "case_id": case_id,
                "examiner": examiner,
                "active": _is_run_active(child.name),
                "modified_utc": mtime,
            }
        )
    return {
        "runs": runs,
        "root_files": _runs_root_files(),
        "total_size_mb": round(total_bytes / (1024**2), 2),
        "max_runs_gb": MAX_RUNS_GB,
        "quota_action": QUOTA_ACTION,
    }


# Records the server keeps beside the run workspaces (deletions.log and the like). Only these text types are
# listed or served, so a --runs-dir pointed at a folder with other files does not publish them.
RUNS_ROOT_SUFFIXES = frozenset({".log", ".txt", ".json", ".jsonl", ".csv"})
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mjpg", ".mjpeg"})


def _file_entry(path: Path, rel: str) -> dict[str, Any] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return {
        "path": rel,
        "size_bytes": st.st_size,
        "modified_utc": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
    }


def _is_runs_root_file(path: Path) -> bool:
    return (
        path.is_file()
        and not path.is_symlink()
        and not path.name.startswith(".")
        and path.suffix.lower() in RUNS_ROOT_SUFFIXES
    )


def _runs_root_files() -> list[dict[str, Any]]:
    entries = [_file_entry(p, p.name) for p in sorted(RUNS_DIR.iterdir()) if _is_runs_root_file(p)]
    return [e for e in entries if e]


@app.get("/api/runs_root/{name}")
def api_serve_runs_root_file(name: str) -> FileResponse:
    target = RUNS_DIR / name
    if Path(name).name != name or not _is_runs_root_file(target):
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(target, headers={"Cache-Control": "no-store"})


@app.get("/api/runs/{run_id}/bundle.zip")
def api_download_evidence_bundle(run_id: str, include_source: int = 0, scope: str = "latest") -> FileResponse:
    if scope not in ("latest", "all"):
        raise HTTPException(status_code=422, detail="scope must be 'latest' or 'all'.")
    run_root = safe_run_dir(run_id)
    if not run_root.exists():
        raise HTTPException(status_code=404, detail=f"Run workspace '{run_id}' not found.")
    previews = [m for m in sorted((run_root / "02_jobs").glob("*/manifest.json")) if is_preview_manifest(m)]
    if previews and (scope == "all" or not (run_root / "manifest.json").is_file()):
        raise HTTPException(
            status_code=409,
            detail="This run holds NON-FORENSIC preview results, which cannot be exported as evidence. "
            "Run the analysis in Forensic mode and export the latest job (scope=latest).",
        )
    _acquire_run_use(run_id)  # held until the ZIP has been streamed (HeldFileResponse releases it)
    try:
        zip_path = _build_evidence_bundle_zip(run_root, run_id, bool(include_source), scope)
    except FileNotFoundError as exc:
        _release_run_use(run_id)
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BundleIntegrityError as exc:
        _release_run_use(run_id)
        raise HTTPException(
            status_code=409,
            detail={"message": "Evidence integrity check failed; no bundle was produced.", "problems": exc.problems},
        ) from exc
    except Exception as exc:
        _release_run_use(run_id)
        raise HTTPException(status_code=500, detail=f"Failed to build evidence bundle: {exc}") from exc
    return HeldFileResponse(
        zip_path,
        media_type="application/zip",
        filename=zip_path.name,
        headers={"Cache-Control": "no-store"},
        run_id=run_id,
    )


@app.delete("/api/runs/{run_id}")
def api_delete_run(run_id: str) -> dict[str, Any]:
    run_root = safe_run_dir(run_id)
    if not run_root.exists():
        raise HTTPException(status_code=404, detail=f"Run workspace '{run_id}' not found.")
    try:
        removed = _remove_run_dir_if_idle(run_root)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Run '{run_id}' could not be fully deleted ({exc}). It is hidden and will be finished at the next start; see deletions.log.",
        ) from exc
    if not removed:
        raise HTTPException(
            status_code=409,
            detail=f"Run workspace '{run_id}' is in use (queued or running job, or an open request).",
        )
    return {"deleted": True, "run_id": run_id}


def _public_artifact(run_id: str, file_path: str) -> Path:
    """The artifact file a client may read, or 404."""
    run_root = safe_run_dir(run_id)
    target = (run_root / file_path).resolve()
    if not target.is_relative_to(run_root) or not target.is_file():
        raise HTTPException(status_code=404, detail="Artifact not found.")
    # Internal working files are not artifacts: scratch stores, B5 raw/unstamped frames, B5 input
    # sequences, in-progress writes and dot-files, and the original source (it leaves via the bundle).
    # Lower-cased: on a case-insensitive filesystem "00_SOURCE" opens the same folder as "00_source".
    rel_parts = tuple(part.lower() for part in target.relative_to(run_root).parts)
    if (
        any(part in INTERNAL_ARTIFACT_DIRS or part.startswith(".") or part.endswith(".part") for part in rel_parts)
        or rel_parts[0] == "00_source"
    ):
        raise HTTPException(status_code=404, detail="Artifact not found.")
    return target


def _source_file(run_id: str, name: str) -> Path:
    """The stored source media of a run, for viewing it. `name` is a bare file name inside 00_source."""
    source_dir = safe_run_dir(run_id) / "00_source"
    target = (source_dir / name).resolve()
    if target.parent != source_dir or not target.is_file() or name.startswith(".") or name.endswith(".part"):
        raise HTTPException(status_code=404, detail="Source file not found.")
    return target


def _video_artifact(run_id: str, path: str) -> Path:
    """A video whose single frames may be decoded: a result video, or the run's own source media."""
    parts = Path(path).parts
    if len(parts) == 2 and parts[0] == "00_source":
        target = _source_file(run_id, parts[1])
    else:
        target = _public_artifact(run_id, path)
    if target.suffix.lower() not in VIDEO_SUFFIXES:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    return target


# The two routes below are registered before the generic artifact route, like video_info.
@app.get("/api/runs/{run_id}/files")
def api_run_files(run_id: str) -> dict[str, Any]:
    """Every viewable file of a run: the source media and all artifacts, without internal working files."""
    run_root = safe_run_dir(run_id)
    if not run_root.is_dir():
        raise HTTPException(status_code=404, detail=f"Run workspace '{run_id}' not found.")
    files: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(run_root):
        dirnames[:] = sorted(d for d in dirnames if d not in INTERNAL_ARTIFACT_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith(".") or name.endswith(".part"):
                continue
            path = Path(dirpath) / name
            if not path.resolve().is_relative_to(run_root):
                continue  # a link out of the workspace is not part of it
            entry = _file_entry(path, path.relative_to(run_root).as_posix())
            if entry:
                files.append(entry)
    return {"run_id": run_id, "files": files}


@app.get("/api/runs/{run_id}/source/{name}")
def api_serve_source(run_id: str, name: str) -> FileResponse:
    target = _source_file(run_id, name)
    _acquire_run_use(run_id)
    return HeldFileResponse(target, headers={"Cache-Control": "no-store"}, run_id=run_id)


# Registered before the generic artifact route, which would otherwise take these names for file paths.
@app.get("/api/runs/{run_id}/video_info")
def api_video_info(run_id: str, path: str) -> dict[str, Any]:
    target = _video_artifact(run_id, path)
    with run_in_use(run_id):
        try:
            info = VIDEO_FRAMES.info(target)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Video not readable: {exc}") from exc
        # Where a time comes from is stated, never assumed (see CLAUDE.md): a source file's OpenCV fps is a demuxer
        # default for raw MJPEG and wrong for variable-rate files, so only constant-rate files get `index / fps`.
        info["timing_basis"] = "container_fps"
        if Path(path).parts[:1] == ("00_source",):
            if target.suffix.lower() in MJPEG_EXTENSIONS:
                info["timing_basis"], info["fps"] = "unknown", 0.0
            else:
                times = _variable_rate_timestamps(target)
                if times is not None and len(times) == info["count"]:
                    info["timing_basis"], info["times"] = "pts", [round(t, 6) for t in times]
                elif times is not None:
                    info["timing_basis"], info["fps"] = "unknown", 0.0
        return info


@app.get("/api/runs/{run_id}/video_frame")
def api_video_frame(
    run_id: str, path: str, index: int = Query(ge=0, le=1_000_000), w: int = Query(default=640, ge=64, le=2560)
) -> Response:
    target = _video_artifact(run_id, path)
    _acquire_run_use(run_id)
    try:
        data = VIDEO_FRAMES.png(target, index, w)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=f"Frame not available: {exc}") from exc
    finally:
        _release_run_use(run_id)
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/runs/{run_id}/{file_path:path}")
def api_serve_artifact(run_id: str, file_path: str) -> FileResponse:
    target = _public_artifact(run_id, file_path)
    _acquire_run_use(run_id)
    return HeldFileResponse(target, headers={"Cache-Control": "no-store"}, run_id=run_id)


def check_bind_security(host: str, token: str | None, insecure_no_token: bool) -> str | None:
    """Refuse to serve uploaded evidence to the network without a token. Returns a warning to log when
    the operator explicitly accepted the risk, None when the bind is safe; raises SystemExit otherwise."""
    if host in LOOPBACK_HOSTS or token:
        return None
    if insecure_no_token:
        return (
            f"Binding to non-loopback host '{host}' with NO API token (--insecure-no-token): anyone who can "
            "reach this port can read, upload and delete evidence."
        )
    raise SystemExit(
        f"Refusing to bind to non-loopback host '{host}' without an API token: every run's source media, "
        "manifests and the delete route would be open to the network. Pass --api-token (or set "
        "MIRRORLAB_API_TOKEN), bind to 127.0.0.1, or pass --insecure-no-token to accept the risk."
    )


def main() -> None:
    global RUNS_DIR, JOB_SEMAPHORE, JOB_SLOTS, API_TOKEN, MAX_RUNS_GB, QUOTA_ACTION
    parser = argparse.ArgumentParser(description="MirrorLab Single-File Linux Forensic Backend")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument("--runs-dir", type=Path, default=Path("./runs"), help="Output runs directory")
    parser.add_argument(
        "--cors-origins",
        default=None,
        help="Comma-separated allowed CORS origins (default: $MIRRORLAB_CORS_ORIGINS, else localhost and 127.0.0.1 on the bound port)",
    )
    parser.add_argument(
        "--no-auto-install",
        action="store_true",
        help="Do not install missing Python packages automatically (also $MIRRORLAB_AUTO_INSTALL=0); exit with the pip command instead",
    )
    parser.add_argument(
        "--allow-file-origin",
        action="store_true",
        help="Also allow origin 'null' (index.html opened as a file, or any sandboxed iframe). Use with --api-token",
    )
    parser.add_argument(
        "--api-token",
        default=None,
        help="Optional shared-secret token required in X-MirrorLab-Token header for /api/* routes",
    )
    parser.add_argument(
        "--insecure-no-token",
        action="store_true",
        help="Allow a non-loopback --host without --api-token (anyone on the network can read and delete evidence)",
    )
    parser.add_argument(
        "--max-concurrent-jobs",
        type=int,
        default=1,
        help="Maximum concurrent pipeline worker jobs (default: 1)",
    )
    parser.add_argument(
        "--max-runs-gb",
        type=float,
        default=None,
        help="Optional disk quota in GB for runs/ directory (see --quota-action)",
    )
    parser.add_argument(
        "--quota-action",
        choices=["refuse", "prune"],
        default=None,
        help="What to do when --max-runs-gb is exceeded: refuse the upload with HTTP 507 (default, "
        "$MIRRORLAB_QUOTA_ACTION) or prune the oldest inactive runs, source media included",
    )
    args = parser.parse_args()

    RUNS_DIR = args.runs_dir.resolve()
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    swept = _sweep_deleting_dirs()
    if swept:
        logger.info("Finished %d interrupted run deletion(s): %s", len(swept), ", ".join(swept))
    # The first hardware probe imports torch (seconds); do it now so the first /api/health is quick.
    threading.Thread(target=probe_hardware, name="hw-probe", daemon=True).start()
    JOB_SLOTS = max(1, int(args.max_concurrent_jobs))
    JOB_SEMAPHORE = threading.Semaphore(JOB_SLOTS)

    if args.api_token is not None:
        API_TOKEN = args.api_token.strip() or None
    if args.max_runs_gb is not None:
        MAX_RUNS_GB = args.max_runs_gb
    if args.quota_action is not None:
        QUOTA_ACTION = args.quota_action

    if args.cors_origins:
        origins = [o.strip() for o in args.cors_origins.split(",") if o.strip()]
    elif os.environ.get("MIRRORLAB_CORS_ORIGINS", "").strip():
        origins = _initial_cors_origins()
    else:
        origins = [
            f"http://127.0.0.1:{args.port}",
            f"http://localhost:{args.port}",
        ]
    configure_security(
        origins,
        allow_file_origin=args.allow_file_origin or "null" in origins,
        restrict_host=args.host in LOOPBACK_HOSTS,
    )

    bind_warning = check_bind_security(args.host, API_TOKEN, args.insecure_no_token)
    if bind_warning:
        logger.warning("%s", bind_warning)

    if GPU_MODE != "off":
        # Start the Vulkan helper and its self-test in the background so the first request is fast.
        threading.Thread(target=GPU.ensure_started, name="gpu-init", daemon=True).start()
    atexit.register(GPU.close)

    if _OPENBLAS_FORCED:
        logger.info("ARM Linux CPU detected: set OPENBLAS_CORETYPE=ARMV8 to avoid OpenBLAS illegal-instruction crashes.")
    logger.info(
        "Starting MirrorLab Backend v%s on http://%s:%d (runs_dir=%s, max_jobs=%d, cors=%s)",
        APP_VERSION,
        args.host,
        args.port,
        RUNS_DIR,
        max(1, int(args.max_concurrent_jobs)),
        origins,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()