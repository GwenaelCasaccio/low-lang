// std.str en C : la référence de `cpu-lang bench src/cpu_lang/lib/std/str.cl --against`.
// Une tranche slice<u8> arrive en deux registres, l'adresse puis la longueur : ici deux paramètres.
// La boucle écrite en C ; la glibc (memcmp, memchr) serait une autre référence, en assembleur.
#include <stdbool.h>
#include <stdint.h>

bool str_eq(const uint8_t *a, uint64_t alen, const uint8_t *b, uint64_t blen) {
    if (alen != blen) return false;
    uint64_t i = 0;
    while (i < alen && a[i] == b[i]) i++;
    return i == alen;
}

uint64_t str_hash(const uint8_t *s, uint64_t len) {
    uint64_t h = 14695981039346656037ULL;  // FNV-1a
    for (uint64_t i = 0; i < len; i++) {
        h ^= s[i];
        h *= 1099511628211ULL;
    }
    return h;
}

uint64_t str_find(const uint8_t *s, uint64_t len, uint8_t c) {
    uint64_t i = 0;
    while (i < len && s[i] != c) i++;
    return i;
}
