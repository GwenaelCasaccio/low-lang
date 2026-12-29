// A match statement in a function whose Option result regunions returns in registers (tag, value):
// its value and each arm's body are rewritten like any other statement; a match on r.tag (a
// possible niche) stays refused.

import std.option

fn classify(x: u64) -> Option<u64> {
    var k: u64 = 0
    match (x & 3) {
        0 => { k = 10 }
        1, 2 => { k = x + 1 }
        else => {
            return Option.None
        }
    }
    return Option.Some(k)
}

fn total(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var r: Option<u64> = classify(i)
        if (r.tag == Option.Some) {
            s += r.Some
        }
    }
    return s
}

test "match in an Option function" {
    assert(total(4) == 15)
}
