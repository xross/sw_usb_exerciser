cmake_minimum_required(VERSION 3.21)
include($ENV{XMOS_CMAKE_PATH}/xcommon.cmake)
project(sw_usb_exerciser)

add_subdirectory(app_xuh_uac2)
add_subdirectory(app_xuh_uac2_32ch)
add_subdirectory(app_xuh_uac2_analogue)
