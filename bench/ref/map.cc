// bench/map.cl en C++ : mêmes noms, mêmes signatures (mem ne sert pas : std::unordered_map a malloc).
#include <cstdint>
#include <unordered_map>

using Map = std::unordered_map<uint64_t, uint64_t>;

static uint64_t key(uint64_t i) {  // splitmix64
    uint64_t z = (i + 1) * 11400714819323198485u;
    z = (z ^ (z >> 30)) * 13787848793156543929u;
    z = (z ^ (z >> 27)) * 10723151780598845931u;
    return z ^ (z >> 31);
}

static Map &table(int which, uint64_t n, uint64_t room) {
    static Map maps[3];
    Map &m = maps[which];
    if (m.empty()) {
        m.reserve(room);
        for (uint64_t i = 0; i < n; i++) m[key(i)] = i;
    }
    return m;
}

static uint64_t look(const Map &m, uint64_t n, uint64_t mask, uint64_t from) {
    uint64_t s = 0, x = 1;
    for (uint64_t i = 0; i < n; i++) {
        x = (x * 5 + 12345) & mask;
        auto it = m.find(key(x + from));
        if (it != m.end()) s += it->second;
    }
    return s;
}

extern "C" {

uint64_t hit_small(uint64_t n) { return look(table(0, 3500, 3500), n, 2047, 0); }
uint64_t miss_small(uint64_t n) { return look(table(0, 3500, 3500), n, 2047, 1000000); }
uint64_t miss_fresh(uint64_t n) { return look(table(0, 3500, 3500), n, 262143, 1000000); }
uint64_t miss_half(uint64_t n) { return look(table(2, 1700, 3500), n, 2047, 1000000); }
uint64_t hit_large(uint64_t n) { return look(table(1, 400000, 400000), n, 262143, 0); }
uint64_t miss_large(uint64_t n) { return look(table(1, 400000, 400000), n, 262143, 1000000); }

uint64_t fill_u64(uint64_t *, uint64_t, uint64_t n) {
    Map m;
    for (uint64_t i = 0; i < n; i++) m[key(i)] = i;
    return m.size();
}

uint64_t churn_u64(uint64_t *, uint64_t, uint64_t n) {
    Map m;
    for (uint64_t i = 0; i < 1000; i++) m[key(i)] = i;
    for (uint64_t j = 0; j < n; j++) {
        m.erase(key(j));
        m[key(j + 1000)] = j;
    }
    return m.size();
}
}
