#########
Test plan
#########

This plan gives the requirements for the USB Audio device and the tests
that show compliance. Pytest reads this file: each automated test case names
the test specification that it executes.

*****
Terms
*****

.. list-table::
   :header-rows: 1
   :widths: 22 78

   * - Term
     - Meaning
   * - Microframe
     - The 125 µs interval between two high-speed SOF packets. There are 8000
       microframes in one second.
   * - Transaction
     - One isochronous token and its data packet. IN is capture, OUT is
       playback, feedback is the explicit feedback endpoint. The host
       normally sends one IN and one OUT transaction in each microframe and
       one feedback transaction in each 1 ms frame.
   * - Frame
     - One sample on each of the eight channels. Not a USB frame, unless
       the text says so.
   * - Silent frame
     - A frame with the value zero on all eight channels.
   * - Gap
     - Consecutive transactions on one endpoint that the host does not send.
   * - Strict check
     - Each returned sample must be the next sample of the test signal. No
       discontinuity is permitted.

************
Requirements
************

A requirement with the status ``supported`` applies to the device.

Streaming
=========

.. req:: Bit-exact playback and capture
   :id: R_STREAM
   :status: supported
   :tags: streaming

   While the host sends each transaction in its interval, the device shall
   play each frame that it receives one time and in sequence, and shall
   return each frame that it captures one time and in sequence. This applies
   to all eight channels at 44.1, 48, 88.2, 96, 176.4 and 192 kHz.

.. req:: Explicit feedback
   :id: R_FEEDBACK
   :status: supported
   :tags: streaming, feedback

   The device shall report its sample rate on the feedback endpoint as 16.16
   frames per microframe, within 0.01 frame per microframe of the nominal
   rate. A host that sends the number of frames that the feedback requests
   shall not cause the device to lose or to repeat a frame.

.. req:: Stream start
   :id: R_START
   :status: supported
   :tags: streaming, restart

   After the host starts playback and capture, the device shall play the
   first frame of the first OUT packet. Capture shall contain not more than
   10 ms of silent frames before the first returned frame.

.. req:: Stream end
   :id: R_STOP
   :status: supported
   :tags: streaming, restart

   When the host stops playback 10 ms before it stops capture, the device
   shall return each frame that it received. Only silent frames shall follow
   the last frame.

.. req:: Restart and sample rate change
   :id: R_RESTART
   :status: supported
   :tags: restart

   The device shall meet :need:`R_START` and :need:`R_STOP` for
   each stream when the host stops and starts the interfaces again without a
   new enumeration, with the same sample rate or with a new sample rate. No
   sample of an earlier stream shall appear in a later stream.

.. req:: Stream formats
   :id: R_FORMAT
   :status: supported
   :tags: streaming, format

   The device shall meet :need:`R_STREAM`, :need:`R_START` and
   :need:`R_STOP` in each alternate setting of its two streaming interfaces:
   24-bit samples in four-byte subslots, 24-bit samples in three-byte
   subslots and 16-bit samples in two-byte subslots. The host can select a
   different alternate setting for each direction and for each stream. No
   sample of an earlier stream shall appear in a later stream.

.. req:: Mixer continues without USB streams
   :id: R_MIXER
   :status: supported
   :tags: mixer, restart

   With the default configuration (``XUA_LOW_POWER_NON_STREAMING`` not
   set), audio that the mixer sends from an analogue input to an analogue
   output shall continue without an interruption when the host starts or
   stops playback or capture, and while the two interfaces are idle. A
   change of the sample rate can interrupt it.

.. req:: Two channels and low sample rates
   :id: R_STEREO
   :status: supported
   :tags: streaming, format

   A device build with two channels in each direction shall meet
   :need:`R_STREAM`, :need:`R_START`, :need:`R_STOP`, :need:`R_RESTART`,
   :need:`R_TIMING`, :need:`R_IN_GAP` and :need:`R_OUT_GAP` at 16, 32, 44.1,
   48, 96 and 192 kHz, in each alternate setting of :need:`R_FORMAT`.

.. req:: Volume and mute requests in a stream
   :id: R_VOLUME
   :status: supported
   :tags: streaming, control

   When the host sets the volume or the mute control of a feature unit while
   the device streams, each channel shall get its new gain not later than
   10 ms after the request, and shall not go back to the gain before it. The
   gain of a sample shall be that of its volume, within 0.2 % or one step
   of a 24-bit sample. The device shall not lose or repeat a frame, and
   shall report the value of each control that the host set.

.. req:: MIDI with audio streams
   :id: R_MIDI
   :status: supported
   :tags: streaming, midi

   A device with MIDI through its serial port shall send each USB MIDI event
   of the host on its serial output, one time and in sequence. It shall send
   one USB MIDI event to the host for each message on its serial input, one
   time and in sequence. This applies while the device streams audio, while
   the host changes the sample rate or sets and clears the audio interfaces,
   and for each position of a MIDI transaction between the audio
   transactions of a microframe. The requirements for the audio streams
   apply without change.

Service timing
==============

.. req:: Transaction position
   :id: R_TIMING
   :status: supported
   :tags: timing

   The device shall meet :need:`R_STREAM` for all positions of the IN,
   OUT and feedback transactions in the microframe and for all orders of the
   three. This includes positions and orders that change in each microframe.

Missed service
==============

.. req:: Missed IN transactions
   :id: R_IN_GAP
   :status: supported
   :tags: recovery, capture

   When the host does not send IN transactions, the device can discard
   captured frames. The frames that it returns shall be in sequence: the
   device shall not repeat a frame, shall not return an earlier frame and
   shall not return invalid data. The loss shall not be more than the frames
   of the gap plus 32 packets. Capture shall be continuous again not later
   than 5 ms after the host sends the next IN transaction.

.. req:: Missed OUT transactions
   :id: R_OUT_GAP
   :status: supported
   :tags: recovery, playback

   When the host does not send OUT transactions, the device shall play
   silent frames while it has no data. It shall not lose, repeat or exchange
   a frame that it received, and it shall not play an incomplete frame. The
   silence shall not be more than the frames of the gap plus 32 packets, and
   shall end not later than 5 ms after the host sends the next OUT
   transaction. The first frame after the silence shall be the next frame
   that the host sent.

.. req:: Missed feedback transactions
   :id: R_FB_GAP
   :status: supported
   :tags: recovery, feedback

   When the host does not poll the feedback endpoint for up to 128 ms and
   uses the last value, the device shall continue to meet
   :need:`R_STREAM`. No frame shall be lost and no silent frame shall
   be played.

