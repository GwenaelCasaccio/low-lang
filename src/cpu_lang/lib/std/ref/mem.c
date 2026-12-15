// std.mem en C : la référence de `cpu-lang bench src/cpu_lang/lib/std/mem.cl --against`.
// La boucle écrite en C, sans `restrict` : gcc 15 la garde scalaire à -O2, la vectorise à -O3, et
// n'appelle memcpy ni à l'un ni à l'autre. Le memcpy de la glibc n'est donc pas mesuré ici.
#include <stdint.h>

void copy_u8(uint8_t *dst, const uint8_t *src, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = src[i];
}
