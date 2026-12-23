// Raw pointer operations, written in unsafe (#696, step 1).
//
// A ptr<T> carries no length: bounds(check), the refinements and index<lo..hi> see only slices.
// Three operations reach memory the compiler knows nothing about: `p[i]` on a ptr<T> (p[0], the
// value p points to, is not counted), `&p[k]`, and `ptr<T>(e)` from a number (ptr<T>(0) is not
// counted). They are allowed everywhere, and listed by `cpu-lang check` with their lines: the
// surface to audit.
//
// `@safety(ptr)` at the top of a file makes each one outside `unsafe { ... }` or an `@unsafe fn`
// a warning: opt-in for now, the time for the std to move its own into unsafe blocks, a file at
// a time. `unsafe` changes nothing in the code: the block is a plain block.
//
// A pointer taken from a slice keeps its origin (#696, step 2): with `var p: ptr<T> = &a[k]` (or
// `a.ptr`), p, a and k never written again, `p[i]` is `a[k + i]` and `slice(p, n)` is
// `a[k..k + n]`. They are not raw: under bounds(check) they are proven or tested on a, as its own
// accesses. `slice(p, n)` and `p[lo..hi]` on a pointer of unknown origin are raw.
//
// `@unsafe` is catching: a call to an @unsafe fn is raw too, so its caller writes it in unsafe.
// `@trusted("why")` admits a function's raw operations for a reason `cpu-lang check` shows: its
// callers need nothing. The last resort, when neither a slice nor a proof will do.

@safety(ptr)

// a ptr<u64> and its length, as C passes them: p[i] is written in unsafe, said on purpose
fn total(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        unsafe {
            s += p[i]
        }
    }
    return s
}

// the same through a slice: the length travels with the address, nothing to mark
fn total_slice(a: slice<u64>) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < a.len; i += 1) {
        s += a[i]
    }
    return s
}

// the address of the k-th element, k unchecked: the whole function is unsafe
@unsafe
fn at(p: ptr<u64>, k: u64) -> ptr<u64> {
    return &p[k]
}

// p[0]: the value p points to, as safe as p itself
fn first(p: ptr<u64>) -> u64 {
    return p[0]
}

// p comes from a: p[i] is a[k + i], tested against a.len under bounds(check), not raw
@bounds(check)
fn from(a: slice<u64>, k: u64, i: u64) -> u64 {
    var p: ptr<u64> = &a[k]
    return p[i]
}

// a call to at, @unsafe, is raw: written in unsafe
fn sixth(p: ptr<u64>) -> u64 {
    var q: ptr<u64> = p
    unsafe {
        q = at(p, 5)
    }
    return first(q)
}

// the length comes from the caller and cannot be checked here: trusted, for a reason
@trusted("n est le nombre d'éléments de p, donné par l'appelant")
fn largest(p: ptr<u64>, n: u64) -> u64 {
    var m: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i] > m) {
            m = p[i]
        }
    }
    return m
}

test "unsafe : la même chose qu'un bloc" {
    var a: [u64; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = i + 1
    }
    assert(total(&a[0], 8) == 36)
    assert(total_slice(a[..]) == 36)
    assert(first(at(&a[0], 5)) == 6)
    assert(from(a[..], 2, 3) == 6)
    assert(sixth(&a[0]) == 6)
    assert(largest(&a[0], 8) == 8)
}
