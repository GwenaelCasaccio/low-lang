// std.hash : ce qu'une clé de table sait faire, son hachage et son égalité.
//
//   impl Hash for Point {                         // une clé à soi
//       fn hash(k: Point) -> u64 { ... }
//       fn eq(a: Point, b: Point) -> bool { ... }
//   }
//
// Deux clés égales ont le même hachage. std.map se sert des 7 bits du bas (l'octet de contrôle)
// et des suivants (le groupe de départ) : les deux doivent dépendre de toute la clé.
//
// Entiers : une multiplication par un impair (2^64 / nombre d'or), dont les bits du haut, les
// mieux mélangés, reviennent en bas. Sur 64 bits, la moitié haute de la clé est d'abord repliée
// sur la basse : un produit ne porte ses bits que vers le haut, et des clés comme i << 48 ou les
// bits d'un f64 tomberaient sinon toutes dans le même groupe.
// Octets : hash_bytes (wyhash), 48 octets par tour. str_hash (std.str) reste FNV-1a.
import std.str
@safety(ptr)
interface Hash {
    fn hash(k: Self) -> u64
    fn eq(a: Self, b: Self) -> bool
}

const HASH_ODD = 11400714819323198485

impl Hash for u64 {
    @inline
    fn hash(k: u64) -> u64 {
        var h: u64 = k
        h = h ^ (h >> 32)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: u64, b: u64) -> bool {
        var same: bool = a == b
        return same
    }
}

impl Hash for i64 {
    @inline
    fn hash(k: i64) -> u64 {
        var h: u64 = u64(k)
        h = h ^ (h >> 32)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: i64, b: i64) -> bool {
        var same: bool = a == b
        return same
    }
}

impl Hash for u32 {
    @inline
    fn hash(k: u32) -> u64 {
        var h: u64 = u64(k)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: u32, b: u32) -> bool {
        var same: bool = a == b
        return same
    }
}

impl Hash for i32 {
    @inline
    fn hash(k: i32) -> u64 {
        var h: u64 = u64(k)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: i32, b: i32) -> bool {
        var same: bool = a == b
        return same
    }
}

impl Hash for u16 {
    @inline
    fn hash(k: u16) -> u64 {
        var h: u64 = u64(k)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: u16, b: u16) -> bool {
        var same: bool = a == b
        return same
    }
}

impl Hash for i16 {
    @inline
    fn hash(k: i16) -> u64 {
        var h: u64 = u64(k)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: i16, b: i16) -> bool {
        var same: bool = a == b
        return same
    }
}

impl Hash for u8 {
    @inline
    fn hash(k: u8) -> u64 {
        var h: u64 = u64(k)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: u8, b: u8) -> bool {
        var same: bool = a == b
        return same
    }
}

impl Hash for i8 {
    @inline
    fn hash(k: i8) -> u64 {
        var h: u64 = u64(k)
        h = h * HASH_ODD
        return h ^ (h >> 32)
    }
    @inline
    fn eq(a: i8, b: i8) -> bool {
        var same: bool = a == b
        return same
    }
}

// --- des octets -----------------------------------------------------------------------------

const _WY0 = 3257665815644502181
const _WY1 = 10067880064238660809
const _WY2 = 5418857496715711651
const _WY3 = 5573817676018592327
const _WY_SEED = 14592010190165110953       // la graine 0, déjà mélangée

// wyhash (version finale 4, graine 0 ; Wang Yi, domaine public) : des produits de 64 par 64 bits,
// les deux moitiés des 128 bits repliées par xor. De 1 à 16 octets : des lectures qui se
// recouvrent, sans boucle, et deux produits ; au-delà, _hash_long.
// Pas pour se défendre d'un adversaire qui choisit les clés : la graine est connue.
@data(s.len = 65536, s = uniform(0, 255))
@expect(vs_c <= 1.2)
fn hash_bytes(s: slice<u8>) -> u64 {
    if (s.len > 16) {
        if (s.len >= 48) {
            return tail _hash_long(s.ptr, s.len)
        }
        return tail _hash_rest(s.ptr, s.len, _WY_SEED, 0)
    }
    var p: ptr<u8> = s.ptr
    var n: u64 = s.len
    var a: u64 = 0
    var b: u64 = 0
    if (n >= 4) {
        var k: u64 = (n >> 3) << 2      // 0 ou 4 : jusqu'à 7 octets, les mêmes lus deux fois
        unsafe { var q: ptr<u32> = ptr<u32>(p) }
        a = u64(q[0]) << 32
        unsafe { q = ptr<u32>(&p[k]) }
        a |= u64(q[0])
        var last: u64 = n - 4
        unsafe { q = ptr<u32>(&p[last]) }
        b = u64(q[0]) << 32
        last -= k
        unsafe { q = ptr<u32>(&p[last]) }
        b |= u64(q[0])
    } else {
        if (n != 0) {
            a = u64(p[0]) << 16
            a |= u64(p[n >> 1]) << 8
            a |= u64(p[n - 1])
        }
    }
    var r: u64 = _hash_end(a, b, _WY_SEED, n)
    return r
}

