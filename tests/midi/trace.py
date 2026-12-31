"""The bulk transactions of the MIDI endpoints in a Beagle trace."""
from collections import namedtuple

from common.usb import ACK, DATA0, DATA1, IN, NAK, OUT, PID, transactions

# data is the payload without the PID and the CRC, or None when there is no
# data packet. handshake is the name of the PID, or None.
Transaction = namedtuple("Transaction", "time direction data pid handshake")


def bulk(trace, out_address, in_address):
    """Each IN and OUT transaction of the two endpoints, in bus order."""
    found = []
    for group in transactions(trace):
        _, pid, raw, _, _ = group[0]
        if pid not in (IN, OUT):
            continue
        token = bytes.fromhex(raw)
        if len(token) != 3:
            continue
        endpoint = (int.from_bytes(token[1:], "little") >> 7) & 15
        if endpoint != ((in_address if pid == IN else out_address) & 15):
            continue
        data = data_pid = handshake = None
        for _, later, raw, _, _ in group[1:]:
            if later in (DATA0, DATA1) and data is None:
                data, data_pid = bytes.fromhex(raw)[1:-2], PID[later]
            elif later is not None and later not in (DATA0, DATA1):
                handshake = PID.get(later, f"{later:#04x}")
        found.append(Transaction(group[0][0], "IN" if pid == IN else "OUT", data, data_pid, handshake))
    return found


def answered(found, direction):
    """The transactions of one direction that the device did not answer with NAK."""
    return [t for t in found if t.direction == direction and
            (t.handshake != "NAK" if direction == "OUT" else t.data is not None)]
