// std.reduce : réductions sur des tableaux, un seul source pour tous les types.
//
//   import std.reduce
//   var s: f32 = sum(f32, a, n)                        // a: ptr<f32>, n éléments
//   var t: f32 = sum(f32, xs)                          // ou une tranche, xs: slice<f32>
//   var m: Option<u32> = max(u32, b, m)                // None si le tableau est vide
//   var k: u64 = count(f32, xs, |x| [lim] x > lim)
//
// T : f32, f64, ou un entier de 8 à 64 bits. 8 float ou u32 par vecteur sur x86-64, 4 sur NEON ;
// les entiers de 8 et 16 bits, et un produit de 64 bits, un élément à la fois.
// sum et dot d'entiers bouclent comme + (sum_overflow dit si le total tient) ; ceux de flottants
// additionnent dans un autre ordre que la boucle : l'arrondi change.
//
// Les instances nommées en bas (sum_f32, dot_f32...) portent les contrats en cycles par élément,
// pour chaque cœur. Le nombre d'accumulateurs U vient de `cpu-lang explore -f <fn> --set U=...` :
// assez de chaînes indépendantes pour couvrir la latence, pas plus que les ports n'en absorbent.
@safety(ptr)
import std.option

// La somme, 0 pour un tableau vide
@data(n = 4096)
fn sum(comptime T: type, a: ptr<T>, n: u64) -> T {
    comptime U = 4
    var s: T
    unsafe { s = sum(i in 0..n, unroll = U) a[i] }
    return s
}

// La somme des a[i] * b[i]
@data(n = 4096)
fn dot(comptime T: type, a: ptr<T>, b: ptr<T>, n: u64) -> T {
    comptime U = 6
    var s: T
    unsafe { s = sum(i in 0..n, unroll = U) a[i] * b[i] }
    return s
}

// Le plus grand élément, None si n == 0 (avec un NaN, le résultat n'est pas défini)
@data(n = 4096)
fn max(comptime T: type, a: ptr<T>, n: u64) -> Option<T> {
    comptime U = 8
    if (n == 0) {
        return Option.None
    }
    var m: T
    unsafe { m = max(i in 0..n, unroll = U) a[i] }
    return Option.Some(m)
}

// Le plus petit élément, None si n == 0 (avec un NaN, le résultat n'est pas défini)
@data(n = 4096)
fn min(comptime T: type, a: ptr<T>, n: u64) -> Option<T> {
    comptime U = 8
    if (n == 0) {
        return Option.None
    }
    var m: T
    unsafe { m = min(i in 0..n, unroll = U) a[i] }
    return Option.Some(m)
}

// L'indice du premier des plus grands : max, puis une recherche
fn argmax(comptime T: type, a: ptr<T>, n: u64) -> Option<u64> {
    var m: Option<T> = max(T, a, n)
    if (m.tag == Option.None) {
        return Option.None
    }
    unsafe { var xs: slice<T> = slice(a, n) }
    var want: T = m.Some
    var i: u64 = 0
    i = find(x in xs) x == want
    return Option.Some(i)
}

// L'indice du premier des plus petits : min, puis une recherche
fn argmin(comptime T: type, a: ptr<T>, n: u64) -> Option<u64> {
    var m: Option<T> = min(T, a, n)
    if (m.tag == Option.None) {
        return Option.None
    }
    unsafe { var xs: slice<T> = slice(a, n) }
    var want: T = m.Some
    var i: u64 = 0
    i = find(x in xs) x == want
    return Option.Some(i)
}

// Le nombre d'éléments où p est vrai ; p : une comparaison, |x| x > 3
fn count(comptime T: type, a: ptr<T>, n: u64, comptime p: fn(T) -> bool) -> u64 {
    var k: u64 = 0
    unsafe { k = count(i in 0..n, unroll = 4) p(a[i]) }
    return k
}

