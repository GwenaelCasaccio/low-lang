// std.mem : copier, remplir, comparer, chercher dans des blocs de mémoire. Écrit dans le langage,
// sans la libc (std.libc a malloc, memcpy...) : le simulateur voit chaque boucle.
//
//   import std.mem
//   copy(f32, dst, src, n)                        // n éléments ; dst et src ne se chevauchent pas
//   move(u64, a, &a[1], n)                        // comme copy, mais ils peuvent se chevaucher
//   fill(f32, a, 1.5, n)                          // a[0] .. a[n - 1] = 1.5
//   if (compare(u8, a, b, n) == 0) { ... }        // -1, 0 ou 1 : l'ordre au premier écart
//   var k: Option<u64> = find(u32, a, n, 7)       // l'indice du premier 7, ou None
//
// n compte des éléments. copy_u8 et copy_u64 sont copy pour un type donné. Que les blocs de copy
// ne se chevauchent pas n'est pas vérifié (comme memcpy). compare et find prennent u8, i8,
// u32, i32, u64, i64, f32 et f64, et suivent le `==` du type : un NaN diffère de tout (compare
// rend alors 1), 0.0 égale -0.0.
//
// x86-64 : des vecteurs ymm de 32 octets, deux par tour. aarch64 : deux registres q de 16 octets.
// Les derniers octets passent par un vecteur qui recouvre les précédents, et les blocs plus
// courts qu'un vecteur par deux accès qui se recouvrent : aucune boucle octet par octet.
// copy jusqu'à 256 octets (128 sur aarch64) et fill jusqu'à 256 sur x86-64 n'ont pas de boucle.
@safety(ptr)
import std.option

// --- copier ---------------------------------------------------------------------------------

// n octets, n < 16 : deux accès de la plus grande taille qui tient, le second finit à n. Tout est
// lu avant d'écrire : les deux blocs peuvent se chevaucher.
fn _move_small(dst: ptr<u8>, src: ptr<u8>, n: u64) {
    if (n >= 8) {
        unsafe { var s8: ptr<u64> = ptr<u64>(src) }
        unsafe { var d8: ptr<u64> = ptr<u64>(dst) }
        unsafe { var s8z: ptr<u64> = ptr<u64>(u64(src) + n - 8) }
        unsafe { var d8z: ptr<u64> = ptr<u64>(u64(dst) + n - 8) }
        var a8: u64 = s8[0]
        var b8: u64 = s8z[0]
        d8[0] = a8
        d8z[0] = b8
        return
    }
    if (n >= 4) {
        unsafe { var s4: ptr<u32> = ptr<u32>(src) }
        unsafe { var d4: ptr<u32> = ptr<u32>(dst) }
        unsafe { var s4z: ptr<u32> = ptr<u32>(u64(src) + n - 4) }
        unsafe { var d4z: ptr<u32> = ptr<u32>(u64(dst) + n - 4) }
        var a4: u32 = s4[0]
        var b4: u32 = s4z[0]
        d4[0] = a4
        d4z[0] = b4
        return
    }
    if (n > 0) {  // 1, 2 ou 3 octets : le premier, celui du milieu, le dernier
        var mid: u64 = n >> 1
        var a1: u8 = src[0]
        unsafe { var b1: u8 = src[mid] }
        unsafe { var c1: u8 = src[n - 1] }
        dst[0] = a1
        unsafe { dst[mid] = b1 }
        unsafe { dst[n - 1] = c1 }
    }
}

// Vers l'avant. Juste aussi quand dst est avant src et le chevauche : le dernier vecteur est lu
// avant la boucle, les autres avant d'être écrasés.
@data(n = 4096)
@expect(vs_c <= 1.25)
fn copy_u8(dst: ptr<u8>, src: ptr<u8>, n: u64) for x86_64 {
    if (n >= 32) {  // à part : seuls ces chemins se servent des ymm (vzeroupper)
        if (n > 256) {
            return tail _copy_long(dst, src, n)
        }
        return tail _copy_mid(dst, src, n)
    }
    if (n < 16) {
        return tail _move_small(dst, src, n)
    }
    unsafe { var s: ptr<f32> = ptr<f32>(src) }
    unsafe { var d: ptr<f32> = ptr<f32>(dst) }
    unsafe { var shalf: ptr<f32> = ptr<f32>(u64(src) + n - 16) }
    unsafe { var dhalf: ptr<f32> = ptr<f32>(u64(dst) + n - 16) }
    var a: f32x4 = s[0]
    var b: f32x4 = shalf[0]
    d[0] = a
    dhalf[0] = b
}

