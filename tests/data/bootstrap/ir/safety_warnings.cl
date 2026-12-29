// @safety(ptr): each raw pointer operation outside unsafe { } is a warning (unsafes.warnings, before
// the IR): p[i], &p[i] (one operation, then i), p[lo..hi], slice(p, n), ptr<T>(n), a widening
// ptr<U>(q), a call to an @unsafe function or to a contract p.len >= n given a pointer of unknown
// origin. Sorted by line on x86-64; on aarch64 they come before those of the functions.

@safety(ptr)

@unsafe
fn poke(p: ptr<u64>, i: u64) {
    unsafe { p[i] = 0 }
}

fn take(p: ptr<u32> { p.len >= n }, n: u64) -> u32 {
    unsafe { return p[n - 1] }
}

fn f(p: ptr<u32>, q: ptr<u8>, i: u64, n: u64) -> u64 {
    var a: u32 = p[i]
    var b: ptr<u32> = &p[i + 1]
    var s: slice<u32> = slice(p, n)
    var t: slice<u32> = p[1..n]
    var w: ptr<u64> = ptr<u64>(q)
    var x: ptr<u8> = ptr<u8>(n)
    poke(w, i)
    var c: u32 = take(p, n)
    unsafe { a += p[i + 2] }
    return u64(a) + u64(b[0]) + s.len + t.len + u64(x[0]) + u64(c)
}

fn g(s: slice<u32>, k: u64) -> u32 {
    var c: u32 = take(&s.ptr[k], 1)
    return c
}
