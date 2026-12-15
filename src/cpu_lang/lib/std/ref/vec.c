// std.vec en C : la référence de `cpu-lang bench src/cpu_lang/lib/std/vec.cl --against`.
// c[i] = a[i] op b[i], sans `restrict` : c pourrait recouvrir a ou b. gcc 15 les garde scalaires
// à -O2, et les vectorise à -O3, derrière un test de recouvrement à l'exécution.
#include <stdint.h>

void add_f32(const float *a, const float *b, float *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] + b[i];
}

void mul_f32(const float *a, const float *b, float *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] * b[i];
}

void fma_f32(const float *a, const float *b, float *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] * b[i] + c[i];
}

void copy_f32(float *d, const float *s, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) d[i] = s[i];
}

void add_f64(const double *a, const double *b, double *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] + b[i];
}
