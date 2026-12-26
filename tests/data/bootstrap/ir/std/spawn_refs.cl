import std.thread

// &c[0] passé à trois spawn : c lu par chacun (exprs._names : Ref), son poids devant celui de n

fn bump(m: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        c[0] += 1
    }
}

fn three(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    c[0] = 0
    scope {
        spawn(stack = 16384) bump(m, c, n)
        spawn(stack = 16384) bump(m, &c[0], n)
        spawn(stack = 16384) bump(m, &c[0], n)
    }
}
