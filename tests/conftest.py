"""Test plan parameters and the test bench fixture."""
import os
from pathlib import Path

import pytest
import yaml

import uac2_session

pytest_plugins = ["testplan.pytest_plugin"]

# settings.yml declares the sample rates for the documentation build. Read
# them here so that the test plan and the tests use the same values.
SETTINGS = Path(__file__).resolve().parents[1] / "settings.yml"
RATES = yaml.safe_load(SETTINGS.read_text())["documentation"]["testplan_parameters"]["rate"]["schema"]["items"]["enum"]


def pytest_addoption(parser):
    parser.addoption("--rate", action="append", type=int, choices=RATES, metavar="HZ",
                     help="Run only this sample rate, not those in the test plan. Repeat for more.")


def pytest_generate_tests(metafunc):
    if "rate" not in metafunc.fixturenames:
        return
    from testplan.pytest_plugin import spec_values  # After pytest loads the plugin.

    rates = metafunc.config.getoption("rate") or [int(r) for r in spec_values(metafunc, "rate") or RATES]
    metafunc.parametrize("rate", rates)


def pytest_collection_modifyitems(config, items):
    from testplan.pytest_plugin import deselect_outside_testplan

    # A test specification named by pytest.param() is known only after parametrisation.
    deselect_outside_testplan(config, items, ignore={"rate"} if config.getoption("rate") else ())


@pytest.fixture
def uac2(tmp_path):
    """Run one loopback session on the test bench, with an independent Beagle check."""
    missing = [name for name in uac2_session.BENCH if not os.getenv(name)]
    if missing:
        pytest.skip("No test bench: set " + ", ".join(missing))

    def run(rates, seconds=2, **schedule):
        uac2_session.run(tmp_path, "loopback", rates, seconds, keep_trace=False, **schedule)

    return run


@pytest.fixture
def analogue(tmp_path):
    """Run one session with the analogue host application and the analogue connections."""
    missing = [name for name in uac2_session.ANALOGUE if not os.getenv(name)]
    if missing:
        pytest.skip("No analogue test bench: set " + ", ".join(missing))

    def run(rates, seconds=2, **schedule):
        uac2_session.run(tmp_path, "analogue", rates, seconds, keep_trace=False, **schedule)

    return run


def pytest_sessionfinish(session):
    # The test report includes this file next to the JUnit results.
    xml = session.config.getoption("xmlpath")
    if xml and not hasattr(session.config, "workerinput"):
        Path(xml).with_suffix(".inc").write_text(
            uac2_session.evidence(uac2_session.history, os.getenv("XUH_REPORT_URL")))
