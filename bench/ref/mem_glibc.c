// Les mêmes appels que bench/mem_glibc.cl, à la glibc. La taille passe par une variable que gcc ne
// connaît pas, et le résultat par une barrière : l'appel reste un appel.
#include <stdint.h>
#include <string.h>

#define KEEP(x) __asm__ volatile("" : : "r"(x) : "memory")

void copy_16(uint8_t *dst, const uint8_t *src, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memcpy(dst, src, n); KEEP(dst); }
}

void fill_16(uint8_t *dst, uint8_t x, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memset(dst, x, n); KEEP(dst); }
}

int64_t compare_16(const uint8_t *a, const uint8_t *b, uint64_t n, uint64_t turns) {
    int64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memcmp(a, b, n); }
    return total;
}

uint64_t find_16(const uint8_t *a, uint8_t x, uint64_t n, uint64_t turns) {
    uint64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memchr(a, x, n) != 0; }
    return total;
}

void copy_256(uint8_t *dst, const uint8_t *src, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memcpy(dst, src, n); KEEP(dst); }
}

void fill_256(uint8_t *dst, uint8_t x, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memset(dst, x, n); KEEP(dst); }
}

int64_t compare_256(const uint8_t *a, const uint8_t *b, uint64_t n, uint64_t turns) {
    int64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memcmp(a, b, n); }
    return total;
}

uint64_t find_256(const uint8_t *a, uint8_t x, uint64_t n, uint64_t turns) {
    uint64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memchr(a, x, n) != 0; }
    return total;
}

void copy_4k(uint8_t *dst, const uint8_t *src, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memcpy(dst, src, n); KEEP(dst); }
}

void fill_4k(uint8_t *dst, uint8_t x, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memset(dst, x, n); KEEP(dst); }
}

int64_t compare_4k(const uint8_t *a, const uint8_t *b, uint64_t n, uint64_t turns) {
    int64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memcmp(a, b, n); }
    return total;
}

uint64_t find_4k(const uint8_t *a, uint8_t x, uint64_t n, uint64_t turns) {
    uint64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memchr(a, x, n) != 0; }
    return total;
}

void copy_1m(uint8_t *dst, const uint8_t *src, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memcpy(dst, src, n); KEEP(dst); }
}

void fill_1m(uint8_t *dst, uint8_t x, uint64_t n, uint64_t turns) {
    for (uint64_t k = 0; k < turns; k++) { memset(dst, x, n); KEEP(dst); }
}

int64_t compare_1m(const uint8_t *a, const uint8_t *b, uint64_t n, uint64_t turns) {
    int64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memcmp(a, b, n); }
    return total;
}

uint64_t find_1m(const uint8_t *a, uint8_t x, uint64_t n, uint64_t turns) {
    uint64_t total = 0;
    for (uint64_t k = 0; k < turns; k++) { KEEP(a); total += memchr(a, x, n) != 0; }
    return total;
}
