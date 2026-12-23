"""Capture USB 2.0 traffic while a bounded host test runs."""
from multiprocessing import get_context


def capture(serial, path, run_host):
    # A native read can block after the target disconnects, even with
    # bg_timeout set. Keep the reader separate from Pyxrun and its cleanup.
    ctx = get_context("spawn")
    parent, child = ctx.Pipe()
    reader = ctx.Process(target=_record, args=(serial, path, child))
    reader.start()
    child.close()
    try:
        if not parent.poll(10):
            raise TimeoutError("Beagle did not start")
        try:
            parent.recv()
        except EOFError as exc:
            raise RuntimeError("Beagle setup failed") from exc
        passed = run_host()
        parent.send("stop")
        reader.join(3)
        if reader.is_alive():
            raise TimeoutError(f"Beagle did not stop; partial trace: {path}")
        if reader.exitcode:
            raise RuntimeError(f"Beagle capture failed; partial trace: {path}")
        return passed
    finally:
        parent.close()
        if reader.is_alive():
            reader.kill()
        reader.join()


def _record(serial, path, control):
    import beagle_py as bg

    def checked(fn, *args):
        result = fn(*args)
        if result < 0:
            raise RuntimeError(f"{fn.__name__}: {bg.bg_status_string(result)}")
        return result

    _, ports, ids = bg.bg_find_devices_ext(16, 16)
    if serial not in ids:
        raise RuntimeError(f"Beagle {serial} not found")
    port = ports[ids.index(serial)]
    if port & bg.BG_PORT_NOT_FREE:
        raise RuntimeError(f"Beagle {serial} is busy")
    handle = checked(bg.bg_open, port)
    try:
        if bg.bg_unique_id(handle) != serial or bg.bg_samplerate(handle, 0) != 60000:
            raise RuntimeError("Expected the selected Beagle with a 60 MHz clock")
        checked(bg.bg_timeout, handle, 50)
        checked(bg.bg_latency, handle, 10)
        checked(bg.bg_usb2_capture_config, handle, bg.BG_USB2_CAPTURE_REALTIME)
        checked(bg.bg_usb2_target_config, handle, bg.BG_USB2_AUTO_SPEED_DETECT)
        checked(bg.bg_usb_configure, handle, bg.BG_USB_CAPTURE_USB2, bg.BG_USB_TRIGGER_MODE_IMMEDIATE)
        checked(bg.bg_usb2_hw_filter_config, handle, bg.BG_USB2_HW_FILTER_SELF)
        buffer = bg.array_u08(1100)
        with path.open("w") as trace:
            checked(bg.bg_enable, handle, bg.BG_PROTOCOL_USB)
            try:
                control.send("ready")
                while True:
                    n, status, events, start, duration, _, data = bg.bg_usb2_read(handle, buffer)
                    if n < 0:
                        raise RuntimeError(bg.bg_status_string(n))
                    if n or events or status != bg.BG_READ_TIMEOUT:
                        trace.write(f"{start}\t{duration}\t{status}\t{events}\t{data[:n].tobytes().hex()}\n")
                    if not n and control.poll():
                        break
            finally:
                checked(bg.bg_disable, handle)
    finally:
        bg.bg_close(handle)
