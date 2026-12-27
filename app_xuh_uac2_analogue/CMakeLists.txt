cmake_minimum_required(VERSION 3.21)
include($ENV{XMOS_CMAKE_PATH}/xcommon.cmake)
project(app_xuh_uac2_analogue)

# The host application of app_xuh_uac2, with I2S and the codecs of the
# XK-AUDIO-316-MC on tile 1. It plays a tone on its first two analogue
# outputs and measures the tone on its first two analogue inputs.
set(APP_HW_TARGET src/xk-audio-316-mc.xn)
set(APP_INCLUDES src ../app_xuh_uac2/src)
set(APP_C_SRCS ../app_xuh_uac2/src/exercise.c ../app_xuh_uac2/src/uac2.c)
set(APP_XC_SRCS src/main.xc src/meter.xc)
set(XMOS_SANDBOX_DIR ${CMAKE_CURRENT_LIST_DIR}/../..)
include(${CMAKE_CURRENT_LIST_DIR}/../deps.cmake)
list(APPEND APP_DEPENDENT_MODULES "lib_board_support(1.5.0)" "lib_i2s(6.0.1)")
set(APP_COMPILER_FLAGS -O3 -g -report -mno-dual-issue -fxscope -Wall
                       -DUAC2_ANALOGUE=1 -DBOARD_SUPPORT_BOARD=XK_AUDIO_316_MC_AB)
XMOS_REGISTER_APP()