// Vrai si p l'est pour un élément au moins ; s'arrête au premier
fn any(comptime T: type, a: ptr<T>, n: u64, comptime p: fn(T) -> bool) -> bool {
    unsafe { var xs: slice<T> = slice(a, n) }
    var r: bool = 0
    r = any(x in xs) p(x)
    return r
}

// Vrai si p l'est pour tous (donc pour un tableau vide) ; s'arrête au premier faux
fn all(comptime T: type, a: ptr<T>, n: u64, comptime p: fn(T) -> bool) -> bool {
    unsafe { var xs: slice<T> = slice(a, n) }
    var r: bool = 0
    r = all(x in xs) p(x)
    return r
}

// La somme, et vrai si elle ne tient pas dans T. Jusqu'à 32 bits : sur 64 bits, en vecteurs ;
// 64 bits : les retenues comptées à part, le résultat est exact quel que soit l'ordre
fn sum_overflow(comptime T: type, a: ptr<T>, n: u64) -> (T, bool) {
    comptime U = 4
    var zero: T = 0
    var below: T = zero - T(1)
    var neg: bool = below < zero
    var s: T = 0
    var o: bool = 0
    comptime if (size_of(T) < 8) {
        if (neg == 1) {
            var w: i64 = 0
            unsafe { w = sum(i in 0..n, unroll = U) i64(a[i]) }
            s = T(w)
            var bw: i64 = i64(s)
            o = bw != w
        } else {
            var v: u64 = 0
            unsafe { v = sum(j in 0..n, unroll = U) u64(a[j]) }
            s = T(v)
            var bv: u64 = u64(s)
            o = bv != v
        }
        return (s, o)
    }
    var lo: u64 = 0
    var hi: i64 = 0
    var k: u64 = 0
    while (k < n) {
        unsafe { var x: u64 = u64(a[k]) }
        var c: bool = 0
        lo, c = add_overflow(lo, x)
        hi += i64(c)
        if (neg == 1) {
            hi += i64(x) >> 63
        }
        k += 1
    }
    s = T(lo)
    if (neg == 1) {
        var top: i64 = i64(lo) >> 63
        o = hi != top
    } else {
        o = hi != 0
    }
    return (s, o)
}

// --- instances nommées, avec leurs contrats ---

@expect(golden_cove: vs_c <= 0.75)
@expect(gracemont: vs_c <= 0.75)
@expect(neoverse_n2: vs_c <= 1.25)
@expect(golden_cove: cycles_per_element <= 0.0625)
@expect(gracemont: cycles_per_element <= 0.125)
@expect(neoverse_n2: cycles_per_element <= 0.16)
@expect(golden_cove: vector_bits == 256)
@expect(gracemont: vector_bits == 256)
schedule sum_f32 = sum(T = f32, U = 4)

@expect(golden_cove: vs_c <= 0.75)
@expect(gracemont: vs_c <= 0.75)
@expect(neoverse_n2: vs_c <= 1.25)
@expect(golden_cove: cycles_per_element <= 0.125)
@expect(gracemont: cycles_per_element <= 0.25)
@expect(neoverse_n2: cycles_per_element <= 0.31)
@expect(golden_cove: vector_bits == 256)
@expect(gracemont: vector_bits == 256)
schedule sum_f64 = sum(T = f64, U = 4)

@expect(golden_cove: vs_c <= 1.2)
@expect(gracemont: vs_c <= 1.2)
@expect(neoverse_n2: vs_c <= 1.2)
@expect(golden_cove: cycles_per_element <= 0.34)
@expect(gracemont: cycles_per_element <= 0.7)
@expect(neoverse_n2: cycles_per_element <= 0.31)
@expect(golden_cove: vector_bits == 256)
@expect(gracemont: vector_bits == 256)
schedule sum_u64 = sum(T = u64, U = 4)

