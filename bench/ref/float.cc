// bench/float.cl en C++ : std::from_chars et std::to_chars, strtod et snprintf.
#include <charconv>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

static uint64_t lengths[32768];
static char text[1048576];
static double values[32768];
static float singles[24576];
static bool ready;

static void put(uint64_t k, uint64_t whole, uint64_t part, uint64_t digits, uint64_t exp) {
    char *p = text + k * 32, *e = std::to_chars(p, p + 24, whole).ptr;
    *e++ = '.';
    for (uint64_t i = 0; i < digits; i++, part /= 10) e[digits - 1 - i] = char('0' + part % 10);
    e += digits;
    if (exp) {
        *e++ = 'e';
        *e = '-';
        e += exp & 1;
        e = std::to_chars(e, e + 8, exp).ptr;
    }
    *e = 0;
    lengths[k] = e - p;
}

static void prepare() {
    if (ready) return;
    ready = true;
    uint64_t x = 1;
    for (uint64_t i = 0; i < 8192; i++) {
        x = x * 6364136223846793005u + 1442695040888963407u;
        uint64_t r = x ^ (x >> 29);
        put(i, r % 10000, (r >> 32) % 100, 2, 0);
        put(i + 8192, 0, r % 100000000000000000u, 16 + (x >> 63), 0);
        put(i + 16384, 1 + r % 9, r % 10000000000000000u, 16, 1 + (x >> 40) % 300);
        put(i + 24576, 1 + r % 9000000, r, 18, 0);
        values[i] = double(int64_t(r % 1000000)) / 100.0;
        values[i + 8192] = double(int64_t(r >> 11)) / 9007199254740992.0;
        uint64_t bits = (x & 0x800fffffffffffffu) | ((1 + (r >> 20) % 2046) << 52);
        memcpy(&values[i + 16384], &bits, 8);
        values[i + 24576] = double(int64_t(r % 1000000));
        singles[i] = float(values[i]);
        singles[i + 8192] = float(values[i + 8192]);
        uint32_t single = uint32_t((x & 0x807fffffu) | ((1 + (r >> 20) % 254) << 23));
        memcpy(&singles[i + 16384], &single, 4);
    }
}

template <class T> static T read(uint64_t n, uint64_t from) {
    prepare();
    T sum = 0;
    for (uint64_t i = 0; i < n; i++) {
        const char *p = text + (from + i) * 32;
        T v = 0;
        std::from_chars(p, p + lengths[from + i], v);
        sum += v;
    }
    return sum;
}

static double read_strtod(uint64_t n, uint64_t from) {
    prepare();
    double sum = 0;
    for (uint64_t i = 0; i < n; i++) sum += strtod(text + (from + i) * 32, nullptr);
    return sum;
}

template <class T> static uint64_t write(uint64_t n, const T *from) {
    prepare();
    char out[32];
    uint64_t sum = 0;
    for (uint64_t i = 0; i < n; i++) {
        sum += std::to_chars(out, out + 32, from[i]).ptr - out;
        asm volatile("" : : "r"(out) : "memory");
    }
    return sum;
}

static uint64_t write_printf(uint64_t n, uint64_t from) {
    prepare();
    char out[32];
    uint64_t sum = 0;
    for (uint64_t i = 0; i < n; i++) sum += snprintf(out, 32, "%.17g", values[from + i]);
    return sum;
}

extern "C" {

double money(uint64_t n) { return read<double>(n, 0); }
double unit(uint64_t n) { return read<double>(n, 8192); }
double wide(uint64_t n) { return read<double>(n, 16384); }
double many(uint64_t n) { return read<double>(n, 24576); }
float money_f32(uint64_t n) { return read<float>(n, 0); }
float unit_f32(uint64_t n) { return read<float>(n, 8192); }
double money_strtod(uint64_t n) { return read_strtod(n, 0); }
double unit_strtod(uint64_t n) { return read_strtod(n, 8192); }
double wide_strtod(uint64_t n) { return read_strtod(n, 16384); }
double many_strtod(uint64_t n) { return read_strtod(n, 24576); }
uint64_t write_money(uint64_t n) { return write(n, values); }
uint64_t write_money_printf(uint64_t n) { return write_printf(n, 0); }
uint64_t write_unit(uint64_t n) { return write(n, values + 8192); }
uint64_t write_unit_printf(uint64_t n) { return write_printf(n, 8192); }
uint64_t write_wide(uint64_t n) { return write(n, values + 16384); }
uint64_t write_wide_printf(uint64_t n) { return write_printf(n, 16384); }
uint64_t write_whole(uint64_t n) { return write(n, values + 24576); }
uint64_t write_whole_printf(uint64_t n) { return write_printf(n, 24576); }
uint64_t write_money_f32(uint64_t n) { return write(n, singles); }
uint64_t write_unit_f32(uint64_t n) { return write(n, singles + 8192); }
uint64_t write_wide_f32(uint64_t n) { return write(n, singles + 16384); }

}
