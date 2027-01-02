// @opt(licm) and @opt(cse) past a store to another base (alias.may_alias: two objects, a local
// array and a parameter, noalias between parameters) or a call (effects.function_effects: pure,
// what it calls included; recursion, an extern, a global written, a store through a callee).

struct P {
    x: u64
    y: u64
}

global T: [u64; 16]
global C: u64 = 0

extern fn ext(x: u64) -> u64

fn sq(x: u64) -> u64 {
    return x * x
}

fn twice(x: u64) -> u64 {
    return sq(x) + sq(x)
}

fn bump(x: u64) -> u64 {
    C = C + x
    return x
}

fn poke(p: ptr<u64>, x: u64) -> u64 {
    p[0] = x
    return x
}

fn two(a: ptr<u64>, b: ptr<u64>, n: u64, k: u64) -> u64 {
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = b[k] * 3
    }
    return a[0]
}

fn two_noalias(a: ptr<u64> noalias, b: ptr<u64>, n: u64, k: u64) -> u64 {
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = b[k] * 3
    }
    return a[0]
}

fn local_array(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var a: [u64; 8]
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = b[k] * 3
        t += a[i] + T[k + 2] * 5
    }
    return t
}

fn to_global(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < 8; i += 1) {
        T[i] = b[k] * 3
        t += T[i]
    }
    return t
}

fn types(a: ptr<u32>, b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = u32(i)
        t += b[k] * 3
    }
    return t
}

fn calls(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += twice(i) + b[k] * 3
    }
    return t
}

fn calls_impure(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += bump(i) + b[k] * 3
    }
    return t
}

fn calls_store(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += poke(b, i) + b[k] * 3
    }
    return t
}

fn calls_extern(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += ext(i) + b[k] * 3
    }
    return t
}

fn struct_ptr(s: ptr<P>, b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    opt(try(cse)) {
        t = b[k] * 2 + s[0].x
        s[0].y = t
        t += b[k] * 2
    }
    return t
}

fn pointer_var(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var q: ptr<u64> = b
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        q[i] = i
        t += b[k] * 3
    }
    return t
}

fn fact(x: u64) -> u64 {
    if (x < 2) {
        return 1
    }
    return x * fact(x - 1)
}

fn chain(x: u64) -> u64 {
    return bump(x) + sq(x)
}

fn rec(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += fact(i) + b[k] * 3
    }
    return t
}

fn chained(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += chain(i) + b[k] * 3
    }
    return t
}

@data(b = T)
fn data(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < 8; i += 1) {
        T[i] = i
        t += b[k] * 3
    }
    return t
}

fn mem(p: ptr<u64>, q: ptr<P>, i: u64) -> u64 {
    var r: u64 = 0
    opt(try(cse)) {
        r = p[i + 1] * 2 + q[0].x
        p[0] = r
        r += p[i + 1] * 2 + q[0].x
    }
    return r
}


fn inner(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    unsafe {
        var a: [u64; 8]
        @opt(try(licm))
        for (var i: u64 = 0; i < 8; i += 1) {
            a[i] = b[k] * 3
            t += a[i]
        }
    }
    return t
}

fn later(b: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < 8; i += 1) {
        b[i] = b[k] * 3
        t += b[i]
    }
    if (n > 3) {
        var q: ptr<u64> = b
        t += q[0]
    }
    return t
}
