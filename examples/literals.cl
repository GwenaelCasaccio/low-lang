// Littéraux dans les expressions : x86 n'a pas d'immédiat flottant.
//
// - `0.5` devient une constante en .rodata (.LC0), du type de l'expression : 4 octets pour un
//   f32, 8 pour un f64, et pour un vecteur la valeur dans chaque voie (32 octets pour f32x8),
//   lue directement par l'instruction : vfmadd231ps ymm1, ymm0, [rip + .LC0]. Une ligne de
//   cache de plus à garder chaude ; même valeur et même forme : une seule constante.
// - `x = 0.0` est un zéro sans mémoire (vxorps).
// - `"texte"` est un tableau anonyme en .rodata (.Lstr0, octets puis 0) ; on passe son
//   adresse (lea rdi, [rip + .Lstr0]). Deux chaînes égales : un seul tableau.
// - seul dans un appel variadique (printf), un littéral flottant est un f64, comme en C.
//
//   cpu-lang build examples/literals.cl -o literals && ./literals

extern fn printf(fmt: ptr<u8>, ...) -> i32
extern fn puts(s: ptr<u8>) -> i32

// a[i] = a[i] * 0.5 + 1.0 sur 8 voies : deux constantes de 32 octets, l'une pliée dans le FMA
@data(n = 4096)
fn scale(a: ptr<f32>, n: u64) {
    for (var i: u64 = 0; i < n; i += 8) {
        var v: f32x8 = a[i]
        a[i] = v * 0.5 + 1.0
    }
}

fn celsius(f: f64) -> f64 {
    return (f - 32.0) * 0.5555555555555556
}

fn main() -> i32 {
    puts("littéraux")
    var x: f32 = 0.0
    x = x + 2.5
    var c: f64 = celsius(212.0)
    printf("%.1f %.2f %.3f\n", f64(x), c, 0.125)
    puts("littéraux")
    return 0
}