// 32 à 256 octets, sans boucle : la moitié des vecteurs depuis le début, l'autre depuis la fin ;
// ils se recouvrent au milieu. Tout est lu avant d'écrire.
fn _copy_mid(dst: ptr<u8>, src: ptr<u8>, n: u64) for x86_64 {
    unsafe { var s: ptr<f32> = ptr<f32>(src) }
    unsafe { var d: ptr<f32> = ptr<f32>(dst) }
    unsafe { var sz: ptr<f32> = ptr<f32>(u64(src) + n - 128) }  // sz[24] : les 32 derniers octets
    unsafe { var dz: ptr<f32> = ptr<f32>(u64(dst) + n - 128) }
    var a: f32x8 = s[0]
    unsafe { var z: f32x8 = sz[24] }
    if (n > 64) {
        unsafe { var b: f32x8 = s[8] }
        unsafe { var y: f32x8 = sz[16] }
        if (n > 128) {
            unsafe { var c: f32x8 = s[16] }
            unsafe { var e: f32x8 = s[24] }
            unsafe { var x: f32x8 = sz[8] }
            var w: f32x8 = sz[0]
            unsafe { d[16] = c }
            unsafe { d[24] = e }
            unsafe { dz[8] = x }
            dz[0] = w
        }
        unsafe { d[8] = b }
        unsafe { dz[16] = y }
    }
    d[0] = a
    unsafe { dz[24] = z }
}

@data(n = 4096)
fn _copy_long(dst: ptr<u8>, src: ptr<u8>, n: u64) for x86_64 {
    unsafe { var s: ptr<f32> = ptr<f32>(src) }
    unsafe { var d: ptr<f32> = ptr<f32>(dst) }
    unsafe { var sz: ptr<f32> = ptr<f32>(u64(src) + n - 32) }
    unsafe { var dz: ptr<f32> = ptr<f32>(u64(dst) + n - 32) }
    var last: f32x8 = sz[0]
    var words: u64 = ((n - 1) >> 6) << 4  // il reste 1 à 64 octets après la boucle
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 1.2)
    @expect(gracemont: cycles_per_iter <= 2.9)
    while (i < words) {
        unsafe { var v: f32x8 = s[i] }
        unsafe { var w: f32x8 = s[i + 8] }
        unsafe { d[i] = v }
        unsafe { d[i + 8] = w }
        i += 16
    }
    if (((n - 1) & 63) >= 32) {
        unsafe { var x: f32x8 = s[i] }
        unsafe { d[i] = x }
    }
    dz[0] = last
}

@data(n = 4096)
@expect(vs_c <= 1.25)
fn copy_u8(dst: ptr<u8>, src: ptr<u8>, n: u64) for aarch64 {
    if (n < 16) {
        return tail _move_small(dst, src, n)
    }
    unsafe { var last: u8x16 = src[n - 16] }
    if (n <= 32) {
        var first: u8x16 = src[0]
        dst[0] = first
        unsafe { dst[n - 16] = last }
        return
    }
    if (n <= 128) {
        return tail _copy_mid(dst, src, n)
    }
    var end: u64 = ((n - 1) >> 5) << 5
    unsafe { var src16: ptr<u8> = ptr<u8>(u64(src) + 16) }  // prêts avant la boucle : elle ne calcule que i
    unsafe { var dst16: ptr<u8> = ptr<u8>(u64(dst) + 16) }
    var i: u64 = 0
    @expect(neoverse_n2: cycles_per_iter <= 2.3)
    while (i < end) {
        unsafe { var v: u8x16 = src[i] }
        unsafe { var w: u8x16 = src16[i] }
        unsafe { dst[i] = v }
        unsafe { dst16[i] = w }
        i += 32
    }
    if (((n - 1) & 31) >= 16) {
        unsafe { var x: u8x16 = src[i] }
        unsafe { dst[i] = x }
    }
    unsafe { dst[n - 16] = last }
}

