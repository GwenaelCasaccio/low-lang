// Itérateurs externes (std.iter) : celui qui lit avance, une valeur à la fois.
//
// - Merge : deux tableaux triés lus comme un seul. Le côté qui avance dépend des données.
// - Lexer : un nombre, un nom ou un signe à chaque next ; peek montre le suivant sans avancer.
//
//   cpu-lang test examples/iterators.cl
//   cpu-lang asm examples/iterators.cl

target x86_64 uarch golden_cove

import std.iter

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

// les valeurs distinctes de a et b réunis
fn distinct_values(a: ptr<u64>, n: u64, b: ptr<u64>, m: u64) -> u64 {
    var it: Merge
    it.a = a
    it.b = b
    it.i = 0
    it.j = 0
    it.n = n
    it.m = m
    var count: u64 = 0
    var last: u64 = 0
    while (var x = next(&it)) {
        if (count == 0 || x != last) {
            count += 1
        }
        last = x
    }
    return count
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

// le jeton suivant, sans avancer
fn peek(lx: mut ptr<Lexer>) -> Option<Token> {
    var pos: u64 = lx[0].pos
    var t: Option<Token> = next(lx)
    lx[0].pos = pos
    return t
}

// 2 * 3 + 4 * 5 : les produits d'abord, trouvés en regardant le signe suivant
fn product(lx: mut ptr<Lexer>) -> u64 {
    var value: u64 = 1
    while (var t = next(lx)) {
        value *= t.value
        if (var sign = peek(lx)) {
            if (sign.value != '*') {
                break
            }
            next(lx)
        }
    }
    return value
}

fn sum_of_products(text: slice<u8>) -> u64 {
    var lx: Lexer = lexer(text)
    var total: u64 = product(&lx)
    while (var sign = next(&lx)) {
        total += product(&lx)
    }
    return total
}

// combien de valeurs rend un itérateur, quel qu'il soit
fn count(comptime T: type, comptime I: Iterator<T>, it: mut ptr<I>) -> u64 {
    var n: u64 = 0
    while (var x = I.next(it)) {
        n += 1
    }
    return n
}

test "fusion de deux suites" {
    var a: [u64; 4]
    var b: [u64; 3]
    a[0] = 1
    a[1] = 3
    a[2] = 3
    a[3] = 8
    b[0] = 2
    b[1] = 3
    b[2] = 9
    assert(distinct_values(a, 4, b, 3) == 5)
    assert(distinct_values(a, 0, b, 3) == 3)
    assert(distinct_values(a, 0, b, 0) == 0)
}

test "lexeur" {
    var lx: Lexer = lexer("ab + 12*c")
    assert(count(Token, Lexer, &lx) == 5)
    assert(sum_of_products("2 * 3 + 4 * 5 + 7") == 33)
}
