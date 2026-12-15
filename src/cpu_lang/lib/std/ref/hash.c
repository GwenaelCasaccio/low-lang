// The same function in C: wyhash, final version 4, seed 0 (Wang Yi, public domain).
#include <stdint.h>
#include <string.h>

static const uint64_t S0 = 0x2d358dccaa6c78a5, S1 = 0x8bb84b93962eacc9, S2 = 0x4b33a62ed433d4a3, S3 = 0x4d5a2da51de1aa47;

static inline uint64_t r8(const uint8_t *p) { uint64_t v; memcpy(&v, p, 8); return v; }
static inline uint64_t r4(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static inline uint64_t mix(uint64_t a, uint64_t b) {
    unsigned __int128 r = (unsigned __int128)a * b;
    return (uint64_t)r ^ (uint64_t)(r >> 64);
}

uint64_t hash_bytes(const uint8_t *p, uint64_t len) {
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
