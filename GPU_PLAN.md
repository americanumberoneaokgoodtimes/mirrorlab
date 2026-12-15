# MirrorLab GPU / NPU implementation plan

Status (2026-12-13): **planned, nothing implemented**. No GPU code exists in `index.html` or
`MirrorLab.py`; the CUDA/torch path in `MirrorLab.py` (RAFT, Retinexformer) does not apply to this phone.

## What the hardware allows (measured on this device)

| Path | Works? | Notes |
|---|---|---|
| Vulkan from Kali proot (where `MirrorLab.py` runs) | No | Only llvmpipe (CPU). Adreno vendor driver is bionic-only; Mesa Turnip here has no `/dev/kgsl` backend. |
| **Vulkan from native Termux** | **Yes** | Adreno **840** (not 820), Vulkan 1.4.295. Must load `/system/lib64/libvulkan.so` (`LD_LIBRARY_PATH=/system/lib64`); Termux's own loader only finds llvmpipe. Test kernel: 4M floats in 1.89 ms vs 44.9 ms llvmpipe. |
| OpenCL | No | Blocked by Android linker namespace from Termux; unloadable from Kali. |
| Hexagon HTP v81 NPU | Not yet | `/dev/fastrpc-*` permission-denied from Kali and Termux. Needs `adb shell` (wireless debugging pairing). QNN SDK 2.29 at `~/llama.cpp/qnn_2.29_sdk`; v81 skel libs under `~/ai-hub-apps/geniex_chat_android/.../hexagon-v81/`. |
| WebGPU in Android Chrome | Expected, untested | Chrome uses the vendor Vulkan driver natively. The Kali Chromium only sees llvmpipe, so it cannot be tested from here. |

## Where the time goes (what to put on the GPU first)

Ranked by cost per frame in both engines; all are data-parallel per pixel:

1. **B1 perspective warp + translation search** (every frame, every run). Bilinear warp is a trivial compute shader; the browser's brute-force 11×11 shift search becomes one dispatch of reductions.
2. **B1 RPCA**: Gram matrix `Lᵀ L` (pixels × T, T ≤ 120) and the projection `L = tempL · F`. These are matrix multiplications over ~10⁵–10⁶ rows; the eigen-decomposition (T×T) stays on the CPU.
3. **B4**: temporal medians, bilateral 5×5, Gaussian/unsharp. Classic image kernels.
4. **B8**: per-frame FFT Wiener deconvolution (radix-2 FFT shaders, or a fixed-size VkFFT-style kernel).
5. **B2** optical flow, **B9** box filters, **B10** temporal filters, **B7** colour transforms. Cheap but run on every frame.

Decode (OpenCV/ffmpeg) and H.264 encode stay on the CPU; on Android the hardware codecs need MediaCodec, which is out of scope.

## Backend: Termux Vulkan compute helper (`mirrorlab-gpu`)

The server keeps running in Kali (it needs OpenCV). It starts a long-lived helper process that runs in native Termux:

```
env -i HOME=… PREFIX=/data/data/com.termux/files/usr LD_LIBRARY_PATH=/system/lib64 \
    /data/data/com.termux/files/home/…/mirrorlab-gpu --serve <socket>
```

- **Helper**: C (Termux `clang`), Vulkan compute, GLSL compiled to SPIR-V at build time with `glslc` (both already installed in Termux). Built on top of the tested `vkcompute.c` prototype in the scratchpad.
- **Transport**: Unix socket for commands plus a shared-memory file in `/data/data/com.termux/files/usr/tmp` (visible to both userlands) for frame buffers, so megabytes of pixels are never copied through a pipe. Commands: `warp`, `gram`, `matmul`, `bilateral5`, `gauss`, `median_t`, `fft_wiener`, `ping`.
- **Server side** (`MirrorLab.py`): a small `GpuBackend` class with `available()`, plus one function per kernel that mirrors the existing NumPy/OpenCV call. Each `run_bN_*` keeps its current CPU code as the fallback: `out = gpu.bilateral5(x) if gpu.ok else cv2.bilateralFilter(...)`.
- **Probing**: `probe_hardware()` reports `gpu_backend: "vulkan-termux" | "none"`, the device name, and the reason when unavailable (e.g. "Termux helper not built", "Vulkan loader found only llvmpipe"). The UI shows this next to the RAM line, following the user-level-reporting rule.
- **Provenance**: each artifact's `metrics.method` gets ` [GPU: Adreno 840 Vulkan]` or ` [CPU]`; the manifest records the helper version and SPIR-V hashes.
- **Correctness gate**: on startup the helper runs every kernel on a fixed test image and compares against the CPU reference. Any kernel exceeding 1/255 max error is disabled and logged, never silently used.

## Browser: WebGPU path in the worker

- Feature-detect `navigator.gpu` inside the worker (WebGPU is available in workers). Request an adapter once and report `adapter.info` (vendor/architecture) in the log and manifest.
- WGSL kernels for the same list (warp, Gram, matmul, bilateral5, gaussian, temporal median, FFT). Keep the JS functions as the fallback, the same way the Python backend keeps CPU code.
- Upload each frame once to a storage buffer and chain branch kernels on the GPU. Read back only what the UI needs (RGBA frames for the compare player).
- B4/B8 parity: the WGSL versions must stay within the existing 3/255 parity of the Python method; reuse the Node parity harness against a headless WebGPU run where available. Otherwise check in Android Chrome with a small test page.
- Stage 0 deliverable: a standalone `webgpu_check.html` that reports adapter info and runs one kernel with a CPU comparison, opened in the phone's Chrome to confirm Adreno is used.

## NPU (optional, later)

The NPU only helps neural branches (B2 RAFT, B3 Retinexformer, a real B5 model). It requires:
1. Enabling Wireless debugging and pairing: `adb pair <ip:port> <code>`, then `adb connect`.
2. Converting the models to QNN context binaries with the SDK (host side, glibc is fine).
3. Running inference through `adb shell` as an on-device service the server talks to.

Do this only after the Vulkan path ships.

## Phases

1. **Done**: environment survey; Vulkan compute proven on Adreno 840 from Termux.
2. **Not done**: WebGPU check in Android Chrome on the phone. The WGSL path was verified only on Dawn/llvmpipe (Node), where it is bit-exact against JS.
3. **Partly done**: `mirrorlab-gpu` helper (`gpu/`).
   - **B4 post-filter (`b4post`):** 3 shared-tile passes plus a shared-memory transport. Measured 4.2 ms per 960×720 frame vs 5.3 ms CPU; the self-test enables it only if it wins by ≥10%. Parity ≤3/255. Status is shown in `/api/health` → `hardware.gpu_compute`, and the frontend logs it.
   - **B1 warp:** not ported. After the streaming rework, B1 alignment runs on 4 CPU threads and is no longer the bottleneck.
4. **Superseded for RPCA:** the sketch-and-lift RPCA turned the big decomposition into a few batched GEMMs (`lift` ≈5 s for 250×1460×850), so a GPU `gram`/`matmul` is low priority. B8 `fft_wiener` is still open.
5. **Done for B4**: WebGPU kernels in the worker (blend/upscale/bilateral/gauss), with a self-test and JS fallback, recorded in `metrics.compute`.
6. NPU (needs adb), if the neural branches are wanted on-device.

Each phase ends with: CPU-vs-GPU parity numbers, wall-clock timings on a real clip, and the user-facing status line verified.
