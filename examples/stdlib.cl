// La bibliothèque standard : import std.*, chaque fonction avec ses contrats.
//
//   cpu-lang build examples/stdlib.cl -o stdlib && ./stdlib
//   cpu-lang sim src/cpu_lang/lib/std/reduce.cl --uarch all -t 0    // les contrats de std.reduce
//   cpu-lang sim examples/stdlib.cl -f dot_f32 -t 0                 // une fonction importée, ici
//
// std.reduce (sum, dot, max, min, count... pour tout type), std.vec (add, mul, fma, copy) : écrites avec sum/max/for,
// leurs coûts par élément sont des contrats vérifiés sur Golden Cove et Gracemont.
// std.libc : la libc (malloc, memset, printf...), opaque pour le simulateur. std.io : écrire sans elle.

import std.option
import std.reduce
import std.vec
import std.libc
import std.io

const N = 1024
global a: [f32; N] align 64
global b: [f32; N] align 64
global c: [f32; N] align 64

fn main() -> i32 {
    var i: u64 = 0
    while (i < N) {
        a[i] = f32(i)
        b[i] = 2.0
        i += 1
    }
    var s: f32 = sum_f32(a, N)
    print_f32(s)                     // 523776.0
    s = dot_f32(a, b, N)
    print_f32(s)                     // 1047552.0
    var m: Option<f32> = max(f32, a, N)      // None si le tableau est vide
    if (m.tag == Option.Some) {
        print_f32(m.Some)            // 1023.0
    }
    var xs: slice<f32> = slice(a, N)
    var k: u64 = count(f32, xs, |x| x > 1000.0)
    print_u64(k)                     // 23
    add_f32(a, b, c, N)
    s = sum_f32(c, N)
    print_f32(s)                     // 525824.0

    var p: ptr<u8> = malloc(64)
    memset(p, 7, 64)
    var last: u64 = p[63]
    print_u64(last)                     // 7
    free(p)

    var d: ptr<f32> = alloc_f32(N)      // aligned_alloc(64, ...) : une ligne de cache
    copy_f32(d, a, N)
    s = sum_f32(d, N)
    print_f32(s)                        // 523776.0
    free(ptr<u8>(d))                    // ptr<T>(p) : même adresse, aucune instruction
    return 0
}
