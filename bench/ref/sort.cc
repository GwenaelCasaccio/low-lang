// bench/sort.cl en C++ : mêmes noms, mêmes signatures.
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>

static int by_value(const void *x, const void *y) {
    uint32_t a = *static_cast<const uint32_t *>(x), b = *static_cast<const uint32_t *>(y);
    return (a > b) - (a < b);
}

extern "C" {

void sort_random_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::sort(a, a + n);
}

void sort_random_u64(const uint64_t *src, uint64_t *a, uint64_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::sort(a, a + n);
}

void sort_random_f32(const float *src, float *a, float *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::sort(a, a + n);
}

void sort_sorted_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::sort(a, a + n);
}

void sort_by_random_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::sort(a, a + n);
}

void sort_by_few_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::sort(a, a + n);
}

void sort_by_sorted_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::sort(a, a + n);
}

void stable_random_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::stable_sort(a, a + n);
}

void stable_sorted_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    std::stable_sort(a, a + n);
}

void qsort_random_u32(const uint32_t *src, uint32_t *a, uint32_t *tmp, uint64_t n) {
    (void)tmp;
    memcpy(a, src, n * sizeof *a);
    qsort(a, n, sizeof *a, by_value);
}
}