.. req:: Latency after recovery
   :id: R_LATENCY
   :status: supported
   :tags: recovery, latency

   After the device recovers from a gap, the levels of its playback and
   capture FIFOs shall return to their levels before the gap. The delay from
   USB OUT to USB IN shall thus return to its initial value, and repeated
   gaps shall not cause the delay to drift.

Test bench
==========

.. req:: Trace checker rejects faults
   :id: R_CHECKER
   :status: supported
   :tags: test-bench

   The trace checker shall fail a capture that contains a transaction in an
   incorrect microframe, a frame that is lost, repeated, out of sequence or
   invalid, silence where it is not permitted, loss or silence that is more
   than the limit, or a playback frame that does not return.

.. req:: Diagnostics for each gap
   :id: R_REPORT
   :status: supported
   :tags: test-bench

   For each gap of a sweep, the session report shall record the frame steps,
   the invalid frames, the silent frames and, for a feedback sweep, the
   feedback values around the gap. The record shall continue after the first
   error.

*******************
Test specifications
*******************

A test specification has the status ``implemented`` for a standard test,
``optional`` for a test that requires an explicit option, and ``planned``
when it has no automated test. A specification can set
the ``rate`` field to select the sample rates of its test cases. Without
this field, the test runs one time at each of the six rates. The table
under `Test specification parameters`_ lists the specifications that set it.

Unless a specification gives a different procedure, each test case does
these steps:

#. Load the device and the host. Enumerate the device one time.
#. Set the clock to the sample rate and read it back.
#. Start capture, then playback, and send the test signal for the given time.
#. Stop playback 10 ms before capture. Set the two interfaces to alternate
   setting 0.

The common pass criteria for each stream are:

* The host gets 8000 IN transactions and 1000 feedback transactions for
  each second, and sends 8000 OUT transactions for each second, less the
  specified gap and the last 10 ms of playback. There are no transfer
  errors and no other gaps.
* Each packet contains a permitted number of complete frames, and the total
  in each direction is within 80 frames for each second of the nominal
  number.
* Each feedback value is within 0.01 frame per microframe of nominal.
* The returned samples pass the strict check, after not more than 10 ms of
  silent frames at the start. The first returned frame is frame 0.
* Each playback frame returns. Only silent frames follow the last one.
* The trace checker gets the same result from the analyser capture, and
  finds each token in its microframe.

Streaming tests
===============

.. test-spec:: Loopback at each sample rate
   :id: S_LOOPBACK
   :status: implemented
   :tags: streaming
   :specifies: R_STREAM, R_FEEDBACK, R_START, R_STOP

   One stream of 2 s with the normal host scheduler. Each sample rate has
   its own enumeration.

   Pass criteria: the common criteria.

.. test-spec:: Sustained loopback at each sample rate
   :id: S_SOAK
   :status: implemented
   :tags: streaming
   :specifies: R_STREAM, R_FEEDBACK

   One stream of 60 s at each of the six sample rates. Each rate has a
   separate enumeration. At 44.1 kHz, packets contain five or six frames
   and the 17-bit frame counter wraps 20 times. At 192 kHz the nominal
   load is 24 frames per microframe in each direction.

   Pass criteria: the common criteria.

.. test-spec:: Restarts and sample rate changes
   :id: S_RESTART
   :status: implemented
   :tags: restart
   :specifies: R_RESTART, R_START, R_STOP

   Nine streams of 2 s in one enumeration, in this sequence: 44.1, 44.1, 48,
   48, 88.2, 96, 176.4, 192 and 44.1 kHz. Between two streams the host stops
   the two interfaces. A repeated rate restarts without a clock write. A new
   rate changes the clock while the two interfaces are idle.

   Pass criteria: the common criteria for each of the nine streams. Each
   stream starts at frame 0 and contains no sample of an earlier stream.

.. test-spec:: Independent start and stop of playback and capture
   :id: S_SPLIT
   :status: implemented
   :tags: restart
   :specifies: R_RESTART, R_START, R_STOP
   :rate: 44100, 96000, 192000

   Two streams of 1 s (8000 microframes) in one enumeration. In each stream
   the capture interface and the playback interface are active in different
   ranges of microframes. The host sets an interface 3 ms before its first
   transaction and clears it 1 ms after its last one. It sends these
   requests while the other interface has traffic. There is one test case
   for each of these pairs of ranges:

   .. list-table::
      :header-rows: 1
      :widths: 34 22 22 22

      * - Test case
        - Capture
        - Playback
        - Single direction
      * - ``capture-first``
        - 0 to 8000
        - 800 to 7200
        - Capture, 100 ms at each end
      * - ``capture-first-10ms``
        - 0 to 8000
        - 80 to 7200
        - Capture, 10 ms at the start
      * - ``playback-first``
        - 800 to 8000
        - 0 to 7200
        - Playback, 100 ms at the start
      * - ``playback-first-10ms``
        - 80 to 8000
        - 0 to 7200
        - Playback, 10 ms at the start
      * - ``capture-stops-first``
        - 0 to 4000
        - 0 to 8000
        - Playback, 500 ms at the end
      * - ``playback-stops-first``
        - 0 to 8000
        - 0 to 4000
        - Capture, 500 ms at the end
      * - ``capture-then-playback``
        - 0 to 6000
        - 2000 to 8000
        - Capture 250 ms, then playback 250 ms
      * - ``playback-then-capture``
        - 2000 to 8000
        - 0 to 6000
        - Playback 250 ms, then capture 250 ms

   Pass criteria: the common criteria for the transactions of each
   interface in its range, with these differences. There is no transaction
   on an interface that is not set. While capture is active alone before
   playback, it returns silent frames only. When capture starts after
   playback, the first returned frame is one that the host sent in the 5 ms
   before, and all later frames follow it in sequence. When capture stops
   less than 10 ms after playback, the last playback frames need not return.
   When playback stops first, each playback frame returns.

   This test uses the digital return of the device, thus it cannot check
   the audio that the device plays while capture is not active.
   :need:`S_SOLO` does that check.