@expect(golden_cove: vs_c <= 1.25)
@expect(gracemont: vs_c <= 1.25)
@expect(neoverse_n2: vs_c <= 1.25)
@expect(golden_cove: cycles_per_element <= 0.0625)
@expect(gracemont: cycles_per_element <= 0.13)
@expect(neoverse_n2: cycles_per_element <= 0.16)
@expect(golden_cove: vector_bits == 256)
@expect(gracemont: vector_bits == 256)
schedule sum_u32 = sum(T = u32, U = 4)

@expect(golden_cove: vs_c <= 1.25)
@expect(gracemont: vs_c <= 1.25)
@expect(neoverse_n2: vs_c <= 1.25)
@expect(golden_cove: cycles_per_element <= 0.084)
@expect(gracemont: cycles_per_element <= 0.25)
@expect(neoverse_n2: cycles_per_element <= 0.20)
@expect(golden_cove: vector_bits == 256)
@expect(gracemont: vector_bits == 256)
schedule dot_f32 = dot(T = f32, U = 6)

@expect(golden_cove: vs_c <= 0.5)
@expect(gracemont: vs_c <= 0.5)
@expect(neoverse_n2: vs_c <= 0.95)
@expect(golden_cove: cycles_per_element <= 0.0625)
@expect(gracemont: cycles_per_element <= 0.125)
@expect(neoverse_n2: cycles_per_element <= 0.13)
@expect(golden_cove: vector_bits == 256)
@expect(gracemont: vector_bits == 256)
schedule max_f32 = max(T = f32, U = 8)

@expect(golden_cove: vs_c <= 0.5)
@expect(gracemont: vs_c <= 0.5)
@expect(neoverse_n2: vs_c <= 0.95)
@expect(golden_cove: cycles_per_element <= 0.0625)
@expect(gracemont: cycles_per_element <= 0.125)
@expect(neoverse_n2: cycles_per_element <= 0.13)
@expect(golden_cove: vector_bits == 256)
@expect(gracemont: vector_bits == 256)
schedule min_f32 = min(T = f32, U = 8)

// --- tests : `cpu-lang test src/cpu_lang/lib/std/reduce.cl` (exécutés sur la machine) -------
// Chaque réduction comparée à une boucle scalaire pour n de 0 à 64 : boucle principale vide,
// pleine, et chaque taille de reste. Les valeurs sont des entiers : les sommes sont exactes.

global UN: [u64; 64] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64]
global FL: [f32; 64] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 31.0, 32.0, 33.0, 34.0, 35.0, 36.0, 37.0, 38.0, 39.0, 40.0, 41.0, 42.0, 43.0, 44.0, 45.0, 46.0, 47.0, 48.0, 49.0, 50.0, 51.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.0, 63.0, 64.0]
global DB: [f64; 64] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 31.0, 32.0, 33.0, 34.0, 35.0, 36.0, 37.0, 38.0, 39.0, 40.0, 41.0, 42.0, 43.0, 44.0, 45.0, 46.0, 47.0, 48.0, 49.0, 50.0, 51.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.0, 63.0, 64.0]
global MIX: [f32; 64] = [0.00, 24.75, -6.50, -23.25, 12.25, 20.00, -17.50, -15.50, 21.50, 10.00, -24.00, -3.75, 25.00, -2.75, -24.25, 9.00, 22.00, -14.75, -18.25, 19.25, 13.25, -22.75, -7.25, 24.75, 1.00, -25.00, 5.50, 23.50, -11.50, -20.50, 16.75, 16.25, -21.00, -10.75, 23.75, 4.75, -25.00, 1.75, 24.50, -8.00, -22.50, 13.75, 19.00, -18.75, -14.00, 22.25, 8.25, -24.50, -2.00, 25.00, -4.50, -23.75, 10.50, 21.00, -16.00, -17.00, 20.25, 11.75, -23.50, -5.75, 24.75, -0.75, -24.75, 7.00]

