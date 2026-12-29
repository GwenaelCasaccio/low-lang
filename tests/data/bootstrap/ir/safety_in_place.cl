// @safety(ptr): slice(&s.ptr[k], n) written where it is read is not raw (unsafes.derived uses
// unsafes.origin, which does not look at writes: k may be written later). A reduction over a slice
// (find(x in rest)) declares only its element variable: the types of the other names stay known.

@safety(ptr)

fn f(s: slice<u8>, n: u64) -> u64 {
    var aim: u64 = n
    var rest: slice<u8> = slice(&s.ptr[aim], s.len - aim)
    var at: u64
    at = find(x in rest) x == 10
    return at
}

fn g(s: slice<u8>, n: u64) -> u64 {
    var aim: u64 = n
    aim += 1
    var rest: slice<u8> = slice(&s.ptr[aim], s.len - aim)
    return rest.len
}

fn h(s: slice<u8>, n: u64) -> u64 {
    var k: u64 = 0
    while (k < n) {
        var aim: u64 = max(k * 2, n)
        var rest: slice<u8> = slice(&s.ptr[aim], s.len - aim)
        var at: u64
        at = find(x in rest) x == 10
        k += at + 1
    }
    return k
}
