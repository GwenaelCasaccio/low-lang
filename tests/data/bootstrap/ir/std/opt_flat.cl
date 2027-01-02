// @opt(flatten(it)) (optflat.py) : des cas de tests/test_flat_iterators.py, la passe sous try,
// et des itérateurs au hasard (random_iterator, random_struct_iterator).

import std.iter

struct Pair { a: u64, b: u64 }

// Itérateurs externes (std.iter) : celui qui lit avance, une valeur à la fois.
//
// - Merge : deux tableaux triés lus comme un seul. Le côté qui avance dépend des données.
// - Lexer : un nombre, un nom ou un signe à chaque next ; peek montre le suivant sans avancer.
//
//   cpu-lang test examples/iterators.cl
//   cpu-lang asm examples/iterators.cl




struct Merge {
    a: ptr<u64>
    b: ptr<u64>
    i: u64
    j: u64
    n: u64
    m: u64
}

impl Iterator<u64> for Merge {
    fn next(it: mut ptr<Merge>) -> Option<u64> {
        var i: u64 = it[0].i
        var j: u64 = it[0].j
        if (i < it[0].n) {
            var x: u64 = it[0].a[i]
            @cold
            if (j == it[0].m) {
                it[0].i = i + 1
                return Option.Some(x)
            }
            if (x <= it[0].b[j]) {
                it[0].i = i + 1
                return Option.Some(x)
            }
        }
        if (j < it[0].m) {
            it[0].j = j + 1
            return Option.Some(it[0].b[j])
        }
        return Option.None
    }
}


@opt(try(flatten(it)))
fn joined_0(a: ptr<u64>, n: u64, b: ptr<u64>, m: u64) -> u64 {
    var it: Merge
    it.a = a
    it.b = b
    it.i = 0
    it.j = 0
    it.n = n
    it.m = m
    var t: u64 = 0
    while (var x = next(&it)) {
        if (x == 7) {
            continue
        }
        t = t * 3 + x
    }
    return t
}


fn called(a: ptr<u64>, n: u64, b: ptr<u64>, m: u64) -> u64 {
    var it: Merge
    it.a = a
    it.b = b
    it.i = 0
    it.j = 0
    it.n = n
    it.m = m
    var t: u64 = 0
    while (var x = next(&it)) {
        if (x == 7) {
            continue
        }
        t = t * 3 + x
    }
    return t
}

struct Upto { i: u64, n: u64 }

impl Iterator<u64> for Upto {
    fn next(it: mut ptr<Upto>) -> Option<u64> {
        var i: u64 = it[0].i
        if (i >= it[0].n) {
            return Option.None
        }
        it[0].i = i + 1
        return Option.Some(i)
    }
}

fn upto(i: u64, n: u64) -> Upto {
    var it: Upto
    it.i = i
    it.n = n
    return it
}
fn count(it: ptr<Upto>) -> u64 {
return it[0].n
}


fn f_3(n: u64) -> u64 {
    var it: Upto = upto(0, n)
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
t += count(&it)
    }
    return t
}

fn f_5(n: u64) -> u64 {
    var it: Upto = upto(0, n)
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

fn f_6(n: u64) -> u64 {
    var it: Upto = upto(0, n)
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
if (x > 3) {
break
}
    }
    return t
}

fn f_7(n: u64) -> u64 {
    var it: Upto = upto(0, n)
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        if (x == 2) {
continue
}
t = t * 3 + x
    }
    return t
}

@opt(try(flatten(it)))
fn f_8() -> u64 {
var it: Upto
it.i = 1
return it.i
}

enum Kind: u8 { Number, Ident, Sign }

struct Token { kind: u64, start: u64, value: u64 }

struct Lexer { text: ptr<u8>, pos: u64, len: u64 }

fn lexer(text: slice<u8>) -> Lexer {
    var lx: Lexer
    lx.text = text.ptr
    lx.pos = 0
    lx.len = text.len
    return lx
}

