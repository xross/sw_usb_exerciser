###############################
sw_usb_exerciser: USB exerciser
###############################

``sw_usb_exerciser`` runs programmable USB host applications. It controls
transaction timing, records traffic and compares it with the expected
traffic. The first test suite is USB Audio Class 2 (UAC2).

How it works
************

The UAC2 regression uses two XK-AUDIO-316-MC boards. One runs the USB
host. The other runs the XMOS USB Audio Reference Design. The test PC
controls both boards through their debug adapters. USB audio travels
between the boards through a Beagle USB 480 analyser.

**Once per run**, the runner builds two host applications and four device
images. It builds all six even if you select only one hardware test.

* ``app_xuh_uac2`` uses the ``reference`` device image for digital
  loopback and the ``formats`` image for tests that change sample formats.
* ``app_xuh_uac2_analogue`` uses the ``analogue`` image for tests of
  one direction at a time and the ``mixer`` image for mixer tests.

**For each hardware session**, pytest selects one host image and one
device image. ``Pyxrun`` loads them into RAM and passes the host its
settings as command-line arguments. These include the sample rates,
stream duration, formats, token order, jitter and gaps. For example,
the 48 kHz loopback test and the 192 kHz IN gap test use the same two
images. Only the arguments change.

**Two checks must pass.** The host checks the audio while it runs the
test. The test PC then independently checks the USB requests, transaction
timing and audio samples in the Beagle capture. See the
`test bench guide <doc/rst/testbench.rst>`_ for the signal paths and checks.

Run the regression
******************

**First run?** Follow the `runner guide <doc/rst/regression.rst>`_ to
set up a test bench. Replace ``lab`` with the name of your bench.

On a configured controller, start in the root of ``sw_usb_exerciser``.
Fetch the latest ``lib_xua`` development branch and run the standard suite::

    . .venv/bin/activate
    git -C ../lib_xua fetch origin develop
    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop

The runner uses committed sources. ``origin/develop`` selects the branch
you fetched. ``develop`` selects your local branch, which can be older.
Omit ``--lib-xua`` to test the current commit in ``../lib_xua``.

For a short check, run one digital loopback session at 48 kHz::

    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop -- \
        -k test_loopback --rate 48000

Open the **Run report** path or URL printed at the end.
Select a hardware test to inspect its capture.

The standard suite has **245 cases**: 216 hardware sessions and 29 checker
tests. Allow more than an hour, plus build time. The optional
latency limit adds 12 sessions for a total of 257 cases.

* `Runner guide <doc/rst/regression.rst>`__: bench setup, command options,
  test selection, reports and troubleshooting.
* `Test plan <doc/rst/testplan.rst>`_: stimuli and pass criteria.
* `Advanced: manual builds and sessions`_: use existing images or program
  a custom stream.

UAC2 hardware
=============

The suite tests eight-channel USB Audio Class 2 playback, capture
and explicit feedback at 44.1, 48, 88.2, 96, 176.4 and 192 kHz.
The host applications use the non-blocking packet API in
`lib_xuh <https://github.com/xross/lib_xuh>`_. By default, the host schedules
ready packets. The exerciser can also specify token order and timing,
apply repeatable jitter and omit consecutive transactions. Each run
produces an offline HTML report. A Beagle capture adds a packet viewer.

Connect the ``USB DEVICE`` connectors of the two boards through a Beagle
USB 480. Connect its analysis port to the test PC. The host board
cannot supply VBUS. Supply 5 V on VBUS from an external source, for example
with a splitter cable. Connect the ``DEBUG`` connector of each board to the
test PC. For the digital test, set the DAC I2S/TDM jumpers of the device
board to I2S (2–3). For the full suite, connect line outputs 0 and 1 of
each board to line inputs 0 and 1 of the other board. Only the single-direction
and mixer tests use these cables. The digital loopback path is::

    USB OUT -> lib_xua -> I2S TX -> PCM5122 digital loopback -> I2S RX -> lib_xua -> USB IN

