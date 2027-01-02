"""The MIDI transactions in the trace of an audio session.

The host sends USB MIDI events in its MIDI OUT packets. The device gets
serial MIDI bytes from the host board and sends events for them in its
MIDI IN packets. See shared/uac2/midi_link.h for the patterns.

This module also has the conversion between serial MIDI and USB MIDI events
(USB MIDI 1.0, table 4-1) and makes shared/uac2/midi_tables.h from it:

    cd tests && python -m uac2.midi
"""
from collections import Counter
from pathlib import Path

from common.usb import ACK, DATA0, DATA1, NAK, PID

MIDI_OUT, MIDI_IN = 2, 3  # Endpoint numbers of 2AMi8o8mxxxxx
# The events before the first event of the sequence: from the time when a board had no supply.
MAX_BEFORE_FIRST = 8
PATTERNS = {"notes": 0, "dense": 1, "messages": 2}
HEADER = Path(__file__).resolve().parents[2] / "shared" / "uac2" / "midi_tables.h"

# Bytes of an event that are MIDI bytes, for each code index number. 0 and 1 are reserved.
EVENT_BYTES = [0, 0, 2, 3, 3, 1, 2, 3, 3, 3, 3, 3, 2, 2, 3, 1]

# Serial MIDI for the pattern "messages": each type of message, running
# status, real-time bytes between and in other messages, and system
# exclusive messages of each length from 2 to 8 bytes.
MESSAGES = bytes.fromhex(
    "903c40 3e41 4042"          # Note on, then running status two times
    "f8"                        # Timing clock
    "813c00"                    # Note off
    "a23c10"                    # Polyphonic key pressure
    "b3077f 0a40"               # Control change, running status
    "c405 06"                   # Program change, running status
    "d533 34 35"                # Channel pressure, running status two times
    "e60040"                    # Pitch bend
    "97 fa 30 f8 31"            # Note on with two real-time bytes in it
    "f123"                      # MIDI time code quarter frame
    "f21122"                    # Song position pointer
    "f305"                      # Song select
    "f6"                        # Tune request
    "f0f7"                      # System exclusive, 2 to 8 bytes
    "f001f7"
    "f00203f7"
    "f0040506f7"
    "f00708090af7"
    "f00d0e0f1415f7"
    "f07e7f09010b0cf7"
    "f010 f8 1112 fe 13f7"      # System exclusive with two real-time bytes in it
    "fe fa fb fc"               # Active sensing, start, continue, stop
    "98457f f8 467e"            # Running status after a real-time byte
)


def event(cin, status, k):
    return bytes([cin, status | ((k >> 14) & 15), k & 127, (k >> 7) & 127])


def events_from_bytes(data):
    """The USB MIDI events, on cable 0, of a serial MIDI byte sequence."""
    def pack(cin, message):
        return bytes([cin, *message, 0, 0][:4])

    events, status, message, sysex = [], None, [], None
    for b in data:
        if b >= 0xf8:  # Real-time: one byte, at each position.
            events.append(pack(0xf, [b]))
        elif sysex is not None:
            assert b < 0x80 or b == 0xf7, "No status byte in a system exclusive message"
            sysex.append(b)
            if b == 0xf7:
                events.append(pack(4 + len(sysex), sysex))  # Ends with one, two or three bytes.
                sysex = None
            elif len(sysex) == 3:
                events.append(pack(4, sysex))  # Starts or continues.
                sysex = []
        elif b == 0xf0:
            sysex, status, message = [b], None, []
        elif b == 0xf6:
            events.append(pack(5, [b]))
            status, message = None, []
        elif b >= 0x80:
            assert b not in (0xf4, 0xf5, 0xf7), "Not a defined status byte at this position"
            status, message = b, [b]
        else:
            assert status is not None, "Data byte without a status byte"
            message.append(b)
            length = 2 if (status & 0xf0) in (0xc0, 0xd0) or status in (0xf1, 0xf3) else 3
            if len(message) == length:
                if status < 0xf0:
                    events.append(pack(status >> 4, message))
                    message = [status]  # Running status.
                else:
                    events.append(pack(length, message))  # System common of two or three bytes.
                    status, message = None, []
    assert sysex is None and len(message) <= 1, "The sequence stops in a message"
    return events


def bytes_from_events(events):
    """The serial MIDI bytes of a sequence of USB MIDI events."""
    return b"".join(e[1:1 + EVENT_BYTES[e[0] & 15]] for e in events)


MESSAGE_EVENTS = events_from_bytes(MESSAGES)


