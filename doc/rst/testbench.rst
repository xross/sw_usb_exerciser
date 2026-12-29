##########
Test bench
##########

*********
Equipment
*********

.. list-table::
   :header-rows: 1
   :widths: 25 30 45

   * - Function
     - Equipment
     - Use
   * - Device under test
     - XK-AUDIO-316-MC
     - Runs the ``2AMi8o8xxxxxx`` configuration of ``sw_usb_audio``, loaded
       into RAM for each session.
   * - USB host
     - XK-AUDIO-316-MC
     - Runs ``app_xuh_uac2`` on tile 0. It enumerates the device, sends the
       test signal and checks the returned samples.
   * - USB analyser
     - Total Phase Beagle USB 480
     - Records all packets between the host and the device. The test PC
       checks the trace offline.
   * - VBUS supply
     - 5 V source and a splitter cable
     - Supplies VBUS to the device. The host board cannot supply VBUS.
   * - Test PC
     - The on-board XTAG adapters of the two boards and the analyser
     - Starts the applications with ``Pyxrun``. It does not carry USB audio.

The ``USB DEVICE`` connector of the host connects to the ``USB DEVICE``
connector of the device through the analyser. The digital loopback tests
use this audio path::

    USB OUT -> lib_xua -> I2S TX -> PCM5122 digital loopback -> I2S RX -> lib_xua -> USB IN

The device build uses ``I2S_LOOPBACK=1`` and ``USB_LOOPBACK=0``. The four
DACs return their I2S input on their data output, thus each sample goes
through the device FIFOs and the physical I2S pins. Software loopback
inside the device firmware is not used, because it bypasses AudioHub and I2S.

The first two analogue outputs of each board connect to the first two
analogue inputs of the other board. The mixer test (:need:`S_MIXER`) and
the single-direction tests (:need:`S_SOLO`) use these connections.
Digital loopback requires both directions. For the analogue tests the
host runs ``app_xuh_uac2_analogue``, which has I2S and the codecs of the
host board on tile 1 at 48 kHz, and the device runs the same configuration
without ``I2S_LOOPBACK``::

    USB OUT -> lib_xua -> device DAC -> cable -> host ADC -> meter on the host
    tone on the host -> host DAC -> cable -> device ADC -> lib_xua -> USB IN

*****************
Device under test
*****************

The regression builds four images of the same target. The reference
image uses this configuration:

* USB Audio Class 2.0 at high speed, asynchronous, with explicit feedback.
* Eight playback channels and eight capture channels.
* Type I PCM with 24-bit samples in four-byte subslots.
* Sample rates of 44.1, 48, 88.2, 96, 176.4 and 192 kHz.

The analogue image disables digital loopback. The stream format tests
(:need:`S_FORMAT`, :need:`S_FORMAT_CHANGE`) use a digital loopback image
with three alternate settings for each streaming interface:

.. list-table::
   :header-rows: 1
   :widths: 30 35 35

   * - Alternate setting
     - Sample
     - Subslot
   * - 1
     - 24 bits
     - Four bytes
   * - 2
     - 16 bits
     - Two bytes
   * - 3
     - 24 bits
     - Three bytes

The mixer test (:need:`S_MIXER`) uses the analogue configuration with
eight mixes (``MAX_MIX_COUNT=8``). The host sets the device mixer with
the class requests of ``lib_xua``: mixer unit 60 and output channel map 51.

The run information in :doc:`test_results` identifies the firmware of each
run.

***********
Test signal
***********

Each 32-bit sample contains the channel number and a 17-bit frame counter.
Channel *c* (1 to 8) of frame *n* has the value::

    c << 25 | (n & 0x1ffff) << 8

The frame counter starts at zero in each stream. A checker can thus find a
lost, repeated, late or exchanged sample from the data alone, on each
channel. A silent frame has the value zero on all eight channels.

