"""Load the selected suite before pytest parses its command-line options."""
import os

suite = os.getenv("EXERCISER_SUITE", "uac2")
pytest_plugins = ["testplan.pytest_plugin", f"{suite}.plugin"]
