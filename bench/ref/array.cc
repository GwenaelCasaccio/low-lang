// bench/array.cl en C++ : mêmes noms, mêmes signatures (mem ne sert pas : std::vector a malloc).
#include <cstdint>
#include <vector>

// Le tableau est vu de l'extérieur : sinon gcc ôte les écritures que personne ne relit.
template <class T> static void seen(std::vector<T> &v) { asm volatile("" : : "r"(v.data()) : "memory"); }

extern "C" {

uint64_t push_u64(uint64_t *, uint64_t, uint64_t n) {
    std::vector<uint64_t> v;
    for (uint64_t i = 0; i < n; i++) v.push_back(i);
    seen(v);
    return v.size();
}

uint64_t push_f32(uint64_t *, uint64_t, uint64_t n) {
    std::vector<float> v;
    for (uint64_t i = 0; i < n; i++) v.push_back(1.5f);
    seen(v);
    return v.size();
}

uint64_t reserved_u64(uint64_t *, uint64_t, uint64_t n) {
    std::vector<uint64_t> v;
    v.reserve(n);
    for (uint64_t i = 0; i < n; i++) v.push_back(i);
    seen(v);
    return v.size();
}

uint64_t grow_u64(uint64_t *, uint64_t, uint64_t n) {
    uint64_t total = 0;
    for (int round = 0; round < 8; round++) {
        std::vector<uint64_t> v;
        v.resize(n);
        for (uint64_t i = 0; i < n; i++) v[i] = i;
        seen(v);
        total += v.size();
    }
    return total;
}

uint64_t extend_u64(uint64_t *, uint64_t, const uint64_t *xs, uint64_t n) {
    std::vector<uint64_t> v;
    for (uint64_t i = 0; i + 16 <= n; i += 16) v.insert(v.end(), xs + i, xs + i + 16);
    seen(v);
    return v.size();
}

uint64_t pop_u64(uint64_t *, uint64_t, uint64_t n) {
    std::vector<uint64_t> v;
    for (uint64_t i = 0; i < n; i++) v.push_back(i);
    seen(v);
    uint64_t s = 0;
    while (!v.empty()) {
        s += v.back();
        v.pop_back();
    }
    return s;
}

}