impl Iterator<Token> for Lexer {
    fn next(lx: mut ptr<Lexer>) -> Option<Token> {
        var text: ptr<u8> = lx[0].text
        var len: u64 = lx[0].len
        var p: u64 = lx[0].pos
        while (p < len && text[p] == ' ') {
            p += 1
        }
        if (p == len) {
            return Option.None
        }
        var t: Token
        t.start = p
        t.value = 0
        var c: u64 = u64(text[p])
        if (c - '0' < 10) {
            t.kind = Kind.Number
            while (p < len && u64(text[p]) - '0' < 10) {
                t.value = t.value * 10 + u64(text[p]) - '0'
                p += 1
            }
        } else if (c - 'a' < 26) {
            t.kind = Kind.Ident
            while (p < len && u64(text[p]) - 'a' < 26) {
                p += 1
            }
        } else {
            t.kind = Kind.Sign
            t.value = c
            p += 1
        }
        lx[0].pos = p
        return Option.Some(t)
    }
}


@opt(try(flatten(lx)))
fn joined_9(text: slice<u8>) -> u64 {
    var lx: Lexer = lexer(text)
    var t: u64 = 0
    while (var k = next(&lx)) {
        if (k.kind == Kind.Sign) {
            continue
        }
        t = t * 3 + k.value + k.start
    }
    return t * 10 + lx.pos
}