``I2S_LOOPBACK=1`` tells ``lib_board_support`` to power down the ADCs and
enable digital return on all four DACs. Keep ``USB_LOOPBACK=0``. Software
loopback copies samples inside the device firmware and bypasses the I2S
pins. The host cannot distinguish the two paths from the data alone.

Round-trip latency
==================

Each digital loopback report gives the time from the OUT token to the IN
token for the same audio frame. The checker uses the absolute frame number
after it checks the samples on all channels. It never matches silence or
a missing frame. The report gives the minimum, median, maximum and
peak-to-peak time from the Beagle timestamps. A second measurement counts
microframes between tokens. This removes the effect of token position
within a microframe. Compare the graphs across stream starts, rate and
format changes, different schedules and service gaps.

The standard gap sweeps measure recovery. For a separate pass or fail
result, select a tolerance in audio frames. For example, to test a limit
of one frame at 48 kHz::

    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop -- \
        -k test_latency_after_recovery --rate 48000 --latency-tolerance-frames 1

This example limit is not a product requirement. The test checks both
the change at each gap and the total change since the first measurement.
The current device can pass all data checks and fail this test.

Adding a device class
=====================

Keep the host protocol and endpoint API in ``lib_xuh``. The periodic
service, gap and jitter functions in ``shared/exerciser`` do not depend on
audio. Put device class code in ``shared/<suite>`` and board entry points
in ``app_*``. The two UAC2 applications use the same sources.

``tests/common`` supplies the Pyxrun session, Beagle capture, high-speed
USB decoding and report archive. Add ``tests/<suite>/suite.yml`` to
specify the device repositories, application, build target, image flags
and environment variable prefixes. Add ``plugin.py`` for pytest options
and fixtures, and the tests, payload checks and report template in the
same package. The runner discovers the suite from the manifest. The
UAC2 package shows how to provide the host arguments and completion
message, check the trace and publish the results.

Advanced: manual builds and sessions
************************************

Use these instructions to run pytest directly on the test PC. The
regression script sets the image paths, adapters and capture options for
you. For manual tests, make sure both boards are available.
``tests/test_uac2.py`` runs one custom session.

Build and run
=============

Activate XTC Tools 15.3.1. Start in this repository's root directory.
The runner uses separate host and device sandboxes to honour both dependency
lists. For a manual build, the host and device can use ``lib_xud`` v4.0.1.
The ``lib_xuh`` pin ``8375c51e`` differs from that release only in copyright
notices. ``deps.cmake`` pins the host library.
If a sibling ``lib_xuh`` already exists, check its revision before building.
The tested device uses ``sw_usb_audio`` at ``f5bd9db``, ``lib_xua`` at
``12b412c3``, ``lib_board_support`` v1.5.0 and ``lib_xud`` v4.0.1.

Set ``SW_USB_AUDIO`` to the absolute path of the device checkout.
XCommon CMake stores pre-compilation analysis in the application source
directory. Before changing the device flags, save the previous image and
clear the generated analysis for this target, even if you use a different
CMake build directory. Build the digital loopback images::

    app="$SW_USB_AUDIO/app_usb_aud_xk_316_mc"
    cmake -E rm -rf "$app/.build_2AMi8o8xxxxxx"
    cmake -G "Unix Makefiles" -S "$app" -B "$app/build" "-DEXTRA_BUILD_FLAGS=-DI2S_LOOPBACK=1;-DUSB_LOOPBACK=0"
    xmake -C "$app/build" -j3 2AMi8o8xxxxxx
    cmake -G "Unix Makefiles" -S . -B build -DUAC2_LOOPBACK=ON
    xmake -C build -j3

Install the test dependencies in a virtual environment with Python 3.10
or later. Set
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

    cmake -E rm -rf "$app/.build_2AMi8o8xxxxxx"
    cmake -S "$app" -B "$app/build" -DEXTRA_BUILD_FLAGS=
    xmake -C "$app/build" -j3 2AMi8o8xxxxxx
    cmake -S . -B build -DUAC2_LOOPBACK=OFF
    xmake -C build -j3
    XUH_AUDIO_MODE=duplex python -m pytest -vs tests/test_uac2.py

Analogue check of one direction
===============================

