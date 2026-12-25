import std.io

global g0: u64 = 1

enum Color {
    Red
    Green = 4
}

enum Small: u8 { A, B = 3, C }

union U {
    a: u64
    b: u32
    none
}

union V { x: u64, y }

const K = 5

struct S {
    v: u64
}

fn g(n: u64) {
}

fn f(s: slice<u8>, c: Color, p: ptr<u64>) -> u64 {
    var t: u64 = 0
    for x in s {
        t += u64(x)
    }
    for &y in s {
        y = 1
    }
    for (i, x) in enumerate(s) {
        t += i
    }
    for i in 0..t {
        t -= 1
    }
    do {
        t += 1
    } while (t < 10)
    defer g(t)
    defer g(t)?
    defer m.h(t)
    defer inline g(t)
    inline g(t)
    noinline g(t)
    t = inline g(t) + noinline m.h(1)
    defer {
        g(1)
        g(2)
    }
    unsafe {
        t += p[0]
    }
    match (c) {
        Color.Red => {
            return 1
        }
        Color.Green, Color.Red => {
            t = 2
        }
        else => {
            return 2
        }
    }
    match (t) {
        0 => {
            t = 1
        }
        1, 2 => {
            t = 3
        }
    }
    unsafe {
        t = 4
    }
    return t
}

test "a test" {
    var s: [u8; 4]
    assert(f(s[..], Color.Red, &g0) == 1)
    assert(K)
}
