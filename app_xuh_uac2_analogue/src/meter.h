#ifndef METER_H_
#define METER_H_

/* Commands from the exerciser to the meter on tile 1. */
enum { METER_RESET = 1, METER_READ = 2, METER_LOOP_RESET = 3, METER_LOOP_READ = 4 };

/* The meter sends these words for METER_READ: the number of complete 10 ms
 * blocks since METER_RESET, then for each of the two inputs the least and
 * the greatest number of rising zero crossings in a block and the least and
 * the greatest peak of a block. */
enum { METER_CHANNELS = 2, METER_WORDS = 1 + 4 * METER_CHANNELS };

/* A second measurement of the first input, which can continue across the
 * streams. The meter sends these words for METER_LOOP_READ: the number of
 * complete 10 ms blocks since METER_LOOP_RESET, the least and the greatest
 * number of rising zero crossings in a block, the least and the greatest
 * peak of a block, and the greatest number of samples from one rising zero
 * crossing to the next. */
enum { METER_LOOP_WORDS = 6 };

/* Tones of the host on its analogue outputs, and their amplitude. */
enum { METER_TONE_0_HZ = 3000, METER_TONE_1_HZ = 4000, METER_AMPLITUDE = 1 << 29 };
/* A sample must pass this level in each direction to count as a crossing. */
enum { METER_THRESHOLD = 1 << 24 };

#endif
