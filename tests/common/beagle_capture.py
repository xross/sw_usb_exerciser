"""Capture USB 2.0 traffic while a bounded host test runs."""
from multiprocessing import get_context
from time import monotonic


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
        try:
            parent.send("stop")
        except BrokenPipeError:
            pass  # The reader may already have reported a capture failure.
        reader.join(3)
        log = path.with_suffix(".log")
        lines = log.read_text().splitlines() if log.exists() else []
        detail = f"{lines[-1]}; " if lines else ""
        if reader.is_alive():
            raise TimeoutError(f"Beagle did not stop; {detail}partial trace: {path}")
        if reader.exitcode:
            raise RuntimeError(f"Beagle capture failed; {detail}partial trace: {path}")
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
        capacity = checked(bg.bg_host_buffer_size, handle, 0)
        log_path = path.with_suffix(".log")
        with path.open("w", buffering=1024 * 1024) as trace, log_path.open("w", buffering=1) as log:
            checked(bg.bg_enable, handle, bg.BG_PROTOCOL_USB)
            try:
                _stream(bg, handle, capacity, control, trace, log)
            except Exception as exc:
                print(exc, file=log)
                raise
            finally:
                checked(bg.bg_disable, handle)
    finally:
        bg.bg_close(handle)


def _stream(bg, handle, capacity, control, trace, log):
    buffer = bg.array_u08(1100)
    payload = memoryview(buffer)
    packets = size = peak = 0
    previous, repeats = None, 0
    started = monotonic()
    next_sample = started
    print(f"Capture enabled, host buffer {capacity} B; waiting for first read", file=log)
    control.send("ready")
    while True:
        n, status, events, start, duration, _, _ = bg.bg_usb2_read(handle, buffer)
        if n < 0:
            raise RuntimeError(f"bg_usb2_read: {bg.bg_status_string(n)}")
        # The analyser API can give one record without end: the same time,
        # events and data. Stop, or the trace gets millions of copies.
        record = (start, events, bytes(payload[:n]))
        repeats = repeats + 1 if n and record == previous else 0
        previous = record
        if repeats >= 1000:
            raise RuntimeError(f"Beagle gave the same record {repeats} times: time {start}, events {events:#x}")
        idle = not n and status == bg.BG_READ_TIMEOUT
        if not idle or events:
            trace.write(f"{start}\t{duration}\t{status}\t{events}\t{payload[:n].hex()}\n")
        packets += bool(n)
        size += n
        # A bus event can precede queued packets. Wait for an idle timeout,
        # which can itself include a suspend or disconnect event.
        stopping = idle and control.poll()
        now = monotonic()
        if now >= next_sample or stopping or status & bg.BG_READ_USB_END_OF_CAPTURE:
            used = bg.bg_host_buffer_used(handle)
            rc, state, _, _, remaining, _ = bg.bg_usb2_capture_status(handle)
            if min(used, rc) < 0:
                raise RuntimeError(f"Beagle buffer query: {bg.bg_status_string(min(used, rc))}")
            peak = max(peak, used)
            print(f"{now - started:.2f}s: {packets} packets, {size} bytes, host {used}/{capacity} B "
                  f"(sampled peak {peak} B), analyser pending {remaining} KB, state {state}", file=log)
            if state == bg.BG_CAPTURE_STATUS_TRANSFER:
                raise RuntimeError("Beagle hardware buffer full")
            next_sample = now + 1
        if status & bg.BG_READ_USB_END_OF_CAPTURE:
            raise RuntimeError("Unexpected end of Beagle capture")
        if status & bg.BG_READ_USB_TRUNCATION_MODE:
            raise RuntimeError("Beagle truncated packet data")
        if stopping:
            return
