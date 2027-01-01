"""The MIDI transactions in the trace of an audio session.

The host sends one USB MIDI event in each MIDI OUT packet. The device gets
serial MIDI messages from the host board and sends one event for each in
its MIDI IN packets. See shared/uac2/midi_link.h for the two sequences.
"""
from collections import Counter

from common.usb import ACK, DATA0, DATA1, NAK, PID

MIDI_OUT, MIDI_IN = 2, 3  # Endpoint numbers of 2AMi8o8mxxxxx
# The events before the first event of the sequence: from the time when a board had no supply.
MAX_BEFORE_FIRST = 8


def event(cin, status, k):
    return bytes([cin, status | ((k >> 14) & 15), k & 127, (k >> 7) & 127])


class MidiTraffic:
    """Checks each MIDI transaction and records its place in the microframe."""

    def __init__(self, limit=512):
        self.limit = limit
        self.sent = self.received = self.before_first = 0
        self.in_sequence = False
        self.toggle = {"OUT": None, "IN": None}
        self.naks = Counter()
        self.in_stream = Counter()
        self.packets = Counter()
        self.longest = 0
        # The transaction before each MIDI transaction in its microframe, and
        # the position of its token in the microframe in steps of 10 us.
        self.after = {"OUT": Counter(), "IN": Counter()}
        self.position = {"OUT": Counter(), "IN": Counter()}

    def note(self, direction, offset, previous, streaming):
        self.packets[direction] += 1
        self.after[direction][previous] += 1
        self.position[direction][offset // 600] += 1
        self.in_stream[direction] += bool(streaming)

    def data_pid(self, direction, pid):
        assert pid in (DATA0, DATA1), f"MIDI {direction}: {PID.get(pid, hex(pid))} in place of a data packet"
        assert pid != self.toggle[direction], f"MIDI {direction}: two packets with {PID[pid]}"
        self.toggle[direction] = pid

    def out(self, data, handshake, offset, previous, streaming):
        """One OUT transaction: the data packet and the handshake of the device."""
        if handshake == bytes([NAK]):
            self.naks["OUT"] += 1
            return
        assert handshake == bytes([ACK]), f"MIDI OUT: handshake {handshake.hex()}"
        self.data_pid("OUT", data[0])
        want = event(9, 0x90, self.sent)
        assert data[1:-2] == want, f"MIDI OUT event {self.sent}: the host sent {data[1:-2].hex()}, not {want.hex()}"
        self.sent += 1
        self.note("OUT", offset, previous, streaming)

    def into(self, data, handshake, offset, previous, streaming):
        """One IN transaction with a data packet and the handshake of the host."""
        assert handshake == bytes([ACK]), f"MIDI IN: handshake {handshake.hex()}"
        self.data_pid("IN", data[0])
        payload = data[1:-2]
        assert payload and len(payload) % 4 == 0 and len(payload) <= self.limit, (
            f"MIDI IN packet of {len(payload)} bytes")
        self.longest = max(self.longest, len(payload))
        for i in range(0, len(payload), 4):
            got, want = payload[i:i + 4], event(8, 0x80, self.received)
            if not self.in_sequence:
                if got != want:
                    self.before_first += 1
                    assert self.before_first <= MAX_BEFORE_FIRST, f"MIDI IN: event {got.hex()} before the sequence"
                    continue
                self.in_sequence = True
            assert got == want, f"MIDI IN event {self.received}: the device sent {got.hex()}, not {want.hex()}"
            self.received += 1
        self.note("IN", offset, previous, streaming)

    def finish(self):
        assert self.sent and self.received, f"MIDI events: {self.sent} to the device, {self.received} from the device"
        for direction in ("OUT", "IN"):
            after = ", ".join(f"{kind} {count}" for kind, count in self.after[direction].most_common())
            low, high = min(self.position[direction]), max(self.position[direction])
            print(f"Beagle: MIDI {direction} {self.packets[direction]} packets, {self.in_stream[direction]} in a stream, "
                  f"NAK {self.naks[direction]}, token {low * 10}..{high * 10 + 10} us after SOF; after: {after}")
        print(f"Beagle: MIDI events {self.sent} to the device, {self.received} from the device in sequence, "
              f"{self.before_first} before the first, longest IN packet {self.longest} bytes")

    def summary(self):
        return dict(sent=self.sent, received=self.received, beforeFirst=self.before_first, longest=self.longest,
                    naks=dict(self.naks), inStream=dict(self.in_stream),
                    after={d: dict(c) for d, c in self.after.items()},
                    position={d: {str(k * 10): v for k, v in sorted(c.items())} for d, c in self.position.items()})
