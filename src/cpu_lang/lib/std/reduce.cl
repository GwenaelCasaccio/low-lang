// std.reduce : réductions sur des tableaux, avec leurs contrats de performance.
//
//   import std.reduce
//   var s: f32 = sum_f32(a, n)
//
// Chaque fonction porte ses contrats en cycles par élément, sur P-core (Golden Cove) et sur
// E-core (Gracemont), vérifiés par `cpu-lang sim --uarch all` sur ce fichier et par les tests.
// Le nombre d'accumulateurs U vient de `cpu-lang explore -f <fn> --set U=...` : assez de
// chaînes indépendantes pour couvrir la latence, pas plus que les ports n'en absorbent.
// Hypothèses : n quelconque (reste scalaire) ; max et min demandent au moins un élément.

@data(n = 4096)
@expect(golden_cove: vs_c <= 0.75)
@expect(gracemont: vs_c <= 0.75)
@expect(neoverse_n2: vs_c <= 1.25)
fn sum_f32(a: ptr<f32>, n: u64) -> f32 {
    comptime U = 4
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.125)
    @expect(neoverse_n2: cycles_per_element <= 0.16)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
@expect(golden_cove: vs_c <= 0.75)
@expect(gracemont: vs_c <= 0.75)
@expect(neoverse_n2: vs_c <= 1.25)
fn sum_f64(a: ptr<f64>, n: u64) -> f64 {
    comptime U = 4
    var s: f64
    @expect(golden_cove: cycles_per_element <= 0.125)
    @expect(gracemont: cycles_per_element <= 0.25)
    @expect(neoverse_n2: cycles_per_element <= 0.31)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
@expect(vs_c <= 1.2)
fn sum_u64(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 4
    var s: u64
    @expect(golden_cove: cycles_per_element <= 0.34)
    @expect(gracemont: cycles_per_element <= 0.7)  // mesuré 0,67 (bench -u gracemont), simulé 0,52
    @expect(neoverse_n2: cycles_per_element <= 0.31)  // NEON : 128 bits par instruction
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
@expect(vs_c <= 1.25)
fn dot_f32(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    comptime U = 6
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.084)
    @expect(gracemont: cycles_per_element <= 0.25)
    @expect(neoverse_n2: cycles_per_element <= 0.20)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    s = sum(i in 0..n, unroll = U) a[i] * b[i]
    return s
}

@data(n = 4096)
@expect(golden_cove: vs_c <= 0.5)
@expect(gracemont: vs_c <= 0.5)
@expect(neoverse_n2: vs_c <= 0.95)
fn max_f32(a: ptr<f32>, n: u64) -> f32 {
    comptime U = 8
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.125)
    @expect(neoverse_n2: cycles_per_element <= 0.13)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    s = max(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
@expect(golden_cove: vs_c <= 0.5)
@expect(gracemont: vs_c <= 0.5)
@expect(neoverse_n2: vs_c <= 0.95)
fn min_f32(a: ptr<f32>, n: u64) -> f32 {
    comptime U = 8
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.125)
    @expect(neoverse_n2: cycles_per_element <= 0.13)  // NEON : 128 bits par instruction
    @expect(golden_cove: vector_bits == 256)  // ymm : 8 f32 ou 4 f64 par instruction
    @expect(gracemont: vector_bits == 256)
    s = min(i in 0..n, unroll = U) a[i]
    return s
}


// --- tests : `cpu-lang test src/cpu_lang/lib/std/reduce.cl` (exécutés sur la machine) -------
// Chaque réduction comparée à une boucle scalaire pour n de 0 à 64 : boucle principale vide,
// pleine, et chaque taille de reste. Les valeurs sont des entiers : les sommes sont exactes.

global UN: [u64; 64] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64]
global FL: [f32; 64] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 31.0, 32.0, 33.0, 34.0, 35.0, 36.0, 37.0, 38.0, 39.0, 40.0, 41.0, 42.0, 43.0, 44.0, 45.0, 46.0, 47.0, 48.0, 49.0, 50.0, 51.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.0, 63.0, 64.0]
global DB: [f64; 64] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 31.0, 32.0, 33.0, 34.0, 35.0, 36.0, 37.0, 38.0, 39.0, 40.0, 41.0, 42.0, 43.0, 44.0, 45.0, 46.0, 47.0, 48.0, 49.0, 50.0, 51.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.0, 63.0, 64.0]
global MIX: [f32; 64] = [0.00, 24.75, -6.50, -23.25, 12.25, 20.00, -17.50, -15.50, 21.50, 10.00, -24.00, -3.75, 25.00, -2.75, -24.25, 9.00, 22.00, -14.75, -18.25, 19.25, 13.25, -22.75, -7.25, 24.75, 1.00, -25.00, 5.50, 23.50, -11.50, -20.50, 16.75, 16.25, -21.00, -10.75, 23.75, 4.75, -25.00, 1.75, 24.50, -8.00, -22.50, 13.75, 19.00, -18.75, -14.00, 22.25, 8.25, -24.50, -2.00, 25.00, -4.50, -23.75, 10.50, 21.00, -16.00, -17.00, 20.25, 11.75, -23.50, -5.75, 24.75, -0.75, -24.75, 7.00]

test "sum_f32 = boucle scalaire, n de 0 à 64" {
    var n: u64 = 0
    var i: u64
    var x: f32
    var s: f32
    var want: f32
    while (n <= 64) {
        s = sum_f32(FL, n)
        want = 0.0
        i = 0
        while (i < n) {
            x = FL[i]
            want += x
            i += 1
        }
        assert(s == want)
        n += 1
    }
}

test "sum_f64 = boucle scalaire, n de 0 à 64" {
    var n: u64 = 0
    var i: u64
    var x: f64
    var s: f64
    var want: f64
    while (n <= 64) {
        s = sum_f64(DB, n)
        want = 0.0
        i = 0
        while (i < n) {
            x = DB[i]
            want += x
            i += 1
        }
        assert(s == want)
        n += 1
    }
}

test "sum_u64 : n(n+1)/2, n de 0 à 64" {
    var n: u64 = 0
    var s: u64
    var want: u64
    while (n <= 64) {
        s = sum_u64(UN, n)
        want = n * (n + 1)
        want = want / 2
        assert(s == want)
        n += 1
    }
}

test "dot_f32 = somme des carrés, n de 0 à 64" {
    var n: u64 = 0
    var i: u64
    var x: f32
    var s: f32
    var want: f32
    while (n <= 64) {
        s = dot_f32(FL, FL, n)
        want = 0.0
        i = 0
        while (i < n) {
            x = FL[i]
            want += x * x
            i += 1
        }
        assert(s == want)
        n += 1
    }
}

test "max_f32 et min_f32 = boucle scalaire, n de 1 à 64" {
    var n: u64 = 1
    var i: u64
    var x: f32
    var hi: f32
    var lo: f32
    var got: f32
    while (n <= 64) {
        hi = MIX[0]
        lo = MIX[0]
        i = 1
        while (i < n) {
            x = MIX[i]
            if (x > hi) {
                hi = x
            }
            if (x < lo) {
                lo = x
            }
            i += 1
        }
        got = max_f32(MIX, n)
        assert(got == hi)
        got = min_f32(MIX, n)
        assert(got == lo)
        n += 1
    }
}
