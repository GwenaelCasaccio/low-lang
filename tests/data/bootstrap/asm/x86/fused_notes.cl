// The notes at the top of a function (ir.fused, ir.borrows): each generator fused into a loop (its
// body copied once per yield), in the order the loops are fused (inner loops first), and the mut
// parameters (noalias, deduced from the exclusive borrow).
gen fn upto(n: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        yield i
    }
}

gen fn twice(a: u64, b: u64) -> u64 {
    yield a
    yield b
}

fn sum(p: mut ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (x in upto(n)) {
        for (y in twice(x, 2)) {
            s += y
        }
    }
    p[0] = s
    return s
}
