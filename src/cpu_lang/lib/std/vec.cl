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
fn add_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.105)
    @expect(gracemont: cycles_per_element <= 0.375)
    for i in 0..n, unroll = U {
        c[i] = a[i] + b[i]
    }
}

@data(n = 4096)
fn mul_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.105)
    @expect(gracemont: cycles_per_element <= 0.375)
    for i in 0..n, unroll = U {
        c[i] = a[i] * b[i]
    }
}

// c[i] += a[i] * b[i] : un vfmadd231ps par vecteur
@data(n = 4096)
fn fma_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.125)
    @expect(gracemont: cycles_per_element <= 0.375)
    for i in 0..n, unroll = U {
        c[i] += a[i] * b[i]
    }
}

@data(n = 4096)
fn copy_f32(d: ptr<f32>, s: ptr<f32>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.0625)
    @expect(gracemont: cycles_per_element <= 0.16)
    for i in 0..n, unroll = U {
        d[i] = s[i]
    }
}

// 3 tableaux de 4096 f64 = 96 Kio : plus que le L1 (48 Kio), le L2 fixe le rythme
@data(n = 4096)
fn add_f64(a: ptr<f64>, b: ptr<f64>, c: ptr<f64>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.375)
    @expect(gracemont: cycles_per_element <= 0.75)
    for i in 0..n, unroll = U {
        c[i] = a[i] + b[i]
    }
}