// 33 à 128 octets, sans boucle, tout lu avant d'écrire
fn _copy_mid(dst: ptr<u8>, src: ptr<u8>, n: u64) for aarch64 {
    unsafe { var sz: ptr<u8> = ptr<u8>(u64(src) + n - 64) }  // sz[48] : les 16 derniers octets
    unsafe { var dz: ptr<u8> = ptr<u8>(u64(dst) + n - 64) }
    var a: u8x16 = src[0]
    unsafe { var b: u8x16 = src[16] }
    unsafe { var y: u8x16 = sz[32] }
    unsafe { var z: u8x16 = sz[48] }
    if (n > 64) {
        unsafe { var c: u8x16 = src[32] }
        unsafe { var e: u8x16 = src[48] }
        unsafe { var x: u8x16 = sz[16] }
        var w: u8x16 = sz[0]
        unsafe { dst[32] = c }
        unsafe { dst[48] = e }
        unsafe { dz[16] = x }
        dz[0] = w
    }
    dst[0] = a
    unsafe { dst[16] = b }
    unsafe { dz[32] = y }
    unsafe { dz[48] = z }
}

// Vers l'arrière, n >= 32 (x86-64) ou 16 (aarch64) : dst est après src et le chevauche
@data(n = 4096)
fn _move_back(dst: ptr<u8>, src: ptr<u8>, n: u64) for x86_64 {
    unsafe { var s0: ptr<f32> = ptr<f32>(src) }
    unsafe { var d0: ptr<f32> = ptr<f32>(dst) }
    var first: f32x8 = s0[0]
    var odd: u64 = n & 3
    unsafe { var s: ptr<f32> = ptr<f32>(u64(src) + odd) }  // s[n >> 2] : la fin du bloc
    unsafe { var d: ptr<f32> = ptr<f32>(u64(dst) + odd) }
    var i: u64 = n >> 2
    var blocks: u64 = (n - 1) >> 6
    @expect(golden_cove: cycles_per_iter <= 1.4)
    @expect(gracemont: cycles_per_iter <= 2.9)
    while (blocks > 0) {
        unsafe { var v: f32x8 = s[i - 8] }
        unsafe { var w: f32x8 = s[i - 16] }
        unsafe { d[i - 8] = v }
        unsafe { d[i - 16] = w }
        i -= 16
        blocks -= 1
    }
    if (((n - 1) & 63) >= 32) {
        unsafe { var x: f32x8 = s[i - 8] }
        unsafe { d[i - 8] = x }
    }
    d0[0] = first
}

@data(n = 4096)
fn _move_back(dst: ptr<u8>, src: ptr<u8>, n: u64) for aarch64 {
    var first: u8x16 = src[0]
    unsafe { var s16: ptr<u8> = ptr<u8>(u64(src) - 16) }
    unsafe { var d16: ptr<u8> = ptr<u8>(u64(dst) - 16) }
    unsafe { var s32: ptr<u8> = ptr<u8>(u64(src) - 32) }
    unsafe { var d32: ptr<u8> = ptr<u8>(u64(dst) - 32) }
    var i: u64 = n
    @expect(neoverse_n2: cycles_per_iter <= 2.3)
    while (i > 32) {
        unsafe { var v: u8x16 = s16[i] }
        unsafe { var w: u8x16 = s32[i] }
        unsafe { d16[i] = v }
        unsafe { d32[i] = w }
        i -= 32
    }
    if (i > 16) {
        unsafe { var x: u8x16 = s16[i] }
        unsafe { d16[i] = x }
    }
    dst[0] = first
}

