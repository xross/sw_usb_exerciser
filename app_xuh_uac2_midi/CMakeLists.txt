cmake_minimum_required(VERSION 3.21)
include($ENV{XMOS_CMAKE_PATH}/xcommon.cmake)
project(app_xuh_uac2_midi)

# The host application of app_xuh_uac2 with the digital loopback check, and
# MIDI traffic on the bulk endpoints and on the serial MIDI connection to the
# device while the audio streams run. See shared/uac2/midi_link.h.
set(APP_HW_TARGET src/xk-audio-316-mc.xn)
include(${CMAKE_CURRENT_LIST_DIR}/../shared/uac2/app.cmake)
set(APP_XC_SRCS src/main.xc ../shared/uac2/midi_wire.xc)
list(APPEND APP_C_SRCS ../shared/uac2/midi_usb.c)
# lib_uart gives the serial receiver. Its transmitter needs a 1-bit port, and
# the MIDI output is bit 0 of a 4-bit port, so midi_wire.xc has a transmitter.
list(APPEND APP_DEPENDENT_MODULES "lib_board_support(1.5.0)" "lib_uart(3.2.0)")
list(APPEND APP_COMPILER_FLAGS -DUAC2_LOOPBACK=1 -DUAC2_MIDI=1 -DBOARD_SUPPORT_BOARD=XK_AUDIO_316_MC_AB)
XMOS_REGISTER_APP()
