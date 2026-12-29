"""Load a device and run one bounded host application with optional capture."""
import os


def run_pair(directory, host_image, device_image, arguments, marker, timeout, check):
    import Pyxrun  # Only hardware runs require an active XTC environment.

    host = os.environ["XUH_HOST_ADAPTER"]
    device = os.environ["XUH_DEVICE_ADAPTER"]
    assert host and device and host != device
    assert host_image.is_file() and device_image.is_file()

    def run_host():
        return Pyxrun.run(host_image, adapter_id=host, timeout=timeout, appargs=arguments,
                          log_path=directory / "host.log", until=marker)

    with Pyxrun.Session(device_image, device, timeout=timeout):
        if "BEAGLE_SERIAL" not in os.environ:
            assert run_host(), "Host did not report PASS"
            return
        from .beagle_capture import capture

        trace = directory / "beagle.tsv"
        print(f"Beagle trace: {trace}")
        serial = int(os.environ["BEAGLE_SERIAL"].replace("-", ""))
        passed = capture(serial, trace, run_host)
    check(trace)
    assert passed, "Host did not report PASS"
