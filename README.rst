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
timing and audio samples in the Beagle capture.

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

The MIDI suite
==============

``--suite midi`` uses the same bench. ``app_xuh_midi`` does a list of steps
on the two bulk endpoints of the MIDIStreaming interface: OUT packets with
given bytes, IN packets, control requests, and a sequence of events that
the device must return. The host makes no verdict. Each test compares the
results of the host and the bulk transactions in the Beagle capture with
the behaviour that it expects.

The suite builds six device images. ``serial`` is the configuration with
MIDI through the serial port. ``loop`` returns each event to the host in
the MIDI task (``MIDI_LOOPBACK``), so the bench needs no MIDI cable.
``loop_fs`` is the same at full speed::

    python scripts/regression.py --bench lab --suite midi --lib-xua origin/develop

``serial_fs``, ``uac1`` and ``uac1_sync`` have MIDI through the serial port
at full speed: USB Audio Class 2.0 at full speed, and USB Audio Class 1.0 in
its asynchronous and synchronous modes. The tests of
``tests/midi/test_full_speed.py`` use these images and ``serial`` with the
``traffic`` step of the host: MIDI events on the bulk endpoints and serial
MIDI bytes to the device at the same time. For these tests, two MIDI cables
must connect the MIDI output of each board to the MIDI input of the other.

``lib_xuh`` has no isochronous transfers at full speed. The full-speed tests
thus have no audio streams. They check the descriptors, and the MIDI traffic
while the host sets and clears the audio streaming interfaces.

For an investigation, ``--midi-steps`` runs a list of steps and prints the
results::

    python scripts/regression.py --bench lab --suite midi -- -s -k test_probe \
        --midi-build loop --midi-steps "out:09903c40 drain out: out:09903d40 drain"

Documentation
*************

* `Runner guide <doc/rst/regression.rst>`__: set up a bench, select tests,
  estimate run time and disk space, read reports and troubleshoot failures.
* `Test bench <doc/rst/testbench.rst>`_: follow the signal paths and see
  how the host and the trace checker verify the audio.
* `Manual builds and sessions <doc/rst/manual.rst>`_: reuse images, program
  a custom stream, inject faults or check a saved capture.
* `Test plan <doc/rst/testplan.rst>`_: requirements, stimuli and pass criteria.
* `Backlog <TODO.rst>`_: proposed tests and bench improvements.

Adding a device class
*********************

Keep the host protocol and endpoint API in
`lib_xuh <https://github.com/xross/lib_xuh>`_. The periodic service, gap
and jitter functions in ``shared/exerciser`` do not depend on audio.
Put device class code in ``shared/<suite>`` and board entry points in
``app_*``. The two UAC2 applications use the same sources.

``tests/common`` supplies the Pyxrun session, Beagle capture, high-speed
USB decoding and report archive. Add ``tests/<suite>/suite.yml`` to
specify the device repositories, application, build target, image flags
and environment variable prefixes. Add ``plugin.py`` for pytest options
and fixtures, and the tests, payload checks and report template in the
same package. The runner discovers the suite from the manifest. The
UAC2 package shows how to provide the host arguments and completion
message, check the trace and publish the results.
