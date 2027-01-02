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
 * The periods of the plan are in ticks of the host: 125 us, which is one
 * microframe at high speed. At full speed the host does one transaction in
 * each tick at most, and none in the last tick of a frame.
 *
 * midi_usb() has its own logical core on the USB tile and owns the two bulk
 * slots. Its traffic thus continues while exercise() changes the sample
 * rate or stops and starts a stream. It sends each OUT packet and each first
 * IN token at a position in the microframe that changes with each packet,
 * so that the MIDI transactions move in relation to the audio transactions.
 *
 * The last argument of the application can be midi=E:P:Q:H:L:W. It gives
 * the values of MidiPlan. Without it, the plan is 1:9:11:0:0:0.
 */

/* The pattern of the traffic.
 *
 *   PATTERN_NOTES: the messages of MIDI_BYTE() below in the two directions.
 *   PATTERN_DENSE: to the device as PATTERN_NOTES. On the serial input of
 *   the device, the status byte of channel pressure and then only data
 *   bytes: the device must make one event from each byte.
 *   PATTERN_MESSAGES: the tables of midi_tables.h, again and again. They
 *   have each type of message in the two directions.
 */
enum { PATTERN_NOTES, PATTERN_DENSE, PATTERN_MESSAGES, PATTERNS };

typedef struct
{
    unsigned out_events;    /* Events in each OUT packet: 1 to 128 */
    unsigned out_period;    /* Microframes between two OUT packets. With 1, the
                             * host sends more than the serial output of the
                             * device can take, and the device answers NAK. */
    unsigned in_period;     /* Microframes between two IN requests */
    unsigned hold_at;       /* The host sends no IN token for hold_length ms, */
    unsigned hold_length;   /* from hold_at ms after the start of the traffic */
    unsigned pattern;
} MidiPlan;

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
    WIRE_START = 1, /* Start the bytes and the check. Bits 8 and up: the pattern. No reply. */
    WIRE_STOP,      /* Stop after the current message, or at the end of the table. No reply. */
    WIRE_READ       /* Reply: WIRE_WORDS words. */
};

/* Reply to WIRE_READ: bytes received and bytes that were not the next byte
 * of the sequence, then the index, the expected value and the value of the
 * first such byte. Then the bytes sent, and 1 while the bytes continue. */
enum { WIRE_WORDS = 7, WIRE_SENT = 5, WIRE_RUNNING = 6 };

/* One byte on the wire is ten bits of 32 us. midi_wire() sends a byte each
 * 330 us: 1010 messages in each second. */
enum { MIDI_BIT_TICKS = 3200, WIRE_BYTE_TICKS = 33000 };

#ifndef __XC__
#include "xuh_host.h"

/* Read the midi= argument. Returns zero if it is not valid. */
int midi_plan(const char *argument);
/* Find and claim the two bulk endpoints of the MIDIStreaming interface and
 * start the traffic. */
XUH_Status midi_start(XUH_Host *host, const XUH_Device *device);
/* Start the traffic on two endpoints that the caller claimed. The caller
 * must not use them again. out_size is wMaxPacketSize of the OUT endpoint. */
XUH_Status midi_start_on(XUH_Ep out, XUH_Ep in, unsigned out_size);
/* Stop the traffic, take the events that remain and print the results.
 * Returns zero if each direction has all its events in sequence. */
int midi_finish(void);
#endif

#endif
