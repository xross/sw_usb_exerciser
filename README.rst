###############################
sw_usb_exerciser: USB exerciser
###############################

``app_xuh_uac2`` tests eight-channel USB Audio Class 2 playback, capture
and explicit feedback at 48 kHz. It runs on an XK-EVK-XU316 connected
directly to an XK-AUDIO-316-MC running the XMOS USB Audio Reference Design.
The test PC controls the two debug adapters. It does not carry USB audio.

The application uses the generic scheduler and non-blocking packet API in
`lib_xuh <https://github.com/xross/lib_xuh>`_. The UAC2 client lives here
so that the test controls the packet contents and feedback policy. It does
not yet set token order, inject jitter or deliberately skip transfers.

Hardware
========

Connect the USB host and device directly, with VBUS supplied on the host
connection. Connect an XTAG to each board. For the digital test, set the
XK-AUDIO-316-MC DAC I2S/TDM jumpers to I2S (2–3). No analogue cables are
required. The data path is::

    USB OUT -> lib_xua -> I2S TX -> PCM5122 digital loopback -> I2S RX -> lib_xua -> USB IN

``I2S_LOOPBACK=1`` tells ``lib_board_support`` to power down the ADCs and
enable digital return on all four DACs. Keep ``USB_LOOPBACK=0``. Software
loopback copies samples inside the device firmware and bypasses the I2S
pins. The host cannot distinguish the two paths from the data alone.

Build and run
=============

Activate XTC Tools 15.3.1. Start in this repository's root directory.
Use separate host and device sandboxes because the two builds require
different ``lib_xud`` revisions. ``deps.cmake`` pins the host library.
If a sibling ``lib_xuh`` already exists, check its revision before building.
The tested device uses ``sw_usb_audio`` at ``f5bd9db``, ``lib_xua`` at
``12b412c3``, ``lib_board_support`` v1.5.0 and ``lib_xud`` v4.0.1.

Set ``SW_USB_AUDIO`` to the absolute path of the device checkout. Build
the digital loopback images::

    app="$SW_USB_AUDIO/app_usb_aud_xk_316_mc"
    cmake -G "Unix Makefiles" -S "$app" -B "$app/build" "-DEXTRA_BUILD_FLAGS=-DI2S_LOOPBACK=1;-DUSB_LOOPBACK=0"
    xmake -C "$app/build" -j3 2AMi8o8xxxxxx
    cmake -G "Unix Makefiles" -S . -B build -DUAC2_LOOPBACK=ON
    xmake -C build -j3

Install the test dependencies in a virtual environment. Set
``XUH_HOST_ADAPTER`` and ``XUH_DEVICE_ADAPTER`` to the respective XTAG
serial numbers. Reserve both boards before running the test::

    python3 -m venv .venv
    . .venv/bin/activate
    python -m pip install -r tests/requirements.txt
    export XUH_DEVICE_XE="$app/bin/2AMi8o8xxxxxx/app_usb_aud_xk_316_mc_2AMi8o8xxxxxx.xe"
    XUH_AUDIO_MODE=loopback python -m pytest -vs tests/test_uac2.py

The test loads the device into RAM, starts the host with xSCOPE and
requires the selected mode's pass message within 15 seconds of starting
the host. To run with the normal device firmware, rebuild both images in
the same directories and select duplex mode::

    cmake -S "$app" -B "$app/build" -DEXTRA_BUILD_FLAGS=
    xmake -C "$app/build" -j3 2AMi8o8xxxxxx
    cmake -S . -B build -DUAC2_LOOPBACK=OFF
    xmake -C build -j3
    XUH_AUDIO_MODE=duplex python -m pytest -vs tests/test_uac2.py

What the test checks
====================

The client selects a single programmable internal clock and alternate
setting 1 on each AudioStreaming interface. It requires eight channels
of Type I PCM in four-byte subslots. It sets the clock to 48000 Hz and
reads it back before starting capture and playback.

One task keeps a packet active on each of three endpoints. Playback starts
at six sample frames per microframe. The client adds the latest 16.16
feedback value for each new packet and carries the fractional part forward.
After two seconds it drains all slots and sets both interfaces to alternate
setting 0.

* Both modes require 16000 packets per data endpoint and 2000 feedback
  packets with no transfer errors or service gaps. Each IN packet must
  contain five to seven complete sample frames. The total must be within
  160 frames of 96000. Feedback must be within 0.01 of six frames per
  microframe.
* Loopback mode allows up to 480 frames of initial silence. It then
  compares each returned sample on all eight channels against a pattern
  that encodes the channel and frame number, starting at frame zero. The
  last few transmitted frames can still be in the device when capture
  stops. The test checks the returned frames only.
* Duplex mode sends a 1 kHz sine on channels 1 and 2 and silence on the
  other channels. Capture peaks and rising crossings are diagnostics.
  A pass does not establish analogue quality or channel mapping.

Optional Beagle USB 480 capture
===============================

Connect the XK-EVK-XU316 to the Beagle target host port and the
XK-AUDIO-316-MC to its target device port. Connect the analysis port
to the test PC. Extract the `Beagle Software API
<https://www.totalphase.com/products/beagle-software-api/>`_ for the PC
architecture outside the repository. With the same images, environment
and board reservations as above, use the serial number from ``detect.py``::

    export PYTHONPATH="$HOME/.local/opt/beagle-api-macos-arm64-v6.00/python${PYTHONPATH:+:$PYTHONPATH}"
    python "$HOME/.local/opt/beagle-api-macos-arm64-v6.00/python/detect.py"
    BEAGLE_SERIAL=1234-567890 XUH_AUDIO_MODE=loopback python -m pytest -vs tests/test_uac2.py

Omit ``BEAGLE_SERIAL`` to run without the analyser. The test prints the
path to ``beagle.tsv`` in the pytest temporary directory. Each row contains
the start and duration in 60 MHz ticks, read status, event flags and the
packet bytes in hex. The capture includes the two resets before enumeration.

The independent check expects the ``2AMi8o8xxxxxx`` endpoint map. It checks
high-speed negotiation, SOF numbers and spacing (7500 ± 10 analyser ticks),
packet status, DATA0, service intervals, payload sizes and feedback values.
It reports control NAKs, endpoint order and offsets from SOF. In loopback
mode it checks the transmitted pattern and compares the returned bytes
with the transmitted bytes after startup silence.

The control IN to ACK gap is an estimate. The check subtracts the data
packet wire time, including SYNC, bit stuffing and EOP, from the difference
between packet start times. The analyser resolution is 16.67 ns. This
diagnostic is not an electrical compliance test.
