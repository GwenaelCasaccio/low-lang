// fn sum(comptime T: type, ...) : chaque appel sum(u32, a, n) appelle l'instance sum__u32, faite une
// fois (generics.instantiate) : T remplacé dans les types, T(x) une conversion, size_of(T), max_of(T)
// et les autres questions répondues, le comptime if que T décide ; les instances viennent après les
// fonctions, dans l'ordre où elles sont faites, instance="sum(T = u32)"

import mods.scales

struct Pair(comptime T: type) {
    a: T
    b: T
}

fn first(comptime T: type, p: ptr<Pair<T>>) -> T {
    var s: T = p[0].a + p[0].b
    return s
}

fn bytes(comptime T: type, n: u64) -> u64 {
    return n * size_of(T)
}

fn top(comptime T: type) -> u64 {
    return u64(max_of(T)) + u64(is_signed(T)) + u64(is_float(T))
}

fn low(comptime T: type) -> i64 {
    return i64(min_of(T))
}

fn sum(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i]
    }
    return s
}

fn outer(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = sum(T, a, n)
    return T(s + 1)
}

fn put(comptime T: type, d: ptr<T> noalias, s: ptr<T>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        d[i] = s[i]
    }
}

fn two(comptime T: type, comptime U: type, x: T, y: U) -> u64 {
    return u64(x) + u64(y)
}

fn wide(comptime T: type, x: T) -> u64 {
    comptime if (size_of(T) == 8) {
        return u64(x)
    } else {
        return u64(x) + 1
    }
}

// sans générique aussi : le comptime if décidé par size_of
fn wide_u8(x: u8) -> u64 {
    comptime if (size_of(u8) == 8) {
        return u64(x)
    } else {
        return u64(x) + 2
    }
}

fn twice(comptime T: type, x: T) -> T {
    return T(x + x)
}

fn rec(comptime T: type, x: T, d: u64) -> T {
    if (d == 0) {
        return x
    }
    return rec(T, twice(T, x), d - 1)
}

fn unused(comptime T: type, x: T) -> T {
    return x
}

// une fonction marquée noalias n'est pas une générique
fn shift(a: ptr<u64>, b: ptr<u64> noalias, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        b[i] = a[i] + 1
    }
}

fn main(a: ptr<u32>, b: ptr<u64>, q: ptr<Pair<u16>>, n: u64) -> u64 {
    var x: u32 = outer(u32, a, n)
    var y: u64 = bytes(u16, n) + top(u8) + top(i32) + top(u64)
    var z: u16 = first(u16, q)
    put(u64, b, b, n)
    var w: i64 = low(i16) + low(u8)
    var v: u64 = two(u8, i64, u8(n), w) + scale_u64(n) + scale(u16, u16(n), 2)
    var r: u64 = rec(u64, n, 3) + u64(rec(i32, i32(n), 2)) + wide(u8, 3) + wide(i64, 5) + wide_u8(7)
    shift(b, b, n)
    return u64(x) + y + u64(z) + u64(w) + v + r
}
