// std.str : chaînes d'octets, des tranches slice<u8> (pas de 0 final nécessaire).
//
//   import std.str
//   var n: u64 = str_len("bonjour")                // une chaîne C (littéral) : sa longueur
//   if (str_eq(a, b)) { ... }                      // a, b : slice<u8>
//   var h: u64 = str_hash(s)                       // FNV-1a 64 bits : table de symboles
//   var (v: u64, used: u64) = str_parse_u64(s)     // "4096 + x" : 4096, 4 octets lus
//   var k: u64 = str_find(s, 32)                   // premier espace, s.len si absent
//   var c: slice<u8> = str_concat(&ar, a, b)?      // dans une arène (std.arena) ; None : elle est
//                                                  // pleine. Un 0 suit : c.ptr est une chaîne C
//   str_print("salut\n")
//
// Une tranche passe dans deux registres, comme une adresse suivie d'une longueur : les appels
// d'avant, str_eq(a, an, b, bn), restent valables et donnent le même code.
//
// Tout est écrit ici, octet par octet : le simulateur voit chaque boucle, et leurs contrats
// disent leur coût. str_hash est limitée par sa chaîne de dépendances (xor puis imul : 1 + 3
// cycles par octet sur Golden Cove, 6 sur Gracemont ; rien ne commence avant l'octet
// précédent) ; str_eq et str_find par leurs branchements et leurs chargements (environ 1
// octet par cycle).
@safety(ptr)
import std.arena
import std.num

// la longueur d'une chaîne terminée par 0 (un littéral, une chaîne C)
@data(s = const(1))
fn str_len(s: ptr<u8>) -> u64 {
    var n: u64 = 0
    while (unsafe { s[n] } != 0) {
        n += 1
    }
    return n
}

@data(a.len = 4096, b.len = 4096, a = const(7), b = const(7))
@expect(vs_c <= 1.25)
fn str_eq(a: slice<u8>, b: slice<u8>) -> bool {
    var same: bool = 0
    if (a.len == b.len) {
        var i: u64 = 0
        @vectorize
        @expect(golden_cove: cycles_per_iter <= 2.5)
        @expect(gracemont: cycles_per_iter <= 3.5)
        while (i < a.len && a[i] == b[i]) {
            i += 1
        }
        same = i == a.len
    }
    return same
}

// FNV-1a : h = (h ^ octet) * 1099511628211, depuis 14695981039346656037
@data(s.len = 4096, s = uniform(0, 255))
@expect(vs_c <= 1.1)
fn str_hash(s: slice<u8>) -> u64 {
    var h: u64 = 14695981039346656037
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 4.5)
    @expect(gracemont: cycles_per_iter <= 6.5)
    @expect(bottleneck == dependances)
    while (i < s.len) {
        h = h ^ s[i]
        h = h * 1099511628211
        i += 1
    }
    return h
}

// l'indice du premier octet c, ou s.len s'il n'y en a pas ; 32 octets par test (vpcmpeqb +
// vpmovmskb + tzcnt), les derniers (moins de 32) un par un
@data(s.len = 4096, s = const(1), c = 0)
@expect(vs_c <= 1.25)
fn str_find(s: slice<u8>, c: u8) -> u64 {
    var i: u64
    @expect(golden_cove: cycles_per_iter <= 2.0)
    @expect(gracemont: cycles_per_iter <= 3.0)
    i = find(x in s) x == c
    return i
}

// un entier décimal en tête de s : sa valeur et le nombre d'octets lus ; 0 : pas de chiffre, ou la
// valeur dépasse un u64 (std.num)
fn str_parse_u64(s: slice<u8>) -> (u64, u64) {
    return tail num_parse_u64(s)
}

// une copie de s dans l'arène, suivie d'un 0 (utilisable comme chaîne C) ; None : arène pleine
fn str_copy(ar: ptr<Arena>, s: slice<u8>) -> Option<slice<u8>> {
    var o: Option<ptr<u8>> = arena_alloc(u8, ar, s.len + 1)
    if (o.tag == Option.None) {
        return Option.None
    }
    var out: ptr<u8> = o.Some
    var i: u64 = 0
    while (i < s.len) {
        unsafe { out[i] = s[i] }
        i += 1
    }
    unsafe { out[s.len] = 0 }
    unsafe { return Option.Some(slice(out, s.len)) }
}

// a puis b, dans l'arène, suivis d'un 0 ; longueur a.len + b.len ; None : arène pleine
fn str_concat(ar: ptr<Arena>, a: slice<u8>, b: slice<u8>) -> Option<slice<u8>> {
    var o: Option<ptr<u8>> = arena_alloc(u8, ar, a.len + b.len + 1)
    if (o.tag == Option.None) {
        return Option.None
    }
    var out: ptr<u8> = o.Some
    var i: u64 = 0
    while (i < a.len) {
        unsafe { out[i] = a[i] }
        i += 1
    }
    var tail: ptr<u8> = out
    tail += a.len                             // une adresse x86 n'a qu'un index : out[a.len + j] non
    var j: u64 = 0
    while (j < b.len) {
        unsafe { tail[j] = b[j] }
        j += 1
    }
    unsafe { tail[b.len] = 0 }
    unsafe { return Option.Some(slice(out, a.len + b.len)) }
}

// x en décimal, dans l'arène, suivi d'un 0 ; None : arène pleine
fn str_from_u64(ar: ptr<Arena>, x: u64) -> Option<slice<u8>> {
    var text: [u8; 24]
    var n: u64 = num_write_u64(&text[0], x)
    var o: Option<slice<u8>> = str_copy(ar, &text[0], n)
    return o
}

fn str_print(s: slice<u8>) {
    sys_write(1, s.ptr, s.len)
}
