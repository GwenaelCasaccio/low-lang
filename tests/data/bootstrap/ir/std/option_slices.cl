// Option<slice<u8>> in registers: one slice whose address is 0 for None (regunions before slices).
import std.str
import std.alloc

fn pick(a: slice<u8>, b: slice<u8>, first: u64) -> Option<slice<u8>> {
    if (first == 1) {
        return Option.Some(a)
    }
    if (b.len == 0) {
        return Option.None
    }
    var r: Option<slice<u8>> = Option.Some(b)
    return r
}

fn joined_len(ar: ptr<Arena>, a: slice<u8>, b: slice<u8>) -> u64 {
    var r: Option<slice<u8>> = str_concat(ar, a, b)
    if (r.tag != Option.Some) {
        return 0
    }
    var t: slice<u8> = r.Some
    return t.len + r.Some.len
}

fn digits(ar: ptr<Arena>, x: u64) -> u64 {
    var o: Option<slice<u8>>
    o = str_from_u64(ar, x)
    if (o.tag == Option.None) {
        return 0
    }
    var q: Option<slice<u8>> = o
    if (q.tag == Option.Some) {
        return q.Some[0]
    }
    return 1
}

fn chosen(a: slice<u8>, b: slice<u8>) -> u64 {
    var r: Option<slice<u8>> = pick(a, b, 0)
    if (r.tag == Option.None) {
        r = Option.Some(a)
    }
    return r.Some.len
}

fn copied(ar: ptr<Arena>, a: slice<u8>) -> Option<slice<u8>> {
    return str_copy(ar, a)
}
