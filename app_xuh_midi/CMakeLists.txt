cmake_minimum_required(VERSION 3.21)
include($ENV{XMOS_CMAKE_PATH}/xcommon.cmake)
project(app_xuh_midi)

set(APP_HW_TARGET src/xk-audio-316-mc.xn)
include(${CMAKE_CURRENT_LIST_DIR}/../shared/midi/app.cmake)
XMOS_REGISTER_APP()
