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

The device build uses ``I2S_LOOPBACK=1`` and ``USB_LOOPBACK=0``. The
board support code switches off the ADCs. The four DACs return their
I2S input on their data output. Each sample goes through the device
FIFOs and the physical I2S pins. Software loopback
inside the device firmware bypasses AudioHub and I2S. The host cannot
distinguish the two paths from the samples alone.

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

The regression builds five images of the same application. Four have the
same target. The reference image uses this configuration:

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

The 32-channel tests (:need:`S_CHANNELS32`, :need:`S_CHANNELS32_SOAK`) use
the target ``2AMi32o32xxxxxx_tdm8_mix8_hibw``, which has an 800 MHz system
clock:

* 32 playback channels and 32 capture channels, as TDM on the I2S lines.
* Eight mixes.
* Sample rates of 44.1, 48, 88.2 and 96 kHz.
* Data endpoints with two transactions in a microframe (high-bandwidth
  endpoints) of not more than 832 bytes each. A frame has 128 bytes, thus
  the 11 to 13 frames of a microframe at 88.2 and 96 kHz need two
  transactions.
* The LRCLK check of AudioHub (``_XUA_ENABLE_I2S_TIMING_CHECK=1``): the
  device stops if AudioHub misses the time of an LRCLK edge.

The host for this image is ``app_xuh_uac2_32ch``. It is ``app_xuh_uac2``
built for 32 channels. The codecs of the board return only eight channels
on the I2S lines. Before each stream the host thus sets the capture
channel map of the device (unit 52), and each capture channel gets the
playback channel of the same number from the mixer of the device. The
samples go through the USB buffers and the mixer while AudioHub runs TDM.
They do not go through the I2S pins.

The run information in :doc:`test_results` identifies the firmware of each
run.

***********
Test signal
***********

Each 32-bit sample contains the channel number and a 17-bit frame counter.
Channel *c* (1 to 8, or 1 to 32 for the 32-channel image) of frame *n* has
the value::

    c << 25 | (n & 0x1ffff) << 8

The frame counter starts at zero in each stream. A checker can thus find a
lost, repeated, late or exchanged sample from the data alone, on each
channel. A silent frame has the value zero on all channels.

A subslot of three bytes contains the three most significant bytes of this
value. If playback or capture has 16-bit samples, the device returns only
16 bits. The sample then has a 12-bit frame counter, and a subslot contains
its most significant bytes::

    c << 28 | (n & 0xfff) << 16

**********
Stimulus
**********

The host uses the non-blocking packet API in ``lib_xuh``. By default,
it schedules ready packets. It can also specify token order and timing,
apply repeatable jitter and omit consecutive transactions.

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

******************
Round-trip latency
******************

Each digital loopback report gives the time from the OUT token to the IN
token for the same audio frame. The checker uses the absolute frame number
after it checks the samples on all channels. It never matches silence or
a missing frame. The report gives the minimum, median, maximum and
peak-to-peak time from the Beagle timestamps. A second measurement counts
microframes between tokens. This removes the effect of token position
within a microframe. Compare the graphs across stream starts, rate and
format changes, different schedules and service gaps.

See :doc:`regression` to set an optional recovery limit and
:doc:`manual` to inspect a saved capture.
