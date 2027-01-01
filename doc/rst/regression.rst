#################
Regression runner
#################

The **controller** has the Git repositories. The **test PC** has the two
XK-AUDIO-316-MC boards and the Beagle USB 480. They can be the same
computer. Run ``scripts/regression.py`` on the controller in the root of
``sw_usb_exerciser``.

**********************
Run a configured bench
**********************

Replace ``lab`` with your bench name. To test the latest ``lib_xua``
development branch, fetch it on the controller::

    . .venv/bin/activate
    git -C ../lib_xua fetch origin develop
    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop

The runner prints the source commits and the job directory. It builds
two host applications and four device images. It then runs the tests
in series on the selected boards. Open
the **Run report** link at the end to see the results.

For one short test, add a pytest selection after ``--``::

    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop -- \
        -k test_loopback --rate 48000

*******************
Set up a test bench
*******************

Controller
==========

Install Git and Python 3.12. For a new workspace, clone the three
repositories into the same parent directory. Use full clones so the
device build can use the commit in ``tests/uac2/suite.yml``::

    git clone -b develop https://github.com/xross/sw_usb_exerciser.git
    git clone https://github.com/xmos/sw_usb_audio.git
    git clone https://github.com/xmos/lib_xua.git
    cd sw_usb_exerciser
    python3.12 -m venv .venv
    . .venv/bin/activate
    python -m pip install -r tests/requirements.txt
    cp benches/example.yml benches/lab.yml

Only PyYAML is necessary on the controller to run the script. The other
packages let you list tests and run the checker tests locally.

For a remote bench, set up an SSH host name such as ``test-computer``.
Check that SSH works without a password prompt::

    ssh -o BatchMode=yes test-computer true

Test PC software and connections
================================

Connect the host's ``USB DEVICE`` port through the Beagle to the device's
``USB DEVICE`` port. Supply 5 V on VBUS externally. Connect both debug
adapters and the Beagle analysis port to the test PC. Set the device's
DAC I2S/TDM jumpers to I2S (2–3). For the full suite, connect line
outputs 0 and 1 of each board to line inputs 0 and 1 of the other.

Install Bash, Git, CMake, Python 3.12 and XMOS XTC Tools 15.3.1. The test PC
needs access to GitHub for build dependencies. Identify the XTAG serial
number of each board. On macOS, run these commands on the test PC::

    source /Applications/XMOS_XTC_15.3.1/SetEnv.sh
    xcc --version
    xrun -l

The example bench uses the adapters directly. Make sure both boards and
the analyser are available for the duration of the run.

For a remote bench, install the Python packages from the controller::

    ssh test-computer 'python3.12 -m venv ~/usb-venv'
    scp tests/requirements.txt test-computer:usb-venv/requirements.txt
    ssh test-computer '~/usb-venv/bin/python -m pip install -r ~/usb-venv/requirements.txt'

For a local bench, use the controller's virtual environment. Put its
absolute Python path in the bench file instead of ``~/usb-venv/bin/python``.

Extract the `Beagle Software API <https://www.totalphase.com/products/beagle-software-api/>`_
for the test PC architecture. On the test PC, run the supplied
``detect.py`` with the bench Python. Record the serial number. For example::

    ~/usb-venv/bin/python ~/beagle/python/detect.py

Bench file
==========

Edit ``benches/lab.yml`` on the controller. Git ignores local bench files.
Paths in the file refer to the test PC. Use absolute paths or ``~/`` for
the home directory. The following keys are required unless marked optional.

.. list-table::
   :header-rows: 1

   * - Key
     - Value
   * - ``ssh``
     - SSH host name. Omit this key for local execution.
   * - ``python``
     - Python executable in the test PC's virtual environment.
   * - ``xtc``
     - Path to ``SetEnv.sh`` for the version pinned to both boards.
   * - ``path``
     - Optional prefix for ``PATH``, for example ``/opt/homebrew/bin``.
       Use absolute paths.
   * - ``jobs``
     - Number of parallel build jobs. Use a positive integer.
   * - ``host_adapter``, ``device_adapter``
     - Two different XTAG serial numbers from ``xrun -l``, in quotes.
       The host runs the exerciser. The device runs the reference design.
   * - ``beagle``
     - Quoted ten-digit serial number, for example ``"1234-567890"``.
   * - ``beagle_api``
     - Directory containing ``beagle_py.py`` and the native library.
   * - ``report_dir``
     - Writable directory for run and session reports.
   * - ``report_url``
     - Optional base URL for that directory. Omit it to print a file path.
       This setting does not start a web server.

Check the revisions, then check the builds. Neither command uses a board::

    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop --dry-run
    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop --build-only

Then run the short loopback test above. Each invocation starts a new
build unless you use ``--dry-run`` or request help.

********************
Command-line options
********************

