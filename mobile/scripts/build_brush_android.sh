#!/usr/bin/env bash
set -euo pipefail

# Builds real ArthurBrussee/brush (Burn + CubeCL + wgpu Vulkan) into arm64-v8a libparame_brush.so
# storing the upstream clone, CARGO_HOME, target dir, and temp files on /run/media/harshal/New Volume2.

NV2="${NV2_BUILD_ROOT:-/run/media/harshal/New Volume2/parame-build}"
BRUSH_DIR="$NV2/brush"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MOBILE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
NDK_DIR="${ANDROID_NDK_HOME:-/run/media/harshal/Windows/work/android-sdk/ndk/27.2.12479018}"
NDK_BIN="$NDK_DIR/toolchains/llvm/prebuilt/linux-x86_64/bin"

mkdir -p "$NV2/cargo-home" "$NV2/brush-target" "$NV2/tmp"
export CARGO_HOME="$NV2/cargo-home"
export CARGO_TARGET_DIR="$NV2/brush-target"
export TMPDIR="$NV2/tmp"

if [ ! -d "$BRUSH_DIR/.git" ]; then
  git clone --depth 1 https://github.com/ArthurBrussee/brush.git "$BRUSH_DIR"
fi

# Mirror our clean JNI shim into brush workspace so it shares all patched burn/cubecl/wgpu deps.
mkdir -p "$BRUSH_DIR/apps/parame-brush-jni/src"
cp "$MOBILE_DIR/brush-jni/Cargo.toml" "$BRUSH_DIR/apps/parame-brush-jni/Cargo.toml"
cp "$MOBILE_DIR/brush-jni/src/lib.rs" "$BRUSH_DIR/apps/parame-brush-jni/src/lib.rs"

python3 - "$BRUSH_DIR/Cargo.toml" "$BRUSH_DIR/crates/rrfd/Cargo.toml" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
txt = p.read_text()
if '"apps/parame-brush-jni"' not in txt:
    txt = txt.replace('"apps/brush-c",', '"apps/brush-c",\n    "apps/parame-brush-jni",', 1)
    p.write_text(txt)
# Upstream rrfd/src/android.rs uses jni 0.21 APIs while Cargo.toml bumped to 0.22.
rrfd = Path(sys.argv[2])
rtxt = rrfd.read_text()
if 'jni = "0.22"' in rtxt:
    rrfd.write_text(rtxt.replace('jni = "0.22"', 'jni = "0.21"', 1))
PY

export CC_aarch64_linux_android="$NDK_BIN/aarch64-linux-android31-clang"
export CXX_aarch64_linux_android="$NDK_BIN/aarch64-linux-android31-clang++"
export AR_aarch64_linux_android="$NDK_BIN/llvm-ar"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$NDK_BIN/aarch64-linux-android31-clang"
export ANDROID_NDK_HOME="$NDK_DIR"
export ANDROID_NDK_ROOT="$NDK_DIR"

cargo build \
  --manifest-path "$BRUSH_DIR/Cargo.toml" \
  -p parame-brush-jni \
  --release \
  --target aarch64-linux-android

SO_SRC="$CARGO_TARGET_DIR/aarch64-linux-android/release/libparame_brush.so"
SO_DST="$MOBILE_DIR/android/app/src/main/jniLibs/arm64-v8a/libparame_brush.so"
mkdir -p "$(dirname "$SO_DST")"
cp "$SO_SRC" "$SO_DST"
"$NDK_BIN/llvm-strip" --strip-unneeded "$SO_DST" || true
ls -lh "$SO_DST"
"$NDK_BIN/llvm-readelf" -Ws "$SO_DST" | grep "Java_app_parame_capture_brush_BrushNative_" | awk '{print $8}' | sort
