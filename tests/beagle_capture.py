"""Capture USB 2.0 traffic while a bounded host test runs."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic


def capture(serial, path, run_host):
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
        with path.open("w") as trace, ThreadPoolExecutor(max_workers=1) as pool:
            checked(bg.bg_enable, handle, bg.BG_PROTOCOL_USB)
            try:
                job = pool.submit(run_host)
                # Drain queued packets after the host exits. The USB 480 uses
                # bg_disable, not the triggered analyser's bg_capture_stop.
                deadline = None
                while deadline is None or monotonic() < deadline:
                    n, status, events, start, duration, _, data = bg.bg_usb2_read(handle, buffer)
                    if n < 0:
                        raise RuntimeError(bg.bg_status_string(n))
                    if n or events or status != bg.BG_READ_TIMEOUT:
                        trace.write(f"{start}\t{duration}\t{status}\t{events}\t{data[:n].tobytes().hex()}\n")
                    if deadline is None and job.done():
                        deadline = monotonic() + 0.1
                return job.result()
            finally:
                checked(bg.bg_disable, handle)
    finally:
        bg.bg_close(handle)