// n octets, les deux blocs peuvent se chevaucher (memmove)
fn move_u8(dst: ptr<u8>, src: ptr<u8>, n: u64) {
    var ahead: u64 = u64(dst) - u64(src)  // dst avant src : un très grand nombre
    if (ahead >= n || n <= 128) {
        return tail copy_u8(dst, src, n)  // jusqu'à 128 octets, tout est lu avant d'écrire
    }
    return tail _move_back(dst, src, n)
}

fn copy_u64(dst: ptr<u64>, src: ptr<u64>, n: u64) {
    return tail copy_u8(ptr<u8>(dst), ptr<u8>(src), n << 3)
}

fn copy(comptime T: type, dst: ptr<T>, src: ptr<T>, n: u64) {
    return tail copy_u8(ptr<u8>(dst), ptr<u8>(src), n * size_of(T))
}

fn move(comptime T: type, dst: ptr<T>, src: ptr<T>, n: u64) {
    return tail move_u8(ptr<u8>(dst), ptr<u8>(src), n * size_of(T))
}

// --- remplir --------------------------------------------------------------------------------

// La valeur répétée sur 8 octets
interface Pattern {
    fn pattern(x: Self) -> u64
}

impl Pattern for u8 {
    @inline
    fn pattern(x: u8) -> u64 {
        return u64(x) * 72340172838076673
    }
}

impl Pattern for i8 {
    @inline
    fn pattern(x: i8) -> u64 {
        return u64(u8(x)) * 72340172838076673
    }
}

impl Pattern for u16 {
    @inline
    fn pattern(x: u16) -> u64 {
        return u64(x) * 281479271743489
    }
}

impl Pattern for i16 {
    @inline
    fn pattern(x: i16) -> u64 {
        return u64(u16(x)) * 281479271743489
    }
}

impl Pattern for u32 {
    @inline
    fn pattern(x: u32) -> u64 {
        return u64(x) * 4294967297
    }
}

impl Pattern for i32 {
    @inline
    fn pattern(x: i32) -> u64 {
        return u64(u32(x)) * 4294967297
    }
}

impl Pattern for u64 {
    @inline
    fn pattern(x: u64) -> u64 {
        return x
    }
}

impl Pattern for i64 {
    @inline
    fn pattern(x: i64) -> u64 {
        return u64(x)
    }
}

impl Pattern for f32 {
    @inline
    fn pattern(x: f32) -> u64 {
        var held: f32 = x
        var bits: ptr<u32> = ptr<u32>(&held)
        return u64(bits[0]) * 4294967297
    }
}

impl Pattern for f64 {
    @inline
    fn pattern(x: f64) -> u64 {
        var held: f64 = x
        var bits: ptr<u64> = ptr<u64>(&held)
        return bits[0]
    }
}

// n octets, n < 16, un multiple de la taille de l'élément
fn _fill_small(dst: ptr<u8>, p: u64, n: u64) {
    if (n >= 8) {
        unsafe { var d8: ptr<u64> = ptr<u64>(dst) }
        unsafe { var d8z: ptr<u64> = ptr<u64>(u64(dst) + n - 8) }
        d8[0] = p
        d8z[0] = p
        return
    }
    if (n >= 4) {
        unsafe { var d4: ptr<u32> = ptr<u32>(dst) }
        unsafe { var d4z: ptr<u32> = ptr<u32>(u64(dst) + n - 4) }
        d4[0] = u32(p)
        d4z[0] = u32(p)
        return
    }
    if (n >= 2) {
        unsafe { var d2: ptr<u16> = ptr<u16>(dst) }
        unsafe { var d2z: ptr<u16> = ptr<u16>(u64(dst) + n - 2) }
        d2[0] = u16(p)
        d2z[0] = u16(p)
        return
    }
    if (n == 1) {
        dst[0] = u8(p)
    }
}

