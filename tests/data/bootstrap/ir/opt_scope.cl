// @opt scopes inside a function: before a loop, opt(...) { } on a block, in a branch or an arm,
// the innermost first (a loop scope inside a function scope, two nested loops); an @inline
// function's own @opt copied with its body. sroa(v) of a struct declared outside the scope: its
// fields read at the entry, those written stored at the exit (not after a return); declared inside:
// no entry. A view var q: ptr<S> = &v is v itself. Refused and reported under try: a break leaving
// the scope, v declared inside and used outside, its address kept or v copied whole outside, its
// address given to a call inside, not a struct.

struct S {
    a: u64
    b: u64
    c: u32
}

enum Kind {
    One
    Two
}

fn hold(s: ptr<S>) -> ptr<S> {
    return s
}

fn look(s: ptr<S>) -> u64 {
    return s[0].b
}

fn put(s: ptr<S>, x: u64) {
    s[0].a = x
}

fn add(x: u64, y: u64) -> u64 {
    return x + y
}

@inline
@opt(sroa(v))
fn step(n: u64) -> u64 {
    var v: S
    v.a = n
    v.b = n + 1
    return v.a * v.b
}

fn loop1(n: u64) -> u64 {
    var v: S
    v.a = 0
    v.b = n
    @opt(sroa(v))
    while (v.a < n) {
        v.a += 1
        v.b += v.a
    }
    return v.a + v.b
}

fn block1(n: u64) -> u64 {
    var v: S
    v.a = n
    opt(sroa(v)) {
        v.b = v.a + 1
        v.c = u32(n)
    }
    return v.b + u64(v.c)
}

fn born(n: u64) -> u64 {
    var r: u64 = 0
    opt(sroa(w)) {
        var w: S
        w.a = n
        w.b = n + 2
        r = w.a * w.b
    }
    return r
}

@opt(sroa(v))
fn nested(n: u64) -> u64 {
    var v: S
    var w: S
    v.a = n
    w.a = 1
    w.b = 2
    @opt(sroa(w), inline(add))
    for (var i: u64 = 0; i < n; i += 1) {
        w.b = add(w.b, w.a)
    }
    return v.a + w.b
}

fn inner(n: u64) -> u64 {
    var v: S
    v.a = 0
    v.b = 0
    @opt(sroa(v))
    for (var i: u64 = 0; i < n; i += 1) {
        @opt(try(sroa(v)))
        for (var j: u64 = 0; j < i; j += 1) {
            v.a += j
        }
        v.b += v.a
    }
    return v.b
}

fn leaving(n: u64) -> u64 {
    var v: S
    v.a = 0
    v.b = 0
    while (v.a < n) {
        opt(try(sroa(v))) {
            v.a += 1
            if (v.a > 5) {
                break
            }
        }
        v.b += 1
    }
    return v.a + v.b
}

fn cont(n: u64) -> u64 {
    var v: S
    v.a = 0
    v.b = 0
    for (var i: u64 = 0; i < n; i += 1) {
        opt(sroa(v)) {
            v.a += i
            for (var j: u64 = 0; j < i; j += 1) {
                if (j == 3) {
                    continue
                }
                v.b += 1
            }
        }
    }
    return v.a + v.b
}

fn lent(n: u64) -> u64 {
    var v: S
    v.a = n
    v.b = 1
    var k: u64 = look(&v)
    var q: ptr<S> = &v
    @opt(sroa(v))
    while (v.a > 0) {
        v.a -= 1
        v.b += v.a
    }
    return v.b + k + q[0].a
}

fn held(n: u64) -> u64 {
    var v: S
    v.a = n
    var q: ptr<S> = hold(&v)
    opt(try(sroa(v))) {
        v.b = v.a + 1
    }
    return v.b + q[0].a
}

fn copied(n: u64) -> u64 {
    var v: S
    var w: S
    v.a = n
    v.b = 1
    @copy
    w = v
    opt(try(sroa(v))) {
        v.b = v.a + 1
    }
    return v.b + w.a
}

fn view(n: u64) -> u64 {
    var v: S
    v.a = n
    opt(try(sroa(v))) {
        var q: ptr<S> = &v
        q[0].b = q[0].a + 1
        v.a = look(q)
    }
    opt(sroa(v)) {
        var q2: ptr<S> = &v
        q2[0].b = q2[0].a + 1
        v.a = q2[0].b
    }
    return v.a
}

fn ends(n: u64) -> u64 {
    var v: S
    v.a = n
    v.b = 3
    opt(sroa(v)) {
        v.b += v.a
        return v.b
    }
}

fn outside(n: u64) -> u64 {
    var r: u64 = 0
    opt(try(sroa(w))) {
        var w: S
        w.a = n
        r = w.a
    }
    w.a = 2
    return r + w.a
}

fn branch(n: u64) -> u64 {
    var v: S
    v.a = n
    v.b = 0
    if (n > 3) {
        opt(sroa(v)) {
            v.b = v.a * 2
        }
    } else {
        v.b = 1
    }
    return v.b
}

fn armed(n: u64, k: Kind) -> u64 {
    var v: S
    v.a = n
    v.b = 0
    match (k) {
        Kind.One => {
            opt(sroa(v)) {
                v.b = v.a + 1
            }
        }
        Kind.Two => {
            v.b = 2
        }
        else => {
            v.b = 4
        }
    }
    put(&v, 3)
    return v.a + v.b
}

fn twice(n: u64) -> u64 {
    var v: S
    v.a = n
    v.b = 0
    opt(sroa(v)) {
        v.b = v.a
    }
    opt(sroa(v)) {
        var t: u64 = v.b + 1
        v.a = t
    }
    opt(sroa(v)) {
        n += 1
    }
    return v.a + n
}

fn notstruct(n: u64) -> u64 {
    var x: u64 = n
    opt(try(sroa(x)), try(sroa(nope))) {
        x += 1
    }
    return x
}

fn copies(n: u64) -> u64 {
    var x: u64 = step(n)
    var y: u64 = step(x)
    return x + y
}
