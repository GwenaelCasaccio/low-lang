// Calls through function addresses: a fn(...) parameter, a local fn(...) variable read from a
// ptr<fn(...)> table, the address kept in its register or moved to r11 (x86-64), blr (aarch64),
// float arguments, calls in conditions and expressions, many calls, a parameter hiding a function.

fn add(a: u64, b: u64) -> u64 {
    return a + b
}

fn mul(a: u64, b: u64) -> u64 {
    return a * b
}

fn seven() -> u64 {
    return 7
}

fn fold(op: fn(u64,u64)->u64, p: ptr<u64>, n: u64) -> u64 {
    var acc: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        acc = op(acc, p[i])
    }
    return acc
}

fn pick(ops: ptr<fn(u64,u64)->u64>, k: u64, a: u64, b: u64) -> u64 {
    var g: fn(u64,u64)->u64 = ops[k]
    var r: u64 = g(a, b)
    return r + g(b, a)
}

fn third(x: u64, y: u64, h: fn() -> u64) -> u64 {
    var z: u64 = h()
    return x + y + z
}

fn add2(add: fn(u64,u64)->u64, x: u64) -> u64 {
    return add(x, x)
}

fn use(p: ptr<u64>, n: u64) -> u64 {
    return fold(&add, p, n) + fold(&mul, p, n) + third(1, 2, &seven) + add2(&mul, 3)
}

fn half(x: f64) -> f64 {
    return x * 0.5
}

fn inc(x: u64) -> u64 {
    return x + 1
}

fn put(x: u64) {
    return
}

fn fl(h: fn(f64)->f64, x: f64) -> f64 {
    return h(x) + h(x + 1.0)
}

fn expr(h: fn(u64)->u64, a: u64, b: u64) -> u64 {
    if (h(a) > b) {
        return h(b) * 2 + a
    }
    return 0
}

fn many(h: fn(u64)->u64, a: u64, b: u64, c: u64, d: u64, e: u64) -> u64 {
    var x1: u64 = h(a)
    var x2: u64 = h(b)
    var x3: u64 = h(c)
    var x4: u64 = h(d)
    var x5: u64 = h(e)
    var x6: u64 = h(x1)
    var x7: u64 = h(x2)
    var x8: u64 = h(x3)
    var x9: u64 = h(x4)
    var x10: u64 = h(x5)
    var x11: u64 = h(x6)
    return x1 + x2 + x3 + x4 + x5 + x6 + x7 + x8 + x9 + x10 + x11 + a + b + c + d + e
}

fn side(h: fn(u64), p: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        h(p[i])
    }
}

fn store(h: fn(u64)->u64, p: ptr<u64>, i: u64) {
    p[i] = h(i)
}

fn self_pass(h: fn(u64)->u64, x: u64) -> u64 {
    return h(h(x))
}

fn use_more(p: ptr<u64>) -> u64 {
    side(&put, p, 4)
    store(&inc, p, 1)
    return expr(&inc, 1, 2) + many(&inc, 1, 2, 3, 4, 5) + u64(fl(&half, 2.0)) + self_pass(&inc, 3)
}
