// std.math en C : la référence de `cpu-lang bench src/cpu_lang/lib/std/math.cl --against`.
//
// La boucle qu'un programmeur C écrit autour de la libm de glibc. À -O2, un appel par élément
// (expf, exp, logf, log, sin, cos, tanh : moins d'un ULP) ; à -O3 -ffast-math, gcc appelle
// les versions vectorielles de libmvec (_ZGVdN8v_expf...), 8 voies AVX2 à la fois.
#include <math.h>
#include <stdint.h>

void exp_all_f32(float *dst, const float *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = expf(a[i]);
}

void exp_all_f64(double *dst, const double *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = exp(a[i]);
}

void log_all_f32(float *dst, const float *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = logf(a[i]);
}

void log_all_f64(double *dst, const double *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = log(a[i]);
}

// exp_fast : la même expf / exp, rien de plus rapide en C sans perdre la précision
void exp_fast_all_f32(float *dst, const float *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = expf(a[i]);
}

void exp_fast_all_f64(double *dst, const double *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = exp(a[i]);
}

void sin_all_f64(double *dst, const double *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = sin(a[i]);
}

void cos_all_f64(double *dst, const double *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = cos(a[i]);
}

void tanh_all_f64(double *dst, const double *a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = tanh(a[i]);
}