The digital return cannot show the audio of a stream that has only
playback or only capture. ``app_xuh_uac2_analogue`` is the same host
application with I2S and the codecs of the host board on tile 1, always at
48 kHz. Connect the first two analogue outputs of each board to the first
two analogue inputs of the other board. Use a device image without
``I2S_LOOPBACK``, and give its path in ``XUH_ANALOGUE_DEVICE_XE``. The
build of this repository makes the two host applications. It also needs
``lib_board_support`` v1.5.0 and ``lib_i2s`` v6.0.1 in the host sandbox.

The host sends a tone of 1 kHz and of 2 kHz on the first two playback
channels and measures them on its analogue inputs. It plays a tone of 3 kHz
and of 4 kHz on its analogue outputs and measures them in the capture
data. In this mode ``XUH_AUDIO_SPLIT`` can name only one interface, and
the other interface is then not set::

    export XUH_AUDIO_MODE=analogue XUH_AUDIO_SCHEDULE=IN:14,FB:42,OUT:70
    XUH_AUDIO_SPLIT=OUT:0-8000 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SPLIT=IN:0-8000,OUT:4000-8000 python -m pytest -vs tests/test_uac2.py

Each interface that the list names must have 100 ms or more. The
measurement is in blocks of 10 ms. Each block must have the number of
rising zero crossings of its tone, with a tolerance of one, and a peak that
is not less than half of the greatest peak. This shows that the tone is on
the correct channel and has no interruption. It is not a measurement of
audio quality.

Mixer loop
==========

The mixer of the device can send an analogue input to an analogue output
without USB. This audio must continue when USB streams start and stop. For
this check, build a device image with eight mixes and without
``I2S_LOOPBACK``, and give its path in ``XUH_MIXER_DEVICE_XE``::

    cmake -E rm -rf "$app/.build_2AMi8o8xxxxxx"
    cmake -G "Unix Makefiles" -S "$app" -B "$app/build_mixer" -DEXTRA_BUILD_FLAGS=-DMAX_MIX_COUNT=8
    xmake -C "$app/build_mixer" -j3 2AMi8o8xxxxxx

With ``XUH_AUDIO_MIXER=1`` the analogue host application sets the clock,
then sets the mixer: mix 1 has only the first analogue input, and the first
analogue output has mix 1. The 3 kHz tone of the host then returns on its
first analogue input. The host measures this tone from before the first
stream to after the last one, with 100 ms without a stream before and
after each stream. Use one sample rate::

    export XUH_AUDIO_MODE=analogue XUH_AUDIO_MIXER=1 XUH_AUDIO_SCHEDULE=IN:14,FB:42,OUT:70
    XUH_AUDIO_RATES=48000,48000 XUH_AUDIO_SPLIT=OUT:0-8000 python -m pytest -vs tests/test_uac2.py

Each block of 10 ms must have 30 rising zero crossings, with a tolerance
of one, and no interval between two crossings can be more than 19 samples.
The test passes ``mixer`` to the host application before the schedule.

Stream formats
==============

The reference configuration has 24-bit samples in four-byte subslots. For
other formats, build a second device image with three alternate settings
of each streaming interface, in a different build directory, and give its
path in ``XUH_FORMAT_DEVICE_XE``::

    cmake -E rm -rf "$app/.build_2AMi8o8xxxxxx"
    cmake -G "Unix Makefiles" -S "$app" -B "$app/build_formats" "-DEXTRA_BUILD_FLAGS=-DI2S_LOOPBACK=1;-DUSB_LOOPBACK=0;-DOUTPUT_FORMAT_COUNT=3;-DSTREAM_FORMAT_OUTPUT_3_RESOLUTION_BITS=24;-DHS_STREAM_FORMAT_OUTPUT_3_SUBSLOT_BYTES=3;-DINPUT_FORMAT_COUNT=3;-DSTREAM_FORMAT_INPUT_2_RESOLUTION_BITS=16;-DSTREAM_FORMAT_INPUT_3_RESOLUTION_BITS=24;-DHS_STREAM_FORMAT_INPUT_3_SUBSLOT_BYTES=3"
    xmake -C "$app/build_formats" -j3 2AMi8o8xxxxxx

