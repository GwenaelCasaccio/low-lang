// comptime K: Hash, une borne d'interface (generics.instantiate) : l'instance h2__u64 comme pour un
// type, K.hash(k) devenu u64__hash(k) ; u64.hash(a) écrit directement ; les méthodes des impls de la
// std renommées Type__f (generics._impls), dans l'ordre de l'interface, après les fonctions et avant
// les instances, avec leur module (std.hash, std.mem) ; seules les atteintes restent.

import std.hash
import std.mem

fn h2(comptime K: Hash, k: K) -> u64 {
    return K.hash(k) + 1
}

fn spread(comptime T: Pattern, x: T) -> u64 {
    return T.pattern(x) ^ 1
}

fn main(a: u64, b: u32, c: i8, d: u16) -> u64 {
    var r: u64 = h2(u64, a) + h2(u32, b) + u64.hash(a)
    r += spread(i8, c) + spread(u16, d) + h2(i8, c)
    return r + u16.pattern(d)
}
