// next(&g): a generator resumed by next becomes a state machine (generators._machine). X.frame
// holds what crosses a yield (sorted by size, parameters first) and the state; X__next jumps by
// the state (a goto table), returns Option.Some(v) at each yield and Option.None at the end. The
// caller creates the frame field by field; a frame passed as ptr<X.frame> is resumed through it.

import std.option

gen fn evens(a: ptr<u64>, n: u64, small: u32) -> u64 {
    var i: u64 = 0
    var seen: u16 = 0
    while (i < n) {
        if ((a[i] & 1) == 0) {
            seen += 1
            yield a[i] + u64(small)
        }
        i += 1
    }
    yield u64(seen)
}

fn drain(f: ptr<evens.frame>) -> u64 {
    var s: u64 = 0
    var r: Option<u64> = next(f)
    while (r.tag == Option.Some) {
        s = s + r.Some
        r = next(f)
    }
    return s
}

fn first_two(a: ptr<u64>, n: u64) -> u64 {
    var g: evens.frame = evens(a, n, 1)
    var x: Option<u64> = next(&g)
    var y: Option<u64> = next(&g)
    var s: u64 = 0
    if (x.tag == Option.Some) {
        s = x.Some
    }
    if (y.tag == Option.Some) {
        s = s * 1000 + y.Some
    }
    g = evens(a, n, 0)
    return s + drain(&g)
}

global A: [u64; 5] = [2, 3, 4, 7, 8]

test "a generator resumed by next" {
    assert(first_two(A, 5) == 3005 + 17)
}
