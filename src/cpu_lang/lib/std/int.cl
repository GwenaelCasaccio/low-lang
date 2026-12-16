// std.int : les entiers, ce que l'opérateur seul ne dit pas (#288).
//
//   import std.int
//   var o: Option<u32> = checked_add(u32, a, b)   // None : a + b ne tient pas dans un u32
//   var s: i8 = saturating_mul(i8, a, b)          // 127 ou -128 plutôt que de boucler
//   var w: u64 = wrapping_sub(u64, a, b)          // boucle, même dans un @overflow(check)
//   var n: u64 = clz(u16, x)                      // zéros en tête ; 16 si x est nul
//   var t: u64 = ctz(u16, x)                      // zéros en queue ; 16 si x est nul
//   var r: u32 = rotl(u32, x, 7)                  // rotr aussi ; le compte modulo 32
//   var b: u32 = bswap(u32, x)                    // l'ordre des octets
//   var m: u8 = bit_reverse(u8, x)                // l'ordre des bits
//
// T : un entier, signé ou non, de 8 à 64 bits. Le débordement vient de add_overflow, sub_overflow
// et mul_overflow : le drapeau de la machine sur 32 et 64 bits, une comparaison sur 8 et 16.
// Les bits à 1 : popcount(x), une instruction du langage.
//
// x86-64 n'a pas d'instruction pour bit_reverse : bswap, puis trois échanges par masques (bits,
// paires, quartets). aarch64 : rbit. Une rotation d'un compte variable est faite de deux décalages.

import std.option

interface Integer {                                // où saturer, une fois le débordement connu
    fn past_add(a: Self, b: Self) -> Self
    fn past_sub(a: Self, b: Self) -> Self
    fn past_mul(a: Self, b: Self) -> Self
}

impl Integer for u8 {
    @inline
    fn past_add(a: u8, b: u8) -> u8 {
        var m: u8 = 255
        return m
    }
    @inline
    fn past_sub(a: u8, b: u8) -> u8 {
        return 0
    }
    @inline
    fn past_mul(a: u8, b: u8) -> u8 {
        var m: u8 = 255
        return m
    }
}

impl Integer for u16 {
    @inline
    fn past_add(a: u16, b: u16) -> u16 {
        var m: u16 = 65535
        return m
    }
    @inline
    fn past_sub(a: u16, b: u16) -> u16 {
        return 0
    }
    @inline
    fn past_mul(a: u16, b: u16) -> u16 {
        var m: u16 = 65535
        return m
    }
}

impl Integer for u32 {
    @inline
    fn past_add(a: u32, b: u32) -> u32 {
        var m: u32 = 4294967295
        return m
    }
    @inline
    fn past_sub(a: u32, b: u32) -> u32 {
        return 0
    }
    @inline
    fn past_mul(a: u32, b: u32) -> u32 {
        var m: u32 = 4294967295
        return m
    }
}

impl Integer for u64 {
    @inline
    fn past_add(a: u64, b: u64) -> u64 {
        var m: u64 = 18446744073709551615
        return m
    }
    @inline
    fn past_sub(a: u64, b: u64) -> u64 {
        return 0
    }
    @inline
    fn past_mul(a: u64, b: u64) -> u64 {
        var m: u64 = 18446744073709551615
        return m
    }
}

impl Integer for i8 {
    @inline
    fn past_add(a: i8, b: i8) -> i8 {
        var m: i8 = 127
        var l: i8 = -128
        var low: bool = b < 0
        return select(low, l, m)
    }
    @inline
    fn past_sub(a: i8, b: i8) -> i8 {
        var m: i8 = 127
        var l: i8 = -128
        var low: bool = b < 0
        return select(low, m, l)
    }
    @inline
    fn past_mul(a: i8, b: i8) -> i8 {
        var m: i8 = 127
        var l: i8 = -128
        var signs: i8 = a ^ b
        var low: bool = signs < 0
        return select(low, l, m)
    }
}

