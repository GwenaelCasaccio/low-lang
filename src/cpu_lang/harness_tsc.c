// Benchmark harness without PMU access: a whole function, called with the values of its @data.
//
// Time: rdtsc on x86-64, cntvct_el0 on aarch64 (both readable by any user). They tick at a fixed
// rate, not at the core's clock, so each trial measures the core clock too: a chain of dependent
// `add rax, rdx` costs exactly one cycle per add on Golden Cove and Gracemont (register + register:
// not eliminated at rename, unlike `add rax, 1` on Golden Cove), `add x0, x0, x1` one cycle on the
// Neoverse N2. Calibrated before and after the timed calls of the trial.
//
// Before each call, the globals and buffers get back their initial contents (outside the timed
// region): every call runs the same work, from the state the simulator starts from. A buffer the
// first call left as it was is not copied again: the calls are repeated calls, like the
// simulator's (a gather reading 4 MiB of a 32 MiB table found its lines in the L3; copied before
// each call, the table pushed them out: 29 cycles per read on Golden Cove instead of 10).
//
//   usage: bench <data file> <reps> <trials> [cpu of each thread...]
//
// @data(threads = N, x.stride = k): N threads, one per CPU given, call the function together
// (a barrier before each call), thread t on buffer x + t*k bytes, like the simulator's cores in
// lockstep. Measured: thread 0's call, the median over the calls of a trial (the fastest would
// pick a call the others did not overlap), with its clock calibrated while the others calibrate
// theirs (the cores' clock drops when several work).
//   output: one line "cycles_per_call ghz ticks_per_call cycles_per_tick empty_ticks rejected" (median
//   trial; rejected: trials done again because the clock moved between their two calibrations),
//   then "pmu_cycles instructions branch_misses" per call, or "-1 -1 -1", then one value per raw
//   event of CPULANG_PMU_RAW (per call; -1 if it could not be counted)
//
// Counters: with CPULANG_PMU=<type of the PMU> (cpu_core, cpu_atom: hybrid CPUs; x86-64, one
// thread), the core's own counts (perf_event_open, user space) around each call of a pass of
// their own, after the timed calls, averaged, minus those of an empty call. Without the right
// (kernel.perf_event_paranoid > 2), "-1 -1 -1": the times stay valid.
// CPULANG_PMU_RAW="cfg,cfg;cfg,...": raw events of that PMU, by groups; a group is counted in a
// pass of its own (a core has few counters: 4 to 8 per thread).
//
// With CPULANG_VALUES=<file>, nothing is timed: two calls (the first one may fill a table that the
// second finds, @data(keep = 1)), what each returned, then the buffers, written to that file. `bench
// --against` compares them with the C reference's: a wrong version can be fast.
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
#include <pthread.h>
#include <sched.h>
#include <linux/perf_event.h>  // every target: main names its events, even where nothing is counted
#include <unistd.h>
#if defined(__x86_64__)
#include <sys/ioctl.h>
#include <sys/syscall.h>
#endif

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
#define THREADS @THREADS@                              // cores running the function together
static const size_t BUF_STRIDE[] = {@BUF_STRIDE@};    // bytes between two threads' views of a buffer
typedef @RET@ ret_t;                                   // what FN returns: its register, or unused
#define RET_POINTER @RET_POINTER@                      // 1: an address, compared by where it points
// ---------------------------------------------------------------------------

// six integers and eight doubles: System V and AAPCS64 count them apart, so each lands in its register
extern void FN(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t,
               double, double, double, double, double, double, double, double);
// the function through a pointer at file scope: its name may be that of a local of main (f, p, n)
static __typeof__(FN) *const cl_fn = FN;
#undef FN
#define FN cl_fn

// Gives the buffers their initial contents before a call. The first time, all of them; then
// only those the first call changed (compared once, after that call): the same work from the
// same state changes the same buffers.
static void refresh(uint8_t **bufs, uint8_t *const *images) {
    static int state = 0;  // 0: no call yet, 1: one call made, 2: the changed buffers known
    static int changed[NBUF > 0 ? NBUF : 1];
    if (state == 1) {
        for (int k = 0; k < NBUF; k++) changed[k] = memcmp(bufs[k], images[k], BUF_BYTES[k]) != 0;
        state = 2;
    }
    for (int k = 0; k < NBUF; k++)
        if (state == 0 || changed[k]) memcpy(bufs[k], images[k], BUF_BYTES[k]);
    if (state == 0) state = 1;
}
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

