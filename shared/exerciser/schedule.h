#ifndef EXERCISER_SCHEDULE_H_
#define EXERCISER_SCHEDULE_H_

/* Periodic services use a power-of-two period in USB microframes.
 * For a sweep, advance from the previous target, not the completion time. */
enum
{
    GAP_START = 160,
    GAP_SWEEP = 129,  /* Sweep lengths 1..128, not a single gap of 129. */
    GAP_TOTAL = 128 * 129 / 2
};

static inline unsigned service_index(unsigned start, unsigned first, unsigned period,
                                     unsigned completed, unsigned target,
                                     unsigned at, unsigned count, unsigned window)
{
    unsigned align = -(start + first) & (period - 1u);
    unsigned index = first + completed * period;
    if (count == GAP_SWEEP)
    {
        index = completed ? target - start - align + period : first;
        if (index % window == GAP_START && index / window < 128)
        {
            index += period * (index / window + 1);
        }
    }
    else if (index >= at)
    {
        index += period * count;
    }
    return index + align;
}

static inline unsigned jittered_offset(unsigned index, unsigned offset, unsigned jitter)
{
    return offset + (((index ^ (index >> 3)) & 1) ? jitter : -jitter);
}

/* Permute three non-overlapping slots independently for each microframe.
 * Use a stable endpoint ordinal, not the order of transfer completions. */
static inline unsigned random_offset(unsigned ordinal, unsigned index, unsigned seed)
{
    unsigned x = (index + seed) * 0x9e3779b9u;
    x ^= x >> 16;
    x *= 0x85ebca6bu;
    x ^= x >> 13;
    unsigned slot = (ordinal + (x & 1 ? 1 : 2) * ((x >> 1) % 3)) % 3;
    if (x & 1)
    {
        slot = 2 - slot;
    }
    return 8 + 36 * slot + ((x >> (slot * 8)) & 255) % 13;
}

#endif