def tables_header():
    def rows(values, text, width):
        items = [text(v) for v in values]
        return "\n".join("    " + ", ".join(items[i:i + width]) + "," for i in range(0, len(items), width))

    serial = bytes_from_events(MESSAGE_EVENTS)
    byte = lambda b: f"0x{b:02x}"
    word = lambda e: f"0x{int.from_bytes(e, 'little'):08x}"
    return f"""/* The pattern "messages" of midi_link.h. tests/uac2/midi.py made this file:
 * do not change it. MIDI_TABLE_WIRE_TX has the serial MIDI bytes to the
 * device, and MIDI_TABLE_EVENTS has the USB MIDI events that the device must
 * make from them, each as the word that has its four bytes in bus sequence.
 * The host sends the same events to the device. MIDI_TABLE_WIRE_RX has the
 * serial MIDI bytes that the device must make from them. */
#ifndef MIDI_TABLES_H_
#define MIDI_TABLES_H_

enum
{{
    MIDI_TABLE_WIRE_TX_BYTES = {len(MESSAGES)},
    MIDI_TABLE_EVENT_COUNT = {len(MESSAGE_EVENTS)},
    MIDI_TABLE_WIRE_RX_BYTES = {len(serial)}
}};

#ifdef MIDI_TABLE_WIRE
static const unsigned char MIDI_TABLE_WIRE_TX[MIDI_TABLE_WIRE_TX_BYTES] =
{{
{rows(MESSAGES, byte, 12)}
}};

static const unsigned char MIDI_TABLE_WIRE_RX[MIDI_TABLE_WIRE_RX_BYTES] =
{{
{rows(serial, byte, 12)}
}};
#endif

#ifdef MIDI_TABLE_USB
static const unsigned MIDI_TABLE_EVENTS[MIDI_TABLE_EVENT_COUNT] =
{{
{rows(MESSAGE_EVENTS, word, 6)}
}};
#endif

#endif
"""


class MidiTraffic:
    """Checks each MIDI transaction and records its place in the microframe.

    ``pattern`` is the pattern of midi_link.h, ``out_events`` the number of
    events in each MIDI OUT packet, and ``max_lost`` the number of events
    from the device that can be absent, in one group: the host took no MIDI
    IN packet for a time. Only the pattern "notes" can have absent events.
    """

    def __init__(self, limit=512, pattern="notes", out_events=1, max_lost=0):
        assert pattern in PATTERNS and 1 <= out_events <= 128 and (not max_lost or pattern == "notes")
        self.limit, self.pattern, self.out_events, self.max_lost = limit, pattern, out_events, max_lost
        self.sent = self.received = self.before_first = self.lost = self.gaps = 0
        self.next = 0  # The index in the sequence of the next event from the device.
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

    def to_device(self, k):
        if self.pattern == "messages":
            return MESSAGE_EVENTS[k % len(MESSAGE_EVENTS)]
        return event(9, 0x90, k)

    def from_device(self, k):
        if self.pattern == "messages":
            return MESSAGE_EVENTS[k % len(MESSAGE_EVENTS)]
        if self.pattern == "dense":
            return bytes([0x0d, 0xd0, k & 127, 0])
        return event(8, 0x80, k)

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
        payload = data[1:-2]
        assert len(payload) == 4 * self.out_events, f"MIDI OUT packet of {len(payload)} bytes"
        for i in range(0, len(payload), 4):
            got, want = payload[i:i + 4], self.to_device(self.sent)
            assert got == want, f"MIDI OUT event {self.sent}: the host sent {got.hex()}, not {want.hex()}"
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
            got, want = payload[i:i + 4], self.from_device(self.next)
            if not self.in_sequence:
                if got != want:
                    self.before_first += 1
                    assert self.before_first <= MAX_BEFORE_FIRST, f"MIDI IN: event {got.hex()} before the sequence"
                    continue
                self.in_sequence = True
            if got != want and self.max_lost:
                # A later event of the sequence: the device did not keep the events between.
                k = (got[1] & 15) << 14 | got[3] << 7 | got[2]
                if got == event(8, 0x80, k) and self.next < k <= self.next + self.max_lost - self.lost:
                    self.gaps += 1
                    self.lost += k - self.next
                    assert self.gaps == 1, f"MIDI IN event {self.next}: events are absent at a second position"
                    self.next, want = k, got
            assert got == want, f"MIDI IN event {self.next}: the device sent {got.hex()}, not {want.hex()}"
            self.next += 1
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
              f"{self.lost} absent, {self.before_first} before the first, longest IN packet {self.longest} bytes")

    def summary(self):
        return dict(sent=self.sent, received=self.received, beforeFirst=self.before_first, longest=self.longest,
                    pattern=self.pattern, outEvents=self.out_events, lost=self.lost,
                    naks=dict(self.naks), inStream=dict(self.in_stream),
                    after={d: dict(c) for d, c in self.after.items()},
                    position={d: {str(k * 10): v for k, v in sorted(c.items())} for d, c in self.position.items()})


if __name__ == "__main__":
    HEADER.write_text(tables_header())
    print(f"{HEADER}: {len(MESSAGES)} bytes, {len(MESSAGE_EVENTS)} events")
