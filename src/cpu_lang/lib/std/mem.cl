// std.mem : copier des blocs de mémoire. Écrit dans le langage, sans la libc (std.libc a malloc,
// memcpy...) : le simulateur voit chaque boucle.
//
//   import std.mem
//
// Copier n éléments, de src vers dst :
//   copy_u8(dst, src, n)    copy_u64(dst, src, n)    (copy_f32 : dans std.vec)
// Les deux blocs ne doivent pas se chevaucher (comme memcpy). x86-64 : des vecteurs ymm de 32
// octets (vmovups : les bits tels quels), puis les derniers octets un à un.
// aarch64 : deux registres q de 16 octets par tour, puis le reste. Les @data mesurent n = 4096 o.

@data(n = 4096)
@expect(vs_c <= 1.25)
fn copy_u8(dst: ptr<u8>, src: ptr<u8>, n: u64) for x86_64 {
    comptime U = 2
    var d: ptr<f32> = ptr<f32>(dst)
    var s: ptr<f32> = ptr<f32>(src)
    var words: u64 = n >> 2
    for i in 0..words, unroll = U {
        d[i] = s[i]
    }
    var k: u64 = words << 2
    while (k < n) {
        dst[k] = src[k]
        k += 1
    }
}

@data(n = 4096)
@expect(vs_c <= 1.25)
fn copy_u8(dst: ptr<u8>, src: ptr<u8>, n: u64) for aarch64 {
    var i: u64 = 0
    var end: u64 = (n >> 5) << 5
    var src16: ptr<u8> = ptr<u8>(u64(src) + 16)  // prêts avant la boucle : elle ne calcule que i
    var dst16: ptr<u8> = ptr<u8>(u64(dst) + 16)
    while (i < end) {
        var v: u8x16 = src[i]
        var w: u8x16 = src16[i]
        dst[i] = v
        dst16[i] = w
        i += 32
    }
    while (i < n) {
        dst[i] = src[i]
        i += 1
    }
}

fn copy_u64(dst: ptr<u64>, src: ptr<u64>, n: u64) {
    copy_u8(ptr<u8>(dst), ptr<u8>(src), n << 3)
}

// --- tests : `cpu-lang test src/cpu_lang/lib/std/mem.cl` (exécutés sur la machine) ----------

global COPY_A: [u8; 200]
global COPY_B: [u8; 201]
global COPY_U: [u64; 37]
global COPY_V: [u64; 38]
global COPY_X: [f32; 19]
global COPY_Y: [f32; 19]

test "copy_u8, copy_u64 (et des f32 par copy_u8) : n de 0 à 200, rien écrit après n" {
    var k: u64 = 0
    while (k < 200) {
        COPY_A[k] = u8(k * 7 + 3)
        k += 1
    }
    var n: u64 = 0
    while (n <= 200) {
        k = 0
        while (k <= 200) {
            COPY_B[k] = 0
            k += 1
        }
        copy_u8(COPY_B, COPY_A, n)
        k = 0
        while (k < n) {
            assert(COPY_B[k] == COPY_A[k])
            k += 1
        }
        assert(COPY_B[n] == 0)
        n += 1
    }
    var a: ptr<u64> = COPY_U
    var b: ptr<u64> = COPY_V
    k = 0
    while (k < 37) {
        a[k] = k * 1000003
        k += 1
    }
    b[37] = 5
    copy_u64(b, a, 37)
    k = 0
    while (k < 37) {
        assert(b[k] == a[k])
        k += 1
    }
    assert(b[37] == 5)
    var x: ptr<f32> = COPY_X
    var y: ptr<f32> = COPY_Y
    var f: f32 = 0.5
    k = 0
    while (k < 19) {
        x[k] = f
        f = f * 3.0
        k += 1
    }
    copy_u8(ptr<u8>(y), ptr<u8>(x), 19 << 2)
    var got: f32 = y[18]
    var want: f32 = x[18]
    assert(got == want)
}