.. test-spec:: Audio of one direction through the analogue connections
   :id: S_SOLO
   :status: implemented
   :tags: restart, analogue
   :specifies: R_RESTART, R_START, R_STOP
   :rate: 44100, 96000, 192000

   This test uses the analogue host application and a device image
   without the digital return (see :doc:`testbench`). The host sends a tone
   of 1 kHz on playback channel 1 and of 2 kHz on channel 2, and measures
   the first two analogue outputs of the device. It plays a tone of 3 kHz
   and of 4 kHz on the first two analogue inputs of the device, and
   measures capture channels 1 and 2.

   Two streams of 1 s (8000 microframes) in one enumeration. There is one
   test case for each of these pairs of ranges, set as in :need:`S_SPLIT`:

   .. list-table::
      :header-rows: 1
      :widths: 30 20 20 30

      * - Test case
        - Capture
        - Playback
        - Purpose
      * - ``playback-only``
        - Not set
        - 0 to 8000
        - Playback without capture
      * - ``capture-only``
        - 0 to 8000
        - Not set
        - Capture without playback
      * - ``capture-starts``
        - 4000 to 8000
        - 0 to 8000
        - Playback continues when capture starts
      * - ``playback-starts``
        - 0 to 8000
        - 4000 to 8000
        - Capture continues when playback starts
      * - ``capture-stops``
        - 0 to 4000
        - 0 to 8000
        - Playback continues when capture stops
      * - ``playback-stops``
        - 0 to 8000
        - 0 to 4000
        - Capture continues when playback stops

   The measurement of a direction starts 50 ms after the first transaction
   of its interface and stops 20 ms before the last one. It is in blocks of
   10 ms.

   Pass criteria: the common criteria for the transactions of each
   interface, without the check of the sample values. In each block of each
   channel, the number of rising zero crossings is that of the tone, with a
   tolerance of one, and the peak is not less than half of the greatest
   peak of the stream. The host measures the two directions. The trace
   checker measures the captured tone from the analyser capture.

   This is a check of continuity and of the channel, not of audio quality.
   A discontinuity of less than one period of the tone can be within the
   tolerance.

.. test-spec:: Mixer loop continues when the interfaces start and stop
   :id: S_MIXER
   :status: implemented
   :tags: mixer, restart, analogue
   :specifies: R_MIXER
   :rate: 44100, 96000, 192000

   This test uses the analogue host application and the device build with
   eight mixes, without the digital return (see :doc:`testbench`). After
   enumeration the host sets the clock to the sample rate. It then sets the
   mixer: mix 1 has only the first analogue input, and the first analogue
   output has mix 1. The host plays a tone of 3 kHz on that input, thus the
   tone returns on the first analogue output without USB.

   The host waits 500 ms, then starts the measurement of the returned tone.
   It then runs two streams of 1 s in one enumeration, with 100 ms without
   a stream before and after each one. There is one test case for each of
   these pairs of ranges, set as in :need:`S_SPLIT`:

   .. list-table::
      :header-rows: 1
      :widths: 34 22 22

      * - Test case
        - Capture
        - Playback
      * - ``playback-only``
        - Not set
        - 0 to 8000
      * - ``capture-only``
        - 0 to 8000
        - Not set
      * - ``playback-and-capture``
        - 0 to 8000
        - 0 to 8000
      * - ``capture-starts``
        - 4000 to 8000
        - 0 to 8000
      * - ``playback-starts``
        - 0 to 8000
        - 4000 to 8000
      * - ``capture-stops``
        - 0 to 4000
        - 0 to 8000
      * - ``playback-stops``
        - 0 to 8000
        - 0 to 4000

   The measurement stops after the last stream. It is in blocks of 10 ms,
   and it also records the number of samples from each rising zero crossing
   to the next.

   Pass criteria: in each block the tone has 30 rising zero crossings, with
   a tolerance of one, and a peak that is not less than half of the
   greatest peak. No interval between two rising zero crossings is more
   than 19 samples at 48 kHz (the period of the tone is 16 samples). The
   criteria of :need:`S_SOLO` apply to each stream, with the 3 kHz tone on
   the first analogue output and the 2 kHz playback tone on the second.

   The host sets the sample rate before the measurement starts, and the
   two streams have the same rate. Thus no request of the host during the
   measurement is a reason for an interruption.

.. test-spec:: Loopback in each stream format
   :id: S_FORMAT
   :status: implemented
   :tags: streaming, format
   :specifies: R_FORMAT, R_STREAM

   This test uses the device build with three alternate settings of each
   streaming interface (see :doc:`testbench`). One stream of 1 s with the
   normal host scheduler. There is one test case for each of these pairs of
   alternate settings:

   .. list-table::
      :header-rows: 1
      :widths: 28 36 36

      * - Test case
        - Playback
        - Capture
      * - ``packed-24-bit``
        - 3: 24 bits in three bytes
        - 3: 24 bits in three bytes
      * - ``16-bit``
        - 2: 16 bits in two bytes
        - 2: 16 bits in two bytes
      * - ``packed-playback``
        - 3: 24 bits in three bytes
        - 1: 24 bits in four bytes
      * - ``packed-capture``
        - 1: 24 bits in four bytes
        - 3: 24 bits in three bytes

   Pass criteria: the common criteria. Each packet has a whole number of
   frames of the subslot size of its alternate setting. Each SET_INTERFACE
   request selects the alternate setting of the test case.

.. test-spec:: Change of stream format between streams
   :id: S_FORMAT_CHANGE
   :status: implemented
   :tags: restart, format
   :specifies: R_FORMAT, R_RESTART
   :rate: 44100, 96000, 192000

   This test uses the same device build as :need:`S_FORMAT`. Eight streams
   of 250 ms in one enumeration, at one sample rate. The alternate settings
   of playback and capture are, in sequence: 1 and 1, 3 and 3, 2 and 2,
   3 and 1, 1 and 3, 2 and 3, 3 and 2, then 1 and 1. Thus each stream has a
   different format from the stream before it, in each direction.

   Pass criteria: as :need:`S_FORMAT`, for each of the eight streams. Each
   stream starts at frame 0 and contains no sample of an earlier stream.

.. test-spec:: Repeated restarts
   :id: S_CYCLING
   :status: implemented
   :tags: restart
   :specifies: R_RESTART, R_START, R_STOP

   120 streams of 250 ms in one enumeration. The host repeats this sequence
   15 times: 44.1, 44.1, 48, 96, 96, 192, 176.4 and 88.2 kHz. There are 30
   restarts at the same rate and 89 rate changes.

   Pass criteria: as :need:`S_RESTART`, for each of the 120 streams.

Two-channel tests
=================