The two builds write the same file, thus copy each image before the next
build. Alternate setting 1 is then 24 bits in four bytes, 2 is 16 bits in
two bytes and 3 is 24 bits in three bytes, for playback and for capture.
``XUH_AUDIO_FORMATS`` selects the alternate settings of playback and
capture, as ``OUT:IN``. Give one pair for all streams, or one pair for
each rate::

    export XUH_AUDIO_MODE=loopback
    XUH_AUDIO_FORMATS=3:3 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_RATES=48000,48000,48000 XUH_AUDIO_FORMATS=1:1,3:3,2:2 python -m pytest -vs tests/test_uac2.py

The host reads the subslot size and the sample size of each alternate
setting from the descriptors, and requires eight channels of PCM. A
three-byte subslot has the three most significant bytes of the test
signal. If playback or capture has 16-bit samples, the test signal has a
12-bit frame counter (see ``doc/rst/testbench.rst``). The test passes each
rate to the host application as ``RATE:OUT:IN``.

Rate changes and restarts
=========================

The default is one two-second stream at 48000 Hz. Use ``XUH_AUDIO_RATES``
to select up to 32 streams, in order. ``XUH_AUDIO_REPEAT`` runs that list
of rates again, for up to 1024 streams in one enumeration. Set
``XUH_AUDIO_SECONDS`` to the duration of each stream (0.1 to 600 seconds,
in whole milliseconds). Both modes use the same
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
duration in milliseconds, the repeat count and the rates as application
arguments. Its timeout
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
must be between 8 and 96 µs (112 µs for feedback). The Beagle checks each token against its
requested offset with a tolerance of 0.5 µs.

``XUH_AUDIO_JITTER_US=4`` moves the entire group 4 µs early or late.
The sign alternates each microframe and reverses phase every eight
microframes, so feedback sees both extremes. For example::

    export XUH_AUDIO_JITTER_US=4
    XUH_AUDIO_RATES=48000,44100,192000 python -m pytest -vs tests/test_uac2.py

Boundary stress
---------------

Use a profile name instead of a list of offsets. Run the same test at
all six rates without rebuilding the application::

    unset XUH_AUDIO_JITTER_US XUH_AUDIO_SKIP XUH_AUDIO_RECOVERY
    export XUH_AUDIO_RATES=44100,48000,88200,96000,176400,192000
    for profile in extreme move-in move-out move-fb random sweep; do
        XUH_AUDIO_SCHEDULE=$profile python -m pytest -vs tests/test_uac2.py
    done

* ``extreme`` interchanges IN and OUT between 8 and 90 µs every
  microframe. Each direction alternates between 43 and 207 µs service
  intervals. Feedback stays at 49 µs.
* ``move-in`` and ``move-out`` move only the selected data endpoint.
  The other stays at 49 µs. Feedback takes the free slot when due.
* ``move-fb`` alternates feedback between 8 and 112 µs on successive
  USB frames. IN stays at 35 µs and OUT at 75 µs.
* ``random`` permutes the endpoints and chooses offsets in the ranges
  8–20, 44–56 and 80–92 µs. Set ``XUH_AUDIO_SEED`` (0 to 1000000,
  default 1) to repeat the same positions on every stream.
* ``sweep`` moves each slot 1 µs per microframe from 8 to 94 µs,
  with a 29 µs separation. Slots wrap independently.

The default tests startup as well as steady-state operation. To separate
late initial capture from steady-state stress, set ``XUH_AUDIO_PRIME=80``.
The first 10 ms use IN at 8 µs, OUT at 49 µs and feedback at 90 µs.
The programmed schedule starts at microframe 80. All samples, including
the first 10 ms, must pass the same checks.

Fault injection
---------------

``XUH_AUDIO_SKIP`` omits one or more transactions per stream. Specify the endpoint
and the zero-based microframe index. For feedback, specify the start of
an eight-microframe group; the host omits the feedback poll in that group.
The optional third field is the number of consecutive transactions
(1 to 128). Allow at least 80 microframes before the omission and 160
after it.
Use index zero for IN to delay initial capture. For example::

    XUH_AUDIO_SKIP=IN:4000  python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SKIP=OUT:4000 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SKIP=FB:4000  python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SKIP=FB:4000:16 python -m pytest -vs tests/test_uac2.py

