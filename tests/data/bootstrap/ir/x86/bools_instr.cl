// A bool function may hold written instructions (none of their operands names a bool), and two
// bools compare with == or != like two u8: std.utf8's _utf8_blocks and _check_valid.

fn any_set(p: ptr<u64>, n: u64) -> bool {
    var i: u64 = 0
    while (i < n) {
        var m: u64 = p[i]
        var t: u64
        popcnt t, m
        if (t != 0) {
            return 1
        }
        i += 1
    }
    return 0
}

fn same(p: ptr<u64>, q: ptr<u64>, n: u64) -> u64 {
    var a: bool = any_set(p, n)
    var b: bool = any_set(q, n)
    var bad: u64 = 0
    if (a != b) {
        bad += 1
    }
    if (b == a) {
        bad += 2
    }
    return bad
}

global Z: [u64; 2] = [0, 0]
global W: [u64; 2] = [0, 4]

test "written instructions in a bool function" {
    assert(same(Z, W, 2) == 1)
    assert(same(W, W, 2) == 2)
}
