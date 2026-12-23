// std.vec : élément par élément sur des tableaux, l'opération donnée par une closure.
//
//   import std.vec
//   map(f32, c, a, n, |x| [k] x * k + 1.0)     // c[i] = a[i] * k + 1.0
//   zip(f32, c, a, b, n, |x, y| x + y)         // c[i] = a[i] + b[i]
//   scan(u64, c, a, n, 0, |acc, x| acc + x)    // c[i] = a[0] + ... + a[i]
//
// T : f32, f64, ou un entier de 8 à 64 bits. Les trois sont @inline : la boucle est dans
// l'appelant, celle qu'on écrirait à la main (vérifié par @same_as). map et zip vont par
// vecteurs quand chaque opération de la closure en a un (README, « Élément par élément »).
// Hypothèse non vérifiée : dst est un des tableaux lus, ou n'en recouvre aucun.
//
// add_f32, mul_f32... : les mêmes boucles écrites à la main, avec leurs contrats en cycles par
// élément (`cpu-lang sim --uarch all`) : elles butent sur les ports de load/store (et, au-delà
// du L1, sur la bande passante : essayer --data n=10000000).
@safety(ptr)
// dst[i] = f(a[i])
@inline
fn map(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64, comptime f: fn(T) -> T) {
    comptime U = 2
    for i in 0..n, unroll = U {
        unsafe { dst[i] = f(a[i]) }
    }
}

// dst[i] = f(a[i], b[i])
@inline
fn zip(comptime T: type, dst: ptr<T>, a: ptr<T>, b: ptr<T>, n: u64, comptime f: fn(T, T) -> T) {
    comptime U = 2
    for i in 0..n, unroll = U {
        unsafe { dst[i] = f(a[i], b[i]) }
    }
}

// acc = init, puis acc = f(acc, a[i]) et dst[i] = acc : chaque élément attend le précédent,
// un par un, dans l'ordre. Pour reprendre après un bloc, init est la dernière valeur écrite.
// La boucle est courte : @align_loops(32) sur l'appelant évite à Gracemont deux blocs par tour.
@inline
fn scan(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64, init: T, comptime f: fn(T, T) -> T) {
    var acc: T = init
    var i: u64 = 0
    while (i < n) {
        unsafe { acc = f(acc, a[i]) }
        unsafe { dst[i] = acc }
        i += 1
    }
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn add_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.105)
    @expect(gracemont: cycles_per_element <= 0.5)  // 48 Kio > son L1 de 32 : L2, lignes réécrites
    @expect(neoverse_n2: cycles_per_element <= 0.36)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    for i in 0..n, unroll = U {
        unsafe { c[i] = a[i] + b[i] }
    }
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn mul_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.105)
    @expect(gracemont: cycles_per_element <= 0.5)  // 48 Kio > son L1 de 32 : L2, lignes réécrites
    @expect(neoverse_n2: cycles_per_element <= 0.36)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    for i in 0..n, unroll = U {
        unsafe { c[i] = a[i] * b[i] }
    }
}

// c[i] += a[i] * b[i] : un vfmadd231ps par vecteur
@data(n = 4096)
@expect(vs_c <= 1.3)
fn fma_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.125)
    @expect(gracemont: cycles_per_element <= 0.5)  // 48 Kio > son L1 de 32 : L2, lignes réécrites
    @expect(neoverse_n2: cycles_per_element <= 0.46)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    for i in 0..n, unroll = U {
        unsafe { c[i] += a[i] * b[i] }
    }
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn copy_f32(d: ptr<f32>, s: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.16)
    @expect(neoverse_n2: cycles_per_element <= 0.26)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    for i in 0..n, unroll = U {
        unsafe { d[i] = s[i] }
    }
}

// 3 tableaux de 4096 f64 = 96 Kio : plus que le L1 (48 Kio), le L2 fixe le rythme : par tour
// de 8 éléments, 192 o lus du L2 et 64 o de lignes modifiées réécrites, à ~38 o/cycle
@data(n = 4096)
@expect(vs_c <= 1.3)
fn add_f64(a: ptr<f64>, b: ptr<f64>, c: ptr<f64>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.875)  // mesuré : 0.98 à 1.0 (bench --method tsc)
    @expect(gracemont: cycles_per_element <= 1.0)
    @expect(neoverse_n2: cycles_per_element <= 0.71)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    for i in 0..n, unroll = U {
        unsafe { c[i] = a[i] + b[i] }
    }
}


// --- tests : `cpu-lang test src/cpu_lang/lib/std/vec.cl` (exécutés sur la machine) ----------
// Pour n de 0 à 64 : chaque élément écrit est juste, et rien n'est écrit après n (sentinelle).

global FL: [f32; 64] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 31.0, 32.0, 33.0, 34.0, 35.0, 36.0, 37.0, 38.0, 39.0, 40.0, 41.0, 42.0, 43.0, 44.0, 45.0, 46.0, 47.0, 48.0, 49.0, 50.0, 51.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.0, 63.0, 64.0]
global DB: [f64; 64] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 31.0, 32.0, 33.0, 34.0, 35.0, 36.0, 37.0, 38.0, 39.0, 40.0, 41.0, 42.0, 43.0, 44.0, 45.0, 46.0, 47.0, 48.0, 49.0, 50.0, 51.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.0, 63.0, 64.0]
global OUT: [f32; 65]
global OUTD: [f64; 65]

