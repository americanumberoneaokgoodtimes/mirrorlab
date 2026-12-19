# MirrorLab Forensic Optical Workbench

A tool for examining two-way mirrors and reflections in video. Version 0.9.3.

- `index.html`: the whole frontend, including an in-browser analysis engine. It works offline when
  opened directly in a browser.
- `MirrorLab.py`: an optional FastAPI backend with the same analysis branches, evidence sealing
  (SHA-256 manifests and bundles) and optional GPU paths.

## Run the backend

```bash
uv run --with fastapi --with uvicorn --with python-multipart --with opencv-python-headless \
  --with numpy --with scipy --with pillow --with pydantic python MirrorLab.py
```

Then open <http://127.0.0.1:8000>. For RAFT optical flow and Retinexformer add
`--with torch --with torchvision --with einops --with huggingface-hub`. ffmpeg and ffprobe are
optional but recommended.

| Option | Environment variable | Default |
|---|---|---|
| `--host`, `--port` | | `127.0.0.1`, `8000` |
| `--runs-dir` | | `./runs` (relative to the current directory) |
| `--api-token` | `MIRRORLAB_API_TOKEN` | none |
| `--max-runs-gb` | `MIRRORLAB_MAX_RUNS_GB` | see `--help` |
| `--cors-origins` | `MIRRORLAB_CORS_ORIGINS` | localhost and 127.0.0.1 on the bound port |
| `--no-auto-install` | `MIRRORLAB_AUTO_INSTALL=0` | off; by default a missing core package is installed from PyPI when the script starts (into `.mirrorlab-venv` if the system Python is externally managed). With this flag the script exits and prints the pip command |
| `--allow-file-origin` | | off; adds origin `null` so `index.html` opened as a file (or a sandboxed iframe) can use the API |
| `--max-concurrent-jobs` | | `1` |

Cross-origin requests from foreign or `null` origins get 403 (same-origin, including via a LAN address, always works), and on a loopback bind a non-loopback `Host` header gets 400. When binding to a non-loopback host the Host check is off, so the server refuses to start there without `--api-token` (or `MIRRORLAB_API_TOKEN`); `--insecure-no-token` overrides that and exposes every run to the network.

`runs/` holds uploaded evidence. Back it up and delete from it deliberately.

## Build the optional parts

- `sh tailwind/rebuild.sh` after changing CSS classes in `index.html` (needs `npx`).
- `sh gpu/build.sh` builds the Vulkan helper (native Termux on Android only). See `GPU_PLAN.md`.

## Documentation

`CHANGELOG.md` records changes, `GPU_PLAN.md` covers GPU/NPU work, and `CLAUDE.md` describes the
architecture and the invariants to keep when editing.
