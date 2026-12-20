// bench/sstack.cl en C : mêmes noms, mêmes signatures (une tranche : l'adresse, puis la longueur).
// Les trois font malloc et free pour chaque requête : ce qu'un programme C écrit sans arène.
#include <stdint.h>
#include <stdlib.h>

static uint64_t len_of(uint64_t r) { return 8 + (r * 37 + (r >> 3)) % 57; }

__attribute__((noinline)) static uint64_t work(uint8_t *p, const uint8_t *s, uint64_t at, uint64_t len) {
    p[0] = s[at] - 32;
    p[len - 1] = s[at + len - 1] - 32;
    return (uint64_t)p[0] + p[len - 1];
}

static uint64_t upper(const uint8_t *s, uint64_t m, uint64_t n) {
    (void)m;
    uint64_t acc = 0;
    for (uint64_t r = 0; r < n; r++) {
        uint64_t len = len_of(r), at = (r * 13) & 65407;
        uint8_t *p = malloc(len);
        if (!p) return 0;
        acc += work(p, s, at, len);
        free(p);
    }
    return acc;
}

uint64_t upper_sstack(const uint8_t *s, uint64_t m, uint64_t n) { return upper(s, m, n); }
uint64_t upper_arena(const uint8_t *s, uint64_t m, uint64_t n) { return upper(s, m, n); }
uint64_t upper_heap(const uint8_t *s, uint64_t m, uint64_t n) { return upper(s, m, n); }
