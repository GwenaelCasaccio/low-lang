// bench/text.cl en C : mêmes noms, mêmes signatures (une tranche : l'adresse, puis la longueur).
#define _GNU_SOURCE
#include <stdint.h>
#include <string.h>

uint64_t find_far(const uint8_t *s, uint64_t n, const uint8_t *what, uint64_t m) {
    const uint8_t *at = memmem(s, n, what, m);
    return at ? (uint64_t)(at - s) : n;
}

static uint64_t split(const uint8_t *s, uint64_t n, uint8_t c) {
    uint64_t total = 0;
    const uint8_t *end = s + n;
    for (;;) {
        const uint8_t *at = memchr(s, c, end - s);
        uint64_t len = (at ? at : end) - s;
        total = (total ^ len) * 31;
        if (!at) return total;
        s = at + 1;
    }
}

uint64_t split_short(const uint8_t *s, uint64_t n, uint8_t c) { return split(s, n, c); }
uint64_t split_long(const uint8_t *s, uint64_t n, uint8_t c) { return split(s, n, c); }

// Un test par caractère, d'après la table 3-7 d'Unicode
static uint64_t valid(const uint8_t *p, uint64_t n) {
    uint64_t i = 0;
    while (i < n) {
        uint8_t c = p[i];
        if (c < 0x80) { i++; continue; }
        if (c < 0xC2 || c > 0xF4) return 0;
        uint64_t more = c < 0xE0 ? 1 : c < 0xF0 ? 2 : 3;
        if (i + more >= n) return 0;
        uint8_t lo = c == 0xE0 ? 0xA0 : c == 0xF0 ? 0x90 : 0x80;
        uint8_t hi = c == 0xED ? 0x9F : c == 0xF4 ? 0x8F : 0xBF;
        if (p[i + 1] < lo || p[i + 1] > hi) return 0;
        for (uint64_t k = 2; k <= more; k++)
            if ((p[i + k] & 0xC0) != 0x80) return 0;
        i += more + 1;
    }
    return 1;
}

uint64_t utf8_ascii(const uint8_t *s, uint64_t n) { return valid(s, n); }

uint64_t utf8_mixed(uint8_t *p, uint64_t n) {
    for (uint64_t i = 0; i + 1 < n; i += 4) { p[i] = 0xC3; p[i + 1] = 0xA9; }
    return valid(p, n);
}

uint64_t utf8_length(const uint8_t *s, uint64_t n) {
    uint64_t total = 0;
    for (uint64_t i = 0; i < n; i++) total += (s[i] & 0xC0) != 0x80;
    return total;
}
