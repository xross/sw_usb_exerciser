"""Check a Beagle USB 480 trace of the 48 kHz reference profile offline."""
from collections import Counter, defaultdict
from struct import iter_unpack

SOF, SETUP, IN, OUT = 0xa5, 0x2d, 0x69, 0xe1
DATA0, DATA1, ACK, NAK = 0xc3, 0x4b, 0xd2, 0x5a
PLAYBACK, CAPTURE, FEEDBACK = 0x01, 0x81, 0x82
PERIOD = {PLAYBACK: 1, CAPTURE: 1, FEEDBACK: 8}
FRAME_BYTES = 32


def packets(path):
    # Keep reset/chirp and shutdown events in the trace. Check the complete
    # packet sequence, including any bus events between packets.
    high_speed = False
    seen_packet = False
    event = None
    with path.open() as trace:
        for line, row in enumerate(trace, 1):
            start, _, status, events, raw = row.rstrip("\n").split("\t")
            if not raw:
                if int(events) & 0x40000:  # BG_EVENT_USB_HIGH_SPEED
                    high_speed = True
                if seen_packet and (int(events) or int(status)):
                    event = line
                elif not seen_packet and int(status) & ~0x100:  # Ignore read timeouts
                    print(f"Beagle before traffic: status {int(status):#x}, events {int(events):#x}")
                continue
            assert high_speed, f"Line {line}: missing high-speed negotiation"
            assert not int(status), f"Line {line}: Beagle status {int(status):#x}"
            assert event is None, f"Bus event during traffic at line {event}"
            seen_packet = True
            yield int(start), bytes.fromhex(raw)


def check_pattern(playback, capture):
    for frame, samples in enumerate(iter_unpack("<8I", playback)):
        for channel, sample in enumerate(samples, 1):
            assert sample == (channel << 25 | frame << 8), (frame, channel, sample)
    silence = 0
    while silence < len(capture) and not any(capture[silence:silence + FRAME_BYTES]):
        silence += FRAME_BYTES
    assert silence <= 480 * FRAME_BYTES and silence < len(capture)
    returned = capture[silence:]
    if returned != playback[:len(returned)]:
        for i in range(0, len(returned), 4):
            if returned[i:i + 4] != playback[i:i + 4]:
                raise AssertionError(f"Loopback mismatch: frame {i // FRAME_BYTES}, channel {i // 4 % 8 + 1}")
    print(f"Beagle: {silence // FRAME_BYTES} silent frames, {len(returned) // 4} matching samples")


def ack_gap_ns(data, ticks):
    # Estimate from start-to-start time, not the API's decoded byte duration.
    # Direct high-speed link: 32 SYNC bits, stuffed PID/data/CRC, 8 EOP bits.
    bits = "".join(f"{byte:08b}"[::-1] for byte in data)
    stuffed = sum(len(run) // 6 for run in bits.split("0"))
    return (ticks * 8 - 32 - len(bits) - stuffed - 8) / 0.48


def check_trace(path, mode):
    stream = iter(packets(path))
    sofs, feedback, ack_gaps = [], [], []
    frames, offsets, order = defaultdict(list), defaultdict(list), defaultdict(list)
    audio = {PLAYBACK: bytearray(), CAPTURE: bytearray()}
    naks = 0
    address = None
    for start, token in stream:
        assert len(token) == 3, f"Unexpected packet at tick {start}: {token[:8].hex()}"
        pid, fields = token[0], int.from_bytes(token[1:], "little")
        if pid == SOF:
            assert fields & 0x7ff == (len(sofs) // 8) % 2048, f"SOF sequence at tick {start}"
            sofs.append(start)
            continue
        assert pid in (IN, OUT, SETUP) and sofs, f"Invalid token at tick {start}"
        ep = (fields >> 7) & 15
        data_start, data = next(stream)
        if ep == 0:
            if pid == IN and data == bytes([NAK]):
                naks += 1
                continue
            assert data[0] in (DATA0, DATA1) and len(data) >= 3, start
            handshake_start, handshake = next(stream)
            if pid == OUT and handshake == bytes([NAK]):
                naks += 1
            else:
                assert handshake == bytes([ACK]), start
                if pid == IN:
                    ack_gaps.append(ack_gap_ns(data, handshake_start - data_start))
                elif pid == SETUP and data[1:3] == b"\x00\x05":  # SET_ADDRESS
                    address = data[3]
            continue

        ep |= 0x80 if pid == IN else 0
        assert address and fields & 0x7f == address, f"Wrong device at tick {start}"
        assert ep in PERIOD and pid != SETUP and data[0] == DATA0, start
        frame = len(sofs) - 1
        frames[ep].append(frame)
        offsets[ep].append(start - sofs[-1])
        order[frame].append(f"{ep:02x}")
        payload = data[1:-2]  # PID and CRC16 are included in the trace
        if ep == FEEDBACK:
            assert len(payload) == 4, frame
            value = int.from_bytes(payload, "little")
            assert abs(value - 6 * 65536) <= 65536 // 100, (frame, value)
            feedback.append(value)
        else:
            assert len(payload) in (160, 192, 224), (frame, ep, len(payload))
            audio[ep].extend(payload)

    for ep, period in PERIOD.items():
        ticks = frames[ep]
        assert len(ticks) == 16000 // period, (ep, len(ticks))
        assert all(b - a == period for a, b in zip(ticks, ticks[1:])), f"Service gap on {ep:02x}"
        print(f"Beagle: {ep:02x} {len(ticks)} packets, offset from SOF "
              f"{min(offsets[ep])/60:.3f}..{max(offsets[ep])/60:.3f} us")
    intervals = [b - a for a, b in zip(sofs, sofs[1:])]
    print(f"Beagle: SOF {min(intervals)/60:.3f}..{max(intervals)/60:.3f} us, "
          f"EP0 NAKs {naks}, feedback Q16 {min(feedback)}..{max(feedback)}")
    print("Beagle: token order", dict(Counter(" ".join(seq) for seq in order.values())))
    assert ack_gaps, "Missing control IN transactions"
    print(f"Beagle: estimated EP0 host ACK gap {min(ack_gaps):.1f}..{max(ack_gaps):.1f} ns")
    # 7500 analyser ticks per microframe. Allow clock offset and quantisation.
    assert min(intervals) >= 7490 and max(intervals) <= 7510
    for payload in audio.values():
        assert abs(len(payload) // FRAME_BYTES - 96000) <= 160
    if mode == "loopback":
        check_pattern(audio[PLAYBACK], audio[CAPTURE])