// Les deux derniers produits
@inline
fn _hash_end(a: u64, b: u64, seed: u64, n: u64) -> u64 {
    var x: u64 = a ^ _WY1
    var y: u64 = b ^ seed
    var h: u64 = mulhi(x, y)
    x = (x * y) ^ _WY0 ^ n
    h = h ^ _WY1
    y = mulhi(x, h)
    return (x * h) ^ y
}

// 48 octets ou plus : trois chaînes indépendantes, 48 octets pour le temps d'un produit et de
// deux xor. À part, pour que les clés plus courtes ne sauvegardent pas ses registres.
@data(n = 4096, p = uniform(0, 255))
fn _hash_long(p: ptr<u8>, n: u64) -> u64 {
    var seed: u64 = _WY_SEED
    var x: u64
    var h: u64
    var q: ptr<u64>
    var i: u64 = 0
    var c: u64 = seed
    var d: u64 = seed
    var w1: u64 = _WY1
    var w2: u64 = _WY2
    var w3: u64 = _WY3
    @expect(golden_cove: cycles_per_iter <= 7)
    @expect(gracemont: cycles_per_iter <= 12.5)
    @expect(neoverse_n2: cycles_per_iter <= 6.5)
    while (i + 48 <= n) {
        unsafe { q = ptr<u64>(&p[i]) }
        x = q[0] ^ w1
        unsafe { seed = seed ^ q[1] }
        h = mulhi(seed, x)
        seed = (seed * x) ^ h
        unsafe { x = q[2] ^ w2 }
        unsafe { c = c ^ q[3] }
        h = mulhi(c, x)
        c = (c * x) ^ h
        unsafe { x = q[4] ^ w3 }
        unsafe { d = d ^ q[5] }
        h = mulhi(d, x)
        d = (d * x) ^ h
        i += 48
    }
    seed = seed ^ c ^ d
    return tail _hash_rest(p, n, seed, i)
}

// La suite depuis l'octet i (n > 16) : 16 octets par tour, puis les 16 derniers, déjà lus en partie
fn _hash_rest(p: ptr<u8>, n: u64, seed: u64, i: u64) -> u64 {
    var x: u64
    var h: u64
    var q: ptr<u64>
    while (i + 16 < n) {
        unsafe { q = ptr<u64>(&p[i]) }
        x = q[0] ^ _WY1
        unsafe { seed = seed ^ q[1] }
        h = mulhi(seed, x)
        seed = (seed * x) ^ h
        i += 16
    }
    unsafe { q = ptr<u64>(&p[n]) }
    unsafe { var r: u64 = _hash_end(q[-2], q[-1], seed, n) }
    return r
}

// Une chaîne comme clé : l'adresse et la longueur. Les octets ne sont pas copiés, ils doivent
// vivre aussi longtemps que la table.
struct Str {
    ptr: ptr<u8>
    len: u64
}

impl Hash for Str {
    fn hash(k: Str) -> u64 {
        return hash_bytes(k.ptr, k.len)
    }
    fn eq(a: Str, b: Str) -> bool {
        return str_eq(a.ptr, a.len, b.ptr, b.len)
    }
}

// Une struct comme clé, champ par champ, dans l'ordre de ses champs ; les octets de remplissage ne
// sont pas lus. Chaque champ a son impl Hash, une struct contenue aussi.
//
//   impl Hash for Point {
//       fn hash(k: Point) -> u64 { return fields_hash(Point, k) }
//       fn eq(a: Point, b: Point) -> bool { return fields_eq(Point, a, b) }
//   }
@inline
fn fields_hash(comptime T: type, k: T) -> u64 {
    var h: u64 = 0
    comptime for f in fields(T) {
        h = (h ^ hash_of(type_of(f), field(k, f))) * HASH_ODD
        h = h ^ (h >> 32)
    }
    return h
}

@inline
fn fields_eq(comptime T: type, a: T, b: T) -> bool {
    comptime for f in fields(T) {
        if (!eq_of(type_of(f), field(a, f), field(b, f))) {
            return 0
        }
    }
    return 1
}

// Les méthodes d'un type donné en paramètre : hash_of(type_of(f), x)
@inline
fn hash_of(comptime T: Hash, x: T) -> u64 {
    return T.hash(x)
}

@inline
fn eq_of(comptime T: Hash, a: T, b: T) -> bool {
    return T.eq(a, b)
}