impl Integer for i16 {
    @inline
    fn past_add(a: i16, b: i16) -> i16 {
        var m: i16 = 32767
        var l: i16 = -32768
        var low: bool = b < 0
        return select(low, l, m)
    }
    @inline
    fn past_sub(a: i16, b: i16) -> i16 {
        var m: i16 = 32767
        var l: i16 = -32768
        var low: bool = b < 0
        return select(low, m, l)
    }
    @inline
    fn past_mul(a: i16, b: i16) -> i16 {
        var m: i16 = 32767
        var l: i16 = -32768
        var signs: i16 = a ^ b
        var low: bool = signs < 0
        return select(low, l, m)
    }
}

impl Integer for i32 {
    @inline
    fn past_add(a: i32, b: i32) -> i32 {
        var m: i32 = 2147483647
        var l: i32 = -2147483648
        var low: bool = b < 0
        return select(low, l, m)
    }
    @inline
    fn past_sub(a: i32, b: i32) -> i32 {
        var m: i32 = 2147483647
        var l: i32 = -2147483648
        var low: bool = b < 0
        return select(low, m, l)
    }
    @inline
    fn past_mul(a: i32, b: i32) -> i32 {
        var m: i32 = 2147483647
        var l: i32 = -2147483648
        var signs: i32 = a ^ b
        var low: bool = signs < 0
        return select(low, l, m)
    }
}

impl Integer for i64 {
    @inline
    fn past_add(a: i64, b: i64) -> i64 {
        var m: i64 = 9223372036854775807
        var l: i64 = -9223372036854775808
        var low: bool = b < 0
        return select(low, l, m)
    }
    @inline
    fn past_sub(a: i64, b: i64) -> i64 {
        var m: i64 = 9223372036854775807
        var l: i64 = -9223372036854775808
        var low: bool = b < 0
        return select(low, m, l)
    }
    @inline
    fn past_mul(a: i64, b: i64) -> i64 {
        var m: i64 = 9223372036854775807
        var l: i64 = -9223372036854775808
        var signs: i64 = a ^ b
        var low: bool = signs < 0
        return select(low, l, m)
    }
}

// --- vérifié, saturé, bouclé ----------------------------------------------------------------

@inline
fn checked_add(comptime T: type, a: T, b: T) -> Option<T> {
    var r: T
    var o: bool
    r, o = add_overflow(a, b)
    if (o) {
        return Option.None
    }
    return Option.Some(r)
}

@inline
fn checked_sub(comptime T: type, a: T, b: T) -> Option<T> {
    var r: T
    var o: bool
    r, o = sub_overflow(a, b)
    if (o) {
        return Option.None
    }
    return Option.Some(r)
}

@inline
fn checked_mul(comptime T: type, a: T, b: T) -> Option<T> {
    var r: T
    var o: bool
    r, o = mul_overflow(a, b)
    if (o) {
        return Option.None
    }
    return Option.Some(r)
}

@inline
fn saturating_add(comptime T: Integer, a: T, b: T) -> T {
    var r: T
    var o: bool
    r, o = add_overflow(a, b)
    var edge: T = T.past_add(a, b)
    return select(o, edge, r)
}

@inline
fn saturating_sub(comptime T: Integer, a: T, b: T) -> T {
    var r: T
    var o: bool
    r, o = sub_overflow(a, b)
    var edge: T = T.past_sub(a, b)
    return select(o, edge, r)
}

@inline
fn saturating_mul(comptime T: Integer, a: T, b: T) -> T {
    var r: T
    var o: bool
    r, o = mul_overflow(a, b)
    var edge: T = T.past_mul(a, b)
    return select(o, edge, r)
}

@inline
fn wrapping_add(comptime T: type, a: T, b: T) -> T {
    overflow(wrap) {
        return a + b
    }
}

@inline
fn wrapping_sub(comptime T: type, a: T, b: T) -> T {
    overflow(wrap) {
        return a - b
    }
}

@inline
fn wrapping_mul(comptime T: type, a: T, b: T) -> T {
    overflow(wrap) {
        return a * b
    }
}

// --- bits -----------------------------------------------------------------------------------

@inline
fn _int_lzcnt(x: u64) -> u64 for x86_64 {
    var n: u64
    lzcnt n, x
    return n
}

@inline
fn _int_lzcnt(x: u64) -> u64 for aarch64 {
    var n: u64
    clz n, x
    return n
}

@inline
fn _int_tzcnt(x: u64) -> u64 for x86_64 {
    var n: u64
    tzcnt n, x
    return n
}