These tests use the device build with two channels in each direction
(see :doc:`testbench`). It supports 16 kHz to 192 kHz and has the three
alternate settings of :need:`S_FORMAT`. Each test runs at 16, 32, 44.1,
48, 96 and 192 kHz, unless it gives a different sequence. A packet of
packed 24-bit samples can have an odd number of samples only with an odd
number of channels, thus these tests do not send or receive such a packet.

.. test-spec:: Two-channel loopback in each stream format
   :id: S_STEREO
   :status: implemented
   :tags: streaming, format
   :specifies: R_STEREO

   One stream of 1 s with the normal host scheduler, for each pair of
   alternate settings of :need:`S_FORMAT` and for alternate setting 1 in the
   two directions.

   Pass criteria: the common criteria, with two channels in each frame.

.. test-spec:: Two-channel restarts and sample rate changes
   :id: S_STEREO_RESTART
   :status: implemented
   :tags: restart
   :specifies: R_STEREO

   Nine streams of 0.5 s in one enumeration, in this sequence: 16, 16, 32,
   32, 44.1, 48, 96, 192 and 16 kHz.

   Pass criteria: as :need:`S_RESTART`, for each of the nine streams.

.. test-spec:: Two-channel token positions
   :id: S_STEREO_TIMING
   :status: implemented
   :tags: timing
   :specifies: R_STEREO

   One stream of 1 s with each of the schedules of :need:`S_EXTREME`,
   :need:`S_RANDOM` and :need:`S_POSITION`.

   Pass criteria: the common criteria.

.. test-spec:: Two-channel missed IN and OUT transactions
   :id: S_STEREO_GAPS
   :status: implemented
   :tags: recovery
   :specifies: R_STEREO

   The streams of :need:`S_LATE_IN`, :need:`S_IN_GAP`, :need:`S_OUT_GAP`,
   :need:`S_IN_SWEEP` and :need:`S_OUT_SWEEP`.

   Pass criteria: those of the specification of each stream.

Odd channel count tests
=======================

These tests use two more device builds, with one channel and with three
channels in each direction. They have the rates and the alternate settings
of the two-channel build. A packet can have an odd number of samples. Its
length is then not a whole number of words in the 16-bit and the packed
24-bit formats.

.. test-spec:: Loopback with one channel and with three channels
   :id: S_ODD
   :status: implemented
   :tags: streaming, format
   :specifies: R_STEREO, R_FORMAT

   One stream of 1 s at 16, 44.1, 48, 96 and 192 kHz, for each pair of
   alternate settings of :need:`S_STEREO` and with 16-bit samples in one
   direction only.

   Pass criteria: the common criteria, with the channel count of the build.

.. test-spec:: Change of stream format with an odd channel count
   :id: S_ODD_RESTART
   :status: implemented
   :tags: restart, format
   :specifies: R_STEREO, R_FORMAT, R_RESTART

   The eight streams of :need:`S_FORMAT_CHANGE` at 44.1 kHz.

   Pass criteria: as :need:`S_FORMAT_CHANGE`.

.. test-spec:: Token positions with an odd channel count
   :id: S_ODD_TIMING
   :status: implemented
   :tags: timing
   :specifies: R_STEREO, R_TIMING

   One stream of 1 s at 192 kHz with each of the schedules of
   :need:`S_EXTREME`, :need:`S_RANDOM` and :need:`S_POSITION`, and with OUT
   as the endpoint that moves in :need:`S_MOVE`.

   Pass criteria: the common criteria.

.. test-spec:: Missed IN and OUT transactions with an odd channel count
   :id: S_ODD_GAPS
   :status: implemented
   :tags: recovery
   :specifies: R_STEREO, R_IN_GAP, R_OUT_GAP

   The streams of :need:`S_IN_GAP`, :need:`S_OUT_GAP`, :need:`S_IN_SWEEP`
   and :need:`S_OUT_SWEEP` at 44.1, 48 and 192 kHz.

   Pass criteria: those of the specification of each stream.

Control request tests
=====================

.. test-spec:: Volume and mute requests in a stream
   :id: S_VOLUME
   :status: implemented
   :tags: streaming, control
   :specifies: R_VOLUME
   :rate: 48000, 192000

   One stream of 2 s with fixed token positions. From microframe 2000 the
   host sends one SET CUR request each 125 ms to the feature unit of
   playback (unit 10) or of capture (unit 11). There is one test case for
   each of these sequences:

   * volume and mute of one channel and of the master channel, for playback
     and for capture;
   * the master volume of playback at -1, -2, -3, -6, -12, -18, -24, -36,
     -48, -60, -30 and 0 dB;
   * the master volume of capture at the same values.

   After the stream the host reads each control.

   Pass criteria: the transaction criteria of the common criteria. The
   trace checker multiplies each sample of the test signal by the gain of
   playback and of capture for its channel. Each returned sample has the
   gain before the last request or after it, for not more than 10 ms after
   the request, and then only the gain after it. Each control has the last
   value that the host set. The host does not check the samples.

.. test-spec:: Two-channel volume and mute requests in a stream
   :id: S_STEREO_VOLUME
   :status: implemented
   :tags: streaming, control
   :specifies: R_VOLUME, R_STEREO

   As :need:`S_VOLUME`, with the two-channel device build at 16 kHz and
   48 kHz.

   Pass criteria: as :need:`S_VOLUME`.

Service timing tests
====================

Each test in this section is one stream of 1 s with strict checks. The
trace checker measures the offset of each token from SOF.

.. test-spec:: Token order with jitter
   :id: S_ORDER
   :status: implemented
   :tags: timing
   :specifies: R_TIMING

   Two schedules with fixed offsets from SOF:

   * IN at 14 µs, feedback at 42 µs, OUT at 70 µs;
   * OUT at 14 µs, feedback at 42 µs, IN at 70 µs.

   The host moves the three tokens together by 4 µs, early or late. The
   direction alternates in each microframe and changes phase after each
   eight microframes, thus feedback gets the two extremes.

   Pass criteria: the common criteria.

.. test-spec:: Alternating extreme positions
   :id: S_EXTREME
   :status: implemented
   :tags: timing
   :specifies: R_TIMING

   IN and OUT exchange positions between 8 µs and 90 µs in each microframe.
   The service interval of each direction thus alternates between
   approximately 43 µs and 207 µs. Feedback stays at 49 µs.

   Pass criteria: the common criteria.

