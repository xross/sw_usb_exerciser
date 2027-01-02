cmake_minimum_required(VERSION 3.21)
include($ENV{XMOS_CMAKE_PATH}/xcommon.cmake)
project(app_xuh_midi)

set(APP_HW_TARGET src/xk-audio-316-mc.xn)
include(${CMAKE_CURRENT_LIST_DIR}/../shared/midi/app.cmake)
# The traffic step: MIDI on the bulk endpoints and on the serial MIDI
# connection to the device. See shared/uac2/midi_link.h.
list(APPEND APP_INCLUDES ../shared/uac2)
list(APPEND APP_C_SRCS ../shared/uac2/midi_usb.c)
set(APP_XC_SRCS src/main.xc ../shared/uac2/midi_wire.xc)
list(APPEND APP_DEPENDENT_MODULES "lib_board_support(1.5.0)" "lib_uart(3.2.0)")
list(APPEND APP_COMPILER_FLAGS -DBOARD_SUPPORT_BOARD=XK_AUDIO_316_MC_AB)
# lib_uart has warnings with -Wextra, and it makes each warning an error.
# Keep -Wextra for the sources of this repository only.
list(REMOVE_ITEM APP_COMPILER_FLAGS -Wextra)
foreach(source midi.c midi_usb.c)
    set(APP_COMPILER_FLAGS_${source} ${APP_COMPILER_FLAGS} -Wextra)
endforeach()
XMOS_REGISTER_APP()
