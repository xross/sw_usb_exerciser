"""The test bench fixture and the options of the MIDI suite."""
import os

import pytest

from midi import session as midi_session


def pytest_addoption(parser):
    parser.addoption("--midi-steps", metavar="STEPS",
                     help="Also run these steps of the host, separated by spaces, and print the results.")
    parser.addoption("--midi-build", default="loop", choices=sorted(midi_session.BUILDS),
                     help="The device build for --midi-steps.")


def pytest_collection_modifyitems(config, items):
    if not config.getoption("midi_steps"):
        optional = [item for item in items if "midi_steps" in item.fixturenames]
        config.hook.pytest_deselected(items=optional)
        items[:] = [item for item in items if item not in optional]


@pytest.fixture
def midi_steps(pytestconfig):
    return pytestconfig.getoption("midi_build"), pytestconfig.getoption("midi_steps").split()


@pytest.fixture
def midi(tmp_path):
    """Run one list of steps on the test bench with the named device build."""
    def run(build, steps, verdict=None, **options):
        missing = [name for name in midi_session.bench(build) if not os.getenv(name)]
        if missing:
            pytest.skip("No test bench: set " + ", ".join(missing))
        return midi_session.run(tmp_path, build, steps, verdict, **options)

    return run