.. test-spec:: One endpoint moves
   :id: S_MOVE
   :status: implemented
   :tags: timing
   :specifies: R_TIMING

   Three schedules. In each, only one endpoint changes position:

   * IN alternates between 8 µs and 90 µs. OUT stays at 49 µs.
   * OUT alternates between 8 µs and 90 µs. IN stays at 49 µs.
   * Feedback alternates between 8 µs and 112 µs on successive USB frames.
     IN stays at 35 µs and OUT at 75 µs.

   Pass criteria: the common criteria.

.. test-spec:: Random order and position
   :id: S_RANDOM
   :status: implemented
   :tags: timing
   :specifies: R_TIMING

   In each microframe a repeatable sequence (seed 1) selects the order of
   the three endpoints and an offset in the ranges 8 to 20 µs, 44 to 56 µs
   and 80 to 92 µs. The first 10 ms use fixed positions, because a late
   first IN transaction is a different test (:need:`S_LATE_IN`).

   Pass criteria: the common criteria, which include the first 10 ms.

.. test-spec:: Position sweep
   :id: S_POSITION
   :status: implemented
   :tags: timing
   :specifies: R_TIMING

   Each endpoint moves 1 µs later in each microframe, from 8 µs to 94 µs,
   then starts again. The three endpoints are 29 µs apart, thus the order
   changes when one of them wraps. The first 10 ms use fixed positions.

   Pass criteria: the common criteria, which include the first 10 ms.

Missed service tests
====================

Unless specified otherwise, the positions are fixed: IN at 14 µs, feedback
at 42 µs and OUT at 70 µs. A test that omits IN or OUT transactions permits one
type of discontinuity, from the start of the gap until 5 ms (40 microframes)
after the host sends the next transaction on that endpoint. Outside this
window the checks are strict.

.. test-spec:: Late first IN transaction
   :id: S_LATE_IN
   :status: implemented
   :tags: recovery, capture
   :specifies: R_IN_GAP

   One stream of 1 s. The host does not send the first 16 IN transactions
   (2 ms) of the stream. Playback and feedback start normally.

   Pass criteria: the common criteria, with these changes. The frame number
   can step forward in the window, by not more than the frames of 48
   packets in total. A step backward, a repeated frame or invalid data is a
   failure.

.. test-spec:: One gap of 64 IN transactions
   :id: S_IN_GAP
   :status: implemented
   :tags: recovery, capture
   :specifies: R_IN_GAP
   :rate: 48000, 192000

   One stream of 1 s. After 0.5 s the host does not send 64 consecutive IN
   transactions (8 ms). The FIFOs are at their normal levels before the gap.

   Pass criteria: as :need:`S_LATE_IN`, with a limit of the
   frames of 96 packets.

.. test-spec:: One gap of 64 OUT transactions
   :id: S_OUT_GAP
   :status: implemented
   :tags: recovery, playback
   :specifies: R_OUT_GAP
   :rate: 48000, 192000

   One stream of 1 s. After 0.5 s the host does not send 64 consecutive OUT
   transactions (8 ms). The host continues with the next frame of the test
   signal when it sends OUT again.

   Pass criteria: the common criteria, with these changes. Silent frames are
   permitted in the window, not more than the frames of 96 packets. The
   first frame after the silence is the next frame that the host sent. A
   frame step, forward or backward, is a failure.

.. test-spec:: Sweep of 1 to 128 missed IN transactions
   :id: S_IN_SWEEP
   :status: implemented
   :tags: recovery, capture, sweep
   :specifies: R_IN_GAP

   One stream of 5 s with 128 gaps. Gap N starts at microframe
   ``160 + 300 * (N - 1)`` and omits N IN transactions, for N = 1 to 128
   (125 µs to 16 ms). The gaps start 37.5 ms apart. The stream does not
   restart between gaps, thus the FIFO levels at one gap can depend on the
   gaps before it.

   Pass criteria: as :need:`S_LATE_IN` for each gap, with a limit
   of the frames of N + 32 packets. The host gets 31744 IN transactions.

.. test-spec:: Keep the armed capture packet across FIFO overflow
   :id: S_IN_OVERFLOW
   :status: implemented
   :tags: recovery, capture, timing
   :specifies: R_IN_GAP, R_TIMING

   Combine the gaps of :need:`S_IN_SWEEP` with the token positions of
   :need:`S_POSITION`. Playback continues. The first IN tokens after
   successive gaps are 301 microframes apart. They visit all 87 positions
   from 8 to 94 µs after SOF. This varies the time of completion relative
   to the next FIFO write.

   Pass criteria: apply :need:`S_IN_SWEEP` and check the sample ramp at
   every resume. Packet 0, the first IN packet after the gap, must continue
   the ramp without loss. Loss is permitted only at packet boundaries:

   * Before packet 3 if the device returns the armed packet and both
     packets that followed it.
   * Before packets 1 and 2 if the device skips one packet, returns the
     third retained packet and then returns new data.
   * Before packet 1 only if the device returns the armed packet followed
     by a contiguous pair of newer packets.

   A short gap can have no loss. Each gap of at least 32 missed polls
   must cause loss. Even at 44.1 kHz, the reference FIFO cannot hold
   32 packets. Silence, repeated frames and backward steps are failures.
   The capture shows the packets on the bus. The decouple simulator test
   controls the exact instant at which the device processes a completion.

.. test-spec:: Sweep of 1 to 128 missed OUT transactions
   :id: S_OUT_SWEEP
   :status: implemented
   :tags: recovery, playback, sweep
   :specifies: R_OUT_GAP

   One stream of 5 s with 128 gaps at the positions of
   :need:`S_IN_SWEEP`. Gap N omits N OUT transactions.

   Pass criteria: as :need:`S_OUT_GAP` for each gap, with a limit of
   the frames of N + 32 packets. The host sends 31664 OUT transactions. A
   short gap can cause no silence, because the playback FIFO contains
   sufficient frames.

   Known intermittent failure at 48 kHz: the device does not return the
   playback FIFO to its usual level after a gap that does not empty it
   (:need:`S_LATENCY`). Gap 3 empties the FIFO, and the device fills it to
   five packets again. Gap 4 then removes four packets and causes no
   silence, thus the stream continues with less than one packet in the
   FIFO. Usually this is sufficient until gap 5, which then causes 54
   silent frames. In 1 of 59 sessions the FIFO became empty 18 ms after
   gap 4, and the device played 24 silent frames outside the recovery
   window. The test is correct to fail in this condition.