A subslot of three bytes contains the three most significant bytes of this
value. If playback or capture has 16-bit samples, the device returns only
16 bits. The sample then has a 12-bit frame counter, and a subslot contains
its most significant bytes::

    c << 28 | (n & 0xfff) << 16

**********
Stimulus
**********

The host sends feedback-controlled playback, as an application does. It adds
the latest feedback value for each OUT packet and carries the fraction to
the next packet. It stops playback 10 ms before capture, then sets the two
interfaces to alternate setting 0.

Each session can change these controls without a rebuild:

* **Sample rates.** One sequence can contain up to 32 rates. The host
  can repeat the sequence for up to 1024 streams in one enumeration.
  A repeated rate tests a restart. A new rate changes the clock while
  the two interfaces are idle.
* **Stream format.** Each stream can select an alternate setting for
  playback and one for capture. The host reads the subslot size and the
  sample size of each alternate setting from the descriptors.
* **Token position.** The offset of each IN, OUT and feedback token from the
  start of the microframe, in microseconds. A profile can change the
  positions and the order in each microframe.
* **Omitted transactions.** The host does not send 1 to 128 consecutive
  transactions on one endpoint. The other endpoints continue.

******
Checks
******

Two checks run for each session. A session passes only if the two checks
pass.

The **host** compares each returned sample with the test signal while the
stream runs. It also counts the transactions, the transfer errors and the
service intervals that it did not get.

The **trace checker** on the test PC uses only the analyser capture. It
checks:

* high-speed negotiation, SOF numbers and SOF spacing;
* the sequence of clock and interface requests, the alternate setting that
  each interface request selects, and the status stage of each;
* the microframe of each isochronous transaction and its offset from SOF,
  with a tolerance of 0.5 µs when the session has a schedule;
* the packet sizes and the number of frames in each direction, for the
  subslot size of the stream;
* each feedback value;
* each playback sample and each capture sample against the test signal.

Checks are strict unless the test specification permits a fault. A
specification that omits IN or OUT transactions permits one type of
discontinuity, in a limited window. All other samples must be correct.

**********************
Running the regression
**********************

``tests/pytest.ini`` selects the regression. Each test case has a
``testplan`` marker with the ID of its test specification. A specification
can set the ``rate`` field to select the sample rates of its test cases.
Without this field, a test with a rate parameter runs at all six rates.

See :doc:`regression` for bench setup, test selection and troubleshooting.
From the repository root on the controller, run::

    git -C ../lib_xua fetch origin develop
    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop

The runner prints the link to the HTML results. To use existing images
instead, reserve both boards and run pytest directly::

    export XUH_HOST_ADAPTER=... XUH_DEVICE_ADAPTER=... BEAGLE_SERIAL=...
    export XUH_DEVICE_XE=/path/to/app_usb_aud_xk_316_mc_2AMi8o8xxxxxx.xe
    export XUH_ANALOGUE_DEVICE_XE=/path/to/analogue.xe
    export XUH_FORMAT_DEVICE_XE=/path/to/formats.xe
    export XUH_MIXER_DEVICE_XE=/path/to/mixer.xe
    export XUH_DEVICE_REV="identity of the device build"
    (cd tests && python -m pytest --junitxml=pytest_result.xml)

If an adapter ID or the Beagle serial number is missing, pytest skips
all hardware sessions. If an image variable is missing, pytest skips the
sessions that use that image. The tests of the trace checker do not use
hardware. Build this document from the repository root after the tests::

    xmosdoc html

The build reads ``tests/pytest_result.xml`` and
``tests/pytest_result.inc``. To use results from the runner, copy these
two files from the run report directory into ``tests/`` before the build.

***************
Session reports
***************

Each hardware test case writes a session report: an HTML page with the
result, the transaction statistics, the timing charts and a viewer for the
captured packets. A sweep session has a table with one row for each gap.
The session reports contain the full capture and can be large, thus they
are not part of this document. :doc:`test_results` gives the session of each
test case. Set ``XUH_REPORT_URL`` to the address of the report catalogue to
make each session a link.
