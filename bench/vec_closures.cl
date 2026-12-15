// map, zip, scan (std.vec, #278) contre la même boucle en C :
//
//   cpu-lang sim bench/vec_closures.cl --uarch all -t 0        // @same_as : la boucle à la main
//   cpu-lang bench bench/vec_closures.cl --against --method tsc --uarch all -d n=65536
//
// La closure est recopiée dans la boucle, et la boucle dans la fonction : zip_add_f32 doit
// coûter add_f32, écrite à la main dans std.vec, à 1 % près.

import std.vec

@data(n = 4096)
@same_as(add_f32)
@expect(vs_c <= 1.3)
fn zip_add_f32(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    zip(f32, c, a, b, n, |x, y| x + y)
}

@data(n = 4096)
@same_as(add_f64)
@expect(vs_c <= 1.3)
fn zip_add_f64(a: ptr<f64>, b: ptr<f64>, c: ptr<f64>, n: u64) {
    zip(f64, c, a, b, n, |x, y| x + y)
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn zip_xor_u32(a: ptr<u32>, b: ptr<u32>, c: ptr<u32>, n: u64) {
    zip(u32, c, a, b, n, |x, y| x ^ y)
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn map_scale_f32(a: ptr<f32>, c: ptr<f32>, n: u64, k: f32) {
    map(f32, c, a, n, |x| [k] x * k + 1.0)
}

// Une chaîne : chaque somme attend la précédente, en C aussi. La boucle fait 17 octets : sur
// deux blocs de 32, Gracemont la décode en 2 cycles ; alignée, en 1 (1,64 -> 1,00 contre C)
@align_loops(32)
@data(n = 4096)
@expect(vs_c <= 1.3)
fn scan_add_u64(a: ptr<u64>, c: ptr<u64>, n: u64) {
    var zero: u64 = 0
    scan(u64, c, a, n, zero, |acc, x| acc + x)
}

@data(n = 4096)
@expect(vs_c <= 1.3)
fn scan_add_f32(a: ptr<f32>, c: ptr<f32>, n: u64) {
    var zero: f32 = 0.0
    scan(f32, c, a, n, zero, |acc, x| acc + x)
}
