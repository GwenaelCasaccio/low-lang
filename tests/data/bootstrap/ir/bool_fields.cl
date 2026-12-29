// bool struct fields: one byte, 0 or 1. Read by if, while, !, == 0, u64(), passed to a bool
// parameter, returned; written from 0, 1, a bool, a comparison (setcc, cset) or a bool call. A
// function that names one is checked like a function with bool variables.

struct S {
    x: u64
    ok: bool
    done: bool
}

fn pick(a: u64) -> bool {
    return a > 2
}

fn take(c: bool, v: u64) -> u64 {
    if (c) {
        return v
    }
    return 0
}

fn f(p: ptr<S>, n: u64) -> u64 {
    var r: u64 = 0
    p[0].ok = n > 3
    p[1].done = pick(n)
    if (!p[0].ok) {
        r += 1
    }
    while (p[1].done && r < 9) {
        r += 2
        p[1].done = r < 5
    }
    r += u64(p[0].done) + take(p[1].ok, n)
    var s: S
    s.ok = 1
    s.done = p[0].ok
    if (s.ok == 0) {
        return r
    }
    return r + u64(s.done)
}

fn g(p: ptr<S>) -> bool {
    return p[0].ok
}