@inline
fn _int_tzcnt(x: u64) -> u64 for aarch64 {
    var n: u64
    rbit n, x
    clz n, n
    return n
}

@inline
fn _int_bytes(x: u64) -> u64 for x86_64 {
    var r: u64 = x
    bswap r
    return r
}

@inline
fn _int_bytes(x: u64) -> u64 for aarch64 {
    var r: u64
    rev r, x
    return r
}

@inline
fn _int_bits(x: u64) -> u64 for x86_64 {
    var r: u64 = x
    bswap r
    r = ((r >> 4) & 1085102592571150095) | ((r & 1085102592571150095) << 4)
    r = ((r >> 2) & 3689348814741910323) | ((r & 3689348814741910323) << 2)
    return ((r >> 1) & 6148914691236517205) | ((r & 6148914691236517205) << 1)
}

@inline
fn _int_bits(x: u64) -> u64 for aarch64 {
    var r: u64
    rbit r, x
    return r
}

// Sous 64 bits, un bit est mis juste après ceux de x : le compte s'y arrête si x est nul
@inline
fn clz(comptime T: type, x: T) -> u64 {
    if (size_of(T) == 8) {
        return _int_lzcnt(u64(x))
    }
    var one: u64 = 1
    var y: u64 = (u64(x) << (64 - 8 * size_of(T))) | (one << (63 - 8 * size_of(T)))
    return _int_lzcnt(y)
}

@inline
fn ctz(comptime T: type, x: T) -> u64 {
    if (size_of(T) == 8) {
        return _int_tzcnt(u64(x))
    }
    var one: u64 = 1
    var y: u64 = u64(x) | (one << (8 * size_of(T)))
    return _int_tzcnt(y)
}

// Les bits de x, sans l'extension de son signe
@inline
fn _int_raw(comptime T: type, x: T) -> u64 {
    return (u64(x) << (64 - 8 * size_of(T))) >> (64 - 8 * size_of(T))
}

// Un compte littéral : une instruction sur 32 et 64 bits (rorx, ror)
@inline
fn rotl(comptime T: type, x: T, k: u64) -> T {
    if (size_of(T) == 8) {
        var y: u64 = u64(x)
        return T((y << (k & 63)) | (y >> ((64 - (k & 63)) & 63)))
    }
    if (size_of(T) == 4) {
        var z: u32 = u32(x)
        var turned: u32 = (z << (u32(k) & 31)) | (z >> ((32 - (u32(k) & 31)) & 31))
        return T(turned)
    }
    var raw: u64 = _int_raw(T, x)
    var by: u64 = k & (8 * size_of(T) - 1)
    return T((raw << by) | (raw >> (8 * size_of(T) - by)))
}

@inline
fn rotr(comptime T: type, x: T, k: u64) -> T {
    if (size_of(T) == 8) {
        var y: u64 = u64(x)
        return T((y >> (k & 63)) | (y << ((64 - (k & 63)) & 63)))
    }
    if (size_of(T) == 4) {
        var z: u32 = u32(x)
        var turned: u32 = (z >> (u32(k) & 31)) | (z << ((32 - (u32(k) & 31)) & 31))
        return T(turned)
    }
    var raw: u64 = _int_raw(T, x)
    var by: u64 = k & (8 * size_of(T) - 1)
    return T((raw >> by) | (raw << (8 * size_of(T) - by)))
}

@inline
fn bswap(comptime T: type, x: T) -> T {
    var y: u64 = _int_bytes(u64(x))
    return T(y >> (64 - 8 * size_of(T)))
}

@inline
fn bit_reverse(comptime T: type, x: T) -> T {
    var y: u64 = _int_bits(u64(x))
    return T(y >> (64 - 8 * size_of(T)))
}

// --- tests ----------------------------------------------------------------------------------

