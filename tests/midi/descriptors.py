"""Checks of the descriptors of a full-speed USB Audio device.

The checks use the limits of USB 2.0 for full speed and the packet size
that each alternate setting of an audio streaming interface needs at its
highest sample rate.
"""
INTERFACE, ENDPOINT, CS_INTERFACE = 4, 5, 0x24
AUDIO, STREAMING, MIDISTREAMING = 1, 2, 3
ISO, BULK, INTERRUPT = 1, 2, 3
SYNC = 0x0c  # bmAttributes, bits 3 and 2: the synchronous type.


def each(config):
    """Each descriptor of a configuration."""
    i = 0
    while i < len(config):
        assert config[i] >= 2 and i + config[i] <= len(config), f"Descriptor length {config[i]} at byte {i}"
        yield config[i:i + config[i]]
        i += config[i]


def clock_rates(data):
    """The sample rates of the reply to a RANGE request of a clock source (USB Audio Class 2.0)."""
    count = int.from_bytes(data[:2], "little")
    assert count and len(data) == 2 + 12 * count, f"RANGE reply of {len(data)} bytes for {count} ranges"
    return [int.from_bytes(data[2 + 12 * i + 4:2 + 12 * i + 8], "little") for i in range(count)]


def check_full_speed(device, config, rates=None):
    """Raise AssertionError for a descriptor that is not valid at full speed.

    ``rates`` has the sample rates of the clock source of a USB Audio Class
    2.0 device. A USB Audio Class 1.0 device has its rates in its format
    descriptors. Returns one line of text for each endpoint.
    """
    assert len(device) == 18 and device[1] == 1, "Device descriptor"
    assert device[7] == 64, f"bMaxPacketSize0 is {device[7]}"
    assert len(config) >= 9 and int.from_bytes(config[2:4], "little") == len(config), (
        f"wTotalLength is {int.from_bytes(config[2:4], 'little')} for {len(config)} bytes")
    lines, interface, stream = [], None, None
    data_sizes = {}  # The largest data packet of each audio streaming interface.
    for d in each(config):
        if d[1] == INTERFACE:
            interface = dict(number=d[2], alternate=d[3], cls=d[5], subclass=d[6], protocol=d[7])
            stream = dict(channels=0, subslot=0, rates=list(rates or [])) if (
                d[5] == AUDIO and d[6] == STREAMING and d[3]) else None
        elif d[1] == CS_INTERFACE and stream is not None:
            if interface["protocol"] == 0x20:
                if d[2] == 1:
                    stream["channels"] = d[10]
                elif d[2] == 2:
                    stream["subslot"] = d[4]
            elif d[2] == 2:  # Format type I of USB Audio Class 1.0.
                assert d[3] == 1 and d[7], "Format type I with a list of sample rates"
                stream.update(channels=d[4], subslot=d[5],
                              rates=[int.from_bytes(d[8 + 3 * i:11 + 3 * i], "little") for i in range(d[7])])
        elif d[1] == ENDPOINT:
            address, kind, size, interval = d[2], d[3] & 3, int.from_bytes(d[4:6], "little"), d[6]
            where = f"Interface {interface['number']} alternate {interface['alternate']}, endpoint {address:02x}"
            if kind == ISO:
                assert size <= 1023, f"{where}: isochronous wMaxPacketSize {size}"
                assert interval == 1, f"{where}: isochronous bInterval {interval}"
                if stream is not None and size > 4:
                    assert stream["channels"] and stream["subslot"] and stream["rates"], f"{where}: no format"
                    rate = max(stream["rates"])
                    # An endpoint that is not synchronous can have one more frame in a packet.
                    frames = -(-rate // 1000) if d[3] & 0x0c == SYNC else rate // 1000 + 1
                    need = frames * stream["channels"] * stream["subslot"]
                    assert size >= need, (
                        f"{where}: wMaxPacketSize {size}, but {stream['channels']} channels of {stream['subslot']} "
                        f"bytes at {rate} Hz need {need} bytes")
                    key = (interface["number"], address)
                    data_sizes[key] = max(data_sizes.get(key, 0), size)
                    lines.append(f"{where}: isochronous {size} bytes, {stream['channels']} channels of "
                                 f"{stream['subslot']} bytes, {min(stream['rates'])} to {rate} Hz, needs {need}")
                else:
                    assert size == 3, f"{where}: feedback wMaxPacketSize {size}"
                    lines.append(f"{where}: feedback {size} bytes")
            elif kind == BULK:
                assert size in (8, 16, 32, 64), f"{where}: bulk wMaxPacketSize {size}"
                lines.append(f"{where}: bulk {size} bytes")
            elif kind == INTERRUPT:
                assert size <= 64 and interval, f"{where}: interrupt wMaxPacketSize {size}, bInterval {interval}"
                lines.append(f"{where}: interrupt {size} bytes each {interval} ms")
            else:
                raise AssertionError(f"{where}: control endpoint in a configuration")
    # The host can give 90 % of a frame of 1500 bytes to periodic transfers.
    total = sum(data_sizes.values())
    assert total <= 1350, f"The audio data endpoints need {total} bytes in each frame"
    lines.append(f"Audio data endpoints: {total} bytes in each frame")
    return lines