// n octets du motif p (8 octets), n un multiple de la taille de l'élément
@data(n = 4096)
@expect(vs_c <= 1.25)
fn fill_bytes(dst: ptr<u8>, p: u64, n: u64) for x86_64 {
    if (n >= 32) {  // à part : seuls ces chemins se servent des ymm (vzeroupper)
        if (n > 256) {
            return tail _fill_long(dst, p, n)
        }
        return tail _fill_mid(dst, p, n)
    }
    if (n < 16) {
        return tail _fill_small(dst, p, n)
    }
    unsafe { var d: ptr<u64> = ptr<u64>(dst) }
    unsafe { var e: ptr<u64> = ptr<u64>(u64(dst) + n - 16) }
    d[0] = p
    unsafe { d[1] = p }
    e[0] = p
    unsafe { e[1] = p }
}

// 32 à 256 octets, sans boucle : depuis le début et depuis la fin, comme _copy_mid
fn _fill_mid(dst: ptr<u8>, p: u64, n: u64) for x86_64 {
    var v: i64x4 = splat(p)
    unsafe { var d: ptr<u64> = ptr<u64>(dst) }
    unsafe { var dz: ptr<u64> = ptr<u64>(u64(dst) + n - 128) }
    d[0] = v
    unsafe { dz[12] = v }
    if (n > 64) {
        unsafe { d[4] = v }
        unsafe { dz[8] = v }
        if (n > 128) {
            unsafe { d[8] = v }
            unsafe { d[12] = v }
            unsafe { dz[4] = v }
            dz[0] = v
        }
    }
}

@data(n = 4096)
fn _fill_long(dst: ptr<u8>, p: u64, n: u64) for x86_64 {
    unsafe { var d: ptr<u64> = ptr<u64>(dst) }
    var v: i64x4 = splat(p)
    unsafe { var dz: ptr<u64> = ptr<u64>(u64(dst) + n - 32) }
    var words: u64 = ((n - 1) >> 6) << 3
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 1.2)
    @expect(gracemont: cycles_per_iter <= 2.3)
    while (i < words) {
        unsafe { d[i] = v }
        unsafe { d[i + 4] = v }
        i += 8
    }
    if (((n - 1) & 63) >= 32) {
        unsafe { d[i] = v }
    }
    dz[0] = v
}

@data(n = 4096)
@expect(vs_c <= 1.25)
fn fill_bytes(dst: ptr<u8>, p: u64, n: u64) for aarch64 {
    if (n < 16) {
        return tail _fill_small(dst, p, n)
    }
    var v: i64x2 = splat(p)
    unsafe { var d: ptr<u64> = ptr<u64>(dst) }
    unsafe { var dz: ptr<u64> = ptr<u64>(u64(dst) + n - 16) }
    var at: ptr<u64> = d
    var blocks: u64 = (n - 1) >> 5
    @expect(neoverse_n2: cycles_per_iter <= 1.4)
    while (blocks > 0) {
        at[0] = v
        unsafe { at[2] = v }
        at += 4
        blocks -= 1
    }
    if (((n - 1) & 31) >= 16) {
        at[0] = v
    }
    dz[0] = v
}

fn fill(comptime T: Pattern, dst: ptr<T>, x: T, n: u64) {
    var p: u64 = T.pattern(x)
    return tail fill_bytes(ptr<u8>(dst), p, n * size_of(T))
}

// --- comparer, chercher ---------------------------------------------------------------------

// L'ordre de a et b au premier élément qui diffère : -1 (a avant b), 1, ou 0 s'ils sont égaux
fn compare(comptime T: type, a: ptr<T> { a.len >= n }, b: ptr<T> { b.len >= n }, n: u64) -> i64 {
    var i: u64 = 0
    @vectorize(unroll = 4)
    while (i < n && a[i] == b[i]) {
        i += 1
    }
    if (i == n) {
        return 0
    }
    if (a[i] < b[i]) {
        return -1
    }
    return 1
}

// L'indice du premier élément égal à x
fn find(comptime T: type, a: ptr<T> { a.len >= n }, n: u64, x: T) -> Option<u64> {
    var i: u64 = 0
    @vectorize(unroll = 4)
    while (i < n && a[i] != x) {
        i += 1
    }
    if (i == n) {
        return Option.None
    }
    return Option.Some(i)
}

// --- tests : `cpu-lang test src/cpu_lang/lib/std/mem.cl` (exécutés sur la machine) ----------