test "sum_f32 = boucle scalaire, n de 0 à 64" {
    var n: u64 = 0
    var i: u64
    var x: f32
    var s: f32
    var want: f32
    while (n <= 64) {
        s = sum_f32(FL, n)
        want = 0.0
        i = 0
        while (i < n) {
            x = FL[i]
            want += x
            i += 1
        }
        assert(s == want)
        n += 1
    }
}

test "sum_f64 = boucle scalaire, n de 0 à 64" {
    var n: u64 = 0
    var i: u64
    var x: f64
    var s: f64
    var want: f64
    while (n <= 64) {
        s = sum_f64(DB, n)
        want = 0.0
        i = 0
        while (i < n) {
            x = DB[i]
            want += x
            i += 1
        }
        assert(s == want)
        n += 1
    }
}

test "sum_u64 : n(n+1)/2, n de 0 à 64" {
    var n: u64 = 0
    var s: u64
    var want: u64
    while (n <= 64) {
        s = sum_u64(UN, n)
        want = n * (n + 1)
        want = want / 2
        assert(s == want)
        n += 1
    }
}

test "dot_f32 = somme des carrés, n de 0 à 64" {
    var n: u64 = 0
    var i: u64
    var x: f32
    var s: f32
    var want: f32
    while (n <= 64) {
        s = dot_f32(FL, FL, n)
        want = 0.0
        i = 0
        while (i < n) {
            x = FL[i]
            want += x * x
            i += 1
        }
        assert(s == want)
        n += 1
    }
}

test "max_f32 et min_f32 = boucle scalaire, n de 1 à 64" {
    var n: u64 = 1
    var i: u64
    var x: f32
    var hi: f32
    var lo: f32
    var got: Option<f32>
    while (n <= 64) {
        hi = MIX[0]
        lo = MIX[0]
        i = 1
        while (i < n) {
            x = MIX[i]
            if (x > hi) {
                hi = x
            }
            if (x < lo) {
                lo = x
            }
            i += 1
        }
        got = max_f32(MIX, n)
        assert(got.tag == Option.Some)
        assert(got.Some == hi)
        got = min_f32(MIX, n)
        assert(got.tag == Option.Some)
        assert(got.Some == lo)
        n += 1
    }
}

global R_F64: [f64; 40]

test "f64 : chaque réduction = boucle scalaire, n de 1 à 40" {
    var k: u64 = 0
    while (k < 40) {
        R_F64[k] = f64(k * 7 % 13)
        k += 1
    }
    var lim: f64 = 5.0
    var n: u64 = 1
    while (n <= 40) {
        var xs: slice<f64> = slice(R_F64, n)
        var s: f64 = 0.0
        var d: f64 = 0.0
        var hi: f64 = R_F64[0]
        var lo: f64 = R_F64[0]
        var ih: u64 = 0
        var il: u64 = 0
        var c: u64 = 0
        var j: u64 = 0
        while (j < n) {
            var x: f64 = R_F64[j]
            s += x
            d += x * x
            if (x > hi) {
                hi = x
                ih = j
            }
            if (x < lo) {
                lo = x
                il = j
            }
            if (x > lim) {
                c += 1
            }
            j += 1
        }
        assert(sum(f64, xs) == s)
        assert(dot(f64, R_F64, R_F64, n) == d)
        var m: Option<f64> = max(f64, xs)
        assert(m.Some == hi)
        m = min(f64, xs)
        assert(m.Some == lo)
        var q: Option<u64> = argmax(f64, xs)
        assert(q.Some == ih)
        q = argmin(f64, xs)
        assert(q.Some == il)
        assert(count(f64, xs, |x| [lim] x > lim) == c)
        var some: bool = any(f64, xs, |x| [lim] x > lim)
        var every: bool = all(f64, xs, |x| [lim] x > lim)
        if (c > 0) {
            assert(some == 1)
        } else {
            assert(some == 0)
        }
        if (c == n) {
            assert(every == 1)
        } else {
            assert(every == 0)
        }
        n += 1
    }
}

