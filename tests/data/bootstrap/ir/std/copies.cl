// @copy de std.array (vec_push_reserved : d[n] = x) dans ses instances : une affectation simple
// pour u64, u32 et ptr<u8> (generics.one_value).

import std.array

fn put_all(v: ptr<Vec<u64>>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        vec_push_reserved(u64, v, i * 3)
    }
}

fn put32(v: ptr<Vec<u32>>, x: u32) {
    vec_push_reserved(u32, v, x)
}

fn putp(v: ptr<Vec<ptr<u8>>>, x: ptr<u8>) {
    vec_push_reserved(ptr<u8>, v, x)
}
