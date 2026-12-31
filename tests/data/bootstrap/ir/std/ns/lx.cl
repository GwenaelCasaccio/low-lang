import base

global COUNT: u64 = 0
const K = 3

struct Pt {
    x: u64
    y: u64
}

fn number(x: u64) -> u64 {
    COUNT += 1
    return twice(x) + K + bump(x)
}

fn twice(x: u64) -> u64 {
    var COUNT: u64 = x
    return COUNT * 2
}

fn sum(p: ptr<Pt>) -> u64 {
    return p[0].x + p[0].y + COUNT
}

test "lx" {
    assert(twice(2) == 4)
}