global R_I64: [i64; 40]

test "i64 : chaque réduction = boucle scalaire, n de 1 à 40" {
    var k: u64 = 0
    while (k < 40) {
        R_I64[k] = i64(k * 7 % 13) - 6
        k += 1
    }
    var lim: i64 = 2
    var n: u64 = 1
    while (n <= 40) {
        var xs: slice<i64> = slice(R_I64, n)
        var s: i64 = 0
        var d: i64 = 0
        var hi: i64 = R_I64[0]
        var lo: i64 = R_I64[0]
        var ih: u64 = 0
        var il: u64 = 0
        var c: u64 = 0
        var j: u64 = 0
        while (j < n) {
            var x: i64 = R_I64[j]
            s += x
            d += x * x
            if (x > hi) {
                hi = x
                ih = j
            }
            if (x < lo) {
                lo = x
                il = j
            }
            if (x > lim) {
                c += 1
            }
            j += 1
        }
        assert(sum(i64, xs) == s)
        assert(dot(i64, R_I64, R_I64, n) == d)
        var m: Option<i64> = max(i64, xs)
        assert(m.Some == hi)
        m = min(i64, xs)
        assert(m.Some == lo)
        var q: Option<u64> = argmax(i64, xs)
        assert(q.Some == ih)
        q = argmin(i64, xs)
        assert(q.Some == il)
        assert(count(i64, xs, |x| [lim] x > lim) == c)
        var some: bool = any(i64, xs, |x| [lim] x > lim)
        var every: bool = all(i64, xs, |x| [lim] x > lim)
        if (c > 0) {
            assert(some == 1)
        } else {
            assert(some == 0)
        }
        if (c == n) {
            assert(every == 1)
        } else {
            assert(every == 0)
        }
        n += 1
    }
}

global R_U32: [u32; 40]

test "u32 : chaque réduction = boucle scalaire, n de 1 à 40" {
    var k: u64 = 0
    while (k < 40) {
        R_U32[k] = u32(k * 7 % 13)
        k += 1
    }
    var lim: u32 = 5
    var n: u64 = 1
    while (n <= 40) {
        var xs: slice<u32> = slice(R_U32, n)
        var s: u32 = 0
        var d: u32 = 0
        var hi: u32 = R_U32[0]
        var lo: u32 = R_U32[0]
        var ih: u64 = 0
        var il: u64 = 0
        var c: u64 = 0
        var j: u64 = 0
        while (j < n) {
            var x: u32 = R_U32[j]
            s += x
            d += x * x
            if (x > hi) {
                hi = x
                ih = j
            }
            if (x < lo) {
                lo = x
                il = j
            }
            if (x > lim) {
                c += 1
            }
            j += 1
        }
        assert(sum(u32, xs) == s)
        assert(dot(u32, R_U32, R_U32, n) == d)
        var m: Option<u32> = max(u32, xs)
        assert(m.Some == hi)
        m = min(u32, xs)
        assert(m.Some == lo)
        var q: Option<u64> = argmax(u32, xs)
        assert(q.Some == ih)
        q = argmin(u32, xs)
        assert(q.Some == il)
        assert(count(u32, xs, |x| [lim] x > lim) == c)
        var some: bool = any(u32, xs, |x| [lim] x > lim)
        var every: bool = all(u32, xs, |x| [lim] x > lim)
        if (c > 0) {
            assert(some == 1)
        } else {
            assert(some == 0)
        }
        if (c == n) {
            assert(every == 1)
        } else {
            assert(every == 0)
        }
        n += 1
    }
}

global R_I16: [i16; 40]

