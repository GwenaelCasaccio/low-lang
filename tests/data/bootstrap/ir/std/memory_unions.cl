// memunions: an Option or a Result of a struct lives in memory, its values written field by field
// before regunions. return U.X(s) goes into ret_out, var o: U = f(a) and while (var x = f(a)) pass
// its address, g(U.Some(f(a))) goes through __oN, var t: S = f(a)? renames t to __oN.Some, and
// @copy p[i] = U.Some(s) writes p[i].Some then p[i].tag.

import std.option

struct Token { kind: u64, start: u64, value: u64 }

fn make(n: u64) -> Option<Token> {
    if (n == 0) {
        return Option.None
    }
    var t: Token
    t.kind = 1
    t.start = n
    t.value = n * 2
    return Option.Some(t)
}

fn first(n: u64) -> Option<Token> {
    var t: Token = make(n)?
    t.value += 1
    return Option.Some(t)
}

fn start(n: u64) -> Option<u64> {
    var t: Token = make(n)?
    return Option.Some(t.start)
}

fn takes(o: Option<Token>) -> u64 {
    if (o.tag == Option.Some) {
        return o.Some.kind
    }
    return 7
}

fn give(n: u64) -> u64 {
    var t: Token
    t.kind = n
    t.start = 0
    t.value = 0
    var a: u64 = takes(Option.None)
    return a + takes(Option.Some(tok(t.kind)))
}

fn tok(n: u64) -> Token {
    var t: Token
    t.kind = n
    t.start = n + 1
    t.value = n + 2
    return t
}

fn put(o: ptr<Option<Token>>, n: u64) {
    var t: Token
    t.kind = n
    t.start = 1
    t.value = 2
    @copy
    o[0] = Option.Some(t)
    o[1] = Option.None
}

fn total_bound(n: u64) -> u64 {
    var s: u64 = 0
    var k: u64 = n
    while (var t = make(k)) {
        s += t.value
        k -= 1
    }
    if (var u = make(n)) {
        s += u.start
    }
    return s
}

fn use(n: u64) -> u64 {
    var o: Option<Token> = make(n)
    if (o.tag == Option.None) {
        return 0
    }
    return o.Some.value
}
