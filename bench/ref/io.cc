// bench/io.cl en C++ : fwrite, fprintf et getline de la glibc, tampon de 64 Kio.
#include <charconv>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <sys/mman.h>

static uint64_t values[2048];
static double floats[2048];
static char buffer[65536], line_buffer[65536];
static FILE *null_file;

static FILE *null() {
    if (null_file) return null_file;
    null_file = fopen("/dev/null", "w");
    setvbuf(null_file, buffer, _IOFBF, sizeof buffer);
    uint64_t x = 1;
    for (uint64_t i = 0; i < 2048; i++) {
        x = x * 6364136223846793005u + 1442695040888963407u;
        uint64_t r = x ^ (x >> 29);
        values[i] = r >> (x >> 58);
        floats[i] = (double)(r % 1000000) / 100.0;
    }
    return null_file;
}

extern "C" uint64_t ints_fwrite(uint64_t n) {
    FILE *f = null();
    uint64_t failed = 0;
    for (uint64_t i = 0; i < n; i++) {
        char text[24];
        char *end = std::to_chars(text, text + 24, values[i & 2047]).ptr;
        *end++ = '\n';
        size_t size = end - text;
        failed += fwrite(text, 1, size, f) != size;
    }
    return failed + (fflush(f) != 0);
}

extern "C" uint64_t ints_printf(uint64_t n) {
    FILE *f = null();
    uint64_t failed = 0;
    for (uint64_t i = 0; i < n; i++) failed += fprintf(f, "%lu\n", values[i & 2047]) < 0;
    return failed + (fflush(f) != 0);
}

extern "C" uint64_t floats_printf(uint64_t n) {
    FILE *f = null();
    uint64_t failed = 0;
    for (uint64_t i = 0; i < n; i++) failed += fprintf(f, "%.17g\n", floats[i & 2047]) < 0;
    return failed + (fflush(f) != 0);
}

extern "C" uint64_t lines_getline(uint64_t n) {
    static FILE *f;
    static char *line;
    static size_t cap;
    if (!f) {
        f = fdopen(memfd_create("lignes", 0), "w+");
        setvbuf(f, line_buffer, _IOFBF, sizeof line_buffer);
        uint64_t x = 1;
        for (int i = 0; i < 20000; i++) {
            x = x * 6364136223846793005u + 1442695040888963407u;
            uint64_t size = x >> 58;
            for (uint64_t k = 0; k < size; k++) fputc(97 + k % 26, f);
            fputc('\n', f);
        }
        fflush(f);
    }
    uint64_t sum = 0;
    for (uint64_t j = 0; j < n; j++) {
        rewind(f);
        ssize_t got;
        while ((got = getline(&line, &cap, f)) > 0) sum += got;
    }
    return sum;
}