.. test-spec:: IN and OUT gaps at the same time
   :id: S_BOTH_GAPS
   :status: implemented
   :tags: recovery
   :specifies: R_IN_GAP, R_OUT_GAP
   :rate: 44100, 96000, 192000

   One stream of 1 s with one IN gap and one OUT gap. There is one test
   case for each of these pairs of gaps. The numbers are the first omitted
   microframe and the number of omitted transactions.

   .. list-table::
      :header-rows: 1
      :widths: 30 20 20 30

      * - Test case
        - IN gap
        - OUT gap
        - Relation
      * - ``same``
        - 4000, 64
        - 4000, 64
        - The two gaps are the same.
      * - ``out-inside``
        - 4000, 64
        - 4024, 16
        - The OUT gap is in the IN gap.
      * - ``in-inside``
        - 4024, 16
        - 4000, 64
        - The IN gap is in the OUT gap.
      * - ``out-later``
        - 4000, 64
        - 4032, 64
        - The OUT gap starts in the IN gap and ends after it.
      * - ``in-later``
        - 4032, 64
        - 4000, 64
        - The IN gap starts in the OUT gap and ends after it.
      * - ``adjacent``
        - 4000, 8
        - 4008, 8
        - The OUT gap starts when the IN gap ends.

   Pass criteria: the criteria of :need:`S_IN_GAP` and :need:`S_OUT_GAP`
   in one recovery window. The window starts at the first omitted
   microframe and ends 5 ms after the last one. In the window, capture can
   lose frames and can contain silent frames. The limit of the lost frames
   comes from the length of the IN gap, and the limit of the silent frames
   from the length of the OUT gap.

.. test-spec:: Restart after a gap at the end of a stream
   :id: S_AFTER_GAP
   :status: implemented
   :tags: recovery, restart
   :specifies: R_RESTART, R_START
   :rate: 44100, 96000, 192000

   Four streams of 250 ms (2000 microframes) at one rate in one
   enumeration. Each stream has the same gap near its end. Playback stops
   at microframe 1920. There is one test case for each of these gaps:

   .. list-table::
      :header-rows: 1
      :widths: 34 26 40

      * - Test case
        - Gap
        - Condition at the end of the stream
      * - ``in-to-end``
        - IN, 1936 to 1999
        - The stream stops during the gap.
      * - ``in-before-end``
        - IN, 1928 to 1991
        - Capture gets 8 transactions after the gap.
      * - ``in-before-playback-end``
        - IN, 1840 to 1903
        - Playback stops 16 microframes after the gap.
      * - ``out-before-end``
        - OUT, 1848 to 1911
        - Playback gets 8 transactions after the gap.

   Pass criteria: each stream meets the common criteria up to the first
   omitted microframe. Each stream starts at frame 0 and contains no sample
   of an earlier stream. From the first omitted microframe to the end of
   the stream there is no limit for silent frames or lost frames, and the
   last playback frames need not return, because the device can stop before
   recovery is complete. Each frame that capture returns in this interval
   must be correct, and later than the frame before it.

.. test-spec:: Sweep of 1 to 128 missed feedback transactions
   :id: S_FB_SWEEP
   :status: implemented
   :tags: recovery, feedback, sweep
   :specifies: R_FB_GAP

   One stream of 20 s with 128 gaps. Gap N starts at microframe
   ``160 + 1200 * (N - 1)`` and omits N feedback transactions, for N = 1 to
   128 (1 ms to 128 ms). The gaps start 150 ms apart. During a gap the host
   uses the last feedback value. IN and OUT continue.

   Pass criteria: the common criteria. No discontinuity is permitted. The
   host gets 11744 feedback transactions. The session report shows the
   feedback value before each gap and the two values after it.

Optional latency tests
======================

.. test-spec:: FIFO levels return after recovery
   :id: S_LATENCY
   :status: optional
   :tags: recovery, latency
   :specifies: R_LATENCY

   Use ``--latency-tolerance-frames N`` to run the IN and OUT sweeps again
   at each sample rate. Select a non-negative tolerance in audio frames.
   Without this option the regression reports the measurements but does
   not make a decision about latency.

   Apply the data checks of :need:`S_IN_SWEEP` and :need:`S_OUT_SWEEP`.
   For each verified frame, count the microframes from the OUT transaction
   to the IN transaction. Compute the mean over all returned frames in
   each 10 ms window. Multiply by the sample rate divided by 8000 to get
   the delay in audio frames. This excludes changes in token position.
   A round trip measures the combined delay, not each FIFO separately.

   Pass criteria: for all 128 gaps, the mean over the 10 ms that starts
   5 ms after service resumes must be within N frames of both the mean in
   the 10 ms before the gap and the mean in the 10 ms before the first gap.

   The sweeps show that the FIFO levels change between gaps: the silence of
   one OUT gap differs from the omitted frames by up to 24 frames at 48 kHz.
   This test is thus expected to fail with the current ``lib_xua``.

MIDI tests
==========

These tests use the device build with MIDI through the serial port
(``2AMi8o8mxxxxx`` with the digital return). Two MIDI cables connect the MIDI
output of each board to the MIDI input of the other. The MIDI traffic starts
before the first stream and stops after the last one:

* The host sends one USB MIDI event in a MIDI OUT packet each 9 microframes.
  The host board receives the three bytes of each event on its MIDI input.
* The host board sends a message of three bytes on its MIDI output each
  990 µs, which is 97 % of the capacity of the serial connection. The host
  sends a MIDI IN token each 11 microframes, and again in each microframe
  while the device answers NAK. The device thus has one or two events for
  each first token.
* The host sends each MIDI OUT packet and each first MIDI IN token at a
  position from 5 µs to 90 µs after the start of the microframe. The position
  changes by 7 µs for each OUT packet and by 11 µs for each IN token. The
  MIDI transactions are thus before, between and after the audio
  transactions.

The tests from :need:`S_MIDI_OUT_FLOW` change this traffic with a MIDI plan
(``shared/uac2/midi_link.h``). ``tests/uac2/midi.py`` has the conversion
between serial MIDI and USB MIDI events of USB MIDI 1.0, table 4-1. The
checks use this conversion, and it makes the tables of the host application.

MIDI criteria, for each test in this section: the host board gets the bytes
of each event that the host sent, one time and in sequence. The host gets
one event for each message that the host board sent, one time and in
sequence, after not more than 8 events from the start of the two boards. The
trace checker finds the same two sequences in the MIDI transactions, with
alternate DATA0 and DATA1 packets and no IN packet longer than 512 bytes.