test "add_f32, mul_f32, fma_f32, copy_f32 : éléments justes, rien après n" {
    var n: u64 = 0
    var i: u64
    var x: f32
    var got: f32
    var want: f32
    var sentinel: f32 = -1.0
    while (n <= 64) {
        OUT[n] = sentinel
        add_f32(FL, FL, OUT, n)
        i = 0
        while (i < n) {
            x = FL[i]
            want = x + x
            got = OUT[i]
            assert(got == want)
            i += 1
        }
        got = OUT[n]
        assert(got == sentinel)
        mul_f32(FL, FL, OUT, n)
        fma_f32(FL, FL, OUT, n)
        i = 0
        while (i < n) {
            x = FL[i]
            want = x * x
            want += x * x
            got = OUT[i]
            assert(got == want)
            i += 1
        }
        copy_f32(OUT, FL, n)
        i = 0
        while (i < n) {
            want = FL[i]
            got = OUT[i]
            assert(got == want)
            i += 1
        }
        got = OUT[n]
        assert(got == sentinel)
        n += 1
    }
}

test "add_f64 : éléments justes, rien après n" {
    var n: u64 = 0
    var i: u64
    var x: f64
    var got: f64
    var want: f64
    var sentinel: f64 = -1.0
    while (n <= 64) {
        OUTD[n] = sentinel
        add_f64(DB, DB, OUTD, n)
        i = 0
        while (i < n) {
            x = DB[i]
            want = x + x
            got = OUTD[i]
            assert(got == want)
            i += 1
        }
        got = OUTD[n]
        assert(got == sentinel)
        n += 1
    }
}

global V_F32_A: [f32; 40]
global V_F32_B: [f32; 40]
global V_F32_D: [f32; 41]

test "map, zip, scan(f32) : éléments justes, rien après n, sur place" {
    var i: u64 = 0
    while (i < 40) {
        V_F32_A[i] = f32(i * 7 % 13)
        V_F32_B[i] = f32(i * 5 % 11)
        i += 1
    }
    var k: f32 = f32(3)
    var guard: f32 = 99.0
    var zero: f32 = 0.0
    var x: f32
    var y: f32
    var want: f32
    var got: f32
    var n: u64 = 0
    while (n <= 40) {
        V_F32_D[n] = guard
        map(f32, V_F32_D, V_F32_A, n, |x| [k] x * k + 1.0)
        i = 0
        while (i < n) {
            x = V_F32_A[i]
            want = x * k + 1.0
            got = V_F32_D[i]
            assert(got == want)
            i += 1
        }
        zip(f32, V_F32_D, V_F32_A, V_F32_B, n, |x, y| x + y)
        map(f32, V_F32_D, V_F32_D, n, |x| x + x)  // sur place
        i = 0
        while (i < n) {
            x = V_F32_A[i]
            y = V_F32_B[i]
            want = x + y
            want += want
            got = V_F32_D[i]
            assert(got == want)
            i += 1
        }
        scan(f32, V_F32_D, V_F32_A, n, zero, |acc, x| acc + x)
        want = 0.0
        i = 0
        while (i < n) {
            x = V_F32_A[i]
            want += x
            got = V_F32_D[i]
            assert(got == want)
            i += 1
        }
        got = V_F32_D[n]
        assert(got == guard)
        n += 1
    }
}

global V_F64_A: [f64; 40]
global V_F64_B: [f64; 40]
global V_F64_D: [f64; 41]

test "map, zip, scan(f64) : éléments justes, rien après n, sur place" {
    var i: u64 = 0
    while (i < 40) {
        V_F64_A[i] = f64(i * 7 % 13)
        V_F64_B[i] = f64(i * 5 % 11)
        i += 1
    }
    var k: f64 = f64(3)
    var guard: f64 = 99.0
    var zero: f64 = 0.0
    var x: f64
    var y: f64
    var want: f64
    var got: f64
    var n: u64 = 0
    while (n <= 40) {
        V_F64_D[n] = guard
        map(f64, V_F64_D, V_F64_A, n, |x| [k] x * k + 1.0)
        i = 0
        while (i < n) {
            x = V_F64_A[i]
            want = x * k + 1.0
            got = V_F64_D[i]
            assert(got == want)
            i += 1
        }
        zip(f64, V_F64_D, V_F64_A, V_F64_B, n, |x, y| x + y)
        map(f64, V_F64_D, V_F64_D, n, |x| x + x)  // sur place
        i = 0
        while (i < n) {
            x = V_F64_A[i]
            y = V_F64_B[i]
            want = x + y
            want += want
            got = V_F64_D[i]
            assert(got == want)
            i += 1
        }
        scan(f64, V_F64_D, V_F64_A, n, zero, |acc, x| acc + x)
        want = 0.0
        i = 0
        while (i < n) {
            x = V_F64_A[i]
            want += x
            got = V_F64_D[i]
            assert(got == want)
            i += 1
        }
        got = V_F64_D[n]
        assert(got == guard)
        n += 1
    }
}

