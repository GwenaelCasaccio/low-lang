// The reference of bench/hash.cl: wyhash in C (the code of std/ref/hash.c), and std::unordered_map
// with std::string_view keys and the library's own hash (murmur, in libstdc++).
#include <cstdint>
#include <cstring>
#include <string_view>
#include <unordered_map>

static const uint64_t S0 = 0x2d358dccaa6c78a5, S1 = 0x8bb84b93962eacc9, S2 = 0x4b33a62ed433d4a3, S3 = 0x4d5a2da51de1aa47;
static inline uint64_t r8(const uint8_t *p) { uint64_t v; memcpy(&v, p, 8); return v; }
static inline uint64_t r4(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static inline uint64_t mix(uint64_t a, uint64_t b) {
    unsigned __int128 r = (unsigned __int128)a * b;
    return (uint64_t)r ^ (uint64_t)(r >> 64);
}
static __attribute__((noinline, noclone)) uint64_t wyhash(const uint8_t *p, uint64_t len) {
    uint64_t seed = mix(S0, S1), a, b;
    if (len <= 16) {
        if (len >= 4) {
            uint64_t k = (len >> 3) << 2;
            a = (r4(p) << 32) | r4(p + k);
            b = (r4(p + len - 4) << 32) | r4(p + len - 4 - k);
        } else if (len > 0) {
            a = ((uint64_t)p[0] << 16) | ((uint64_t)p[len >> 1] << 8) | p[len - 1];
            b = 0;
        } else {
            a = b = 0;
        }
    } else {
        uint64_t i = len;
        if (i >= 48) {
            uint64_t see1 = seed, see2 = seed;
            do {
                seed = mix(r8(p) ^ S1, r8(p + 8) ^ seed);
                see1 = mix(r8(p + 16) ^ S2, r8(p + 24) ^ see1);
                see2 = mix(r8(p + 32) ^ S3, r8(p + 40) ^ see2);
                p += 48;
                i -= 48;
            } while (i >= 48);
            seed ^= see1 ^ see2;
        }
        while (i > 16) {
            seed = mix(r8(p) ^ S1, r8(p + 8) ^ seed);
            i -= 16;
            p += 16;
        }
        a = r8(p + i - 16);
        b = r8(p + i - 8);
    }
    unsigned __int128 r = (unsigned __int128)(a ^ S1) * (b ^ seed);
    return mix((uint64_t)r ^ S0 ^ len, (uint64_t)(r >> 64) ^ S1);
}

static uint64_t each(const uint8_t *p, uint64_t n, uint64_t len) {
    uint64_t s = 0;
    for (uint64_t i = 0; i < n; i++) s += wyhash(p + i * 7, len);
    return s;
}

static uint8_t text[262144];

static std::string_view word(uint64_t i) {
    uint64_t z = (i + 1) * 11400714819323198485u;
    return {(const char *)text + i * 32, 4 + ((z >> 40) * 21 >> 24)};
}

using Map = std::unordered_map<std::string_view, uint64_t>;

static Map &words() {
    static Map m;
    if (m.empty()) {
        for (uint64_t i = 0; i < 7596; i++) {
            uint64_t z = i + 1;
            for (int j = 0; j < 3; j++) {
                z = (z ^ (z >> 30)) * 13787848793156543929u;
                memcpy(text + i * 32 + j * 8, &z, 8);
            }
            uint32_t t = (uint32_t)i;
            memcpy(text + i * 32, &t, 4);
        }
        m.reserve(3500);
        for (uint64_t k = 0; k < 3500; k++) m[word(k)] = k;
    }
    return m;
}

static uint64_t look(const Map &m, uint64_t n, uint64_t from) {
    uint64_t s = 0, x = 1;
    for (uint64_t i = 0; i < n; i++) {
        x = (x * 5 + 12345) & 2047;
        auto it = m.find(word(x + from));
        if (it != m.end()) s += it->second;
    }
    return s;
}

extern "C" {

uint64_t hash_8(const uint8_t *p, uint64_t, uint64_t n) { return each(p, n, 8); }
uint64_t hash_16(const uint8_t *p, uint64_t, uint64_t n) { return each(p, n, 16); }
uint64_t hash_32(const uint8_t *p, uint64_t, uint64_t n) { return each(p, n, 32); }

uint64_t hash_mixed(const uint8_t *p, uint64_t, uint64_t n) {
    uint64_t r = 0, x = 1;
    for (uint64_t i = 0; i < n; i++) {
        x = x * 6364136223846793005u + 1442695040888963407u;
        r += wyhash(p + i * 7, ((x >> 33) * 24 >> 31) + 1);
    }
    return r;
}

uint64_t str_hit(uint64_t n) { return look(words(), n, 0); }
uint64_t str_miss(uint64_t n) { return look(words(), n, 4096); }

}
