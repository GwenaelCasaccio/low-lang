// std.mem : mémoire dynamique et blocs d'octets, par la libc.
//
//   import std.mem
//   var a: ptr<f32> = alloc_f32(n)        // n floats, alignés sur une ligne de cache (64 o)
//   ...
//   free(ptr<u8>(a))                      // ptr<T>(p) : même adresse, aucune instruction
//
//   var raw: ptr<u8> = malloc(4096)       // la libc rend des octets...
//   var b: ptr<f64> = ptr<f64>(raw)       // ... vus comme des f64
//
// alloc_* arrondit la taille à un multiple de 64 o et aligne sur 64 (aligned_alloc) : aucune
// ligne de cache n'est partagée avec un autre bloc (pas de faux partage entre deux tableaux),
// et un vecteur de 32 o n'est jamais à cheval sur deux lignes. Elle ne rend jamais NULL : si la
// mémoire manque ou si n * taille déborde, un message sur stderr puis abort(). malloc, lui,
// peut rendre NULL, comme en C : if (p == 0) { ... }.
//
// Ces fonctions sont celles de la libc (liées par `cpu-lang build`) : le simulateur ne voit
// pas leur code, une boucle qui les appelle n'est pas simulée.
//
// Copier n éléments, de src vers dst, écrit en cpu-lang (le simulateur voit chaque boucle) :
//   copy_u8(dst, src, n)    copy_u64(dst, src, n)    (copy_f32 : dans std.vec)
// Les deux blocs ne doivent pas se chevaucher (comme memcpy ; memmove sinon). x86-64 : des
// vecteurs ymm de 32 octets (vmovups : les bits tels quels), puis les derniers octets un à un.
// aarch64 : deux registres q de 16 octets par tour, puis le reste. Les @data mesurent n = 4096 o.

extern fn malloc(n: u64) -> ptr<u8>
extern fn calloc(count: u64, size: u64) -> ptr<u8>
extern fn aligned_alloc(alignment: u64, n: u64) -> ptr<u8>   // alignment : 64 pour une ligne
extern fn free(p: ptr<u8>)
extern fn realloc(p: ptr<u8>, n: u64) -> ptr<u8>   // peut déplacer le bloc (NULL si la mémoire manque)
extern fn memcpy(dst: ptr<u8>, src: ptr<u8>, n: u64) -> ptr<u8>
extern fn memmove(dst: ptr<u8>, src: ptr<u8>, n: u64) -> ptr<u8>
extern fn memset(dst: ptr<u8>, value: i32, n: u64) -> ptr<u8>
extern fn memcmp(a: ptr<u8>, b: ptr<u8>, n: u64) -> i32
extern fn abort() -> noreturn
extern fn perror(s: ptr<u8>)
extern fn write(fd: i32, buf: ptr<u8>, n: u64) -> i64

// La taille en octets d'un bloc de n éléments de `size` octets, arrondie à 64. Au-delà de
// 2^56 éléments, n * size pourrait dépasser 64 bits et allouer un bloc trop petit : arrêt.
fn _alloc64(n: u64, size: u64) -> ptr<u8> {
    var limit: u64 = 72057594037927936
    if (n > limit) {
        write(2, "std.mem: alloc: taille hors limite (> 2^56 éléments)\n", 55)
        abort()
    }
    var total: u64 = n * size
    total += 63
    total = total >> 6
    total = total << 6
    if (total == 0) {
        total = 64  // n = 0 : un bloc valide quand même (aligned_alloc(64, 0) peut rendre NULL)
    }
    var p: ptr<u8> = aligned_alloc(64, total)
    if (p == 0) {
        perror("std.mem: alloc")  // la raison donnée par la libc (errno)
        abort()
    }
    return p
}

fn alloc_u8(n: u64) -> ptr<u8> {
    var p: ptr<u8> = _alloc64(n, 1)
    return p
}

fn alloc_u64(n: u64) -> ptr<u64> {
    var p: ptr<u8> = _alloc64(n, 8)
    return ptr<u64>(p)
}

fn alloc_f32(n: u64) -> ptr<f32> {
    var p: ptr<u8> = _alloc64(n, 4)
    return ptr<f32>(p)
}

fn alloc_f64(n: u64) -> ptr<f64> {
    var p: ptr<u8> = _alloc64(n, 8)
    return ptr<f64>(p)
}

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

test "alloc_* : alignés sur 64 o, n éléments écrits puis relus" {
    var n: u64 = 1
    var i: u64
    var x: f32
    var got: f32
    var addr: u64
    var low: u64
    while (n <= 1000) {
        var a: ptr<f32> = alloc_f32(n)
        addr = u64(a)
        low = addr & 63
        assert(low == 0)
        i = 0
        while (i < n) {
            x = f32(i)
            a[i] = x
            i += 1
        }
        i = 0
        while (i < n) {
            x = f32(i)
            got = a[i]
            assert(got == x)
            i += 1
        }
        free(ptr<u8>(a))
        n = n * 3
    }
    var d: ptr<f64> = alloc_f64(5)
    addr = u64(d)
    low = addr & 63
    assert(low == 0)
    free(ptr<u8>(d))
    var w: ptr<u64> = alloc_u64(9)
    addr = u64(w)
    low = addr & 63
    assert(low == 0)
    free(ptr<u8>(w))
}

test "memset, memcmp sur un bloc d'octets" {
    var p: ptr<u8> = alloc_u8(100)
    var q: ptr<u8> = alloc_u8(100)
    memset(p, 7, 100)
    memset(q, 7, 100)
    var same: i32 = memcmp(p, q, 100)
    assert(same == 0)
    var last: u64 = p[99]
    assert(last == 7)
    free(p)
    free(q)
}

global COPY_A: [u8; 200]
global COPY_B: [u8; 201]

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
    var a: ptr<u64> = alloc_u64(37)
    var b: ptr<u64> = alloc_u64(38)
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
    var x: ptr<f32> = alloc_f32(19)
    var y: ptr<f32> = alloc_f32(19)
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
    free(ptr<u8>(a))
    free(ptr<u8>(b))
    free(ptr<u8>(x))
    free(ptr<u8>(y))
}