test "u8 : toutes les paires" {
    for (var x: i64 = 0; x <= 255; x += 1) {
        for (var y: i64 = 0; y <= 255; y += 1) {
            var a: u8 = u8(x)
            var b: u8 = u8(y)
            var e: i64
            e = x + y
            var add_w: u8 = wrapping_add(u8, a, b)
            assert(add_w == u8(e))
            var add_c: Option<u8> = checked_add(u8, a, b)
            var add_s: u8 = saturating_add(u8, a, b)
            if (e < 0) {
                assert(add_c.tag == Option.None)
                assert(add_s == 0)
            } else if (e > 255) {
                assert(add_c.tag == Option.None)
                assert(add_s == 255)
            } else {
                assert(add_c.tag == Option.Some)
                assert(add_c.Some == add_w)
                assert(add_s == add_w)
            }
            e = x - y
            var sub_w: u8 = wrapping_sub(u8, a, b)
            assert(sub_w == u8(e))
            var sub_c: Option<u8> = checked_sub(u8, a, b)
            var sub_s: u8 = saturating_sub(u8, a, b)
            if (e < 0) {
                assert(sub_c.tag == Option.None)
                assert(sub_s == 0)
            } else if (e > 255) {
                assert(sub_c.tag == Option.None)
                assert(sub_s == 255)
            } else {
                assert(sub_c.tag == Option.Some)
                assert(sub_c.Some == sub_w)
                assert(sub_s == sub_w)
            }
            e = x * y
            var mul_w: u8 = wrapping_mul(u8, a, b)
            assert(mul_w == u8(e))
            var mul_c: Option<u8> = checked_mul(u8, a, b)
            var mul_s: u8 = saturating_mul(u8, a, b)
            if (e < 0) {
                assert(mul_c.tag == Option.None)
                assert(mul_s == 0)
            } else if (e > 255) {
                assert(mul_c.tag == Option.None)
                assert(mul_s == 255)
            } else {
                assert(mul_c.tag == Option.Some)
                assert(mul_c.Some == mul_w)
                assert(mul_s == mul_w)
            }
        }
    }
}

test "i8 : toutes les paires" {
    for (var x: i64 = -128; x <= 127; x += 1) {
        for (var y: i64 = -128; y <= 127; y += 1) {
            var a: i8 = i8(x)
            var b: i8 = i8(y)
            var e: i64
            e = x + y
            var add_w: i8 = wrapping_add(i8, a, b)
            assert(add_w == i8(e))
            var add_c: Option<i8> = checked_add(i8, a, b)
            var add_s: i8 = saturating_add(i8, a, b)
            if (e < -128) {
                assert(add_c.tag == Option.None)
                assert(add_s == -128)
            } else if (e > 127) {
                assert(add_c.tag == Option.None)
                assert(add_s == 127)
            } else {
                assert(add_c.tag == Option.Some)
                assert(add_c.Some == add_w)
                assert(add_s == add_w)
            }
            e = x - y
            var sub_w: i8 = wrapping_sub(i8, a, b)
            assert(sub_w == i8(e))
            var sub_c: Option<i8> = checked_sub(i8, a, b)
            var sub_s: i8 = saturating_sub(i8, a, b)
            if (e < -128) {
                assert(sub_c.tag == Option.None)
                assert(sub_s == -128)
            } else if (e > 127) {
                assert(sub_c.tag == Option.None)
                assert(sub_s == 127)
            } else {
                assert(sub_c.tag == Option.Some)
                assert(sub_c.Some == sub_w)
                assert(sub_s == sub_w)
            }
            e = x * y
            var mul_w: i8 = wrapping_mul(i8, a, b)
            assert(mul_w == i8(e))
            var mul_c: Option<i8> = checked_mul(i8, a, b)
            var mul_s: i8 = saturating_mul(i8, a, b)
            if (e < -128) {
                assert(mul_c.tag == Option.None)
                assert(mul_s == -128)
            } else if (e > 127) {
                assert(mul_c.tag == Option.None)
                assert(mul_s == 127)
            } else {
                assert(mul_c.tag == Option.Some)
                assert(mul_c.Some == mul_w)
                assert(mul_s == mul_w)
            }
        }
    }
}