test "i16 : chaque réduction = boucle scalaire, n de 1 à 40" {
    var k: u64 = 0
    while (k < 40) {
        R_I16[k] = i16(k * 7 % 13) - 6
        k += 1
    }
    var lim: i16 = 2
    var n: u64 = 1
    while (n <= 40) {
        var xs: slice<i16> = slice(R_I16, n)
        var s: i16 = 0
        var d: i16 = 0
        var hi: i16 = R_I16[0]
        var lo: i16 = R_I16[0]
        var ih: u64 = 0
        var il: u64 = 0
        var c: u64 = 0
        var j: u64 = 0
        while (j < n) {
            var x: i16 = R_I16[j]
            s += x
            d += x * x
            if (x > hi) {
                hi = x
                ih = j
            }
            if (x < lo) {
                lo = x
                il = j
            }
            if (x > lim) {
                c += 1
            }
            j += 1
        }
        assert(sum(i16, xs) == s)
        assert(dot(i16, R_I16, R_I16, n) == d)
        var m: Option<i16> = max(i16, xs)
        assert(m.Some == hi)
        m = min(i16, xs)
        assert(m.Some == lo)
        var q: Option<u64> = argmax(i16, xs)
        assert(q.Some == ih)
        q = argmin(i16, xs)
        assert(q.Some == il)
        assert(count(i16, xs, |x| [lim] x > lim) == c)
        var some: bool = any(i16, xs, |x| [lim] x > lim)
        var every: bool = all(i16, xs, |x| [lim] x > lim)
        if (c > 0) {
            assert(some == 1)
        } else {
            assert(some == 0)
        }
        if (c == n) {
            assert(every == 1)
        } else {
            assert(every == 0)
        }
        n += 1
    }
}

global R_U8: [u8; 40]

test "u8 : chaque réduction = boucle scalaire, n de 1 à 40" {
    var k: u64 = 0
    while (k < 40) {
        R_U8[k] = u8(k * 7 % 13)
        k += 1
    }
    var lim: u8 = 5
    var n: u64 = 1
    while (n <= 40) {
        var xs: slice<u8> = slice(R_U8, n)
        var s: u8 = 0
        var d: u8 = 0
        var hi: u8 = R_U8[0]
        var lo: u8 = R_U8[0]
        var ih: u64 = 0
        var il: u64 = 0
        var c: u64 = 0
        var j: u64 = 0
        while (j < n) {
            var x: u8 = R_U8[j]
            s += x
            d += x * x
            if (x > hi) {
                hi = x
                ih = j
            }
            if (x < lo) {
                lo = x
                il = j
            }
            if (x > lim) {
                c += 1
            }
            j += 1
        }
        assert(sum(u8, xs) == s)
        assert(dot(u8, R_U8, R_U8, n) == d)
        var m: Option<u8> = max(u8, xs)
        assert(m.Some == hi)
        m = min(u8, xs)
        assert(m.Some == lo)
        var q: Option<u64> = argmax(u8, xs)
        assert(q.Some == ih)
        q = argmin(u8, xs)
        assert(q.Some == il)
        assert(count(u8, xs, |x| [lim] x > lim) == c)
        var some: bool = any(u8, xs, |x| [lim] x > lim)
        var every: bool = all(u8, xs, |x| [lim] x > lim)
        if (c > 0) {
            assert(some == 1)
        } else {
            assert(some == 0)
        }
        if (c == n) {
            assert(every == 1)
        } else {
            assert(every == 0)
        }
        n += 1
    }
}

test "tableau vide : 0, None, aucun, tous" {
    var xs: slice<u32> = slice(R_U32, 0)
    assert(sum(u32, xs) == 0)
    var m: Option<u32> = max(u32, xs)
    assert(m.tag == Option.None)
    m = min(u32, xs)
    assert(m.tag == Option.None)
    var q: Option<u64> = argmax(u32, xs)
    assert(q.tag == Option.None)
    q = argmin(u32, xs)
    assert(q.tag == Option.None)
    assert(any(u32, xs, |x| x < 99) == 0)
    assert(all(u32, xs, |x| x > 99) == 1)
}

global O_U64: [u64; 12]