.. test-spec:: MIDI in a loopback stream
   :id: S_MIDI_LOOPBACK
   :status: implemented
   :tags: streaming, midi
   :specifies: R_MIDI, R_STREAM, R_FEEDBACK

   The stream of :need:`S_LOOPBACK`, with the host scheduler.

   Pass criteria: the common criteria and the MIDI criteria.

.. test-spec:: MIDI with token positions
   :id: S_MIDI_TIMING
   :status: implemented
   :tags: timing, midi
   :specifies: R_MIDI, R_TIMING

   One stream of 1 s with each of the schedules of :need:`S_EXTREME`,
   :need:`S_MOVE`, :need:`S_RANDOM` and :need:`S_POSITION`. The audio
   transactions and the MIDI transactions both move in the microframe.

   Pass criteria: the common criteria and the MIDI criteria.

.. test-spec:: MIDI through restarts and sample rate changes
   :id: S_MIDI_RESTART
   :status: implemented
   :tags: restart, midi
   :specifies: R_MIDI, R_RESTART

   The streams of :need:`S_RESTART`. The MIDI traffic continues while the
   host stops a stream, changes the sample rate and starts the next stream.

   Pass criteria: the common criteria and the MIDI criteria.

.. test-spec:: MIDI with missed audio transactions
   :id: S_MIDI_GAPS
   :status: implemented
   :tags: recovery, midi
   :specifies: R_MIDI, R_IN_GAP, R_OUT_GAP
   :rate: 48000, 192000

   One stream of 1 s with fixed token positions and 64 missed IN
   transactions, 64 missed OUT transactions, or 64 missed IN transactions
   with 16 missed OUT transactions inside them.

   Pass criteria: those of :need:`S_IN_GAP`, :need:`S_OUT_GAP` and
   :need:`S_BOTH_GAPS`, and the MIDI criteria.

.. test-spec:: MIDI with independent interfaces
   :id: S_MIDI_SPLIT
   :status: implemented
   :tags: streaming, midi
   :specifies: R_MIDI, R_START, R_STOP
   :rate: 48000, 192000

   Two streams of 1 s in which the host sets and clears the two audio
   interfaces at different times, as in :need:`S_SPLIT`: capture first,
   playback first, and capture then playback.

   Pass criteria: those of :need:`S_SPLIT` and the MIDI criteria.

.. test-spec:: MIDI with volume and mute requests
   :id: S_MIDI_VOLUME
   :status: implemented
   :tags: streaming, control, midi
   :specifies: R_MIDI, R_VOLUME
   :rate: 48000

   The first sequence of :need:`S_VOLUME`: control, bulk and isochronous
   transfers at the same time.

   Pass criteria: those of :need:`S_VOLUME` and the MIDI criteria.

.. test-spec:: MIDI OUT flow control
   :id: S_MIDI_OUT_FLOW
   :status: implemented
   :tags: streaming, restart, midi
   :specifies: R_MIDI, R_STREAM, R_RESTART
   :rate: 48000, 192000

   The host sends MIDI OUT packets of 128 events (512 bytes) or of 37 events
   with no time between them. This is more than the serial output of the
   device can take, and the device must answer NAK. There is one loopback
   stream of 2 s for each size, and one session of seven streams of 1 s at
   different sample rates with packets of 128 events. After the last stream
   the host waits until the device has sent its bytes.

   Pass criteria: the common criteria and the MIDI criteria. The host board
   gets each byte of each event that the device accepted, one time and in
   sequence.

.. test-spec:: Each type of MIDI message
   :id: S_MIDI_MESSAGES
   :status: implemented
   :tags: streaming, restart, midi
   :specifies: R_MIDI, R_STREAM
   :rate: 48000, 192000

   The serial input of the device gets a table of 95 bytes again and again:
   each channel message, running status, system common messages, real-time
   bytes between and in other messages, and system exclusive messages of 2
   to 8 bytes. The host sends the 46 USB MIDI events of this table to the
   device, one or five in a packet, and in one session of seven streams 128
   in a packet with no time between the packets.

   Pass criteria: the common criteria. The host gets the 46 events of the
   table in sequence for each table that the host board sent. The host
   board gets the serial bytes of each event that the device accepted, in
   sequence.

.. test-spec:: One MIDI event for each serial byte
   :id: S_MIDI_DENSE
   :status: implemented
   :tags: streaming, restart, timing, midi
   :specifies: R_MIDI, R_STREAM, R_TIMING, R_RESTART
   :rate: 48000, 192000

   The serial input of the device gets the status byte of channel pressure
   and then only data bytes, one each 330 µs. With running status each byte
   is one event: 3030 events in each second. The host sends a MIDI IN token
   each 3 microframes. There is one loopback stream of 2 s, one stream of
   1 s with each of the schedules of :need:`S_EXTREME` and :need:`S_RANDOM`,
   and one session with the streams of :need:`S_RESTART`.

   Pass criteria: the common criteria and the MIDI criteria, with one event
   for each data byte.

.. test-spec:: No MIDI IN tokens for a time
   :id: S_MIDI_IN_HOLD
   :status: implemented
   :tags: streaming, recovery, midi
   :specifies: R_MIDI, R_STREAM
   :rate: 48000, 192000

   One loopback stream of 2 s. From 500 ms after the start of the MIDI
   traffic the host sends no MIDI IN token for 20 ms, 100 ms or 1 s, while
   the serial input of the device continues. In one more case the time is
   300 ms and the host sends MIDI OUT packets of 128 events with no time
   between them.

   The device has no flow control on its serial input, so it cannot keep
   all events of that time.

   Pass criteria: the common criteria. Each event from the device is an
   event of the sequence and is later in the sequence than the event before
   it. Events are absent at one position at most, and not more of them than
   the serial input had in the time without tokens. The host board gets each
   byte of each event that the host sent.

Optional random sessions
========================

.. test-spec:: Sessions with random parameters
   :id: S_RANDOM_SESSION
   :status: optional
   :tags: streaming, restart, recovery, timing, format

   Use ``--random-sessions N`` to run N sessions, and ``--random-seed`` to
   select the seed of the first one. A session takes these from its seed:
   the device build, one to six streams with their sample rates and stream
   formats, the stream length, the token schedule, and one omission, two
   omissions or independent interfaces.

   Pass criteria: those of the specifications that have the same streams.

   These sessions are for extended runs. A PR run must not use them. Make a
   directed test for each failure.

