// views.globals_at sur des chaînes : var t: ptr<u8> = "abc" lue seulement à des indices constants
// devient u8@&.Lstr0[k], lue à [rip + .Lstr0 + k] (x86-64), où qu'elle soit déclarée (un if, une
// boucle), et disparaît si rien ne la lit ; gardée si l'indice varie, si elle est passée ou récrite.
// Des chaînes dans une fonction qui a un comptime N = v et une closure (comptime._literals).

fn peek(p: ptr<u8>) -> u64 {
    return u64(p[0])
}

fn apply(comptime f: fn(u64) -> u64, x: u64) -> u64 {
    return f(x)
}

fn views(q: ptr<u8>, n: u64) -> u64 {
    var unused: ptr<u8> = "never read"
    var t: ptr<u8> = "abc"
    var s: u64 = u64(q[1]) + u64(t[1]) + u64(t[2])
    if (n > 3) {
        var w: ptr<u8> = "de"
        s += u64(w[1])
    }
    for (var i: u64 = 0; i < n; i += 1) {
        var h: ptr<u8> = "hello"
        s += u64(h[0]) + i
    }
    var v: ptr<u8> = "xyz"
    s += u64(v[n & 1])
    var p: ptr<u8> = "abc"
    s += peek(p)
    var r: ptr<u8> = "q"
    r = "de"
    s += u64(r[0])
    return s
}

fn closures(q: ptr<u8>, n: u64) -> u64 {
    comptime K = 3
    var t: ptr<u8> = "abc"
    var k: u64 = 2
    var s: u64 = u64(q[1]) * K
    var r: u64 = apply(|x| [k] x * k, s)
    return r + u64(t[1])
}
