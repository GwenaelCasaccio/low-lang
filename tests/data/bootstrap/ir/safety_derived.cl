// Under @safety(ptr), a call to g(p: ptr<T> { p.len >= n }) is not raw when its argument comes
// from a slice (unsafes._Raw.derived): t.ptr, &t[k] with k a pure expression, &p[k] with p of
// known origin (a contracted parameter that is never written). No warning, nothing in unsafe.

@safety(ptr)

fn equal(a: ptr<u8> { a.len >= n }, b: ptr<u8> { b.len >= n }, n: u64) -> bool {
    for (var i: u64 = 0; i < n; i += 1) {
        if (a[i] != b[i]) {
            return 0
        }
    }
    return 1
}

fn starts(s: slice<u8>, prefix: slice<u8>) -> bool {
    if (prefix.len > s.len || prefix.len == 0) {
        return prefix.len == 0
    }
    return equal(s.ptr, prefix.ptr, prefix.len)
}

fn at(s: slice<u8>, k: u64, w: slice<u8>) -> bool {
    if (k + w.len > s.len || w.len == 0) {
        return 0
    }
    return equal(&s[k], &w[0], w.len)
}

fn inner(p: ptr<u8> { p.len >= n }, q: ptr<u8> { q.len >= n }, n: u64) -> bool {
    return equal(&p[0], q, n)
}

test "derived arguments" {
    var s: slice<u8> = "abcdef"
    var w: slice<u8> = "cd"
    assert(starts(s, "abc"))
    assert(at(s, 2, w))
    assert(inner(s.ptr, s.ptr, 3))
}
