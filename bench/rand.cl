// std.rand (#290) contre les implémentations de référence en C (bench/ref/rand.c :
// xoshiro256starstar.c de Vigna, pcg64_random_r d'O'Neill sur __uint128_t) :
//
//   cpu-lang bench bench/rand.cl --against --uarch all
//
// Chaque fonction tire n nombres d'un générateur semé par 42 et rend leur somme (ou leur xor) :
// les deux côtés rendent la même valeur. fill : n cases par xoshiro_fill, puis leur xor.

import std.rand

global _OUT: [u64; 65536]

@data(n = 65536)
@expect(golden_cove: vs_c <= 1.25)
@expect(gracemont: vs_c <= 1.4)
@expect(neoverse_n2: vs_c <= 1.2)
fn xoshiro_sum(n: u64) -> u64 {
    var r: Xoshiro = xoshiro_seed(42)
    var s: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 3.2)
    @expect(gracemont: cycles_per_iter <= 4.2)
    @expect(neoverse_n2: cycles_per_iter <= 4.2)
    for (var i: u64 = 0; i < n; i += 1) {
        s += xoshiro_next(&r)
    }
    return s
}

@data(n = 65536)
@expect(golden_cove: vs_c <= 1.3)
@expect(gracemont: vs_c <= 1.3)
@expect(neoverse_n2: vs_c <= 2.1)                // 1,99 mesuré : constantes de 64 bits refaites à chaque tour (#317), rotation variable en 6 instructions (#474)
fn pcg_sum(n: u64) -> u64 {
    var p: Pcg = pcg_seed(42)
    var s: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 7.6)
    @expect(gracemont: cycles_per_iter <= 11.5)
    @expect(neoverse_n2: cycles_per_iter <= 10.3)
    for (var i: u64 = 0; i < n; i += 1) {
        s += pcg_next(&p)
    }
    return s
}

@data(n = 65536)
@expect(golden_cove: vs_c <= 1.15)
@expect(gracemont: vs_c <= 1.6)
@expect(neoverse_n2: vs_c <= 1.25)
fn below_sum(n: u64) -> u64 {
    var r: Xoshiro = xoshiro_seed(42)
    var s: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 10.5)
    @expect(gracemont: cycles_per_iter <= 15.8)
    @expect(neoverse_n2: cycles_per_iter <= 5.8)
    for (var i: u64 = 0; i < n; i += 1) {
        s += xoshiro_below(&r, 1000)
    }
    return s
}

@data(n = 65536)
@expect(golden_cove: vs_c <= 1.1)
@expect(gracemont: vs_c <= 1.35)
@expect(neoverse_n2: vs_c <= 1.35)
fn unit_sum(n: u64) -> u64 {
    var r: Xoshiro = xoshiro_seed(42)
    var s: f64 = 0.0
    @expect(golden_cove: cycles_per_iter <= 4.2)
    @expect(gracemont: cycles_per_iter <= 5.1)
    @expect(neoverse_n2: cycles_per_iter <= 6.3)
    for (var i: u64 = 0; i < n; i += 1) {
        s += xoshiro_f64(&r)
    }
    return u64(s)
}

@data(n = 65536)
@expect(golden_cove: vs_c <= 1.3)
@expect(gracemont: vs_c <= 1.55)
@expect(neoverse_n2: vs_c <= 1.4)
fn fill(n: u64) -> u64 {
    var r: Xoshiro = xoshiro_seed(42)
    xoshiro_fill(&r, &_OUT[0], n)
    var x: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        x = x ^ _OUT[i]
    }
    return x
}
