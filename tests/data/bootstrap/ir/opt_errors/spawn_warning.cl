// l'avertissement de stacks.check après tous les autres, même triés par ligne (sema._x86)

import std.thread

struct S {
    a: u64
}

@opt(sroa(p))
fn work(p: ptr<u64>, n: u64) {
    p[0] = n
}

fn f(p: ptr<u64>, a: i64, n: u64) -> u64 {
    scope {
        spawn(stack = 65536) work(p, 3)
    }
    if (a < n) {
        return 1
    }
    return 0
}

@opt(cse, frob(x))
fn g(n: u64) -> u64 {
    return n + 1
}