The host sends the next OUT samples at the next service opportunity.
It keeps the most recent feedback value until the next poll. Each
endpoint must resume on its original schedule. Only the specified gap
is allowed. The loopback comparison still requires every returned
sample in order. A discontinuity fails the test even if USB service
resumes. The frame total accounts for the omitted intervals.

``XUH_AUDIO_RECOVERY=1`` explicitly selects a different test for an IN or
OUT fault. It requires loopback mode and a Beagle. For example::

    export XUH_AUDIO_RATES=48000 XUH_AUDIO_SCHEDULE=IN:14,FB:42,OUT:70
    export XUH_AUDIO_RECOVERY=1
    XUH_AUDIO_SKIP=IN:0:16 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SKIP=IN:4000:64 python -m pytest -vs tests/test_uac2.py
    XUH_AUDIO_SKIP=OUT:4000:16 python -m pytest -vs tests/test_uac2.py

An IN gap can cause a FIFO overflow. Only forward jumps of whole frames
are allowed. The trace checker bounds total loss to the omitted packet
count plus 32 packets of FIFO margin, at the maximum frames per packet
for the rate. An OUT gap can cause underflow. Only complete silent frames
are allowed. The next non-silent frame must be the next playback frame.
The exception window starts at the requested gap and ends 40 microframes
(5 ms) after service resumes. The test checks channel tags, sample sequence
and USB service throughout. It reports observed loss and silence; it
does not infer an internal FIFO state from USB packets alone. Unset all
``XUH_AUDIO_*`` options except mode, rates and duration for a normal run.

To omit transactions on two endpoints in one stream, join two omissions
with ``+``. The two omissions share one exception window, from the first
omitted microframe to 5 ms after the last one. The limit of lost frames
comes from the IN gap and the limit of silence from the OUT gap::

    XUH_AUDIO_SKIP=IN:4000:64+OUT:4024:16 python -m pytest -vs tests/test_uac2.py

``XUH_AUDIO_SPLIT`` gives the microframes of the stream in which each
interface is active. The host then sets and clears the two interfaces
independently, each while the other has traffic. It sets an interface 3 ms
before its first transaction and clears it 1 ms after its last one. One
interface must start with the stream, the limits must be whole USB frames
(multiples of 8), and the two interfaces must have 20 ms or more together.
Feedback follows OUT. This example has capture alone for the first and the
last 100 ms of a one-second stream::

    XUH_AUDIO_SPLIT=IN:0-8000,OUT:800-7200 python -m pytest -vs tests/test_uac2.py

While capture is active alone before playback, it must return silence.
Capture that starts after playback begins at a frame that the host sent in
the 5 ms before, and must continue in sequence. If capture stops less than
10 ms after playback, the last playback frames need not return.

``XUH_AUDIO_END=1`` lets an IN or OUT omission continue up to the last
transaction of its endpoint. Use it to stop a stream during a gap or
immediately after one, and to check the stream that follows. From the
first omitted microframe to the end of the stream, silence and lost frames
have no limit and the last playback frames need not return. Each returned
frame must still be correct and in order. This example runs four streams
of 250 ms in which capture stops 8 ms early::

    export XUH_AUDIO_RATES=48000,48000,48000,48000 XUH_AUDIO_SECONDS=0.25
    XUH_AUDIO_END=1 XUH_AUDIO_SKIP=IN:1936:64 python -m pytest -vs tests/test_uac2.py

Sweep all 128 gap lengths
-------------------------

Use ``IN:sweep`` or ``OUT:sweep`` with recovery checks and a five-second
stream. For example, to collect a separate report for each rate even if
one fails::

    export XUH_AUDIO_MODE=loopback XUH_AUDIO_SECONDS=5
    export XUH_AUDIO_SCHEDULE=IN:14,FB:42,OUT:70
    export XUH_AUDIO_SKIP=IN:sweep XUH_AUDIO_RECOVERY=1
    failed=0
    for rate in 44100 48000 88200 96000 176400 192000; do
        XUH_AUDIO_RATES=$rate python -m pytest -vs tests/test_uac2.py || failed=1
    done
    test "$failed" = 0

