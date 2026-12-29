######################
USB exerciser backlog
######################

When the procedure and pass criteria for a test are agreed, add it to the
`test plan <doc/rst/testplan.rst>`_ with status ``planned``.

USB Audio Class 2
*****************

* **Capture overflow with a completion in flight.** Pause IN polling while
  playback continues. Vary the time of the next IN token around FIFO
  overflow. Use the Beagle capture and the sample ramp to check which
  packet the device sends first and which packets follow it. Check for a
  second loss of audio, unexpected silence, repeated frames and frames in
  the wrong order. Establish how to confirm that the device had a pending
  completion when the FIFO overflowed.
* **Extended soak.** Add an optional 30-minute run at each of the six
  sample rates. Check audio integrity and analyser capture completeness.
* **Latency after recovery.** Measure how long it takes for the FIFO to
  return to its initial latency. Compare successive gaps with the original
  baseline to detect drift. Agree limits before making this a pass criterion.
* **High channel counts.** Exercise 10-channel I²S at 192 kHz and
  32-channel TDM at 96 kHz with an eight-bus mixer. Check USB round-trip
  latency, mixer monitoring latency and the audio clocks at the pins.

Bench and automation
********************

* **Intermittent XTAG connection failures.** Check when each session
  releases its adapter. Record the connection and release times when the
  next session reports that the device is in use.
* **Jenkins.** Set up a mirror and a regression job. Run the checks that
  need no hardware separately from bench tests. Archive the revisions,
  test results and capture reports.
