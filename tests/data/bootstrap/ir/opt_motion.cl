// @opt(licm) and @opt(cse) (optmotion.py): what a loop computes the same way at each turn, before it
// (inner loops first, then the variables they left moved again, a read kept where a store of the
// same base may reach it, not after a break for a read, not an arithmetic that overflow(check)
// tests, a narrow sum left in its type, c + a * b left for its single rounding); what a block
// computes twice, once (the largest first, in a branch or an arm, until a loop or an assignment
// changes it). Refused and reported under try: no loop, nothing to move or share, an argument.

global G: [u64; 8]

fn deep(n: u64, k: u64, m: u64) -> u64 {
    var t: u64 = 0
    @opt(licm)
    for (var i: u64 = 0; i < n; i += 1) {
        for (var j: u64 = 0; j < n; j += 1) {
            for (var l: u64 = 0; l < n; l += 1) {
                t += (k * m + 1) * j + k * m * 5 + G[3] * i
            }
        }
    }
    return t
}

fn taken(n: u64, k: u64) -> u64 {
    var t: u64 = 0
    var q: ptr<u64> = &k
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += k * 3 + q[0]
    }
    return t
}

fn checked(n: u64, k: u64) -> u64 {
    var t: u64 = 0
    overflow(check) {
        @opt(try(licm))
        for (var i: u64 = 0; i < n; i += 1) {
            t += k * 3 + (k & 7)
        }
    }
    return t
}

fn arms(a: u64, b: u64, c: u64) -> u64 {
    var x: u64 = 0
    opt(cse) {
        match (c) {
            1 => {
                x = a * b + 1
                x += a * b + 1
            }
            else => {
                x = (a ^ b) + (a ^ b)
            }
        }
        while (x < 10) {
            x += a * b
        }
        x += a * b * (a * b)
    }
    return x
}

fn convs(a: u32, n: u64) -> u64 {
    var t: u64 = 0
    @opt(licm)
    for (var i: u64 = 0; i < n; i += 1) {
        t += u64(a) * 2 + u64(a & 7)
    }
    return t
}

struct P {
    x: u64
    y: u64
}

fn nest(a: ptr<u64>, n: u64, k: u64, m: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        for (var j: u64 = 0; j < n; j += 1) {
            t += a[j] + (k * m) * i + (i << 2)
        }
    }
    return t
}

fn stores(a: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        a[2] = i
        t += a[1] * k + a[2]
    }
    return t
}

fn fields(s: ptr<P>, n: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        s[0].x = i
        t += s[0].y * 3 + s[0].x
    }
    return t
}

fn leave(a: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        if (t > 100) {
            break
        }
        t += a[k] + k * 7
    }
    return t
}

fn narrow(n: u64, k: u32, m: u32) -> u64 {
    var t: u64 = 0
    var w: u32 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += 1
        w += k * m
    }
    return t + u64(w)
}

fn floats(a: ptr<f64>, n: u64, x: f64, y: f64) -> f64 {
    var t: f64 = 0.0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        t += x * y
        a[i] = t + x * y * 2.0
    }
    return t
}

fn conds(n: u64, k: u64, m: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n && i < k * m; i += 1) {
        if (i > k + m) {
            t += 1
        }
    }
    return t
}

fn redo(a: u64, b: u64, c: u64) -> u64 {
    var x: u64 = 0
    var y: u64 = 0
    var z: u64 = 0
    opt(try(cse)) {
        x = a * b + c * (a * b)
        y = (a * b) << 2
        if (c > 3) {
            z = a + c
            y += a + c
        }
        a += 1
        z += a * b
        x += a * b
    }
    return x + y + z
}

@opt(try(licm), try(cse))
fn none(a: ptr<u64>, n: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        t += a[i] * i
    }
    return t
}

@opt(try(licm(x)), try(cse))
fn args(a: u64, b: u64) -> u64 {
    var t: u64 = a * b
    var u: u64 = a * b
    return t + u
}

fn sum(p: ptr<u64>, n: u64, k: u64, m: u64) -> u64 {
    var t: u64 = 0
    @opt(licm)
    for (var i: u64 = 0; i < n; i += 1) {
        t += p[i] * (k * m + 3)
        t += u64(u32(k)) + m
    }
    return t
}

fn twice(a: u64, b: u64) -> u64 {
    var x: u64 = 0
    var y: u64 = 0
    opt(cse) {
        x = (a * b + 1) * 2
        y = (a * b + 1) * 3
    }
    return x + y
}

@opt(try(licm), try(cse))
fn nothing(a: u64) -> u64 {
    return a + 1
}

// an outer loop: t is written by the inner loop after the first statement of the body
@opt(try(licm))
fn outer(n: u32, k: u32) -> u32 {
    var t: u32 = 1
    var i: u32 = 0
    var j: u32 = 0
    while (j < 3) {
        i = 0
        while (i <= 11) {
            if ((t & 3) == 1) {
                t ^= i * 24
            }
            t ^= j * 5
            i += 3
        }
        j += 1
    }
    return t
}
