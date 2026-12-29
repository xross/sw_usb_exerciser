"""Exercise the USB 480 capture loop without a connected analyser."""
from array import array
from io import StringIO
from unittest.mock import Mock

import pytest

from .beagle_capture import _stream


class Analyser:
    BG_READ_TIMEOUT = 0x100
    BG_READ_USB_END_OF_CAPTURE = 0x40000000
    BG_READ_USB_TRUNCATION_MODE = 0x20000000
    BG_CAPTURE_STATUS_TRANSFER = 5

    def __init__(self, records, state=4):
        self.records = iter(records)
        self.state = state

    def array_u08(self, size):
        return array("B", [0]) * size

    def bg_usb2_read(self, handle, buffer):
        start, status, events, data = next(self.records)
        memoryview(buffer)[:len(data)] = data
        return len(data), status, events, start, 1, 0, buffer

    def bg_host_buffer_used(self, handle):
        return 100

    def bg_usb2_capture_status(self, handle):
        return 0, self.state, 0, 0, 10, 65536


def test_stop_drains_pending_packets():
    # The second packet must not include the tail of the previous read.
    reader = Analyser([(1, 0, 0x40000, b""), (2, 0, 0, b"\xa5\x12\x34"),
                       (7, 0, 0, b"\xd2"), (10, 0x100, 0x100000, b"")])
    trace = StringIO()
    _stream(reader, 1, 1024, Mock(poll=lambda: True), trace, StringIO())
    assert trace.getvalue().splitlines() == [
        "1\t1\t0\t262144\t", "2\t1\t0\t0\ta51234", "7\t1\t0\t0\td2", "10\t1\t256\t1048576\t"]


@pytest.mark.parametrize("state,status,reason", [
    (5, 0x100, "hardware buffer full"),
    (4, 0x40000000, "Unexpected end"),
    (4, 0x20000000, "truncated packet"),
])
def test_incomplete_capture_fails_even_at_stop(state, status, reason):
    reader = Analyser([(12, status, 0, b"")], state)
    with pytest.raises(RuntimeError, match=reason):
        _stream(reader, 1, 1024, Mock(poll=lambda: True), StringIO(), StringIO())
