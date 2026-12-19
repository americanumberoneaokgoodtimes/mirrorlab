#!/bin/sh
# Build the MirrorLab Vulkan helper. Must run with native Termux tools (bionic), because the
# helper has to load Android's /system/lib64/libvulkan.so and the vendor GPU driver.
#   From Termux:            sh gpu/build.sh
#   From a Kali/proot shell: the script re-runs itself under a clean Termux environment.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
T=/data/data/com.termux/files/usr

if [ -z "${MIRRORLAB_IN_TERMUX:-}" ] && [ -x "$T/bin/sh" ]; then
  exec env -i HOME=/data/data/com.termux/files/home PREFIX="$T" PATH="$T/bin" \
    LD_LIBRARY_PATH="$T/lib" TMPDIR="$T/tmp" MIRRORLAB_IN_TERMUX=1 "$T/bin/sh" "$0" "$@"
fi

command -v glslc >/dev/null 2>&1 || { echo "glslc not found: pkg install shaderc" >&2; exit 1; }
command -v clang >/dev/null 2>&1 || { echo "clang not found: pkg install clang" >&2; exit 1; }
[ -f "$T/include/vulkan/vulkan.h" ] || { echo "Vulkan headers missing: pkg install vulkan-headers" >&2; exit 1; }

cd "$HERE"
for p in 0 1 2; do
  glslc -O -DPASS=$p -fshader-stage=compute b4post.comp -o b4post_$p.spv
done
# Links directly against Android's /system/lib64/libvulkan.so (soname libvulkan.so; Termux's
# libvulkan.so.1 would be picked up via RUNPATH). At run time the server also sets LD_LIBRARY_PATH=/system/lib64
# so Android's loader (which finds the Adreno driver) is used; Termux's own loader only exposes
# llvmpipe.
if [ -f /system/lib64/libvulkan.so ]; then
  clang -O2 -Wall -Wextra -Wno-unused-parameter -o mirrorlab-gpu mirrorlab_gpu.c \
    -I"$T/include" /system/lib64/libvulkan.so
else
  # Desktop Linux (untested here): link the distribution's loader; needs libvulkan-dev and glslc.
  ${CC:-cc} -O2 -Wall -Wextra -Wno-unused-parameter -o mirrorlab-gpu mirrorlab_gpu.c -lvulkan
fi
echo "built: $HERE/mirrorlab-gpu (+ b4post_0..2.spv)"
