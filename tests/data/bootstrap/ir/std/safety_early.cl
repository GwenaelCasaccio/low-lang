// @safety(ptr) : ce que Python ne signale pas (unsafes.mark avant slices.rewrite) : s.ptr, un champ tableau,
// un résultat dimensionné, un champ d'une struct générique, une gen fn, sous @overflow(wrap)
@safety(ptr)

import std.alloc

struct R {
    n: u64
    calm: [u64; 8]
}

struct Box(comptime T: type) {
    data: ptr<T>
    n: u64
}

fn rinit(r: ptr<R>, k: u64) {
    r[0].n = 0
    r[0].calm[k] = 0
}

fn hb(s: slice<u8>) -> u64 {
    var p: ptr<u8> = s.ptr
    var n: u64 = s.len
    var a: u64 = 0
    if (n != 0) {
        a = u64(p[n >> 1])
    }
    return a
}

fn block(h: ptr<Heap>, n: u64) -> u64 {
    var p: ptr<u64> = alloc_or_exit(u64, h, n)
    p[1] = n
    return p[0]
}

fn first(b: ptr<Box<u64>>) -> u64 {
    var q: ptr<u8> = ptr<u8>(b[0].data)
    return u64(q[0])
}

@overflow(wrap)
fn from(a: slice<u64>, k: u64, i: u64) -> u64 {
    var p: ptr<u64> = &a[k]
    return p[i]
}
