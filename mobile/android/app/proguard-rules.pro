# ParaMe Capture R8 / ProGuard keep rules (release shrinking)

# Native JNI bridges (Rust Brush, OpenCV SfM, Capture Core)
-keep class app.parame.capture.brush.** { *; }
-keep class app.parame.capture.sfm.** { *; }
-keep class app.parame.capture.capture.** { native <methods>; }
-keepclasseswithmembernames class * {
    native <methods>;
}

# Google MediaPipe Tasks Vision & Protobuf reflection
-keep class com.google.mediapipe.** { *; }
-keep class com.google.protobuf.** { *; }
-dontwarn com.google.mediapipe.**

# CameraX / Camera2 interop
-keep class androidx.camera.** { *; }

# ZXing pure-Java QR decoder
-keep class com.google.zxing.** { *; }

# Preserve source line info for readable crash stack traces
-keepattributes SourceFile,LineNumberTable
-renamesourcefileattribute SourceFile
