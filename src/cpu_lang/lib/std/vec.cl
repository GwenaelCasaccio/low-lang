// std.vec : opérations élément par élément sur des tableaux, avec leurs contrats.
//
//   import std.vec
//   add_f32(a, b, c, n)        // c[i] = a[i] + b[i]
//
// Contrats en cycles par élément, P-core et E-core (`cpu-lang sim --uarch all`). Une
// opération élément par élément lit et écrit la mémoire : ces fonctions butent sur les ports
// de load/store (et, au-delà du L1, sur la bande passante : essayer --data n=10000000).
// Hypothèse non vérifiée : le tableau écrit ne recouvre pas ceux qui sont lus.

@data(n = 4096)
@expect(vs_c <= 1.3)
fn add_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.105)
    @expect(gracemont: cycles_per_element <= 0.5)  // 48 Kio > son L1 de 32 : L2, lignes réécrites
    @expect(vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    for i in 0..n, unroll = U {
        c[i] = a[i] + b[i]
    }
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn mul_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.105)
    @expect(gracemont: cycles_per_element <= 0.5)  // 48 Kio > son L1 de 32 : L2, lignes réécrites
    @expect(vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    for i in 0..n, unroll = U {
        c[i] = a[i] * b[i]
    }
}

// c[i] += a[i] * b[i] : un vfmadd231ps par vecteur
@data(n = 4096)
@expect(vs_c <= 1.3)
fn fma_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.125)
    @expect(gracemont: cycles_per_element <= 0.5)  // 48 Kio > son L1 de 32 : L2, lignes réécrites
    @expect(vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    for i in 0..n, unroll = U {
        c[i] += a[i] * b[i]
    }
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn copy_f32(d: ptr<f32>, s: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.16)
    @expect(vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    for i in 0..n, unroll = U {
        d[i] = s[i]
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
    @expect(vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    for i in 0..n, unroll = U {
        c[i] = a[i] + b[i]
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
