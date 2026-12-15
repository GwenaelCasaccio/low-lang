// std.reduce en C : la référence de `cpu-lang bench src/cpu_lang/lib/std/reduce.cl --against`.
//
// La boucle qu'un programmeur C écrit, compilée par gcc -O2 pour la machine (-march=native),
// sans -ffast-math : gcc ne réordonne pas une somme de flottants, et la garde scalaire (une
// addition par élément, chaînée). Les versions cpu-lang réordonnent, écrit dans leur source
// (plusieurs accumulateurs, des vecteurs) : c'est ce que le rapport mesure.
#include <stdint.h>

float sum_f32(const float *a, uint64_t n) {
    float s = 0;
    for (uint64_t i = 0; i < n; i++) s += a[i];
    return s;
}

double sum_f64(const double *a, uint64_t n) {
    double s = 0;
    for (uint64_t i = 0; i < n; i++) s += a[i];
    return s;
}

uint64_t sum_u64(const uint64_t *a, uint64_t n) {
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) s += a[i];
    return s;
}

uint32_t sum_u32(const uint32_t *a, uint64_t n) {
    uint32_t s = 0;
    for (uint64_t i = 0; i < n; i++) s += a[i];
    return s;
}

float dot_f32(const float *a, const float *b, uint64_t n) {
    float s = 0;
    for (uint64_t i = 0; i < n; i++) s += a[i] * b[i];
    return s;
}

float max_f32(const float *a, uint64_t n) {
    float m = a[0];
    for (uint64_t i = 1; i < n; i++) m = a[i] > m ? a[i] : m;
    return m;
}

float min_f32(const float *a, uint64_t n) {
    float m = a[0];
    for (uint64_t i = 1; i < n; i++) m = a[i] < m ? a[i] : m;
    return m;
}
