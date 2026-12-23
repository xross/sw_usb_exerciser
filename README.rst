###############################
sw_usb_exerciser: USB exerciser
###############################

``app_xuh_uac2`` tests eight-channel USB Audio Class 2 playback, capture
and explicit feedback at 44.1, 48, 88.2, 96, 176.4 and 192 kHz.
It runs on an XK-EVK-XU316 connected to an XK-AUDIO-316-MC running the
XMOS USB Audio Reference Design.
The test PC controls the two debug adapters. It does not carry USB audio.

The application uses the non-blocking packet API in
`lib_xuh <https://github.com/xross/lib_xuh>`_. By default, the host schedules
ready packets. The exerciser can also specify token order and timing,
apply repeatable jitter and omit a transaction.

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

The test loads the device into RAM and starts the host with xSCOPE.
To run with the normal device firmware, rebuild both images in
the same directories and select duplex mode::

    cmake -S "$app" -B "$app/build" -DEXTRA_BUILD_FLAGS=
    xmake -C "$app/build" -j3 2AMi8o8xxxxxx
    cmake -S . -B build -DUAC2_LOOPBACK=OFF
    xmake -C build -j3
    XUH_AUDIO_MODE=duplex python -m pytest -vs tests/test_uac2.py

Rate changes and restarts
=========================

The default is one two-second stream at 48000 Hz. Use ``XUH_AUDIO_RATES``
to select up to 32 streams, in order. Set ``XUH_AUDIO_SECONDS`` to the
duration of each stream (1 to 600 whole seconds). Both modes use the same
arguments. No rebuild is necessary to change the sequence. For example,
with the loopback images and both boards reserved::

    export XUH_AUDIO_MODE=loopback
    XUH_AUDIO_RATES=44100 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_RATES=44100,44100 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_RATES=48000,88200,96000,176400,192000,44100 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SECONDS=60 XUH_AUDIO_RATES=44100 python -m pytest -vs tests/test_uac2.py

The host enumerates the device once per test. It claims the endpoints
once and sets the clock before the first stream. Between streams it
stops both interfaces. A repeated rate tests a restart without a clock
write. A new rate changes the clock while both interfaces are idle.
The host reads the clock back before each start. Pyxrun passes the
duration followed by the rates as application arguments. Its timeout
allows 15 seconds for startup and one extra second per stream.

For a separate enumeration at each rate, run each test independently::

    for rate in 44100 48000 88200 96000 176400 192000; do
        XUH_AUDIO_RATES=$rate python -m pytest -vs tests/test_uac2.py || break
    done

On the reference device with ``lib_xua`` at ``12b412c3``, the loopback
restart tests can detect samples from the previous stream or a missing
first OUT packet in the return path. A successful USB transfer does not
guarantee that the device played every sample. These are test failures.

Programmable ISO timing
=======================

Set ``XUH_AUDIO_SCHEDULE`` to the three token offsets in whole microseconds
from SOF. The offsets determine the order. For example, this sends IN at
14 µs, feedback at 42 µs when due, and OUT at 70 µs::

    export XUH_AUDIO_MODE=loopback
    export XUH_AUDIO_SCHEDULE=IN:14,FB:42,OUT:70
    python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SCHEDULE=OUT:14,FB:42,IN:70 python -m pytest -vs tests/test_uac2.py

The data endpoints start on the next microframe after stream setup.
Feedback stays on the USB frame boundary. Leave at least 24 µs between
offsets for a packet and the next slot scan. All offsets, including jitter,
must be between 8 and 90 µs. The Beagle checks each token against its
requested offset with a tolerance of 0.5 µs.

``XUH_AUDIO_JITTER_US=4`` moves the entire group 4 µs early or late.
The sign alternates each microframe and reverses phase every eight
microframes, so feedback sees both extremes. For example::

    export XUH_AUDIO_JITTER_US=4
    XUH_AUDIO_RATES=48000,44100,192000 python -m pytest -vs tests/test_uac2.py

``XUH_AUDIO_SKIP`` omits one transaction per stream. Specify the endpoint
and the zero-based microframe index. For feedback, specify the start of
an eight-microframe group; the host omits the feedback poll in that group.
Allow at least 80 microframes before and after the omission::

    XUH_AUDIO_SKIP=IN:4000  python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SKIP=OUT:4000 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SKIP=FB:4000  python -m pytest -vs tests/test_uac2.py

The host sends the next OUT samples at the next service opportunity.
It keeps the most recent feedback value until the next poll. Each
endpoint must resume on its original schedule. Only the specified gap
is allowed. The loopback comparison still requires every returned
sample in order. A discontinuity fails the test even if USB service
resumes. Unset all three variables for the normal scheduler.

What the test checks
====================

The client selects a single programmable internal clock and alternate
setting 1 on each AudioStreaming interface. It requires eight channels
of Type I PCM in four-byte subslots.

One task keeps a packet active on each of three endpoints. Playback starts
at the selected rate divided by 8000, in 16.16 fixed point. The client
adds the latest feedback value for each new packet and carries the
fractional part forward.
At the end of each stream it drains all slots and sets both interfaces to
alternate setting 0.

* Both modes require 8000 packets per data endpoint and 1000 feedback
  packets per second, less any specified omission. Transfer errors and
  unexpected service gaps fail the test. At a
  fractional rate, packets must contain one of the two adjacent whole
  frame counts (five or six at 44100 Hz). At an integer rate they can
  differ by one frame from nominal. Each direction's frame total must
  be within 80 frames per second of the target. Feedback must be within
  0.01 frame per microframe of nominal.
* Loopback mode allows up to 10 ms of initial silence per stream. It then
  compares each returned sample on all eight channels against a pattern
  that encodes the channel and a 17-bit frame counter. The counter starts
  at zero on each restart and wraps every 131072 frames. The last few
  transmitted frames can still be in the device when capture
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
Keep the test PC awake during capture. For an SSH session on macOS, run
``caffeinate -uis python -m pytest -vs tests/test_uac2.py`` with the
test variables exported. A blocked analyser read fails the test and the
reader process stops before the boards are released.

The independent check expects the ``2AMi8o8xxxxxx`` endpoint map, clock
source 41 and streaming interfaces 1 and 2. It checks clock writes,
readbacks, interface changes, high-speed negotiation, SOF numbers and
spacing (7500 ± 10 analyser ticks), packet status, DATA0, service
intervals, payload sizes and feedback values.
It reports control NAKs, packet size counts, endpoint order and offsets
from SOF. In loopback mode it checks both directions against the expected
sample sequence. The checker processes the trace one packet at a time.
Allow approximately 15 MB of trace storage per second at 48000 Hz and
52 MB per second at 192000 Hz.

The control IN to ACK gap is an estimate. The check subtracts the data
packet wire time, including SYNC, bit stuffing and EOP, from the difference
between packet start times. The analyser resolution is 16.67 ns. This
diagnostic is not an electrical compliance test.