Use ``python scripts/regression.py --suite uac2 --help`` to see the
source options and the current defaults for this suite.

.. list-table::
   :header-rows: 1

   * - Runner option
     - Effect
   * - ``--bench NAME``
     - Required. Read ``benches/NAME.yml``. You can also give a path
       ending in ``.yml``.
   * - ``--suite uac2``
     - Required. Select the suite in ``tests/uac2/suite.yml``.
   * - ``--lib-xua REF``
     - Select the commit in ``../lib_xua``. Default: ``HEAD``.
   * - ``--sw-usb-audio REF``
     - Select the commit in ``../sw_usb_audio``. Default: the suite's
       pinned commit, currently ``f5bd9dbc``.
   * - ``--dry-run``
     - Read the bench file and resolve the three source commits locally.
       Does not contact the bench, build firmware or check pytest arguments.
   * - ``--build-only``
     - Build all images and print the resolved dependency revisions.
       Does not use the boards, run pytest or publish a test report.
   * - ``-h``, ``--help``
     - Show help. Include ``--suite`` to show suite-specific options.
   * - ``--``
     - Pass the remaining arguments to pytest on the test PC.

``REF`` can be a commit ID, tag, branch or remote-tracking branch in
the corresponding controller checkout. The runner does not fetch these
repositories. ``develop`` is the local branch. ``origin/develop`` is the
last fetched branch from ``origin``. The exerciser and suite manifest
come from the exerciser's committed ``HEAD``. Uncommitted edits in all
three repositories are excluded from the staged trees.

************
Select tests
************

To see which cases a selection will run, use pytest on the controller.
This reads the working tree. Use the same commit as the runner::

    (cd tests && python -m pytest uac2 --collect-only -q)
    (cd tests && python -m pytest uac2 --collect-only -q -k test_in_gap_sweep --rate 96000)

``tests/pytest.ini`` selects the suite. Each ``testplan`` marker gives the
ID of a specification in :doc:`testplan`. Unless the specification sets
the ``rate`` field, a test with a rate parameter runs at all six rates.

Use ``-k`` to match test names and parameter IDs. Quote expressions with
spaces. ``--rate HZ`` overrides the plan for tests with a rate parameter.
Repeat it to select several rates: 44100, 48000, 88200, 96000, 176400 or
192000. It does not change fixed sequences such as ``test_restart``.
Use ``-x`` to stop on the first failure or ``--maxfail=3`` to stop after
three failures. Run hardware cases in series.

Append one of these examples after ``--`` in the runner command:

.. list-table::
   :header-rows: 1

   * - Test
     - Pytest arguments
   * - Digital loopback
     - ``-k test_loopback --rate 48000``
   * - Sustained loopback, 60 seconds at each rate
     - ``-k test_soak``
   * - Restarts and rate cycling
     - ``-k 'test_restart and not after_gap'``
   * - Token order, jitter and timing profiles
     - ``-k 'test_token_order_and_jitter or test_timing_profile'``
   * - Independent interface starts and stops
     - ``-k 'test_regression and test_independent_interfaces'``
   * - Analogue playback and capture
     - ``-k test_single_direction_audio``
   * - Mixer continuity
     - ``-k test_mixer_loop_continues``
   * - Stream formats and changes
     - ``-k test_stream_format``
   * - 32 channels with two transactions in a microframe
     - ``-k test_32_channels``
   * - Late capture and single gaps
     - ``-k 'test_late_capture or test_single_gap'``
   * - IN gap sweep at 96 kHz
     - ``-k test_in_gap_sweep --rate 96000``
   * - Capture FIFO overflow with a moving IN token
     - ``-k test_capture_overflow --rate 192000``
   * - OUT and feedback gap sweeps
     - ``-k 'test_out_gap_sweep or test_feedback_gap_sweep'``
   * - Gaps on both endpoints
     - ``-k test_in_and_out_gaps``
   * - Restart after a gap
     - ``-k test_restart_after_gap``
   * - Optional delay check after IN and OUT gaps
     - ``-k test_latency_after_recovery --latency-tolerance-frames 1``

The standard suite measures round-trip delay without a pass limit.
``--latency-tolerance-frames N`` adds a separate check at all six rates
for each direction. Use a finite, non-negative number of audio frames.
The check compares each gap with the preceding window and with the first
measurement. Audio can pass the data checks and fail this check.
One frame is an example, not a product requirement. To include these
checks with the full suite, omit ``-k``::

    python scripts/regression.py --bench lab --suite uac2 --lib-xua origin/develop -- \
        --latency-tolerance-frames 1

For the checker tests alone, use pytest locally. The runner requires at
least one hardware session::

    (cd tests && python -m pytest -q uac2/test_trace_recovery.py)

*******************
Time and disk space
*******************

