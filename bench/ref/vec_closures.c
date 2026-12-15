// bench/vec_closures.cl en C : la boucle qu'un programmeur écrit, sans `restrict` (c pourrait
// recouvrir a ou b ; gcc -O3 vectorise derrière un test de recouvrement).
#include <stdint.h>

void zip_add_f32(const float *a, const float *b, float *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] + b[i];
}

void zip_add_f64(const double *a, const double *b, double *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] + b[i];
}

void zip_xor_u32(const uint32_t *a, const uint32_t *b, uint32_t *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] ^ b[i];
}

void map_scale_f32(const float *a, float *c, uint64_t n, float k) {
    for (uint64_t i = 0; i < n; i++) c[i] = a[i] * k + 1.0f;
}

void scan_add_u64(const uint64_t *a, uint64_t *c, uint64_t n) {
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) c[i] = s += a[i];
}

void scan_add_f32(const float *a, float *c, uint64_t n) {
    float s = 0;
    for (uint64_t i = 0; i < n; i++) c[i] = s += a[i];
}