test "sum_overflow(u64) : le total, et s'il tient" {
    var k: u64 = 0
    while (k < 12) {
        O_U64[k] = 0
        k += 1
    }
    var s: u64 = 0
    var o: bool = 0
    O_U64[0] = 18446744073709551615
    s, o = sum_overflow(u64, O_U64, 12)
    assert(s == 18446744073709551615)
    assert(o == 0)
    O_U64[9] = 1
    s, o = sum_overflow(u64, O_U64, 12)
    assert(s == 0)
    assert(o == 1)
}

global O_I64: [i64; 12]

test "sum_overflow(i64) : le total, et s'il tient" {
    var k: u64 = 0
    while (k < 12) {
        O_I64[k] = 0
        k += 1
    }
    var s: i64 = 0
    var o: bool = 0
    O_I64[0] = 9223372036854775807
    s, o = sum_overflow(i64, O_I64, 12)
    assert(s == 9223372036854775807)
    assert(o == 0)
    O_I64[9] = 1
    s, o = sum_overflow(i64, O_I64, 12)
    assert(s == -9223372036854775808)
    assert(o == 1)
    O_I64[10] = -1  // dépasse en route, mais le total tient
    s, o = sum_overflow(i64, O_I64, 12)
    assert(s == 9223372036854775807)
    assert(o == 0)
    O_I64[0] = -9223372036854775808
    O_I64[9] = 0
    s, o = sum_overflow(i64, O_I64, 12)
    assert(s == 9223372036854775807)
    assert(o == 1)
}

global O_U32: [u32; 12]

test "sum_overflow(u32) : le total, et s'il tient" {
    var k: u64 = 0
    while (k < 12) {
        O_U32[k] = 0
        k += 1
    }
    var s: u32 = 0
    var o: bool = 0
    O_U32[0] = 4294967295
    s, o = sum_overflow(u32, O_U32, 12)
    assert(s == 4294967295)
    assert(o == 0)
    O_U32[9] = 1
    s, o = sum_overflow(u32, O_U32, 12)
    assert(s == 0)
    assert(o == 1)
}

global O_I32: [i32; 12]

test "sum_overflow(i32) : le total, et s'il tient" {
    var k: u64 = 0
    while (k < 12) {
        O_I32[k] = 0
        k += 1
    }
    var s: i32 = 0
    var o: bool = 0
    O_I32[0] = 2147483647
    s, o = sum_overflow(i32, O_I32, 12)
    assert(s == 2147483647)
    assert(o == 0)
    O_I32[9] = 1
    s, o = sum_overflow(i32, O_I32, 12)
    assert(s == -2147483648)
    assert(o == 1)
    O_I32[10] = -1  // dépasse en route, mais le total tient
    s, o = sum_overflow(i32, O_I32, 12)
    assert(s == 2147483647)
    assert(o == 0)
    O_I32[0] = -2147483648
    O_I32[9] = 0
    s, o = sum_overflow(i32, O_I32, 12)
    assert(s == 2147483647)
    assert(o == 1)
}

global O_I8: [i8; 12]

test "sum_overflow(i8) : le total, et s'il tient" {
    var k: u64 = 0
    while (k < 12) {
        O_I8[k] = 0
        k += 1
    }
    var s: i8 = 0
    var o: bool = 0
    O_I8[0] = 127
    s, o = sum_overflow(i8, O_I8, 12)
    assert(s == 127)
    assert(o == 0)
    O_I8[9] = 1
    s, o = sum_overflow(i8, O_I8, 12)
    assert(s == -128)
    assert(o == 1)
    O_I8[10] = -1  // dépasse en route, mais le total tient
    s, o = sum_overflow(i8, O_I8, 12)
    assert(s == 127)
    assert(o == 0)
    O_I8[0] = -128
    O_I8[9] = 0
    s, o = sum_overflow(i8, O_I8, 12)
    assert(s == 127)
    assert(o == 1)
}
