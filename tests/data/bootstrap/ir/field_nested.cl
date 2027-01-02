struct In_pnest {
    x: u64
    y: u64
}

struct Out_pnest {
    i: In_pnest
    k: u64
}

fn f_pnest(n: u64) -> u64 {
    var v: Out_pnest
    v.i.x = n
    v.i.y = 3
    v.k = 2
    var t: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        t += v.i.x + v.k
        v.i.y += t
    }
    return t + v.i.y
}

struct A_pdeep {
    x: u64
    p: ptr<u64>
}

struct B_pdeep {
    a: A_pdeep
    w: u32
    z: f64
}

struct C_pdeep {
    b: B_pdeep
    c: A_pdeep
    n: u64
}

fn f_pdeep(q: ptr<u64>, n: u64) -> f64 {
    var v: C_pdeep
    v.b.a.x = n
    v.b.a.p = q
    v.b.z = 1.5
    v.c.x = 3
    v.n = 7
    var t: f64 = 0.0
    var u: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        u += v.b.a.x + v.c.x + v.b.a.p[j]
        t = t + v.b.z
        v.n += u
    }
    return t + f64(v.n)
}

struct Buf_pslice {
    s: slice<u8>
    k: u64
}

fn f_pslice(p: ptr<u8>, n: u64) -> u64 {
    var v: Buf_pslice
    v.s = p[0..n]
    v.k = 2
    var t: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        t += v.s.len + v.k
    }
    return t
}

union Val_punion {
    i: u64
    f: f64
    none
}

union Link_punion {
    to: ptr<u64>
    none
}

struct Box_punion {
    v: Val_punion
    l: Link_punion
    k: u64
}

fn f_punion(q: ptr<u64>, n: u64) -> u64 {
    var b: Box_punion
    b.v.tag = Val_punion.i
    b.v.i = n
    b.l.to = q
    b.k = 2
    var t: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        t += b.k
        match (b.v.tag) {
            Val_punion.i => { t += b.v.i }
            Val_punion.f => { t += 3 }
            Val_punion.none => { t += 1 }
        }
    }
    return t
}

fn g_punion(q: ptr<u64>, n: u64) -> u64 {
    var b: Box_punion
    b.l.to = q
    b.k = 2
    var t: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        t += b.k + b.l.to[j]
    }
    return t
}

fn h_punion(n: u64) -> u64 {
    var b: Box_punion
    b.v.tag = Val_punion.i
    b.v.i = n
    b.k = 2
    var t: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        t += b.k + b.v.i
        if (b.v.tag == Val_punion.i) {
            t += 1
        }
    }
    return t
}

struct In_snest {
    x: u64
    y: u64
}

struct Out_snest {
    i: In_snest
    k: u64
}

fn f_snest(n: u64) -> u64 {
    var v: Out_snest
    v.i.x = n
    v.k = 2
    var t: u64 = 0
    @opt(try(sroa(v)))
    for (var j: u64 = 0; j < n; j += 1) {
        t += v.i.x + v.k
    }
    return t
}

struct A_sdeep {
    x: u64
    p: ptr<u64>
}

struct B_sdeep {
    a: A_sdeep
    z: u64
}

fn f_sdeep(q: ptr<u64>, n: u64) -> u64 {
    var v: B_sdeep
    v.a.x = n
    v.a.p = q
    v.z = 1
    var u: u64 = 0
    @opt(try(sroa(v)))
    for (var j: u64 = 0; j < n; j += 1) {
        u += v.a.x + v.a.p[j] + v.z
        v.z += 1
    }
    return u + v.z
}
