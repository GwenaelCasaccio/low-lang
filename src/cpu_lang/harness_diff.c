// cpu-lang advise: one function in two versions (a_ the source as written, b_ rewritten), called
// on the same @data, each with its own copy of the buffers. Prints "ok" when the results and the
// buffers agree, otherwise what differs. Usage: diff data.bin
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// --- generated -------------------------------------------------------------
#define NBUF @NBUF@
#define TOLERANCE @TOLERANCE@                         // float result: relative gap allowed (0: none)
#define WIDTH @WIDTH@                                 // bits of an integer result (u32: 32)
static const int ARG_KIND[6] = {@ARG_KIND@};          // 0: value, 2: buffer k, 3: inside buffer
static const uint64_t ARG_VALUE[6] = {@ARG_VALUE@};
static const uint64_t FARG_BITS[8] = {@FARG_BITS@};
static const size_t BUF_BYTES[] = {@BUF_BYTES@};
static const size_t BUF_OFFSET[] = {@BUF_OFFSET@};
typedef @RET@ ret_t;
extern ret_t a_@FN@(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t,
                    double, double, double, double, double, double, double, double);
extern ret_t b_@FN@(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t,
                    double, double, double, double, double, double, double, double);
// ---------------------------------------------------------------------------

static uint8_t *bufs[2][NBUF > 0 ? NBUF : 1];

static void args_of(int v, uint64_t *args) {
    for (int i = 0; i < 6; i++)
        args[i] = ARG_KIND[i] == 0   ? ARG_VALUE[i]
                  : ARG_KIND[i] == 2 ? (uint64_t)bufs[v][ARG_VALUE[i]]
                                     : (uint64_t)bufs[v][ARG_VALUE[i] >> 32] + (ARG_VALUE[i] & 0xffffffffu);
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror(argv[1]); return 2; }
    for (int k = 0; k < NBUF; k++) {
        size_t total = (BUF_OFFSET[k] + BUF_BYTES[k] + 8192 + 4095) & ~(size_t)4095;
        uint8_t *image = malloc(BUF_BYTES[k] + 1);
        if (!image || fread(image, 1, BUF_BYTES[k], f) != BUF_BYTES[k]) { fprintf(stderr, "données\n"); return 2; }
        for (int v = 0; v < 2; v++) {
            uint8_t *p = aligned_alloc(4096, total);
            if (!p) return 2;
            memset(p, 0, total);
            bufs[v][k] = p + BUF_OFFSET[k];
            memcpy(bufs[v][k], image, BUF_BYTES[k]);
        }
        free(image);
    }
    fclose(f);
    double fargs[8];
    memcpy(fargs, FARG_BITS, sizeof fargs);
    uint64_t a[6], b[6];
    args_of(0, a);
    args_of(1, b);
#define CALL(fn, x) fn(x[0], x[1], x[2], x[3], x[4], x[5], fargs[0], fargs[1], fargs[2], fargs[3], fargs[4], fargs[5], fargs[6], fargs[7])
#if @VOID@
    CALL(a_@FN@, a);
    CALL(b_@FN@, b);
#else
    ret_t ra = CALL(a_@FN@, a);
    ret_t rb = CALL(b_@FN@, b);
    uint64_t ba = 0, bb = 0;
    memcpy(&ba, &ra, sizeof ra);
    memcpy(&bb, &rb, sizeof rb);
    if (WIDTH < 64) {
        ba &= (1ULL << WIDTH) - 1;
        bb &= (1ULL << WIDTH) - 1;
    }
    double gap = 0.0;  // a float sum cut in parts rounds otherwise: its relative gap, allowed up to TOLERANCE
    if (TOLERANCE > 0.0 && (double)ra != (double)rb) {
        double scale = fabs((double)ra) > 1e-300 ? fabs((double)ra) : 1.0;
        gap = fabs((double)ra - (double)rb) / scale;
        if (gap <= TOLERANCE) ba = bb;
    }
    if (ba != bb) {
        if (TOLERANCE > 0.0)
            printf("résultat %.17g, réécrit %.17g (écart relatif %.1e)\n", (double)ra, (double)rb, gap);
        else
            printf("résultat %llu, réécrit %llu\n", (unsigned long long)ba, (unsigned long long)bb);
        return 0;
    }
#endif
    for (int k = 0; k < NBUF; k++)
        for (size_t i = 0; i < BUF_BYTES[k]; i++)
            if (bufs[0][k][i] != bufs[1][k][i]) {
                printf("tampon %d, octet %zu : %u, réécrit %u\n", k, i, bufs[0][k][i], bufs[1][k][i]);
                return 0;
            }
#if !@VOID@
    if (gap > 0.0) {
        printf("ok %.1e\n", gap);
        return 0;
    }
#endif
    printf("ok\n");
    return 0;
}
