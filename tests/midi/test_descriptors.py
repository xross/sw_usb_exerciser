"""The descriptor checks accept a valid full-speed device and find each fault. No hardware."""
import pytest

from .descriptors import check_full_speed, clock_rates

DEVICE = bytes([18, 1, 0, 2, 0, 0, 0, 64, 0xb1, 0x20, 8, 0, 0, 1, 1, 2, 0, 1])


def configuration(iso_size=294, interval=1, bulk=64, feedback=3, rates=(44100, 48000)):
    """USB Audio Class 1.0: playback of two channels of three bytes, with feedback, and a bulk endpoint."""
    body = bytes([9, 4, 1, 1, 2, 1, 2, 0, 0])
    body += bytes([8 + 3 * len(rates), 0x24, 2, 1, 2, 3, 24, len(rates)]) + b"".join(
        r.to_bytes(3, "little") for r in rates)
    body += bytes([9, 5, 0x01, 0x05, iso_size & 255, iso_size >> 8, interval, 0, 0x81])
    body += bytes([9, 5, 0x81, 0x01, feedback, 0, 1, 4, 0])
    body += bytes([9, 4, 3, 0, 2, 1, 3, 0, 0])
    body += bytes([7, 5, 0x02, 2, bulk & 255, bulk >> 8, 0])
    total = 9 + len(body)
    return bytes([9, 2, total & 255, total >> 8, 4, 1, 0, 0x80, 250]) + body


def test_check_accepts_a_valid_device():
    lines = check_full_speed(DEVICE, configuration())
    assert "needs 294" in lines[0] and lines[-1] == "Audio data endpoints: 294 bytes in each frame"
    assert clock_rates(bytes([2, 0]) + b"".join(r.to_bytes(4, "little") * 2 + bytes(4) for r in (44100, 48000))) == [
        44100, 48000]


@pytest.mark.parametrize("change, message", [
    (dict(iso_size=288), "need 294 bytes"),
    (dict(iso_size=1024), "isochronous wMaxPacketSize 1024"),
    (dict(interval=4), "isochronous bInterval 4"),
    (dict(bulk=512), "bulk wMaxPacketSize 512"),
    (dict(feedback=4), "feedback wMaxPacketSize 4"),
    (dict(rates=(44100, 48000, 96000), iso_size=294), "at 96000 Hz need 582 bytes"),
])
def test_check_finds_each_fault(change, message):
    with pytest.raises(AssertionError, match=message):
        check_full_speed(DEVICE, configuration(**change))


def test_check_finds_a_device_descriptor_fault():
    with pytest.raises(AssertionError, match="bMaxPacketSize0 is 8"):
        check_full_speed(DEVICE[:7] + bytes([8]) + DEVICE[8:], configuration())
