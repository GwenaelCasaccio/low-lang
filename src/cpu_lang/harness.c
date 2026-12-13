// Benchmark harness generated around a cpu-lang function.
// Counts user-space PMU events (perf_event_open) around `reps` calls, keeps the best of `trials`.
//
//   usage: bench <pmu_type> <count> <reps> <trials>
//   output: one line "cycles instructions branch_misses l1d_misses" (per call, -1 if unavailable)
#define _GNU_SOURCE
#include <linux/perf_event.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <unistd.h>

// --- generated -------------------------------------------------------------
#define FN @FN@
#define NBUF @NBUF@
#define BUF_SCALE @BUF_SCALE@
static const int ARG_KIND[6] = {@ARG_KIND@};  // 0: zero, 1: count, 2+k: buffer k
static const size_t BUF_OFFSET[] = {@BUF_OFFSET@};  // bytes after a page boundary (@data x.offset)
// ---------------------------------------------------------------------------

extern void FN(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);
// the function through a pointer at file scope: its name may be that of a local of main (f, p, n)
static __typeof__(FN) *const cl_fn = FN;
#undef FN
#define FN cl_fn

enum { EV_CYCLES, EV_INSTR, EV_BRMISS, EV_L1DMISS, EV_COUNT };

static int open_event(uint32_t type, uint64_t config, int group) {
    struct perf_event_attr a;
    memset(&a, 0, sizeof a);
    a.size = sizeof a;
    a.type = type;
    a.config = config;
    a.disabled = group == -1;
    a.exclude_kernel = 1;
    a.exclude_hv = 1;
    a.read_format = PERF_FORMAT_GROUP;
    return (int)syscall(SYS_perf_event_open, &a, 0, -1, group, 0);
}

int main(int argc, char **argv) {
    if (argc != 5) {
        fprintf(stderr, "usage: %s pmu_type count reps trials\n", argv[0]);
        return 2;
    }
    uint64_t ext = strtoull(argv[1], NULL, 10) << 32;  // hybrid CPUs: select the PMU (cpu_core)
    uint64_t count = strtoull(argv[2], NULL, 10);
    long reps = atol(argv[3]);
    long trials = atol(argv[4]);

    size_t bytes = (size_t)(count * BUF_SCALE + 8192 + 63) & ~(size_t)63;
    uint64_t bufs[NBUF > 0 ? NBUF : 1];
    for (int k = 0; k < NBUF; k++) {
        size_t total = (bytes + 4096 + 4095) & ~(size_t)4095;  // aligned_alloc: a multiple of the alignment
        float *p = aligned_alloc(4096, total);  // same page position as the simulation
        if (!p) { perror("aligned_alloc"); return 1; }
        for (size_t i = 0; i < total / sizeof(float); i++) p[i] = 1.0f / (float)(1 + i % 7);
        bufs[k] = (uint64_t)p + BUF_OFFSET[k];
    }
    uint64_t args[6];
    for (int i = 0; i < 6; i++)
        args[i] = ARG_KIND[i] == 0 ? 0 : ARG_KIND[i] == 1 ? count : bufs[ARG_KIND[i] - 2];

    const uint64_t cfg[EV_COUNT] = {
        PERF_COUNT_HW_CPU_CYCLES,
        PERF_COUNT_HW_INSTRUCTIONS,
        PERF_COUNT_HW_BRANCH_MISSES,
        PERF_COUNT_HW_CACHE_L1D | (PERF_COUNT_HW_CACHE_OP_READ << 8) | (PERF_COUNT_HW_CACHE_RESULT_MISS << 16),
    };
    const uint32_t type[EV_COUNT] = {PERF_TYPE_HARDWARE, PERF_TYPE_HARDWARE, PERF_TYPE_HARDWARE, PERF_TYPE_HW_CACHE};
    int slot[EV_COUNT];
    int leader = -1, n = 0;
    for (int e = 0; e < EV_COUNT; e++) {
        int fd = open_event(type[e], cfg[e] | ext, leader);
        if (fd < 0 && e == EV_CYCLES) {
            perror("perf_event_open (vérifier kernel.perf_event_paranoid)");
            return 3;
        }
        slot[e] = fd < 0 ? -1 : n++;
        if (leader == -1) leader = fd;
    }

    double best[EV_COUNT];
    for (int e = 0; e < EV_COUNT; e++) best[e] = -1;
    for (long t = 0; t < trials; t++) {
        struct { uint64_t nr; uint64_t v[EV_COUNT]; } data;
        ioctl(leader, PERF_EVENT_IOC_RESET, PERF_IOC_FLAG_GROUP);
        ioctl(leader, PERF_EVENT_IOC_ENABLE, PERF_IOC_FLAG_GROUP);
        for (long r = 0; r < reps; r++) FN(args[0], args[1], args[2], args[3], args[4], args[5]);
        ioctl(leader, PERF_EVENT_IOC_DISABLE, PERF_IOC_FLAG_GROUP);
        if (read(leader, &data, sizeof data) < (ssize_t)sizeof(uint64_t)) { perror("read"); return 1; }
        double cycles = (double)data.v[slot[EV_CYCLES]] / (double)reps;
        if (best[EV_CYCLES] < 0 || cycles < best[EV_CYCLES]) {
            for (int e = 0; e < EV_COUNT; e++)
                best[e] = slot[e] < 0 ? -1 : (double)data.v[slot[e]] / (double)reps;
        }
    }
    printf("%.3f %.3f %.3f %.3f\n", best[EV_CYCLES], best[EV_INSTR], best[EV_BRMISS], best[EV_L1DMISS]);
    return 0;
}