test "u8 : les bits, toutes les valeurs" {
    for (var v: u64 = 0; v < 256; v += 1) {
        var x: u8 = u8(v)
        var lead: u64 = 0
        while (lead < 8 && ((v >> (7 - lead)) & 1) == 0) {
            lead += 1
        }
        var trail: u64 = 0
        while (trail < 8 && ((v >> trail) & 1) == 0) {
            trail += 1
        }
        var flipped: u64 = 0
        for (var k: u64 = 0; k < 8; k += 1) {
            flipped = (flipped << 1) | ((v >> k) & 1)
        }
        var c: u64 = clz(u8, x)
        assert(c == lead)
        var t: u64 = ctz(u8, x)
        assert(t == trail)
        var r: u8 = bit_reverse(u8, x)
        assert(r == u8(flipped))
        var s: u8 = bswap(u8, x)
        assert(s == u8(v))
        var left: u8 = rotl(u8, x, 3)
        assert(left == u8((v << 3) | (v >> 5)))
        var back: u8 = rotr(u8, left, 3)
        assert(back == x)
        var same: u8 = rotl(u8, x, 8)
        assert(same == x)
    }
}

test "i8 : les bits, toutes les valeurs" {
    for (var v: u64 = 0; v < 256; v += 1) {
        var x: i8 = i8(v)
        var lead: u64 = 0
        while (lead < 8 && ((v >> (7 - lead)) & 1) == 0) {
            lead += 1
        }
        var trail: u64 = 0
        while (trail < 8 && ((v >> trail) & 1) == 0) {
            trail += 1
        }
        var flipped: u64 = 0
        for (var k: u64 = 0; k < 8; k += 1) {
            flipped = (flipped << 1) | ((v >> k) & 1)
        }
        var c: u64 = clz(i8, x)
        assert(c == lead)
        var t: u64 = ctz(i8, x)
        assert(t == trail)
        var r: i8 = bit_reverse(i8, x)
        assert(r == i8(flipped))
        var s: i8 = bswap(i8, x)
        assert(s == i8(v))
        var left: i8 = rotl(i8, x, 3)
        assert(left == i8((v << 3) | (v >> 5)))
        var back: i8 = rotr(i8, left, 3)
        assert(back == x)
        var same: i8 = rotl(i8, x, 8)
        assert(same == x)
    }
}

test "u16 : les bits, toutes les valeurs" {
    for (var v: u64 = 0; v < 65536; v += 1) {
        var x: u16 = u16(v)
        var lead: u64 = 0
        while (lead < 16 && ((v >> (15 - lead)) & 1) == 0) {
            lead += 1
        }
        var trail: u64 = 0
        while (trail < 16 && ((v >> trail) & 1) == 0) {
            trail += 1
        }
        var flipped: u64 = 0
        for (var k: u64 = 0; k < 16; k += 1) {
            flipped = (flipped << 1) | ((v >> k) & 1)
        }
        var c: u64 = clz(u16, x)
        assert(c == lead)
        var t: u64 = ctz(u16, x)
        assert(t == trail)
        var r: u16 = bit_reverse(u16, x)
        assert(r == u16(flipped))
        var s: u16 = bswap(u16, x)
        assert(s == u16((v >> 8) | (v << 8)))
        var left: u16 = rotl(u16, x, 7)
        assert(left == u16((v << 7) | (v >> 9)))
        var back: u16 = rotr(u16, left, 7)
        assert(back == x)
        var same: u16 = rotl(u16, x, 16)
        assert(same == x)
    }
}

test "i16 : les bits, toutes les valeurs" {
    for (var v: u64 = 0; v < 65536; v += 1) {
        var x: i16 = i16(v)
        var lead: u64 = 0
        while (lead < 16 && ((v >> (15 - lead)) & 1) == 0) {
            lead += 1
        }
        var trail: u64 = 0
        while (trail < 16 && ((v >> trail) & 1) == 0) {
            trail += 1
        }
        var flipped: u64 = 0
        for (var k: u64 = 0; k < 16; k += 1) {
            flipped = (flipped << 1) | ((v >> k) & 1)
        }
        var c: u64 = clz(i16, x)
        assert(c == lead)
        var t: u64 = ctz(i16, x)
        assert(t == trail)
        var r: i16 = bit_reverse(i16, x)
        assert(r == i16(flipped))
        var s: i16 = bswap(i16, x)
        assert(s == i16((v >> 8) | (v << 8)))
        var left: i16 = rotl(i16, x, 7)
        assert(left == i16((v << 7) | (v >> 9)))
        var back: i16 = rotr(i16, left, 7)
        assert(back == x)
        var same: i16 = rotl(i16, x, 16)
        assert(same == x)
    }
}
