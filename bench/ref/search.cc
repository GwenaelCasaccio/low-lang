// bench/search.cl en C++ : mêmes noms, mêmes signatures.
#include <algorithm>
#include <cstdint>
#include <cstring>

extern "C" {

uint64_t search_1k(const uint32_t *a, uint64_t n, const uint32_t *keys, uint64_t count) {
    uint64_t total = 0;
    for (uint64_t i = 0; i < count; i++) total += std::lower_bound(a, a + n, keys[i]) - a;
    return total;
}

uint64_t search_64k(const uint32_t *a, uint64_t n, const uint32_t *keys, uint64_t count) {
    uint64_t total = 0;
    for (uint64_t i = 0; i < count; i++) total += std::lower_bound(a, a + n, keys[i]) - a;
    return total;
}

uint64_t search_4m(const uint32_t *a, uint64_t n, const uint32_t *keys, uint64_t count) {
    uint64_t total = 0;
    for (uint64_t i = 0; i < count; i++) total += std::lower_bound(a, a + n, keys[i]) - a;
    return total;
}

uint64_t partition_u32(const uint32_t *src, uint32_t *a, uint64_t n) {
    memcpy(a, src, n * sizeof *a);
    return std::partition(a, a + n, [](uint32_t x) { return x < 500; }) - a;
}

uint64_t unique_u32(const uint32_t *src, uint32_t *a, uint64_t n) {
    memcpy(a, src, n * sizeof *a);
    return std::unique(a, a + n) - a;
}

uint64_t unique_random_u32(const uint32_t *src, uint32_t *a, uint64_t n) {
    memcpy(a, src, n * sizeof *a);
    return std::unique(a, a + n) - a;
}

void reverse_u32(const uint32_t *src, uint32_t *a, uint64_t n) {
    memcpy(a, src, n * sizeof *a);
    std::reverse(a, a + n);
}

void rotate_u32(const uint32_t *src, uint32_t *a, uint64_t n) {
    memcpy(a, src, n * sizeof *a);
    std::rotate(a, a + 5000, a + n);
}

}
