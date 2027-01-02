"""Test plan parameters and the test bench fixture."""
import math
import os
from pathlib import Path

import pytest
import yaml

from uac2 import session as uac2_session

# settings.yml declares the sample rates for the documentation build. Read
# them here so that the test plan and the tests use the same values.
SETTINGS = Path(__file__).resolve().parents[2] / "settings.yml"
RATES = yaml.safe_load(SETTINGS.read_text())["documentation"]["testplan_parameters"]["rate"]["schema"]["items"]["enum"]


def pytest_addoption(parser):
    parser.addoption("--rate", action="append", type=int, choices=RATES, metavar="HZ",
                     help="Run only this sample rate, not those in the test plan. Repeat for more.")
    parser.addoption("--latency-tolerance-frames", type=float, metavar="FRAMES",
                     help="Also check round-trip delay after each IN and OUT gap against this tolerance.")
    parser.addoption("--random-sessions", type=int, default=0, metavar="N",
                     help="Also run N sessions with random builds, rates, formats, schedules and omissions.")
    parser.addoption("--random-seed", type=int, default=1, metavar="SEED",
                     help="Seed of the first random session. Session K uses SEED + K.")


def pytest_generate_tests(metafunc):
    if "random_seed" in metafunc.fixturenames:
        first, count = metafunc.config.getoption("random_seed"), metafunc.config.getoption("random_sessions")
        metafunc.parametrize("random_seed", range(first, first + max(count, 1)))
    if "rate" not in metafunc.fixturenames:
        return
    from testplan.pytest_plugin import spec_values  # After pytest loads the plugin.

    rates = metafunc.config.getoption("rate") or [int(r) for r in spec_values(metafunc, "rate") or RATES]
    metafunc.parametrize("rate", rates)


def pytest_collection_modifyitems(config, items):
    from testplan.pytest_plugin import deselect_outside_testplan

    # A test specification named by pytest.param() is known only after parametrisation.
    deselect_outside_testplan(config, items, ignore={"rate"} if config.getoption("rate") else ())
    tolerance = config.getoption("latency_tolerance_frames")
    if not config.getoption("random_sessions"):
        optional = [item for item in items if "random_seed" in item.fixturenames]
        config.hook.pytest_deselected(items=optional)
        items[:] = [item for item in items if item not in optional]
    if tolerance is None:
        optional = [item for item in items if "latency_limit" in item.fixturenames]
        config.hook.pytest_deselected(items=optional)
        items[:] = [item for item in items if item not in optional]
    elif not math.isfinite(tolerance) or tolerance < 0:
        raise pytest.UsageError("Select a finite, non-negative latency tolerance")


@pytest.fixture
def latency_limit(pytestconfig):
    return pytestconfig.getoption("latency_tolerance_frames")


def session(tmp_path, mode, build, bench):
    missing = [name for name in uac2_session.bench(build) if not os.getenv(name)]
    if missing:
        pytest.skip(f"No {bench}: set " + ", ".join(missing))

    def run(rates, seconds=2, **schedule):
        uac2_session.run(tmp_path, mode, rates, seconds, keep_trace=False, build=build, **schedule)

    return run


@pytest.fixture
def uac2(tmp_path):
    """Run one loopback session on the test bench, with an independent Beagle check."""
    return session(tmp_path, "loopback", "reference", "test bench")


@pytest.fixture
def analogue(tmp_path):
    """Run one session with the analogue host application and the analogue connections."""
    return session(tmp_path, "analogue", "analogue", "analogue test bench")


@pytest.fixture
def mixer(tmp_path):
    """Run one session with the analogue host application and the device build with the mixer."""
    run = session(tmp_path, "analogue", "mixer", "analogue test bench with the mixer build")
    return lambda rates, seconds=2, **schedule: run(rates, seconds, mixer=True, **schedule)


@pytest.fixture
def uac2_formats(tmp_path):
    """Run one loopback session with the device build that has three stream formats."""
    return session(tmp_path, "loopback", "formats", "device build with stream formats")


@pytest.fixture
def uac2_stereo(tmp_path):
    """Run one loopback session with the device build that has two channels and three stream formats."""
    run = session(tmp_path, "loopback", "stereo", "device build with two channels")
    return lambda rates, seconds=2, **schedule: run(rates, seconds, channels=2, **schedule)


@pytest.fixture
def uac2_odd(tmp_path):
    """Run one loopback session with a device build that has one channel or three channels."""
    def run(channels, rates, seconds=2, **schedule):
        build = {1: "mono", 3: "three"}[channels]
        session(tmp_path, "loopback", build, f"device build with {channels} channels")(
            rates, seconds, channels=channels, **schedule)

    return run


@pytest.fixture
def uac2_midi(tmp_path):
    """Run one loopback session with MIDI traffic in the two directions.

    The device build has MIDI through its serial port, and two MIDI cables
    connect the boards.
    """
    run = session(tmp_path, "loopback", "midi", "device build with MIDI")
    return lambda rates, seconds=2, midi=True, **schedule: run(rates, seconds, midi=midi, **schedule)


@pytest.fixture
def uac2_build(tmp_path):
    """Run one loopback session with the named device build."""
    def run(build, channels, rates, seconds=2, **schedule):
        session(tmp_path, "loopback", build, f"device build {build}")(rates, seconds, channels=channels, **schedule)

    return run


def pytest_sessionfinish(session):
    # The test report includes this file next to the JUnit results.
    xml = session.config.getoption("xmlpath")
    if xml and not hasattr(session.config, "workerinput"):
        Path(xml).with_suffix(".inc").write_text(
            uac2_session.evidence(uac2_session.history, os.getenv("XUH_REPORT_URL")))
