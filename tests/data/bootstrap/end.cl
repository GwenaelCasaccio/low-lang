@comptime
fn _lim(i: u64) -> u64 {
    if (i < 2) {
        return 15
    }
    return 128
}

@comptime
fn _pow(k: u64) -> u64 {
    var p: u64 = 1
    for (var i: u64 = 0; i < k; i += 1) {
        p *= 10
    }
    return p
}

global L: [u8; 4] align 32 = |i| _lim(i)
const P: [u64; 5] = |k| _pow(k) + K
const K = 3

fn f(a: slice<u64>) -> u64 {
    var acc: u64 = 0
    for v in chunks<8>(a) { acc = acc + v }
    return acc
}

fn g(comptime T: type, n: u64) -> Option<ptr<T in sstack>> {
    return None
}

fn h(s: u64) -> Option<u64> {
    return Some(s)
}

fn chk(s: u64) -> Option<u64> {
    return None
}

fn f2(s: u64) -> Option<u64> {
    var n: u64 = h(s)?
    chk(n)?
    var m: u64 = h(n)?
    return Some(n + m)
}

struct JStr { p: u64 }

fn json_u64(c: u64) -> u64 {
    return c
}

fn json_object(comptime T: type, c: u64, out: ptr<T>) -> bool {
    comptime for f in fields(T) {
        var found#f: bool = 1
        if (found#f == 0) {
            return 0
        }
        comptime if (type_of(f) == u64) {
            field(out, f) = json_u64(c)
        } else if (type_of(f) == Option<u64>) {
            field(out, f) = json_u64(c)
        } else {
            var inner#f: bool = json_object(type_of(f), c, &field(out, f))
        }
    }
    return 1
}

fn scoped(comptime tail: u64, p: ptr<u64>) -> u64 {
    comptime if (tail == 0) {
        var key#tail: u64 = p[0]
    } else {
        var key#tail: u64 = p[1]
    }
    var in: u64 = key#tail
    in = in ^ 1
    return in
}

fn nonzero(n: u64, k: u64) -> bool {
    if (k == 0) {
        return n
    }
    return n != 0
}
