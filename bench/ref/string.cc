// bench/string.cl en C++ : std::string, la même pour les deux types.
#include <cstdint>
#include <cstring>
#include <new>
#include <string>

static uint8_t text[4096];
static std::string *ready;

static inline uint64_t length(uint64_t i, uint64_t least, uint64_t span) {
    uint64_t z = (i + 1) * 11400714819323198485u;
    return least + ((z >> 40) * span >> 24);
}

static const char *at(uint64_t i) { return (const char *)text + (i & 1023); }

static void prepare() {
    if (ready) return;
    for (uint64_t i = 0; i < 4096; i++) text[i] = (i * 7 & 63) + 32;
    ready = new std::string[4096];
    for (uint64_t k = 0; k < 4096; k++) ready[k].append(at(k), length(k, 1, 23));
}

static void seen(const std::string &s) { asm volatile("" : : "r"(s.data()) : "memory"); }

// 2 048 std::string font 64 Kio : mem (128 Kio) les contient.
static uint64_t build(uint64_t *mem, uint64_t n, uint64_t least, uint64_t span) {
    prepare();
    std::string *all = (std::string *)mem;
    uint64_t sum = 0;
    for (uint64_t i = 0; i < n; i++) {
        new (&all[i]) std::string();
        all[i].append(at(i), length(i, least, span));
    }
    for (uint64_t k = 0; k < n; k++) {
        sum += all[k].size();
        seen(all[k]);
        all[k].~basic_string();
    }
    return sum;
}

static uint64_t pushes(uint64_t n) {
    prepare();
    std::string s;
    for (uint64_t i = 0; i < n; i++) s.push_back((char)i);
    seen(s);
    return s.size();
}

static uint64_t concat(uint64_t n) {
    prepare();
    std::string s;
    for (uint64_t i = 0; i < n; i++) s.append(at(i), length(i, 1, 64));
    seen(s);
    return s.size();
}

static uint64_t read(uint64_t n) {
    prepare();
    uint64_t sum = 0;
    for (uint64_t i = 0; i < n; i++) sum += ready[i].size() + (uint8_t)ready[i].data()[ready[i].size() - 1];
    return sum;
}

extern "C" {

uint64_t string_words(uint64_t *mem, uint64_t, uint64_t n) { return build(mem, n, 1, 15); }
uint64_t string_names(uint64_t *mem, uint64_t, uint64_t n) { return build(mem, n, 16, 8); }
uint64_t string_lines(uint64_t *mem, uint64_t, uint64_t n) { return build(mem, n, 24, 64); }
uint64_t string_pushes(uint64_t n) { return pushes(n); }
uint64_t string_concat(uint64_t n) { return concat(n); }
uint64_t string_read(uint64_t n) { return read(n); }

uint64_t small_words(uint64_t *mem, uint64_t, uint64_t n) { return build(mem, n, 1, 15); }
uint64_t small_names(uint64_t *mem, uint64_t, uint64_t n) { return build(mem, n, 16, 8); }
uint64_t small_lines(uint64_t *mem, uint64_t, uint64_t n) { return build(mem, n, 24, 64); }
uint64_t small_pushes(uint64_t n) { return pushes(n); }
uint64_t small_concat(uint64_t n) { return concat(n); }
uint64_t small_read(uint64_t n) { return read(n); }

}
