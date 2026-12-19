// Banc de ping-pong entre cœurs (#594) : latence d'un transfert de ligne, et partage d'un verrou.
// Un outil de calibrage du modèle de cohérence (sim/mpmd.py), en C : gcc -O2 -pthread pingpong.c
//   pingpong freq CPU                  : GHz du cœur (chaîne d'additions dépendantes)
//   pingpong pp CPU_A CPU_B            : aller simple (ns), store/load, lock xadd, avec pause
//   pingpong lock N CPU...             : N threads, verrou à pause ; prises qui changent de thread
#define _GNU_SOURCE
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1e9 + t.tv_nsec;
}

static void pin(int cpu) {
    cpu_set_t s;
    CPU_ZERO(&s);
    CPU_SET(cpu, &s);
    if (sched_setaffinity(0, sizeof s, &s)) { perror("sched_setaffinity"); exit(1); }
}

static double freq(int cpu) {
    pin(cpu);
    double best = 0;
    for (int t = 0; t < 5; t++) {
        uint64_t x = 0, n = 200000000;
        double a = now_ns();
        for (uint64_t i = 0; i < n; i++) __asm__ volatile("add $1, %0" : "+r"(x));
        double ghz = n / (now_ns() - a);
        if (ghz > best) best = ghz;
    }
    return best;
}

static _Alignas(64) _Atomic uint64_t word;
static _Alignas(64) char pad[64];
static int cpus[16];
static uint64_t rounds;
static int mode;  // 0: store/load, 1: lock xadd
static int with_pause;  // the waiting side pauses between two loads
static _Atomic int go;

static void *side(void *arg) {
    int me = (int)(intptr_t)arg;
    pin(cpus[me]);
    atomic_fetch_add(&go, 1);
    while (atomic_load(&go) < 2) {}
    for (uint64_t i = 0; i < rounds; i++) {
        uint64_t want = 2 * i + me;
        while (atomic_load_explicit(&word, memory_order_acquire) != want) if (with_pause) __builtin_ia32_pause();
        if (mode) atomic_fetch_add_explicit(&word, 1, memory_order_seq_cst);
        else atomic_store_explicit(&word, want + 1, memory_order_release);
    }
    return 0;
}

static double pp(int m) {
    double best = 1e18;
    for (int t = 0; t < 7; t++) {
        mode = m; word = 0; go = 0;
        pthread_t a, b;
        double s = now_ns();
        pthread_create(&a, 0, side, (void *)0);
        pthread_create(&b, 0, side, (void *)1);
        pthread_join(a, 0);
        pthread_join(b, 0);
        double one = (now_ns() - s) / (2.0 * rounds);  // one way: half a round trip
        if (one < best) best = one;
    }
    return best;
}

// the lock: 0 free, 1 taken ; spin = pause then load until 0, then cmpxchg
static _Alignas(64) _Atomic uint64_t lockw;
static _Alignas(64) uint64_t counter;
static _Alignas(64) _Atomic int last_owner;
static uint64_t handoffs[16], taken[16];
static int nthreads;

static void *locker(void *arg) {
    int me = (int)(intptr_t)arg;
    pin(cpus[me]);
    atomic_fetch_add(&go, 1);
    while (atomic_load(&go) < nthreads) {}
    for (uint64_t i = 0; i < rounds; i++) {
        for (;;) {
            uint64_t free_ = 0;
            if (atomic_compare_exchange_weak_explicit(&lockw, &free_, 1, memory_order_acquire, memory_order_relaxed)) break;
            do __builtin_ia32_pause(); while (atomic_load_explicit(&lockw, memory_order_relaxed));
        }
        counter += 1;
        int prev = atomic_load_explicit(&last_owner, memory_order_relaxed);
        if (prev != me) handoffs[me]++;
        taken[me]++;
        atomic_store_explicit(&last_owner, me, memory_order_relaxed);
        atomic_store_explicit(&lockw, 0, memory_order_release);
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc >= 3 && !strcmp(argv[1], "freq")) {
        printf("%.3f\n", freq(atoi(argv[2])));
        return 0;
    }
    if (argc >= 4 && !strcmp(argv[1], "pp")) {
        cpus[0] = atoi(argv[2]); cpus[1] = atoi(argv[3]);
        rounds = 200000;
        double plain = pp(0), locked = pp(1);
        with_pause = 1;
        double paused = pp(0);
        printf("%d %d plain %.1f ns locked %.1f ns  (pause in the wait: %.1f ns)\n", cpus[0], cpus[1], plain, locked, paused);
        return 0;
    }
    if (argc >= 4 && !strcmp(argv[1], "lock")) {
        nthreads = atoi(argv[2]);
        for (int k = 0; k < nthreads; k++) cpus[k] = atoi(argv[3 + k]);
        rounds = 200000;
        double best = 1e18, frac = 0;
        for (int t = 0; t < 5; t++) {
            lockw = 0; counter = 0; go = 0; last_owner = -1;
            memset(handoffs, 0, sizeof handoffs); memset(taken, 0, sizeof taken);
            pthread_t th[16];
            double s = now_ns();
            for (int k = 0; k < nthreads; k++) pthread_create(&th[k], 0, locker, (void *)(intptr_t)k);
            for (int k = 0; k < nthreads; k++) pthread_join(th[k], 0);
            double per = (now_ns() - s) / (nthreads * (double)rounds);
            uint64_t h = 0;
            for (int k = 0; k < nthreads; k++) h += handoffs[k];
            if (per < best) { best = per; frac = h / (double)(nthreads * rounds); }
        }
        printf("lock %d threads: %.1f ns per acquisition, %.3f of them change thread\n", nthreads, best, frac);
        return 0;
    }
    fprintf(stderr, "usage: pingpong freq CPU | pp A B | lock N CPU...\n");
    return 2;
}
