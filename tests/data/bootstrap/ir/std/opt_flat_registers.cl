// flatten ne recopie pas une fonction dont un paramètre porte le nom d'un registre d'une des deux
// cibles (inline._REGISTERS : q1, d10, b31 ; rax ou xmm3, des erreurs sur x86) : « ne se recopie pas » ; x32, X1 ou q01
// n'en sont pas

import std.iter

struct U0 { i: u64, n: u64 }

impl Iterator<u64> for U0 {
    fn next(q1: mut ptr<U0>) -> Option<u64> {
        var i: u64 = q1[0].i
        if (i >= q1[0].n) {
            return Option.None
        }
        q1[0].i = i + 1
        return Option.Some(i)
    }
}

fn f0(n: u64) -> u64 {
    var it: U0
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct U1 { i: u64, n: u64 }

impl Iterator<u64> for U1 {
    fn next(d10: mut ptr<U1>) -> Option<u64> {
        var i: u64 = d10[0].i
        if (i >= d10[0].n) {
            return Option.None
        }
        d10[0].i = i + 1
        return Option.Some(i)
    }
}

fn f1(n: u64) -> u64 {
    var it: U1
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct U4 { i: u64, n: u64 }

impl Iterator<u64> for U4 {
    fn next(x32: mut ptr<U4>) -> Option<u64> {
        var i: u64 = x32[0].i
        if (i >= x32[0].n) {
            return Option.None
        }
        x32[0].i = i + 1
        return Option.Some(i)
    }
}

fn f4(n: u64) -> u64 {
    var it: U4
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct U5 { i: u64, n: u64 }

impl Iterator<u64> for U5 {
    fn next(X1: mut ptr<U5>) -> Option<u64> {
        var i: u64 = X1[0].i
        if (i >= X1[0].n) {
            return Option.None
        }
        X1[0].i = i + 1
        return Option.Some(i)
    }
}

fn f5(n: u64) -> u64 {
    var it: U5
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct U6 { i: u64, n: u64 }

impl Iterator<u64> for U6 {
    fn next(q01: mut ptr<U6>) -> Option<u64> {
        var i: u64 = q01[0].i
        if (i >= q01[0].n) {
            return Option.None
        }
        q01[0].i = i + 1
        return Option.Some(i)
    }
}

fn f6(n: u64) -> u64 {
    var it: U6
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct U7 { i: u64, n: u64 }

impl Iterator<u64> for U7 {
    fn next(b31: mut ptr<U7>) -> Option<u64> {
        var i: u64 = b31[0].i
        if (i >= b31[0].n) {
            return Option.None
        }
        b31[0].i = i + 1
        return Option.Some(i)
    }
}

fn f7(n: u64) -> u64 {
    var it: U7
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct U8 { i: u64, n: u64 }

impl Iterator<u64> for U8 {
    fn next(h2: mut ptr<U8>) -> Option<u64> {
        var i: u64 = h2[0].i
        if (i >= h2[0].n) {
            return Option.None
        }
        h2[0].i = i + 1
        return Option.Some(i)
    }
}

fn f8(n: u64) -> u64 {
    var it: U8
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct U9 { i: u64, n: u64 }

impl Iterator<u64> for U9 {
    fn next(wsp: mut ptr<U9>) -> Option<u64> {
        var i: u64 = wsp[0].i
        if (i >= wsp[0].n) {
            return Option.None
        }
        wsp[0].i = i + 1
        return Option.Some(i)
    }
}

fn f9(n: u64) -> u64 {
    var it: U9
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}