Test bench qualification
========================

These tests give the trace checker a constructed input with a known fault.
They do not use hardware.

.. test-spec:: Checker measures round-trip delay and detects drift
   :id: S_CHK_LATENCY
   :status: implemented
   :tags: test-bench, latency
   :specifies: R_CHECKER

   Match frames across a counter wrap and a packet boundary. Exclude
   silence. Vary token position and check both measurements. Reject a
   repeated frame, a change greater than the limit at one gap and a
   cumulative change greater than the limit across a sweep.

.. test-spec:: Checker finds a transaction in an incorrect microframe
   :id: S_CHK_SCHED
   :status: implemented
   :tags: test-bench
   :specifies: R_CHECKER

   For each of the three sweeps, give the schedule check each service
   interval of the stream. The check must accept each transaction that the
   host sends and must reject a transaction in each omitted interval. The
   number of omitted transactions must be 8256.

.. test-spec:: Checker limits the permitted discontinuity
   :id: S_CHK_BOUND
   :status: implemented
   :tags: test-bench
   :specifies: R_CHECKER

   The checker must reject a frame step without recovery mode, a repeated
   frame after an IN gap, a frame step after an OUT gap, silence that is
   later than 5 ms after the gap, silence that is more than the limit, and
   silence or a frame step during a feedback sweep. For capture overflow,
   check the three permitted sequences across a counter wrap. Reject a
   replaced packet, a step within a packet, loss at the wrong boundary,
   an incorrect skip before a second loss and a long gap with no loss.

.. test-spec:: Checker requires each playback frame to return
   :id: S_CHK_END
   :status: implemented
   :tags: test-bench
   :specifies: R_CHECKER

   After the last playback frame the checker must accept silent frames
   only. It must fail a stream in which the last frames do not return.

.. test-spec:: Checker finds a discontinuity in a tone
   :id: S_CHK_TONE
   :status: implemented
   :tags: test-bench, analogue
   :specifies: R_CHECKER

   The tone check of :need:`S_SOLO` must accept a continuous tone at three
   sample rates. It must reject a tone with 2 ms of silence, a tone with an
   incorrect frequency, two exchanged channels, a level that falls to less
   than half, and a level that is too low. It must measure only the range
   of the stream in which capture is active.

   The test also records the limit of the check: it does not find a loss of
   a whole number of periods of the two tones.

.. test-spec:: Checker reads each stream format
   :id: S_CHK_FORMAT
   :status: implemented
   :tags: test-bench, format
   :specifies: R_CHECKER

   For each subslot size, the checker must accept the test signal in each
   direction, across a wrap of the 12-bit frame counter. It must reject one
   incorrect bit in the last byte of a sample, a packet with a different
   subslot size, and the 24-bit signal in a stream that has 16-bit samples.
   It must fail a trace in which a SET_INTERFACE request selects a
   different alternate setting from that of the test.

.. test-spec:: Checker reads the MIDI sequences
   :id: S_CHK_MIDI
   :status: implemented
   :tags: test-bench, midi
   :specifies: R_CHECKER

   The checker must accept the two MIDI sequences with an OUT packet that
   the device answered with NAK and sent again, and with one event before
   the sequence of the device. It must reject an event two times, a missing
   event, one incorrect byte, two data packets with the same data PID, an IN
   packet that is not a whole number of events, an IN packet of more than
   512 bytes, nine events before the sequence, and a session with no event
   in one direction.

   With a number of events that can be absent, the checker must accept that
   number at one position. It must reject one more, a second position, and
   an event that is earlier in the sequence. It must accept packets of
   many events and the table of :need:`S_MIDI_MESSAGES`, and reject a
   different event in the table.

.. test-spec:: MIDI conversion of the test bench
   :id: S_CHK_MIDI_TABLE
   :status: implemented
   :tags: test-bench, midi
   :specifies: R_CHECKER

   The conversion of ``tests/uac2/midi.py`` must give the events of USB MIDI
   1.0 for examples of each code index number, and the same bytes again
   from these events when the serial bytes have no running status and no
   real-time byte in a message. ``shared/uac2/midi_tables.h`` must be the
   file that the conversion makes.

.. test-spec:: Report records each gap
   :id: S_CHK_DIAG
   :status: implemented
   :tags: test-bench
   :specifies: R_REPORT

   The sweep diagnostics must record silent frames and their microframes
   for an OUT gap, forward and backward frame steps for an IN gap, and the
   feedback values around a feedback gap. For the capture overflow test,
   record the offset of the first IN token after each gap and the expected
   and actual first frame numbers. Continue with the gaps after an error.

***********
Not covered
***********

This plan does not test:

* full-speed operation and USB Audio Class 1.0;
* high-bandwidth isochronous endpoints (more than one transaction for each
  microframe);
* channel counts other than eight and two, and other device
  configurations. With an even number of channels a packet always has an
  even number of samples, thus the tests do not send or receive a packed
  24-bit packet with an odd number of samples;
* 32-bit samples, DSD and DSD over PCM (a simulator test in ``lib_xua``
  checks the order of the DSD bits);
* the mixer with ``XUA_LOW_POWER_NON_STREAMING`` set, mix levels, and
  mixes other than mix 1;
* timed schedules, gaps and independent interfaces in a stream format
  other than 24-bit samples in four-byte subslots;
* implicit feedback and synchronous mode;
* analogue performance and channel mapping at the connectors;
* suspend, resume, reset and disconnection during a stream;
* a token that arrives while the device changes the buffer of an endpoint.
  The sweeps do not put a token at this instant on purpose.

************************
Requirement traceability
************************

.. needtable::
   :types: req
   :columns: id, title, status, specifies_back as "Specified by"
   :sort: lineno
   :colwidths: 22, 33, 15, 30
   :style: table

*************************
Test specification status
*************************

.. needtable::
   :types: test-spec
   :columns: id, title, status, verifies_back as "Automated tests"
   :sort: lineno
   :colwidths: 22, 33, 15, 30
   :style: table

*****************************
Test specification parameters
*****************************

The specifications that select sample rates. Each other specification runs
at all six rates, if its test has a rate.

.. needtable::
   :types: test-spec
   :filter: rate
   :columns: id, title, rate
   :sort: lineno
   :colwidths: 22, 48, 30
   :style: table