Gap N starts at microframe ``160 + 300 * (N - 1)`` and omits N IN polls.
This gives 31744 IN, 39920 OUT and 5000 feedback transactions. There is
no restart between gaps. FIFO occupancy can depend on earlier gaps. Use
``IN:4000:N`` for a separate test of a single gap. The report lists each
gap and links to forward and backward frame steps. The diagnostic scan
continues after the first error. A backward step always fails the test.

``IN:overflow`` uses the same gaps and also checks that the first packet
after each gap continues the ramp. The regression combines this check
with the ``sweep`` schedule. The first IN token after a gap visits all
87 positions from 8 to 94 µs after SOF. To run just this check::

    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop -- \
        -k test_capture_overflow

``OUT:sweep`` omits N OUT transactions at the same positions. This gives
40000 IN, 31664 OUT and 5000 feedback transactions. For each gap the
checker allows only complete silent frames, bounded as for an IN gap,
and then requires the next playback frame. A forward or backward step
fails the test. The report lists the silent frames for each gap and
links to the first and last one.

``FB:sweep`` omits N feedback polls (1 to 128 ms). It requires a
20-second stream and does not use recovery checks. Gap N starts at
microframe ``160 + 1200 * (N - 1)``. This gives 160000 IN, 159920 OUT and
11744 feedback transactions. The host uses the last feedback value during
each gap. All checks stay strict: silence or a frame step fails the test.
The report lists the feedback value before each gap and the two values
after it. Allow approximately 1 GB for the capture at 192000 Hz::

    unset XUH_AUDIO_RECOVERY
    export XUH_AUDIO_MODE=loopback XUH_AUDIO_SECONDS=20
    export XUH_AUDIO_SCHEDULE=IN:14,FB:42,OUT:70 XUH_AUDIO_SKIP=FB:sweep
    XUH_AUDIO_RATES=48000 python -m pytest -vs tests/test_uac2.py

What the test checks
====================

The client selects a single programmable internal clock and, by default,
alternate setting 1 on each AudioStreaming interface. It requires eight
channels of Type I PCM in subslots of two, three or four bytes.

One task keeps a packet active on each of three endpoints. Playback starts
at the selected rate divided by 8000, in 16.16 fixed point. The client
adds the latest feedback value for each new packet and carries the
fractional part forward.
The host stops playback 80 microframes (10 ms) before capture, as an
application does when its audio ends. At the end of each stream it drains
all slots and sets both interfaces to alternate setting 0.

* Both modes require 8000 packets per data endpoint and 1000 feedback
  packets per second, less any specified omission and the final 80 OUT
  packets. Transfer errors and
  unexpected service gaps fail the test. At a
  fractional rate, packets must contain one of the two adjacent whole
  frame counts (five or six at 44100 Hz). At an integer rate they can
  differ by one frame from nominal. Each direction's frame total must
  be within 80 frames per second of the target. Feedback must be within
  0.01 frame per microframe of nominal.
* Loopback mode allows up to 10 ms of initial silence per stream. It then
  compares each returned sample on all eight channels against a pattern
  that encodes the channel and a 17-bit frame counter. The counter starts
  at zero on each restart and wraps every 131072 frames. Every
  transmitted frame must return. Only silence can follow the last one.
* Duplex mode sends a 1 kHz sine on channels 1 and 2 and silence on the
  other channels. Capture peaks and rising crossings are diagnostics.
  A pass does not establish analogue quality or channel mapping.

Optional Beagle USB 480 capture
===============================

Capture is optional for a manual session. The regression requires it.
Connect the host board to the Beagle target host port and the
device board to its target device port. Connect the analysis port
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

Session reports
===============

