#!/usr/bin/env bash
set -euo pipefail

# Builds clean-room Apache-2.0 C++17 + OpenCV 4.10.0 incremental SfM & semi-dense MVS
# into arm64-v8a libparame_sfm.so, keeping OpenCV SDK and CMake build artifacts on New Volume2.

NV2="${NV2_BUILD_ROOT:-/run/media/harshal/New Volume2/parame-build}"
OPENCV_ZIP="$NV2/opencv/opencv-4.10.0-android-sdk.zip"
OPENCV_DIR="$NV2/opencv/OpenCV-android-sdk"
BUILD_DIR="$NV2/sfm-build"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MOBILE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
NDK_DIR="${ANDROID_NDK_HOME:-/run/media/harshal/Windows/work/android-sdk/ndk/27.2.12479018}"
JNI_DST="$MOBILE_DIR/android/app/src/main/jniLibs/arm64-v8a"

if [ ! -d "$OPENCV_DIR/sdk/native/jni" ]; then
  echo "Extracting OpenCV Android SDK to $NV2/opencv..."
  unzip -q -o "$OPENCV_ZIP" -d "$NV2/opencv"
fi

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR" "$JNI_DST"

cmake -S "$MOBILE_DIR/sfm-core" -B "$BUILD_DIR" -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$NDK_DIR/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a \
  -DANDROID_PLATFORM=android-31 \
  -DANDROID_STL=c++_shared \
  -DOPENCV_ANDROID_SDK="$OPENCV_DIR" \
  -DCMAKE_BUILD_TYPE=Release

cmake --build "$BUILD_DIR" -j"$(nproc)"

cp "$BUILD_DIR/libparame_sfm.so" "$JNI_DST/libparame_sfm.so"
# OpenCV 4.10 Android SDK links libc++_shared.so
if [ -f "$NDK_DIR/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so" ]; then
  cp "$NDK_DIR/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so" "$JNI_DST/libc++_shared.so"
fi

"$NDK_DIR/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip" --strip-unneeded "$JNI_DST/libparame_sfm.so" || true
ls -lh "$JNI_DST/libparame_sfm.so" "$JNI_DST/libc++_shared.so"
"$NDK_DIR/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf" -Ws "$JNI_DST/libparame_sfm.so" | grep "Java_app_parame_capture_sfm_SfmNative_" | awk '{print $8}' | sort
