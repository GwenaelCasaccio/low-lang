// std.alloc en C : la référence de `cpu-lang bench src/cpu_lang/lib/std/alloc.cl --against`.
// heap_churn : un bloc de 16 o pris puis rendu, n fois, par malloc et free (la glibc, son
// tcache). La somme des adresses garde chaque bloc vivant jusqu'à son free.
#include <stdint.h>
#include <stdlib.h>

uint64_t heap_churn(uint64_t n) {
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) {
        void *p = malloc(16);
        s += (uint64_t)p;
        __asm__ volatile("" : : "r"(p) : "memory");
        free(p);
    }
    return s;
}
