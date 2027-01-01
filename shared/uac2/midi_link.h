#ifndef MIDI_LINK_H_
#define MIDI_LINK_H_

/* MIDI traffic while the audio streams run, for the device configuration
 * with MIDI through its serial port. Two MIDI cables connect the two
 * boards: the output of each board to the input of the other.
 *
 *   Host to device: midi_usb() sends one USB MIDI event in each OUT packet.
 *   The device sends its three bytes on its serial output. midi_wire()
 *   receives the bytes on the serial input of this board and compares them
 *   with the sequence.
 *
 *   Device to host: midi_wire() sends messages of three bytes on the serial
 *   output of this board, without a gap. The device makes one USB MIDI event
 *   from each message. midi_usb() takes the IN packets and compares the
 *   events with the sequence.
 *
 * midi_usb() has its own logical core on the USB tile and owns the two bulk
 * slots. Its traffic thus continues while exercise() changes the sample
 * rate or stops and starts a stream. It sends each OUT packet and each first
 * IN token at a position in the microframe that changes with each packet,
 * so that the MIDI transactions move in relation to the audio transactions.
 */

/* Message k of a direction: a status byte with bits 14 to 17 of k as the
 * channel, then the two data bytes. Note on to the device, note off from
 * the device. */
#define MIDI_STATUS_TO_DEVICE   0x90
#define MIDI_STATUS_FROM_DEVICE 0x80
#define MIDI_BYTE(status, k, i) \
    ((i) == 0 ? ((status) | (((k) >> 14) & 15)) : (i) == 1 ? ((k) & 127) : (((k) >> 7) & 127))

/* Commands of midi_usb() to midi_wire(). Each has one word. */
enum
{
    WIRE_START = 1, /* Start the messages and the check. No reply. */
    WIRE_STOP,      /* Stop after the current message. Reply: messages sent. */
    WIRE_READ       /* Reply: WIRE_WORDS words. */
};

/* Reply to WIRE_READ: bytes received and bytes that were not the next byte
 * of the sequence, then the index, the expected value and the value of the
 * first such byte. */
enum { WIRE_WORDS = 5 };

/* One byte on the wire is ten bits of 32 us. midi_wire() sends a byte each
 * 330 us: 1010 messages in each second. */
enum { MIDI_BIT_TICKS = 3200, WIRE_BYTE_TICKS = 33000 };

#ifndef __XC__
#include "xuh_host.h"

/* Find and claim the two bulk endpoints of the MIDIStreaming interface and
 * start the traffic. */
XUH_Status midi_start(XUH_Host *host, const XUH_Device *device);
/* Stop the traffic, take the events that remain and print the results.
 * Returns zero if each direction has all its events in sequence. */
int midi_finish(void);
#endif

#endif
