// overflow(wrap) { ... } next to struct variables: structvars turns `var s: Pair` into a one-element
// array around the block's markers, and fields.promote treats OverflowMode as a plain statement
// (one of its _LEAVES), so s.lo and s.hi still move to registers inside the loop.

struct Pair {
    lo: u64
    hi: u64
}

fn mix(n: u64, seed: u64) -> u64 {
    var s: Pair
    s.lo = seed
    s.hi = seed ^ 5
    for (var i: u64 = 0; i < n; i += 1) {
        overflow(wrap) { s.lo = s.lo * 6364136223846793005 + 1442695040888963407 }
        s.hi = s.hi + (s.lo >> 60)
    }
    return s.lo + s.hi
}

fn negate(x: u64) -> u64 {
    var s: Pair
    s.lo = x
    s.hi = 0
    overflow(wrap) { s.hi = 0 - s.lo }
    return s.hi
}

test "wrapping inside struct fields" {
    assert(negate(1) == 18446744073709551615)
    assert(mix(0, 3) == 9)
}
