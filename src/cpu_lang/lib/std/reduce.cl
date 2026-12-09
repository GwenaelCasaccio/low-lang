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
fn sum_f32(a: ptr<f32>, n: u64) -> f32 {
    comptime U = 4
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.125)
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
fn sum_f64(a: ptr<f64>, n: u64) -> f64 {
    comptime U = 4
    var s: f64
    @expect(golden_cove: cycles_per_element <= 0.125)
    @expect(gracemont: cycles_per_element <= 0.25)
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
fn sum_u64(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 4
    var s: u64
    @expect(golden_cove: cycles_per_element <= 0.34)
    @expect(gracemont: cycles_per_element <= 0.5)
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
fn dot_f32(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    comptime U = 6
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.084)
    @expect(gracemont: cycles_per_element <= 0.25)
    s = sum(i in 0..n, unroll = U) a[i] * b[i]
    return s
}

@data(n = 4096)
fn max_f32(a: ptr<f32>, n: u64) -> f32 {
    comptime U = 8
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.125)
    s = max(i in 0..n, unroll = U) a[i]
    return s
}

@data(n = 4096)
fn min_f32(a: ptr<f32>, n: u64) -> f32 {
    comptime U = 8
    var s: f32
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.125)
    s = min(i in 0..n, unroll = U) a[i]
    return s
}
