// examples/alloc_vs_malloc.c : le banc C de examples/alloc_vs_malloc.cl (le mode d'emploi y est).
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <x86intrin.h>

uint64_t cl_churn(uint64_t n);

__attribute__((noinline)) uint64_t c_churn(uint64_t n) {
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) {
        void *p = malloc(16);
        s += (uint64_t)p;
        __asm__ volatile("" : : "r"(p) : "memory");
        free(p);
    }
    return s;
}

static double best(uint64_t (*f)(uint64_t), uint64_t n) {
    double b = 1e30;
    unsigned aux;
    for (int t = 0; t < 30; t++) {
        uint64_t a = __rdtscp(&aux);
        f(n);
        uint64_t z = __rdtscp(&aux);
        double c = (double)(z - a) / n;
        if (c < b) b = c;
    }
    return b;
}

int main(void) {
    const uint64_t n = 100000;
    double cl = 1e30, c = 1e30;
    for (int round = 0; round < 5; round++) {
        double x = best(cl_churn, n), y = best(c_churn, n);
        if (x < cl) cl = x;
        if (y < c) c = y;
    }
    printf("cpu-lang %.2f  C %.2f  (ticks TSC / paire, rapport %.2f)\n", cl, c, c / cl);
    return 0;
}