global V_U64_A: [u64; 40]
global V_U64_B: [u64; 40]
global V_U64_D: [u64; 41]

test "map, zip, scan(u64) : éléments justes, rien après n, sur place" {
    var i: u64 = 0
    while (i < 40) {
        V_U64_A[i] = u64(i * 7 % 13)
        V_U64_B[i] = u64(i * 5 % 11)
        i += 1
    }
    var k: u64 = u64(3)
    var guard: u64 = 99
    var zero: u64 = 0
    var x: u64
    var y: u64
    var want: u64
    var got: u64
    var n: u64 = 0
    while (n <= 40) {
        V_U64_D[n] = guard
        map(u64, V_U64_D, V_U64_A, n, |x| [k] x * k + 1)
        i = 0
        while (i < n) {
            x = V_U64_A[i]
            want = x * k + 1
            got = V_U64_D[i]
            assert(got == want)
            i += 1
        }
        zip(u64, V_U64_D, V_U64_A, V_U64_B, n, |x, y| x + y)
        map(u64, V_U64_D, V_U64_D, n, |x| x + x)  // sur place
        i = 0
        while (i < n) {
            x = V_U64_A[i]
            y = V_U64_B[i]
            want = x + y
            want += want
            got = V_U64_D[i]
            assert(got == want)
            i += 1
        }
        scan(u64, V_U64_D, V_U64_A, n, zero, |acc, x| acc + x)
        want = 0
        i = 0
        while (i < n) {
            x = V_U64_A[i]
            want += x
            got = V_U64_D[i]
            assert(got == want)
            i += 1
        }
        got = V_U64_D[n]
        assert(got == guard)
        n += 1
    }
}

global V_I32_A: [i32; 40]
global V_I32_B: [i32; 40]
global V_I32_D: [i32; 41]

test "map, zip, scan(i32) : éléments justes, rien après n, sur place" {
    var i: u64 = 0
    while (i < 40) {
        V_I32_A[i] = i32(i * 7 % 13)
        V_I32_B[i] = i32(i * 5 % 11)
        i += 1
    }
    var k: i32 = i32(3)
    var guard: i32 = 99
    var zero: i32 = 0
    var x: i32
    var y: i32
    var want: i32
    var got: i32
    var n: u64 = 0
    while (n <= 40) {
        V_I32_D[n] = guard
        map(i32, V_I32_D, V_I32_A, n, |x| [k] x * k + 1)
        i = 0
        while (i < n) {
            x = V_I32_A[i]
            want = x * k + 1
            got = V_I32_D[i]
            assert(got == want)
            i += 1
        }
        zip(i32, V_I32_D, V_I32_A, V_I32_B, n, |x, y| x + y)
        map(i32, V_I32_D, V_I32_D, n, |x| x + x)  // sur place
        i = 0
        while (i < n) {
            x = V_I32_A[i]
            y = V_I32_B[i]
            want = x + y
            want += want
            got = V_I32_D[i]
            assert(got == want)
            i += 1
        }
        scan(i32, V_I32_D, V_I32_A, n, zero, |acc, x| acc + x)
        want = 0
        i = 0
        while (i < n) {
            x = V_I32_A[i]
            want += x
            got = V_I32_D[i]
            assert(got == want)
            i += 1
        }
        got = V_I32_D[n]
        assert(got == guard)
        n += 1
    }
}

global V_U8_A: [u8; 40]
global V_U8_B: [u8; 40]
global V_U8_D: [u8; 41]

test "map, zip, scan(u8) : éléments justes, rien après n, sur place" {
    var i: u64 = 0
    while (i < 40) {
        V_U8_A[i] = u8(i * 7 % 13)
        V_U8_B[i] = u8(i * 5 % 11)
        i += 1
    }
    var k: u8 = u8(3)
    var guard: u8 = 99
    var zero: u8 = 0
    var x: u8
    var y: u8
    var want: u8
    var got: u8
    var n: u64 = 0
    while (n <= 40) {
        V_U8_D[n] = guard
        map(u8, V_U8_D, V_U8_A, n, |x| [k] x * k + 1)
        i = 0
        while (i < n) {
            x = V_U8_A[i]
            want = x * k + 1
            got = V_U8_D[i]
            assert(got == want)
            i += 1
        }
        zip(u8, V_U8_D, V_U8_A, V_U8_B, n, |x, y| x + y)
        map(u8, V_U8_D, V_U8_D, n, |x| x + x)  // sur place
        i = 0
        while (i < n) {
            x = V_U8_A[i]
            y = V_U8_B[i]
            want = x + y
            want += want
            got = V_U8_D[i]
            assert(got == want)
            i += 1
        }
        scan(u8, V_U8_D, V_U8_A, n, zero, |acc, x| acc + x)
        want = 0
        i = 0
        while (i < n) {
            x = V_U8_A[i]
            want += x
            got = V_U8_D[i]
            assert(got == want)
            i += 1
        }
        got = V_U8_D[n]
        assert(got == guard)
        n += 1
    }
}
