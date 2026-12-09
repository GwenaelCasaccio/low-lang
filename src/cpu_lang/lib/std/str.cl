// std.str : chaînes d'octets, une adresse et une longueur (pas de 0 final nécessaire).
//
//   import std.str
//   var n: u64 = str_len("bonjour")                // une chaîne C (littéral) : sa longueur
//   if (str_eq(a, an, b, bn)) { ... }
//   var h: u64 = str_hash(s, n)                    // FNV-1a 64 bits : table de symboles
//   var (v: u64, used: u64) = str_parse_u64(s, n)  // "4096 + x" : 4096, 4 octets lus
//   var k: u64 = str_find(s, n, 32)                // premier espace, n si absent
//   var c: ptr<u8> = str_concat(&ar, a, an, b, bn) // dans une arène (std.arena), avec un 0 final
//   str_print(s, n)
//
// Tout est écrit ici, octet par octet : le simulateur voit chaque boucle, et leurs contrats
// disent leur coût. str_hash est limitée par sa chaîne de dépendances (xor puis imul : 1 + 3
// cycles par octet sur Golden Cove, 6 sur Gracemont ; rien ne commence avant l'octet
// précédent) ; str_eq et str_find par leurs branchements et leurs chargements (environ 1
// octet par cycle).

import std.arena

// la longueur d'une chaîne terminée par 0 (un littéral, une chaîne C)
@data(s = const(1))
fn str_len(s: ptr<u8>) -> u64 {
    var n: u64 = 0
    while (s[n] != 0) {
        n += 1
    }
    return n
}

@data(an = 4096, bn = 4096, a = const(7), b = const(7))
fn str_eq(a: ptr<u8>, an: u64, b: ptr<u8>, bn: u64) -> bool {
    var same: bool = 0
    if (an == bn) {
        var i: u64 = 0
        @vectorize
        @expect(golden_cove: cycles_per_iter <= 2.5)
        @expect(gracemont: cycles_per_iter <= 3.5)
        while (i < an && a[i] == b[i]) {
            i += 1
        }
        same = i == an
    }
    return same
}

// FNV-1a : h = (h ^ octet) * 1099511628211, depuis 14695981039346656037
@data(n = 4096, s = uniform(0, 255))
fn str_hash(s: ptr<u8>, n: u64) -> u64 {
    var h: u64 = 14695981039346656037
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 4.5)
    @expect(gracemont: cycles_per_iter <= 6.5)
    @expect(bottleneck == dependances)
    while (i < n) {
        h = h ^ s[i]
        h = h * 1099511628211
        i += 1
    }
    return h
}

// l'indice du premier octet c, ou n s'il n'y en a pas ; 32 octets par test (vpcmpeqb +
// vpmovmskb + tzcnt), les derniers (moins de 32) un par un
@data(n = 4096, s = const(1), c = 0)
fn str_find(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var i: u64 = 0
    @vectorize
    @expect(golden_cove: cycles_per_iter <= 2.0)
    @expect(gracemont: cycles_per_iter <= 3.0)
    while (i < n && s[i] != c) {
        i += 1
    }
    return i
}

// un entier décimal en tête de s : sa valeur et le nombre d'octets lus (0 : pas de chiffre)
// chaque chiffre : v * 10 + c, une chaîne de dépendances
@data(n = 4096, s = const(55))
fn str_parse_u64(s: ptr<u8>, n: u64) -> (u64, u64) {
    var v: u64 = 0
    var i: u64 = 0
    while (i < n && s[i] >= '0' && s[i] <= '9') {
        v = v * 10 + (s[i] - '0')
        i += 1
    }
    return (v, i)
}

// une copie de s dans l'arène, suivie d'un 0 (utilisable comme chaîne C)
fn str_copy(ar: ptr<Arena>, s: ptr<u8>, n: u64) -> ptr<u8> {
    var out: ptr<u8> = arena_alloc(ar, n + 1, 1)
    var i: u64 = 0
    while (i < n) {
        out[i] = s[i]
        i += 1
    }
    out[n] = 0
    return out
}

// a puis b, dans l'arène, suivis d'un 0 ; longueur an + bn
fn str_concat(ar: ptr<Arena>, a: ptr<u8>, an: u64, b: ptr<u8>, bn: u64) -> ptr<u8> {
    var out: ptr<u8> = arena_alloc(ar, an + bn + 1, 1)
    var i: u64 = 0
    while (i < an) {
        out[i] = a[i]
        i += 1
    }
    var tail: ptr<u8> = out
    tail += an                                // une adresse x86 n'a qu'un index : out[an + j] non
    var j: u64 = 0
    while (j < bn) {
        tail[j] = b[j]
        j += 1
    }
    tail[bn] = 0
    return out
}

// x en décimal, dans l'arène : l'adresse et la longueur
fn str_from_u64(ar: ptr<Arena>, x: u64) -> (ptr<u8>, u64) {
    var digits: u64 = 1
    var rest: u64 = x
    while (rest >= 10) {
        rest = rest / 10
        digits += 1
    }
    var out: ptr<u8> = arena_alloc(ar, digits + 1, 1)
    var k: u64 = digits
    rest = x
    while (k > 0) {
        k -= 1
        var q: u64 = rest / 10
        out[k] = u8(rest - q * 10 + '0')
        rest = q
    }
    out[digits] = 0
    return (out, digits)
}

fn str_print(s: ptr<u8>, n: u64) {
    write(1, s, n)
}