The standard suite has 221 hardware sessions and 30 checker tests
(251 cases). The optional checks add 12 hardware sessions (263 cases).
Allow about 80 minutes plus build time. On the reference bench, the
210-session run took 71 minutes, including six 60-second streams. The
six capture overflow sessions took another two minutes with the same
images. The 216 session reports used 6.4 GB in total. The five
32-channel sessions took four minutes, and the report of the 60-second
session at 96 kHz used 1.6 GB.

Allow space for the builds, all archived sessions and one raw capture
at the same time. At 192 kHz the raw capture uses approximately 52 MB/s,
or 3.1 GB for 60 seconds. Check the file systems for both the test PC's
home directory and ``report_dir``.

****************
Read the results
****************

The test PC keeps the job in ``~/usb-run.XXXXXXXX``. The printed job
name identifies both the build and the run report:

* ``<job>/build-*.log`` contains the CMake and compiler output.
  The runner moves the generated ``.build_<target>`` directory into each
  device build directory so the next image gets its own XC analysis.
  ``<job>/revisions.json`` records the source and library commits.
* ``<report_dir>/test-report/<job>/index.html`` lists the cases and
  links to the session reports, JUnit XML and revisions.
* ``<report_dir>/<session>/index.html`` shows the host log, timing
  charts and packet viewer when a capture is available. Select a chart
  bar or the first failure to inspect the packets.
* **Capture log** opens ``beagle.log``. It shows the elapsed time,
  packet and byte counts, host buffer use and analyser status. The
  counts include USB headers and exclude idle timeouts. The log samples
  the buffers about once a second and at shutdown. A low sampled peak
  does not exclude a brief increase between samples.

For offline use, keep the run directory and its session directories in
the same relative locations. For a remote bench, you can instead serve
the reports on the test PC. From a checkout or the job's
``host/sw_usb_exerciser`` directory, run::

    ~/usb-venv/bin/python tests/serve_reports.py ~/usb-reports --port 8773

In another terminal on the controller, forward the port::

    ssh -N -L 127.0.0.1:8773:127.0.0.1:8773 test-computer

Open ``http://127.0.0.1:8773/``. The read-only catalogue binds to the
loopback interface. It lists completed sessions, filters by result or
text and serves a ZIP of each report.

Build the report by requirement
===============================

The runner creates the run report without ``xmosdoc``. To include the
results in :doc:`test_results`, copy ``pytest_result.xml`` and
``pytest_result.inc`` from the run report directory into ``tests/`` in
the matching checkout. A direct pytest run as described in :doc:`manual`
can also produce these files.

From the repository root, in the active virtual environment, run::

    python -m pip install git+ssh://git@github.com/xmos/xmosdoc@feature/sphinx-needs
    xmosdoc html

Open ``doc/_build/html/index.html``. The report links each result to its
test specification and requirement. Session reports contain the full
capture and are stored separately. To publish the guide and results in
the catalogue, copy the contents of ``doc/_build/html/`` into
``<report_dir>/test-report/``. Keep the job directories in that directory.

***************
Troubleshooting
***************

**Wrong commit or unknown revision**
    Run ``--dry-run``. Check the sibling directory names, Git remotes
    and the printed commits. Fetch the requested revision in its own
    repository. Commit changes before you test them.

**Build fails or waits**
    Read the first error in the corresponding ``build-*.log``. Check
    the printed XTC Tools version, the test PC's non-interactive path,
    GitHub access and available disk space. Retry with ``--build-only``.

**Cannot start a board**
    Run ``xrun -l`` on the test PC. Compare the serial numbers with the
    bench file. Check both debug connections and close other applications
    that use these boards.

**No capture or incomplete capture**
    Check the Beagle serial number, API path and analysis cable. Close
    other applications that use the analyser. Check the target port
    direction, external VBUS and free disk space. Keep the test PC awake.
    On macOS the runner uses ``caffeinate -is`` for the duration of
    pytest. For a manual run, prefix the pytest command with
    ``caffeinate -is`` on the test Mac. Use ``pmset -g log`` to compare
    sleep times with the end of an incomplete trace.
    Inspect the session error and host log before repeating one case.
    If the reader stalls, compare the last capture log entry with the
    expected duration. A full USB 480 hardware buffer stops real-time
    capture. The runner fails the test on this status, packet truncation
    or an unexpected end of capture, even if the host reports a pass.

**No tests, skipped tests or incomplete regression**
    Preview the selection with ``--collect-only`` locally. Check the
    pytest output and each session result. A test run returns a non-zero
    status for a pytest failure, any skipped case, a failed session or no
    hardware sessions. A test omitted by the selection is not a skip.

**Report URL does not open**
    Check the server root, port and SSH tunnel. Use the job-specific
    ``index.html`` on the test PC if there is no server. If the build or
    board setup failed before pytest wrote XML, check the job directory
    and terminal output instead.
