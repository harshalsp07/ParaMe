cmake_minimum_required(VERSION 3.22)
project(parame_sfm LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -O3 -fvisibility=hidden -Wall -Wextra -Wno-unused-parameter")

if(NOT DEFINED OPENCV_ANDROID_SDK)
    set(OPENCV_ANDROID_SDK "/run/media/harshal/New Volume2/parame-build/opencv/OpenCV-android-sdk")
endif()

set(OpenCV_DIR "${OPENCV_ANDROID_SDK}/sdk/native/jni")
find_package(OpenCV REQUIRED COMPONENTS core imgproc imgcodecs features2d calib3d video)

add_library(parame_sfm SHARED
    sfm_engine.cpp
    jni_sfm.cpp
)

target_include_directories(parame_sfm PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${OpenCV_INCLUDE_DIRS}
)

target_link_libraries(parame_sfm
    ${OpenCV_LIBS}
    log
    android
)
