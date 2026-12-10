// Benchmark harness without PMU access: a whole function, called with the values of its @data.
//
// Time: rdtsc on x86-64, cntvct_el0 on aarch64 (both readable by any user). They tick at a fixed
// rate, not at the core's clock, so each trial measures the core clock too: a chain of dependent
// `add rax, rdx` costs exactly one cycle per add on Golden Cove and Gracemont (register + register:
// not eliminated at rename, unlike `add rax, 1` on Golden Cove), `add x0, x0, x1` one cycle on the
// Neoverse N2. Calibrated before and after the timed calls of the trial.
//
// Before each call, the globals and buffers get back their initial contents (outside the timed
// region): every call runs the same work, from the state the simulator starts from.
//
//   usage: bench <data file> <reps> <trials>
//   output: one line "cycles_per_call ghz ticks_per_call cycles_per_tick empty_ticks rejected" (median
//   trial; rejected: trials done again because the clock moved between their two calibrations)
//
// Per trial: the fastest call (in ticks), times the trial's clock ratio. Across trials: the median,
// not the minimum: the clock ratio varies by a few percent from one window to the next, and the
// minimum would pick the trial whose ratio came out low (2.8 cycles for a 3-cycle imul chain).
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <math.h>
#include <string.h>
#include <time.h>

// --- generated -------------------------------------------------------------
#define FN @FN@
#define NBUF @NBUF@
#define NGLOBAL @NGLOBAL@
static const int ARG_KIND[6] = {@ARG_KIND@};          // 0: value, 1: global k, 2: buffer k
static const uint64_t ARG_VALUE[6] = {@ARG_VALUE@};   // the value, or k
static const uint64_t FARG_BITS[8] = {@FARG_BITS@};   // xmm0-7 / v0-v7: an f64, or an f32 in the low 32 bits
static const size_t BUF_BYTES[] = {@BUF_BYTES@};      // contents, from the data file, in order
static const size_t BUF_OFFSET[] = {@BUF_OFFSET@};    // bytes after a page boundary (@data x.offset)
static const int RESTORE[] = {@RESTORE@};             // per global: 1 if writable (.data, .bss), 0 (.rodata)
// ---------------------------------------------------------------------------

// six integers and eight doubles: System V and AAPCS64 count them apart, so each lands in its register
extern void FN(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t,
               double, double, double, double, double, double, double, double);
extern void cpulang_bench_globals(uint64_t *table);  // generated assembly: (address, bytes) per global
extern void cpulang_bench_empty(void);               // `ret`: the cost of timing a call

#if defined(__aarch64__)
// the generic timer's virtual count (1 GHz from Armv8.6: the N2); isb: what precedes completes first
static inline uint64_t tsc_start(void) {
    uint64_t t;
    __asm__ volatile("isb\n\tmrs %0, cntvct_el0\n\tisb" : "=r"(t)::"memory");
    return t;
}

static inline uint64_t tsc_stop(void) { return tsc_start(); }
#else
static inline uint64_t tsc_start(void) {
    uint32_t lo, hi;
    __asm__ volatile("lfence\n\trdtsc\n\tlfence" : "=a"(lo), "=d"(hi)::"memory");
    return (uint64_t)hi << 32 | lo;
}

static inline uint64_t tsc_stop(void) {
    uint32_t lo, hi, aux;
    __asm__ volatile("rdtscp\n\tlfence" : "=a"(lo), "=d"(hi), "=c"(aux)::"memory");
    return (uint64_t)hi << 32 | lo;
}
#endif

static double now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec * 1e9 + (double)t.tv_nsec;
}

#define CHAIN_ADDS 32          // dependent adds per loop turn: the loop branch is hidden under them
#define MAX_DRIFT 0.02         // the two calibrations of a trial agree within 2 %, or it is done again
#define CHAIN_LOOPS 500000L   // x 32: 16 M cycles, a few ms

// core cycles per TSC tick, and the core clock (GHz)
static void clock_ratio(double *per_tick, double *ghz) {
    uint64_t x = 0, one = 1;
    long n = CHAIN_LOOPS;
    double n0 = now_ns();
    uint64_t t0 = tsc_start();
#if defined(__aarch64__)
    __asm__ volatile(
        "1:\n\t"
        ".rept 32\n\tadd %[x], %[x], %[one]\n\t.endr\n\t"
        "subs %[n], %[n], #1\n\tb.ne 1b"
        : [x] "+r"(x), [n] "+r"(n)
        : [one] "r"(one)
        : "cc");
#else
    __asm__ volatile(
        "1:\n\t"
        ".rept 32\n\tadd %[one], %[x]\n\t.endr\n\t"
        "dec %[n]\n\tjnz 1b"
        : [x] "+r"(x), [n] "+r"(n)
        : [one] "r"(one)
        : "cc");
#endif
    uint64_t t1 = tsc_stop();
    double n1 = now_ns();
    double cycles = (double)CHAIN_ADDS * CHAIN_LOOPS;
    *per_tick = cycles / (double)(t1 - t0);
    *ghz = cycles / (n1 - n0);
}

