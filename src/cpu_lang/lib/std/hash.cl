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
// mieux mélangés, reviennent en bas. Chaînes : str_hash (FNV-1a), un octet à la fois ; des
// fonctions plus rapides et une qualité mesurée : #284.

import std.str

interface Hash {
    fn hash(k: Self) -> u64
    fn eq(a: Self, b: Self) -> bool
}

const HASH_ODD = 11400714819323198485

impl Hash for u64 {
    @inline
    fn hash(k: u64) -> u64 {
        var h: u64 = k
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

// Une chaîne comme clé : l'adresse et la longueur. Les octets ne sont pas copiés, ils doivent
// vivre aussi longtemps que la table.
struct Str {
    ptr: ptr<u8>
    len: u64
}

impl Hash for Str {
    fn hash(k: Str) -> u64 {
        return str_hash(k.ptr, k.len)
    }
    fn eq(a: Str, b: Str) -> bool {
        return str_eq(a.ptr, a.len, b.ptr, b.len)
    }
}
