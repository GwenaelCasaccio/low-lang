// bench/num.cl en C++ : std::to_chars et std::from_chars.
#include <charconv>
#include <cstdint>

static uint64_t values[8192], lengths[8192];
static char text[196608], out[65536];
static bool ready;

static void prepare() {
    if (ready) return;
    ready = true;
    uint64_t x = 1;
    for (uint64_t i = 0; i < 2048; i++) {
        x = x * 6364136223846793005u + 1442695040888963407u;
        uint64_t r = x ^ (x >> 29), bits = x >> 58;
        values[i] = r % 10000;
        values[i + 2048] = 10000000 + r % 90000000;
        values[i + 4096] = r >> bits;
        values[i + 6144] = r | 9223372036854775808u;
    }
    for (uint64_t k = 0; k < 8192; k++) lengths[k] = std::to_chars(text + k * 24, text + k * 24 + 24, values[k]).ptr - (text + k * 24);
}

static uint64_t write(uint64_t n, uint64_t from) {
    prepare();
    char *at = out;
    for (uint64_t i = 0; i < n; i++) at = std::to_chars(at, at + 24, values[from + i]).ptr;
    asm volatile("" : : "r"(out) : "memory");
    return at - out;
}

static uint64_t read(uint64_t n, uint64_t from) {
    prepare();
    uint64_t sum = 0;
    for (uint64_t i = 0; i < n; i++) {
        const char *p = text + (from + i) * 24;
        uint64_t v = 0;
        auto r = std::from_chars(p, p + lengths[from + i], v);
        sum += v + (r.ptr - p);
    }
    return sum;
}

extern "C" {

uint64_t write_short(uint64_t n) { return write(n, 0); }
uint64_t write_eight(uint64_t n) { return write(n, 2048); }
uint64_t write_mixed(uint64_t n) { return write(n, 4096); }
uint64_t write_long(uint64_t n) { return write(n, 6144); }
uint64_t read_short(uint64_t n) { return read(n, 0); }
uint64_t read_eight(uint64_t n) { return read(n, 2048); }
uint64_t read_mixed(uint64_t n) { return read(n, 4096); }
uint64_t read_long(uint64_t n) { return read(n, 6144); }

}