// --- several threads (THREADS > 1) -----------------------------------------------------------
// a spinning barrier: a sleeping one (pthread_barrier_t) wakes its threads tens of microseconds
// apart, a good part of a call: the threads would not contend for the whole call
static struct {
    volatile int arrived, generation;
} together;

static void meet(void) {
    int gen = __atomic_load_n(&together.generation, __ATOMIC_ACQUIRE);
    if (__atomic_add_fetch(&together.arrived, 1, __ATOMIC_ACQ_REL) == THREADS) {
        __atomic_store_n(&together.arrived, 0, __ATOMIC_RELAXED);
        __atomic_store_n(&together.generation, gen + 1, __ATOMIC_RELEASE);
        return;
    }
    while (__atomic_load_n(&together.generation, __ATOMIC_ACQUIRE) == gen) {
#if defined(__aarch64__)
        __asm__ volatile("yield");
#else
        __asm__ volatile("pause");
#endif
    }
}
static double shared_fargs[8];
static uint64_t *thread_ticks;  // [rep]: thread 0's ticks for each call of the trial (main)
static long shared_reps;
static volatile int stop_threads;
static uint64_t thread_args[THREADS > 0 ? THREADS : 1][6];
static int thread_cpu[THREADS > 0 ? THREADS : 1];

static void clock_ratio(double *per_tick, double *ghz);

static void pin(int cpu) {
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    if (pthread_setaffinity_np(pthread_self(), sizeof set, &set) != 0) fprintf(stderr, "CPU %d inaccessible\n", cpu);
}

// one trial for thread t: calibrate, the calls (each after the barrier), calibrate again
static void trial_of(int t, double *r0, double *r1) {
    double g;
    meet();
    clock_ratio(r0, &g);
    for (long r = 0; r < shared_reps; r++) {
        meet();  // thread 0 restored the data before
        uint64_t *a = thread_args[t];
        FN(a[0], a[1], a[2], a[3], a[4], a[5], shared_fargs[0], shared_fargs[1], shared_fargs[2], shared_fargs[3],
           shared_fargs[4], shared_fargs[5], shared_fargs[6], shared_fargs[7]);
        meet();
    }
    meet();
    clock_ratio(r1, &g);
}

static void *worker(void *arg) {
    int t = (int)(long)arg;
    pin(thread_cpu[t]);
    for (;;) {
        meet();  // a trial starts, or the end
        if (stop_threads) return NULL;
        double r0, r1;
        trial_of(t, &r0, &r1);
    }
}

// --- counters (CPULANG_PMU) -------------------------------------------------------------------
#define EV_MAX 8
#if defined(__x86_64__)
// a group of events of one PMU, counted together; generic: a perf hardware event (PERF_TYPE_HARDWARE,
// the PMU in the high 32 bits of config), else a raw config of that PMU. The leader, or -1.
static int group_open(uint64_t pmu, const uint64_t *cfg, int generic, int n, int *fds) {
    int leader = -1;
    for (int e = 0; e < n; e++) {
        struct perf_event_attr a;
        memset(&a, 0, sizeof a);
        a.size = sizeof a;
        a.type = generic ? PERF_TYPE_HARDWARE : (uint32_t)pmu;
        a.config = generic ? cfg[e] | pmu << 32 : cfg[e];
        a.disabled = e == 0;
        a.exclude_kernel = 1;
        a.exclude_hv = 1;
        a.read_format = PERF_FORMAT_GROUP;
        fds[e] = (int)syscall(SYS_perf_event_open, &a, 0, -1, leader, 0);
        if (fds[e] < 0) {  // no right, or no such event
            for (int k = 0; k < e; k++) close(fds[k]);
            return -1;
        }
        if (e == 0) leader = fds[e];
    }
    return leader;
}

static inline void group_on(int leader) { ioctl(leader, PERF_EVENT_IOC_ENABLE, PERF_IOC_FLAG_GROUP); }
static inline void group_off(int leader) { ioctl(leader, PERF_EVENT_IOC_DISABLE, PERF_IOC_FLAG_GROUP); }