int main(int argc, char **argv) {
    if (argc != 4) {
        fprintf(stderr, "usage: %s data reps trials\n", argv[0]);
        return 2;
    }
    long reps = atol(argv[2]);
    long trials = atol(argv[3]);

    // buffers: page-aligned plus their offset, contents from the data file (written by cpu-lang)
    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror(argv[1]); return 1; }
    uint8_t *bufs[NBUF > 0 ? NBUF : 1];
    uint8_t *images[NBUF > 0 ? NBUF : 1];
    for (int k = 0; k < NBUF; k++) {
        size_t total = (BUF_OFFSET[k] + BUF_BYTES[k] + 8192 + 4095) & ~(size_t)4095;
        uint8_t *p = aligned_alloc(4096, total);
        images[k] = malloc(BUF_BYTES[k] + 1);
        if (!p || !images[k]) { perror("alloc"); return 1; }
        memset(p, 0, total);
        if (fread(images[k], 1, BUF_BYTES[k], f) != BUF_BYTES[k]) { fprintf(stderr, "données tronquées\n"); return 1; }
        bufs[k] = p + BUF_OFFSET[k];
    }
    fclose(f);

    uint64_t table[2 * (NGLOBAL > 0 ? NGLOBAL : 1)];
    uint8_t *saved[NGLOBAL > 0 ? NGLOBAL : 1];
    if (NGLOBAL > 0) cpulang_bench_globals(table);
    for (int g = 0; g < NGLOBAL; g++) {
        saved[g] = NULL;
        if (!RESTORE[g]) continue;
        saved[g] = malloc(table[2 * g + 1] + 1);
        if (!saved[g]) { perror("malloc"); return 1; }
        memcpy(saved[g], (void *)table[2 * g], table[2 * g + 1]);
    }

    uint64_t args[6];
    for (int i = 0; i < 6; i++)
        args[i] = ARG_KIND[i] == 0   ? ARG_VALUE[i]
                  : ARG_KIND[i] == 1 ? table[2 * ARG_VALUE[i]]
                  : ARG_KIND[i] == 2 ? (uint64_t)bufs[ARG_VALUE[i]]
                                     : (uint64_t)bufs[ARG_VALUE[i] >> 32] + (ARG_VALUE[i] & 0xffffffffu);  // @data(b = a)

    double fargs[8];
    memcpy(fargs, FARG_BITS, sizeof fargs);  // the bits as they are (an f32 in the low half of a double)

    // the cost of timing an empty call, subtracted
    uint64_t empty = UINT64_MAX;
    for (int r = 0; r < 1000; r++) {
        uint64_t t0 = tsc_start();
        cpulang_bench_empty();
        uint64_t t1 = tsc_stop();
        if (t1 - t0 < empty) empty = t1 - t0;
    }

    double warm_ratio, warm_ghz;  // reach a steady clock before the first trial
    for (int w = 0; w < 20; w++) clock_ratio(&warm_ratio, &warm_ghz);

    double *cycles_of = malloc(sizeof(double) * (size_t)trials), *ghz_of = malloc(sizeof(double) * (size_t)trials);
    double *ticks_of = malloc(sizeof(double) * (size_t)trials), *ratio_of = malloc(sizeof(double) * (size_t)trials);
    if (!cycles_of || !ghz_of || !ticks_of || !ratio_of) { perror("malloc"); return 1; }
    long rejected = 0;  // trials whose clock changed between the two calibrations: done again
    for (long t = 0; t < trials; t++) {
        double r0, g0, r1, g1;
        clock_ratio(&r0, &g0);
        uint64_t fastest = UINT64_MAX;
        for (long r = 0; r < reps; r++) {
            for (int g = 0; g < NGLOBAL; g++)
                if (RESTORE[g]) memcpy((void *)table[2 * g], saved[g], table[2 * g + 1]);
            for (int k = 0; k < NBUF; k++) memcpy(bufs[k], images[k], BUF_BYTES[k]);
            uint64_t t0 = tsc_start();
            FN(args[0], args[1], args[2], args[3], args[4], args[5], fargs[0], fargs[1], fargs[2], fargs[3], fargs[4], fargs[5], fargs[6], fargs[7]);
            uint64_t t1 = tsc_stop();
            uint64_t d = t1 - t0 > empty ? t1 - t0 - empty : 0;
            if (d < fastest) fastest = d;
        }
        clock_ratio(&r1, &g1);
        // the clock moved during the trial (another program woke up, the turbo changed): its
        // ratio is unknown, its cycles would be wrong. Again, up to 10 times the trials asked
        if (fabs(r1 - r0) > MAX_DRIFT * (r0 + r1) / 2 && rejected < 10 * trials) {
            rejected++;
            t--;
            continue;
        }
        ratio_of[t] = (r0 + r1) / 2;
        ghz_of[t] = (g0 + g1) / 2;
        ticks_of[t] = (double)fastest;
        cycles_of[t] = ticks_of[t] * ratio_of[t];
    }
    long mid = 0;  // the trial whose cycles are the median
    for (long a = 0; a < trials; a++) {
        long below = 0, equal = 0;
        for (long b = 0; b < trials; b++) {
            below += cycles_of[b] < cycles_of[a];
            equal += cycles_of[b] == cycles_of[a];
        }
        if (below <= trials / 2 && below + equal > trials / 2) { mid = a; break; }
    }
    printf("%.1f %.3f %.1f %.4f %llu %ld\n", cycles_of[mid], ghz_of[mid], ticks_of[mid], ratio_of[mid],
           (unsigned long long)empty, rejected);
    return 0;
}