struct It0 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It0 {
fn next(it: mut ptr<It0>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
if ((it[0].i & 3) != 3) {
return Option.Some(4)
}
it[0].j = it[0].k + it[0].j
it[0].k = 5 + it[0].i
return Option.Some(it[0].j)
}
}
@opt(try(flatten(it)))
fn flat_10_0(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It0
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
it.j += x
it.j += x
if ((x & 31) == 9) {
break
}
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It1 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It1 {
fn next(it: mut ptr<It1>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].j += 1 + 7
p += 1
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_11_1(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It1
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 31) == 9) {
break
}
t = t * 3 + x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It2 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It2 {
fn next(it: mut ptr<It2>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_387682509: u64 = a[it[0].k & 7]
return Option.Some(it[0].i)
}
}
@opt(try(flatten(it)))
fn flat_12_2(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It2
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t += it.k
x += 1
t ^= x
it.j += x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It3 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It3 {
fn next(it: mut ptr<It3>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].j += 9 + p
p += it[0].j
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_13_3(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It3
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 31) == 9) {
break
}
it.j += x
it.j += x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It4 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It4 {
fn next(it: mut ptr<It4>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].k += it[0].j + it[0].i
var v0_589915737: u64 = a[it[0].j & 7]
return Option.Some(it[0].k)
}
}
@opt(try(flatten(it)))
fn flat_14_4(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It4
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It5 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It5 {
fn next(it: mut ptr<It5>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((p & 3) >= 1) {
it[0].i = p
return Option.Some(it[0].j)
}
it[0].j ^= 3 + it[0].j
it[0].i = p
return Option.Some(it[0].j)
}
}
@opt(try(flatten(it)))
fn flat_15_5(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It5
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 31) == 9) {
break
}
it.j += x
x += 1
t ^= x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It6 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It6 {
fn next(it: mut ptr<It6>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].j = it[0].j + 9
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_16_6(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It6
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 3) == 1) {
continue
}
if ((x & 3) == 1) {
continue
}
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It7 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It7 {
fn next(it: mut ptr<It7>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].j = p + p
it[0].i = p
return Option.Some(it[0].j)
}
}
@opt(try(flatten(it)))
fn flat_17_7(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It7
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It8 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It8 {
fn next(it: mut ptr<It8>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].j = it[0].i + it[0].j
var v0_543700332: u64 = 0
return Option.Some(6)
}
}
@opt(try(flatten(it)))
fn flat_18_8(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It8
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
x += 1
t ^= x
it.j += x
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It9 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It9 {
fn next(it: mut ptr<It9>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
p += it[0].j
if ((it[0].k & 3) >= 0) {
it[0].j ^= it[0].j + 7
var v1_255563659: u64 = p
if ((p & 3) != 1) {
if ((p & 3) != 1) {
var v2_869205497: u64 = it[0].k
var v3_406751013: u64 = a[p & 7]
var v4_790524800: u64 = a[it[0].j & 7]
var v5_820728678: u64 = it[0].j
} else {
var v2_985327206: u64 = 1
}
it[0].j += it[0].k + p
}
} else {
var v1_595991908: u64 = it[0].k
}
if ((p & 3) == 3) {
var v1_542144460: u64 = p
if ((1 & 3) != 3) {
it[0].j += it[0].j + it[0].k
var v2_238054904: u64 = p
} else {
var v2_841919652: u64 = 6
if ((v2_841919652 & 3) < 0) {
p += it[0].k
it[0].k = v1_542144460 + p
var v3_869286560: u64 = p
p += p
}
if ((it[0].k & 3) == 2) {
var v3_603370049: u64 = 1
it[0].j = v3_603370049 + it[0].k
it[0].k ^= it[0].k + 4
}
}
}
it[0].j += it[0].j + p
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_19_9(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It9
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
x += 1
t ^= x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It10 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It10 {
fn next(it: mut ptr<It10>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].k = 3 + it[0].k
return Option.Some(it[0].i)
}
}
@opt(try(flatten(it)))
fn flat_20_10(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It10
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
it.j += x
if ((x & 3) == 1) {
continue
}
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It11 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It11 {
fn next(it: mut ptr<It11>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((7 & 3) < 1) {
p += 1
it[0].j ^= 0 + it[0].j
p += p
var v1_259784334: u64 = it[0].k
}
if ((it[0].j & 3) != 3) {
p += 4
}
if ((it[0].k & 3) < 2) {
var v1_822795356: u64 = it[0].k
} else {
if ((it[0].j & 3) < 0) {
it[0].k += it[0].j + it[0].k
var v1_357111100: u64 = p
var v2_759152683: u64 = it[0].k
if ((2 & 3) < 3) {
it[0].i = p
return Option.Some(6)
} else {
it[0].i = p
return Option.None
}
} else {
it[0].i = p
return Option.None
}
}
return Option.Some(it[0].j)
}
}
@opt(try(flatten(it)))
fn flat_21_11(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It11
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 3) == 1) {
continue
}
if ((x & 3) == 1) {
continue
}
it.j += x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It12 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It12 {
fn next(it: mut ptr<It12>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_568149843: u64 = 2
var v1_402389572: u64 = 7
var v2_1788721: u64 = it[0].j
it[0].j = it[0].j + v0_568149843
return Option.Some(5)
}
}
@opt(try(flatten(it)))
fn flat_22_12(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It12
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It13 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It13 {
fn next(it: mut ptr<It13>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
var v1_976611282: u64 = it[0].j
p += v1_976611282
var v2_908160747: u64 = p
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_23_13(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It13
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x
if ((x & 3) == 1) {
continue
}
x += 1
t ^= x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It14 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It14 {
fn next(it: mut ptr<It14>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
if ((it[0].j & 3) != 2) {
if ((it[0].k & 3) >= 3) {
if ((it[0].k & 3) < 2) {
return Option.None
}
if ((it[0].i & 3) == 0) {
var v0_294263945: u64 = 6
it[0].j ^= v0_294263945 + 9
v0_294263945 += v0_294263945
}
it[0].k = 4 + it[0].j
it[0].j ^= it[0].i + it[0].i
} else {
var v0_794935354: u64 = it[0].i
}
it[0].k = 8 + it[0].k
it[0].j += it[0].i + 4
} else {
if ((it[0].i & 3) < 3) {
it[0].i ^= 6 + it[0].k
if ((5 & 3) != 2) {
it[0].i ^= 8 + it[0].i
it[0].i = it[0].i + it[0].k
it[0].j += it[0].i + it[0].j
} else {
return Option.None
}
var v0_730278478: u64 = a[it[0].k & 7]
} else {
it[0].i += 7 + 3
it[0].j += it[0].i + 3
}
it[0].j = it[0].i + it[0].j
var v0_996962161: u64 = 4
it[0].k += v0_996962161 + it[0].j
}
return Option.Some(it[0].j)
}
}
@opt(try(flatten(it)))
fn flat_24_14(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It14
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
x += 1
t ^= x
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It15 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It15 {
fn next(it: mut ptr<It15>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
var v1_790264985: u64 = p
var v2_864227266: u64 = v1_790264985
it[0].i = p
return Option.Some(it[0].k)
}
}
@opt(try(flatten(it)))
fn flat_25_15(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It15
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 3) == 1) {
continue
}
if ((x & 3) == 1) {
continue
}
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It16 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It16 {
fn next(it: mut ptr<It16>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].j += 3 + 0
if ((it[0].j & 3) < 0) {
it[0].j ^= it[0].k + it[0].j
return Option.None
}
if ((0 & 3) >= 2) {
if ((it[0].k & 3) >= 0) {
it[0].k ^= it[0].k + it[0].i
var v0_89770292: u64 = a[it[0].k & 7]
var v1_165903210: u64 = it[0].k
}
var v0_517816126: u64 = a[0 & 7]
}
return Option.Some(it[0].i)
}
}
@opt(try(flatten(it)))
fn flat_26_16(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It16
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 31) == 9) {
break
}
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It17 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It17 {
fn next(it: mut ptr<It17>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((it[0].k & 3) < 2) {
it[0].i = p
return Option.Some(it[0].k)
}
p += p
var v1_850000495: u64 = a[it[0].j & 7]
it[0].j ^= it[0].j + p
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_27_17(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It17
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 31) == 9) {
break
}
x += 1
t ^= x
t += it.k
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It18 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It18 {
fn next(it: mut ptr<It18>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_481922737: u64 = 3
v0_481922737 += it[0].j
return Option.Some(it[0].j)
}
}
@opt(try(flatten(it)))
fn flat_28_18(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It18
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t += it.k
t = t * 3 + x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It19 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It19 {
fn next(it: mut ptr<It19>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((p & 3) < 3) {
it[0].i = p
return Option.None
} else {
return Option.None
}
it[0].i = p
return Option.Some(it[0].j)
}
}
@opt(try(flatten(it)))
fn flat_29_19(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It19
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 31) == 9) {
break
}
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It20 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It20 {
fn next(it: mut ptr<It20>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_682605452: u64 = a[it[0].k & 7]
it[0].i = it[0].k + v0_682605452
return Option.Some(7)
}
}
@opt(try(flatten(it)))
fn flat_30_20(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It20
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
x += 1
t ^= x
x += 1
t ^= x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It21 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It21 {
fn next(it: mut ptr<It21>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].k ^= 4 + 3
if ((it[0].j & 3) < 0) {
it[0].k = it[0].j + p
}
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_31_21(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It21
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 31) == 9) {
break
}
it.j += x
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It22 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It22 {
fn next(it: mut ptr<It22>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_658297010: u64 = a[it[0].i & 7]
if ((v0_658297010 & 3) < 2) {
it[0].k = it[0].k + 0
}
return Option.Some(4)
}
}
@opt(try(flatten(it)))
fn flat_32_22(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It22
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
x += 1
t ^= x
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct It23 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It23 {
fn next(it: mut ptr<It23>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((p & 3) != 3) {
it[0].j ^= it[0].k + p
var v1_488587914: u64 = a[p & 7]
it[0].i = p
return Option.Some(0)
} else {
var v1_37913472: u64 = it[0].j
}
it[0].k ^= it[0].k + p
return Option.Some(7)
}
}
@opt(try(flatten(it)))
fn flat_33_23(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It23
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t += it.k
t += it.k
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct It24 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<u64> for It24 {
fn next(it: mut ptr<It24>) -> Option<u64> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
if ((it[0].j & 3) < 1) {
if ((it[0].j & 3) != 0) {
it[0].k ^= it[0].i + it[0].j
return Option.Some(it[0].k)
}
var v0_816640728: u64 = it[0].j
}
var v0_696839750: u64 = it[0].j
it[0].k = v0_696839750 + 3
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_34_24(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: It24
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x & 3) == 1) {
continue
}
if ((x & 3) == 1) {
continue
}
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St0 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St0 {
fn next(it: mut ptr<St0>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
if ((it[0].i & 3) != 3) {
var p0: Pair
p0.b = it[0].k
p0.a = 4
it[0].k += 1
return Option.Some(p0)
}
it[0].j = it[0].k + it[0].j
it[0].k = 5 + it[0].i
var p1: Pair
p1.b = 7
p1.a = it[0].j
it[0].k += 1
return Option.Some(p1)
}
}
@opt(try(flatten(it)))
fn flat_35_0(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St0
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
it.j += x.b
it.j += x.b
if ((x.a & 31) == 9) {
break
}
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St1 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St1 {
fn next(it: mut ptr<St1>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].j += 1 + 7
p += 1
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_36_1(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St1
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.a & 31) == 9) {
break
}
t = t * 3 + x.a
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St2 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St2 {
fn next(it: mut ptr<St2>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_387682509: u64 = a[it[0].k & 7]
var p0: Pair
p0.a = it[0].i
p0.b = it[0].i
it[0].k += 1
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_37_2(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St2
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t += it.k
t ^= x.a
it.j += x.a
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St3 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St3 {
fn next(it: mut ptr<St3>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].j += 9 + p
p += it[0].j
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_38_3(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St3
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.a & 31) == 9) {
break
}
it.j += x.a
it.j += x.b
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St4 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St4 {
fn next(it: mut ptr<St4>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].k += it[0].j + it[0].i
var v0_589915737: u64 = a[it[0].j & 7]
var p0: Pair
p0.b = it[0].i
p0.a = it[0].k
p0.a += p0.b
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_39_4(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St4
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x.a
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St5 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St5 {
fn next(it: mut ptr<St5>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((p & 3) >= 1) {
it[0].i = p
var p0: Pair
p0.b = 7
p0.a = it[0].j
p0.a += p0.b
return Option.Some(p0)
}
it[0].j ^= 3 + it[0].j
it[0].i = p
var p1: Pair
p1.a = it[0].j
p1.b = 7
return Option.Some(p1)
}
}
@opt(try(flatten(it)))
fn flat_40_5(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St5
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.b & 31) == 9) {
break
}
it.j += x.b
t ^= x.a
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St6 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St6 {
fn next(it: mut ptr<St6>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].j = it[0].j + 9
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_41_6(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St6
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.a & 3) == 1) {
continue
}
if ((x.b & 3) == 1) {
continue
}
t = t * 3 + x.b
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St7 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St7 {
fn next(it: mut ptr<St7>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].j = p + p
it[0].i = p
var p0: Pair
p0.a = it[0].j
p0.b = it[0].k
p0.a += p0.b
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_42_7(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St7
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x.b
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St8 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St8 {
fn next(it: mut ptr<St8>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].j = it[0].i + it[0].j
var v0_543700332: u64 = 0
var p0: Pair
p0.b = it[0].i
p0.a = 6
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_43_8(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St8
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t ^= x.a
it.j += x.b
t = t * 3 + x.b
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St9 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St9 {
fn next(it: mut ptr<St9>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
p += it[0].j
if ((it[0].k & 3) >= 0) {
it[0].j ^= it[0].j + 7
var v1_255563659: u64 = p
if ((p & 3) != 1) {
if ((p & 3) != 1) {
var v2_869205497: u64 = it[0].k
var v3_406751013: u64 = a[p & 7]
var v4_790524800: u64 = a[it[0].j & 7]
var v5_820728678: u64 = it[0].j
} else {
var v2_985327206: u64 = 1
}
it[0].j += it[0].k + p
}
} else {
var v1_595991908: u64 = it[0].k
}
if ((p & 3) == 3) {
var v1_542144460: u64 = p
if ((1 & 3) != 3) {
it[0].j += it[0].j + it[0].k
var v2_238054904: u64 = p
} else {
var v2_841919652: u64 = 6
if ((v2_841919652 & 3) < 0) {
p += it[0].k
it[0].k = v1_542144460 + p
var v3_869286560: u64 = p
p += p
}
if ((it[0].k & 3) == 2) {
var v3_603370049: u64 = 1
it[0].j = v3_603370049 + it[0].k
it[0].k ^= it[0].k + 4
}
}
}
it[0].j += it[0].j + p
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_44_9(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St9
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t ^= x.b
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St10 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St10 {
fn next(it: mut ptr<St10>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].k = 3 + it[0].k
var p0: Pair
p0.a = it[0].i
p0.b = 7
it[0].k += 1
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_45_10(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St10
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
it.j += x.a
if ((x.b & 3) == 1) {
continue
}
t = t * 3 + x.b
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St11 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St11 {
fn next(it: mut ptr<St11>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((7 & 3) < 1) {
p += 1
it[0].j ^= 0 + it[0].j
p += p
var v1_259784334: u64 = it[0].k
}
if ((it[0].j & 3) != 3) {
p += 4
}
if ((it[0].k & 3) < 2) {
var v1_822795356: u64 = it[0].k
} else {
if ((it[0].j & 3) < 0) {
it[0].k += it[0].j + it[0].k
var v1_357111100: u64 = p
var v2_759152683: u64 = it[0].k
if ((2 & 3) < 3) {
it[0].i = p
var p0: Pair
p0.b = it[0].k
p0.a = 6
p0.a += p0.b
return Option.Some(p0)
} else {
it[0].i = p
return Option.None
}
} else {
it[0].i = p
return Option.None
}
}
var p1: Pair
p1.a = it[0].j
p1.b = 7
p1.a += p1.b
return Option.Some(p1)
}
}
@opt(try(flatten(it)))
fn flat_46_11(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St11
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.b & 3) == 1) {
continue
}
if ((x.b & 3) == 1) {
continue
}
it.j += x.b
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St12 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St12 {
fn next(it: mut ptr<St12>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_568149843: u64 = 2
var v1_402389572: u64 = 7
var v2_1788721: u64 = it[0].j
it[0].j = it[0].j + v0_568149843
var p0: Pair
p0.b = it[0].k
p0.a = 5
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_47_12(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St12
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x.b
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St13 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St13 {
fn next(it: mut ptr<St13>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
var v1_976611282: u64 = it[0].j
p += v1_976611282
var v2_908160747: u64 = p
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_48_13(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St13
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t = t * 3 + x.b
if ((x.b & 3) == 1) {
continue
}
t ^= x.a
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St14 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St14 {
fn next(it: mut ptr<St14>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
if ((it[0].j & 3) != 2) {
if ((it[0].k & 3) >= 3) {
if ((it[0].k & 3) < 2) {
return Option.None
}
if ((it[0].i & 3) == 0) {
var v0_294263945: u64 = 6
it[0].j ^= v0_294263945 + 9
v0_294263945 += v0_294263945
}
it[0].k = 4 + it[0].j
it[0].j ^= it[0].i + it[0].i
} else {
var v0_794935354: u64 = it[0].i
}
it[0].k = 8 + it[0].k
it[0].j += it[0].i + 4
} else {
if ((it[0].i & 3) < 3) {
it[0].i ^= 6 + it[0].k
if ((5 & 3) != 2) {
it[0].i ^= 8 + it[0].i
it[0].i = it[0].i + it[0].k
it[0].j += it[0].i + it[0].j
} else {
return Option.None
}
var v0_730278478: u64 = a[it[0].k & 7]
} else {
it[0].i += 7 + 3
it[0].j += it[0].i + 3
}
it[0].j = it[0].i + it[0].j
var v0_996962161: u64 = 4
it[0].k += v0_996962161 + it[0].j
}
var p0: Pair
p0.a = it[0].j
p0.b = it[0].i
p0.a += p0.b
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_49_14(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St14
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t ^= x.a
t = t * 3 + x.a
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St15 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St15 {
fn next(it: mut ptr<St15>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
var v1_790264985: u64 = p
var v2_864227266: u64 = v1_790264985
it[0].i = p
var p0: Pair
p0.a = it[0].k
p0.b = it[0].i
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_50_15(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St15
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.a & 3) == 1) {
continue
}
if ((x.a & 3) == 1) {
continue
}
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St16 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St16 {
fn next(it: mut ptr<St16>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
it[0].j += 3 + 0
if ((it[0].j & 3) < 0) {
it[0].j ^= it[0].k + it[0].j
return Option.None
}
if ((0 & 3) >= 2) {
if ((it[0].k & 3) >= 0) {
it[0].k ^= it[0].k + it[0].i
var v0_89770292: u64 = a[it[0].k & 7]
var v1_165903210: u64 = it[0].k
}
var v0_517816126: u64 = a[0 & 7]
}
var p0: Pair
p0.b = it[0].k
p0.a = it[0].i
it[0].k += 1
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_51_16(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St16
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.b & 31) == 9) {
break
}
t = t * 3 + x.b
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St17 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St17 {
fn next(it: mut ptr<St17>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((it[0].k & 3) < 2) {
it[0].i = p
var p0: Pair
p0.b = 7
p0.a = it[0].k
it[0].k += 1
return Option.Some(p0)
}
p += p
var v1_850000495: u64 = a[it[0].j & 7]
it[0].j ^= it[0].j + p
it[0].i = p
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_52_17(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St17
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.b & 31) == 9) {
break
}
t ^= x.b
t += it.k
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St18 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St18 {
fn next(it: mut ptr<St18>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_481922737: u64 = 3
v0_481922737 += it[0].j
var p0: Pair
p0.a = it[0].j
p0.b = it[0].i
it[0].k += 1
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_53_18(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St18
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t += it.k
t = t * 3 + x.a
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St19 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St19 {
fn next(it: mut ptr<St19>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((p & 3) < 3) {
it[0].i = p
return Option.None
} else {
return Option.None
}
it[0].i = p
var p0: Pair
p0.a = it[0].j
p0.b = 7
p0.a += p0.b
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_54_19(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St19
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.a & 31) == 9) {
break
}
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St20 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St20 {
fn next(it: mut ptr<St20>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_682605452: u64 = a[it[0].k & 7]
it[0].i = it[0].k + v0_682605452
var p0: Pair
p0.a = 7
p0.b = 7
p0.a += p0.b
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_55_20(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St20
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t ^= x.a
t ^= x.b
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St21 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St21 {
fn next(it: mut ptr<St21>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
it[0].k ^= 4 + 3
if ((it[0].j & 3) < 0) {
it[0].k = it[0].j + p
}
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_56_21(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St21
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.a & 31) == 9) {
break
}
it.j += x.b
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St22 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St22 {
fn next(it: mut ptr<St22>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var v0_658297010: u64 = a[it[0].i & 7]
if ((v0_658297010 & 3) < 2) {
it[0].k = it[0].k + 0
}
var p0: Pair
p0.a = 4
p0.b = it[0].i
p0.a += p0.b
return Option.Some(p0)
}
}
@opt(try(flatten(it)))
fn flat_57_22(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St22
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t ^= x.a
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}

struct St23 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St23 {
fn next(it: mut ptr<St23>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
var p: u64 = it[0].i
if ((p & 3) != 3) {
it[0].j ^= it[0].k + p
var v1_488587914: u64 = a[p & 7]
it[0].i = p
var p0: Pair
p0.a = 0
p0.b = it[0].k
p0.a += p0.b
return Option.Some(p0)
} else {
var v1_37913472: u64 = it[0].j
}
it[0].k ^= it[0].k + p
var p1: Pair
p1.b = it[0].k
p1.a = 7
p1.a += p1.b
return Option.Some(p1)
}
}
@opt(try(flatten(it)))
fn flat_58_23(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St23
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
t += it.k
t += it.k
}
return t * 31 + 0 * 7 + it.j * 5 + it.k
}

struct St24 { i: u64, j: u64, k: u64, left: u64, p: ptr<u64> }
impl Iterator<Pair> for St24 {
fn next(it: mut ptr<St24>) -> Option<Pair> {
if (it[0].left == 0) {
return Option.None
}
it[0].left -= 1
var a: ptr<u64> = it[0].p
if ((it[0].j & 3) < 1) {
if ((it[0].j & 3) != 0) {
it[0].k ^= it[0].i + it[0].j
var p0: Pair
p0.b = 7
p0.a = it[0].k
return Option.Some(p0)
}
var v0_816640728: u64 = it[0].j
}
var v0_696839750: u64 = it[0].j
it[0].k = v0_696839750 + 3
return Option.None
}
}
@opt(try(flatten(it)))
fn flat_59_24(a: ptr<u64>, i: u64, j: u64) -> u64 {
var it: St24
it.i = i
it.j = j
it.k = 1
it.left = 12
it.p = a
var t: u64 = 0
while (var x = next(&it)) {
if ((x.b & 3) == 1) {
continue
}
if ((x.a & 3) == 1) {
continue
}
}
return t * 31 + it.i * 7 + it.j * 5 + it.k
}
