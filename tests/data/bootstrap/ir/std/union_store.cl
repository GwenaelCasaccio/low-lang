// A union stored into memory (regunions.store): p[i] = u and s[i].r = u write the tag, then the
// carrier into the widest variant's field; a union held by value inside a struct.
import std.option

struct S {
    a: u64
    r: Option<u64>
}

union Small {
    A: u8
    B: u32
}

fn get(x: u64) -> Option<u64> {
    if (x == 0) {
        return Option.None
    }
    return Option.Some(x)
}

fn f(s: ptr<S>, x: u64, i: u64) {
    s[i].r = get(x)
    s[i + 1].r = Option.Some(x)
    s[0].r = Option.None
}

fn g(o: ptr<Option<u64>>, x: u64) {
    o[x] = get(x)
}

fn h(o: ptr<Small>, x: u32) {
    o[0] = Small.B(x)
}