The hardware test writes one directory per session under ``reports/``
or ``XUH_REPORT_DIR``. Archive the whole directory in Jenkins. It contains
``index.html``, ``summary.json``, the available host log and, with the
analyser, ``beagle.tsv.gz`` and indexed ``trace/`` blocks. Use a current
browser with JavaScript and gzip DecompressionStream support. No external
scripts or network connection are required. Open ``index.html`` from disk.
Select a chart bar, a gap or the first failure to inspect that microframe.
Select a transaction for packet bytes and PCM words. The packet diagram
shows measured token starts and approximate payload widths, not bit stuffing.

Set ``XUH_DEVICE_REV`` to identify the device build and loopback path.
Set ``XUH_ANALOGUE_DEVICE_REV`` for the device build of the analogue check
and ``XUH_FORMAT_DEVICE_REV`` for the device build of the stream format tests.
Set ``XUH_MIXER_DEVICE_REV`` for the device build of the mixer test.
Set ``XUH_HOST_REV`` for a build outside a Git checkout. The report also
records the image hashes, adapters, toolchain path and schedule. Raw captures
can be large. Set an archive retention policy appropriate to the test duration.
To recheck a saved directory containing ``host.log`` and ``beagle.tsv``,
supply the original settings, for example::

    python tests/report.py /path/to/run --seconds 1 --rates 44100,48000 --order extreme
    python tests/report.py /path/to/run --seconds 1 --order IN:14,FB:42,OUT:70 --skip OUT:4000:16 --recovery
    python tests/report.py /path/to/run --seconds 0.25 --rates 44100,48000 --repeat 15
    python tests/report.py /path/to/run --seconds 1 --rates 48000 --formats 3:3

The optional read-only catalogue binds only to the loopback interface.
It lists completed sessions, filters by result or text and serves a ZIP
of each report. Start it on the capture machine::

    python tests/serve_reports.py "${XUH_REPORT_DIR:-reports}" --port 8773

For a remote host, forward the port from the viewing machine::

    ssh -N -L 127.0.0.1:8773:127.0.0.1:8773 test-computer

Open ``http://127.0.0.1:8773/``. The catalogue is separate from the
test runner. It has no build, board control or upload functions.

Test plan and test report
=========================

``doc/rst/testplan.rst`` contains the requirements for the device and the
test specifications of the regression. ``tests/uac2/test_regression.py`` has
one test for each implemented specification, and
``tests/uac2/test_trace_recovery.py`` checks the trace checker without hardware.
A ``testplan`` marker gives each test the ID of its specification. A
specification can set ``:rate:`` to select the sample rates of its test.

The runner creates a run report without ``xmosdoc``. For the separate
report by requirement, copy the run's ``pytest_result.xml`` and
``pytest_result.inc`` to ``tests/`` in the matching checkout. Alternatively,
with the images built, the boards reserved and the variables from
`Optional Beagle USB 480 capture`_ exported, generate these files manually::

    export XUH_DEVICE_REV="sw_usb_audio f5bd9db / lib_xua b46309c4 / I2S_LOOPBACK=1"
    export XUH_REPORT_URL=http://127.0.0.1:8773
    (cd tests && python -m pytest --junitxml=pytest_result.xml)

From the repository root, build the report with the test plan extension::

    python -m pip install git+ssh://git@github.com/xmos/xmosdoc@feature/sphinx-needs
    xmosdoc html

The regression requires all of ``XUH_HOST_ADAPTER``, ``XUH_DEVICE_ADAPTER``,
``XUH_DEVICE_XE`` and ``BEAGLE_SERIAL``. If one is not set, pytest skips
the affected sessions and the report shows them as skipped. The analogue check
requires ``XUH_ANALOGUE_DEVICE_XE`` in place of ``XUH_DEVICE_XE``, and
the stream format tests require ``XUH_FORMAT_DEVICE_XE`` and the mixer
test requires ``XUH_MIXER_DEVICE_XE``. Pytest skips only the sessions of a
build if its variable is not set.

``xmosdoc`` writes the report to ``doc/_build/html``. It reads
``tests/pytest_result.xml`` and ``tests/pytest_result.inc``, thus run
pytest first. The report gives the result for each requirement and each
test specification, and the session of each hardware test case. With
``XUH_REPORT_URL`` set, each session is a link to its report. To add the
test report to the catalogue, copy ``doc/_build/html`` to ``test-report``
in the report directory.
