// @inline f et inline f(x) (inline.py) : après le hoisting, chaque appel remplacé par une copie du
// corps, ses paramètres et ses variables renommés (add3.1.x), chaque return e devenu r = e, le reste du
// corps dans la branche qui ne sort pas ; return f(a) d'une fonction à un seul return : sa valeur rendue
// telle quelle ; ailleurs, une variable à lui (add3.r.3). rotl(x, 7) : le 7 écrit dans les comptes de
// décalage de la copie (une rotation), le paramètre que plus rien ne lit ôté. noinline f(x) reste un appel.

import std.int

@inline
fn add3(x: u64, y: u64) -> u64 {
    var t: u64 = x + y
    if (t > 10) {
        return t - 10
    }
    return t + 3
}

@inline
fn rot(x: u64, k: u64) -> u64 {
    return (x << (k & 63)) | (x >> ((64 - (k & 63)) & 63))
}

@inline
fn inner(x: u64) -> u64 {
    return x * 3
}

@inline
fn outer(x: u64) -> u64 {
    var y: u64 = inner(x) + 1
    return inner(y)
}

fn plain(x: u64) -> u64 {
    return x + 7
}

@inline
fn effect(a: ptr<u64>, x: u64) {
    a[0] = x
}

@inline
fn pick(c: u64, x: u64, y: u64) -> u64 {
    if (c > 3) {
        return x
    }
    return y
}

@inline
fn steps(c: u64, x: u64) -> u64 {
    var r: u64 = x
    if (c > 3) {
        r += 1
    }
    if (c > 9) {
        return r
    }
    var z: u64 = r * 2
    return z
}

fn main(a: ptr<u64>, n: u64, b: u8) -> u64 {
    var r: u64 = rot(a[0], 7)
    var o: u64 = outer(r)
    var q: u64 = inline plain(o)
    var w: u64 = noinline inner(q)
    effect(a, w)
    a[1] = pick(n, q, w)
    rot(n, 3)
    var s: u64 = steps(n, w) + add3(n, 1)
    s += add3(s, 1)
    var g: u64 = rotl(u64, n, 7) + u64(rotr(u8, b, 1))
    return add3(r + o + q + w + s, g)
}
