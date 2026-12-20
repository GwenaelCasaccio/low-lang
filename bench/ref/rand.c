// bench/rand.cl en C : mêmes noms, mêmes signatures. xoshiro256** recopié de
// xoshiro256starstar.c (Blackman et Vigna), PCG64 de pcg64_random_r (O'Neill) sur __uint128_t.
#include <stdint.h>

static uint64_t splitmix(uint64_t *x) {
    uint64_t z = (*x += 0x9e3779b97f4a7c15u);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9u;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebu;
    return z ^ (z >> 31);
}

static inline uint64_t rotl(uint64_t x, int k) { return (x << k) | (x >> (64 - k)); }

typedef struct { uint64_t s[4]; } Xoshiro;

static Xoshiro xoshiro_seed(uint64_t seed) {
    Xoshiro r;
    for (int k = 0; k < 4; k++) r.s[k] = splitmix(&seed);
    return r;
}

static inline uint64_t xoshiro_next(Xoshiro *r) {
    uint64_t *s = r->s;
    const uint64_t result = rotl(s[1] * 5, 7) * 9;
    const uint64_t t = s[1] << 17;
    s[2] ^= s[0];
    s[3] ^= s[1];
    s[1] ^= s[2];
    s[0] ^= s[3];
    s[2] ^= t;
    s[3] = rotl(s[3], 45);
    return result;
}

static inline uint64_t xoshiro_below(Xoshiro *r, uint64_t n) {  // Lemire
    __uint128_t m = (__uint128_t)xoshiro_next(r) * n;
    uint64_t lo = (uint64_t)m;
    if (lo < n) {
        uint64_t floor = -n % n;
        while (lo < floor) {
            m = (__uint128_t)xoshiro_next(r) * n;
            lo = (uint64_t)m;
        }
    }
    return (uint64_t)(m >> 64);
}

typedef struct { __uint128_t state, inc; } Pcg;

#define PCG_MUL (((__uint128_t)2549297995355413924u << 64) + 4865540595714422341u)

static inline void pcg_step(Pcg *p) { p->state = p->state * PCG_MUL + p->inc; }

static Pcg pcg_seed(uint64_t seed) {
    uint64_t a = splitmix(&seed), b = splitmix(&seed), c = splitmix(&seed), d = splitmix(&seed);
    Pcg p;
    p.state = 0;
    p.inc = ((((__uint128_t)d << 64) | c) << 1) | 1;
    pcg_step(&p);
    p.state += ((__uint128_t)b << 64) | a;
    pcg_step(&p);
    return p;
}

static inline uint64_t pcg_next(Pcg *p) {
    pcg_step(p);
    uint64_t hi = (uint64_t)(p->state >> 64);
    uint64_t x = hi ^ (uint64_t)p->state;
    unsigned k = hi >> 58;
    return (x >> k) | (x << ((64 - k) & 63));
}

static uint64_t out[65536];

uint64_t xoshiro_sum(uint64_t n) {
    Xoshiro r = xoshiro_seed(42);
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) s += xoshiro_next(&r);
    return s;
}

uint64_t pcg_sum(uint64_t n) {
    Pcg p = pcg_seed(42);
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) s += pcg_next(&p);
    return s;
}

uint64_t below_sum(uint64_t n) {
    Xoshiro r = xoshiro_seed(42);
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) s += xoshiro_below(&r, 1000);
    return s;
}

uint64_t unit_sum(uint64_t n) {
    Xoshiro r = xoshiro_seed(42);
    double s = 0.0;
    for (uint64_t i = 0; i < n; i++) s += (double)(xoshiro_next(&r) >> 11) * 0x1.0p-53;
    return (uint64_t)s;
}

uint64_t fill(uint64_t n) {
    Xoshiro r = xoshiro_seed(42);
    for (uint64_t i = 0; i < n; i++) out[i] = xoshiro_next(&r);
    uint64_t x = 0;
    for (uint64_t k = 0; k < n; k++) x ^= out[k];
    return x;
}