// the counts since the last read (then reset), divided by `calls`
static void group_take(int leader, int n, double calls, double *into) {
    struct { uint64_t nr; uint64_t v[EV_MAX]; } d;
    for (int e = 0; e < n; e++) into[e] = -1;
    if (read(leader, &d, sizeof d) >= (ssize_t)(8 * (1 + n)))
        for (int e = 0; e < n; e++) into[e] = (double)d.v[e] / calls;
    ioctl(leader, PERF_EVENT_IOC_RESET, PERF_IOC_FLAG_GROUP);
}
#else
static int group_open(uint64_t pmu, const uint64_t *cfg, int generic, int n, int *fds) {
    (void)pmu, (void)cfg, (void)generic, (void)n, (void)fds;
    return -1;
}
static inline void group_on(int leader) { (void)leader; }
static inline void group_off(int leader) { (void)leader; }
static void group_take(int leader, int n, double calls, double *into) {
    (void)leader, (void)calls;
    for (int e = 0; e < n; e++) into[e] = -1;
}
#endif

static int compare_u64(const void *a, const void *b) {
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return x < y ? -1 : x > y;
}

int main(int argc, char **argv) {
    if (argc != 4 + (THREADS > 1 ? THREADS : 0)) {
        fprintf(stderr, "usage: %s data reps trials [cpu of each of the %d threads]\n", argv[0], THREADS);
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
        size_t total = (BUF_OFFSET[k] + BUF_BYTES[k] + BUF_STRIDE[k] * THREADS + 8192 + 4095) & ~(size_t)4095;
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

    const char *values = getenv("CPULANG_VALUES");
    if (values) {
        FILE *o = fopen(values, "wb");
        if (!o) { perror(values); return 1; }
        ret_t (*returns)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, double, double, double, double,
                         double, double, double, double) = (__typeof__(returns))FN;
        for (int call = 0; call < 2; call++) {
            for (int g = 0; g < NGLOBAL; g++)
                if (RESTORE[g]) memcpy((void *)table[2 * g], saved[g], table[2 * g + 1]);
            refresh(bufs, images);
            ret_t v = returns(args[0], args[1], args[2], args[3], args[4], args[5], fargs[0], fargs[1], fargs[2],
                              fargs[3], fargs[4], fargs[5], fargs[6], fargs[7]);
            uint64_t bits = 0;
            memcpy(&bits, &v, sizeof v);
            if (RET_POINTER && bits != 0) {  // buffer k and the offset in it; elsewhere: not comparable
                uint64_t at = UINT64_MAX;
                for (int k = 0; k < NBUF; k++)
                    if (bits - (uint64_t)bufs[k] <= BUF_BYTES[k])
                        at = (uint64_t)(k + 1) << 48 | (bits - (uint64_t)bufs[k]);
                bits = at;
            }
            fwrite(&bits, sizeof bits, 1, o);
        }
        for (int k = 0; k < NBUF; k++) fwrite(bufs[k], 1, BUF_BYTES[k], o);
        return fclose(o) != 0;
    }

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

    if (THREADS > 1) {  // the other threads' arguments: their view of each buffer, stride bytes further
        for (int t = 0; t < THREADS; t++) {
            thread_cpu[t] = atoi(argv[4 + t]);
            for (int i = 0; i < 6; i++) {
                thread_args[t][i] = args[i];
                if (ARG_KIND[i] == 2) thread_args[t][i] += (uint64_t)t * BUF_STRIDE[ARG_VALUE[i]];
                if (ARG_KIND[i] == 3) thread_args[t][i] += (uint64_t)t * BUF_STRIDE[ARG_VALUE[i] >> 32];
            }
        }
        memcpy(shared_fargs, fargs, sizeof fargs);
        pin(thread_cpu[0]);
        pthread_t th[THREADS > 1 ? THREADS : 1];
        for (int t = 1; t < THREADS; t++) pthread_create(&th[t], NULL, worker, (void *)(long)t);
        thread_ticks = malloc(sizeof(uint64_t) * (size_t)reps);
        shared_reps = reps;
    }

    double *cycles_of = malloc(sizeof(double) * (size_t)trials), *ghz_of = malloc(sizeof(double) * (size_t)trials);
    double *ticks_of = malloc(sizeof(double) * (size_t)trials), *ratio_of = malloc(sizeof(double) * (size_t)trials);
    if (!cycles_of || !ghz_of || !ticks_of || !ratio_of) { perror("malloc"); return 1; }
    long rejected = 0;  // trials whose clock changed between the two calibrations: done again
    for (long t = 0; t < trials; t++) {
        double r0, g0, r1, g1;
        uint64_t fastest = UINT64_MAX;
        if (THREADS > 1) {  // thread 0 here: restores the data between the calls of everyone
            meet();  // the workers start the trial
            meet();
            clock_ratio(&r0, &g0);
            for (long r = 0; r < reps; r++) {
                for (int g = 0; g < NGLOBAL; g++)
                    if (RESTORE[g]) memcpy((void *)table[2 * g], saved[g], table[2 * g + 1]);
                refresh(bufs, images);
                meet();
                uint64_t t0 = tsc_start();
                FN(args[0], args[1], args[2], args[3], args[4], args[5], fargs[0], fargs[1], fargs[2], fargs[3],
                   fargs[4], fargs[5], fargs[6], fargs[7]);
                uint64_t t1 = tsc_stop();
                thread_ticks[r] = t1 - t0 > empty ? t1 - t0 - empty : 0;
                meet();
            }
            meet();
            clock_ratio(&r1, &g1);
            qsort(thread_ticks, (size_t)reps, sizeof(uint64_t), compare_u64);
            fastest = thread_ticks[reps / 2];
        }
        else clock_ratio(&r0, &g0);
        for (long r = 0; r < (THREADS > 1 ? 0 : reps); r++) {
            for (int g = 0; g < NGLOBAL; g++)
                if (RESTORE[g]) memcpy((void *)table[2 * g], saved[g], table[2 * g + 1]);
            refresh(bufs, images);
            uint64_t t0 = tsc_start();
            FN(args[0], args[1], args[2], args[3], args[4], args[5], fargs[0], fargs[1], fargs[2], fargs[3], fargs[4], fargs[5], fargs[6], fargs[7]);
            uint64_t t1 = tsc_stop();
            uint64_t d = t1 - t0 > empty ? t1 - t0 - empty : 0;
            if (d < fastest) fastest = d;
        }
        if (THREADS <= 1) clock_ratio(&r1, &g1);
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
    if (THREADS > 1) {
        stop_threads = 1;
        meet();
    }
    printf("%.1f %.3f %.1f %.4f %llu %ld", cycles_of[mid], ghz_of[mid], ticks_of[mid], ratio_of[mid],
           (unsigned long long)empty, rejected);
    // the counted calls: passes of their own, after the timed ones (the ioctl around each call
    // enters the kernel, which disturbs the caches and predictors: kept out of the timing). One
    // pass per group: cycles, instructions, mispredictions; then each group of CPULANG_PMU_RAW
    const char *env = getenv("CPULANG_PMU");
    const char *raw = getenv("CPULANG_PMU_RAW");
    uint64_t pmu = env && *env && THREADS <= 1 ? strtoull(env, NULL, 10) : 0;
    int counting = pmu != 0;
    for (int group = 0;; group++) {
        uint64_t cfg[EV_MAX];
        int n = 0, generic = group == 0;
        if (generic) {
            cfg[0] = PERF_COUNT_HW_CPU_CYCLES, cfg[1] = PERF_COUNT_HW_INSTRUCTIONS, cfg[2] = PERF_COUNT_HW_BRANCH_MISSES;
            n = 3;
        } else {
            if (!raw || !*raw) break;
            while (*raw && *raw != ';' && n < EV_MAX) {
                char *end;
                cfg[n++] = strtoull(raw, &end, 0);
                raw = *end == ',' ? end + 1 : end;
            }
            if (*raw == ';') raw++;
        }
        int fds[EV_MAX];
        int leader = counting ? group_open(pmu, cfg, generic, n, fds) : -1;
        double base[EV_MAX], per_call[EV_MAX];
        if (leader >= 0) {
            for (int r = 0; r < 1000; r++) {  // an empty call's counts, subtracted
                group_on(leader);
                cpulang_bench_empty();
                group_off(leader);
            }
            group_take(leader, n, 1000.0, base);
            long calls = generic ? reps * trials : reps;
            for (long r = 0; r < calls; r++) {
                for (int g = 0; g < NGLOBAL; g++)
                    if (RESTORE[g]) memcpy((void *)table[2 * g], saved[g], table[2 * g + 1]);
                refresh(bufs, images);
                group_on(leader);
                FN(args[0], args[1], args[2], args[3], args[4], args[5], fargs[0], fargs[1], fargs[2], fargs[3],
                   fargs[4], fargs[5], fargs[6], fargs[7]);
                group_off(leader);
            }
            group_take(leader, n, (double)calls, per_call);
            for (int e = 0; e < n; e++) close(fds[e]);
        }
        for (int e = 0; e < n; e++) {
            double v = leader >= 0 && per_call[e] >= 0 ? per_call[e] - base[e] : -1;
            printf(" %.2f", leader < 0 ? -1.0 : v > 0 ? v : 0.0);
        }
        if (generic && leader < 0) counting = 0;  // no right: the raw groups print -1 too
    }
    printf("\n");
    return 0;
}