global COPY_A: [u8; 330]
global COPY_B: [u8; 331]
global COPY_U: [u64; 37]
global COPY_V: [u64; 38]
global COPY_X: [f32; 19]
global COPY_Y: [f32; 19]

test "copy_u8, copy_u64 (et des f32 par copy_u8) : n de 0 à 330, rien écrit après n" {
    var k: u64 = 0
    while (k < 330) {
        COPY_A[k] = u8(k * 7 + 3)
        k += 1
    }
    var n: u64 = 0
    while (n <= 330) {
        k = 0
        while (k <= 330) {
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

global AREA: [u8; 520]
global WANT: [u8; 520]

fn _numbered(p: ptr<u8>, n: u64) {
    var k: u64 = 0
    while (k < n) {
        unsafe { p[k] = u8(k * 7 + 3) }
        k += 1
    }
}

test "move : n de 0 à 330, dst avant et après src, tous les chevauchements proches" {
    var n: u64 = 0
    while (n <= 330) {
        var gap: u64 = 0
        while (gap <= 80) {
            var back: u64 = 0
            while (back < 2) {
                _numbered(AREA, 520)
                _numbered(WANT, 520)
                var from: u64 = 10 + (1 - back) * gap
                var to: u64 = 10 + back * gap
                var k: u64 = 0
                while (k < n) {
                    var at: u64 = to + k
                    WANT[at] = u8((from + k) * 7 + 3)
                    k += 1
                }
                move(u8, &AREA[to], &AREA[from], n)
                k = 0
                while (k < 520) {
                    assert(AREA[k] == WANT[k])
                    k += 1
                }
                back += 1
            }
            gap += 1
        }
        n += 1
    }
}

global F8: [u8; 350]
global F16: [u16; 110]
global FF: [f32; 60]
global FD: [f64; 60]

test "fill : n de 0 à 330, rien écrit autour" {
    var n: u64 = 0
    var k: u64 = 0
    while (n <= 330) {
        fill(u8, F8, 9, 350)
        fill(u8, &F8[5], 171, n)
        k = 0
        while (k < 350) {
            var want: u64 = 9
            if (k >= 5 && k < 5 + n) {
                want = 171
            }
            assert(F8[k] == want)
            k += 1
        }
        n += 1
    }
    n = 0
    while (n <= 50) {
        fill(u16, F16, 1, 110)
        fill(u16, &F16[1], 54321, n)
        fill(f32, FF, 0.25, 60)
        fill(f32, &FF[1], 1.5, n)
        fill(f64, FD, 0.25, 60)
        fill(f64, &FD[1], 2.5, n)
        assert(F16[0] == 1)
        assert(F16[n + 1] == 1)
        assert(FF[0] == 0.25)
        assert(FF[n + 1] == 0.25)
        assert(FD[0] == 0.25)
        assert(FD[n + 1] == 0.25)
        k = 1
        while (k <= n) {
            assert(F16[k] == 54321)
            assert(FF[k] == 1.5)
            assert(FD[k] == 2.5)
            k += 1
        }
        n += 1
    }
}

global I: [i32; 70]
global J: [i32; 70]

test "compare et find : chaque position, l'ordre signé" {
    fill(i32, I, -5, 70)
    fill(i32, J, -5, 70)
    var n: u64 = 70
    assert(compare(i32, I, J, n) == 0)
    assert(compare(i32, I, J, 0) == 0)
    var k: u64 = 0
    while (k < n) {
        J[k] = 3
        assert(compare(i32, I, J, n) == -1)
        assert(compare(i32, J, I, n) == 1)
        assert(compare(i32, I, J, k) == 0)
        var o: Option<u64> = find(i32, J, n, 3)
        assert(o.tag == Option.Some)
        var at: u64 = o.Some
        assert(at == k)
        o = find(i32, J, k, 3)
        assert(o.tag == Option.None)
        J[k] = -5
        k += 1
    }
    copy(i32, J, I, n)
    assert(compare(i32, J, I, n) == 0)
}
