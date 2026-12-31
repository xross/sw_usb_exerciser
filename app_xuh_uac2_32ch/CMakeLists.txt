cmake_minimum_required(VERSION 3.21)
include($ENV{XMOS_CMAKE_PATH}/xcommon.cmake)
project(app_xuh_uac2_32ch)

# The host application of app_xuh_uac2 for a device with 32 channels in each
# direction, whose endpoints have two transactions in a microframe. It
# checks the sample sequence that the device returns (I2S_LOOPBACK).
set(APP_HW_TARGET src/xk-audio-316-mc.xn)
include(${CMAKE_CURRENT_LIST_DIR}/../shared/uac2/app.cmake)
set(APP_XC_SRCS ../app_xuh_uac2/src/main.xc)
list(APPEND APP_COMPILER_FLAGS -Wextra -DUAC2_CHANNELS=32 -DUAC2_LOOPBACK=1)
XMOS_REGISTER_APP()
