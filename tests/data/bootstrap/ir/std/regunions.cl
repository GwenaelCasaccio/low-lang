// Option, Result, une union à soi en registres (regunions.py) : r.tag et r.i (u64 si les variantes
// diffèrent), rendues par plusieurs résultats (u8, porteur), données en deux paramètres ; return f(x)
// reçu dans un temporaire try1, return tail f(x) un saut ; r.X = v, r.X += v, r = s champ par champ

import std.option

union V {
    a: u64
    b: u32
    none
}

fn find(p: ptr<u64>, n: u64, x: u64) -> Option<u64> {
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i] == x) {
            return Option.Some(i)
        }
    }
    return Option.None
}

fn again(p: ptr<u64>, n: u64) -> Option<u64> {
    if (n > 8) {
        return find(p, n, 8)
    }
    return tail find(p, n, n)
}

fn parse(x: u64, y: u64) -> Result<u32, u8> {
    if (x > 7) {
        return Result.Err(u8(y))
    }
    return Result.Ok(u32(x ^ y))
}

fn pick(x: u64) -> V {
    if (x > 100) {
        return V.none
    }
    if (x > 7) {
        return V.b(u32(x))
    }
    return V.a(x + 1)
}

fn weigh(z: u64, o: Result<u32, u8>) -> u64 {
    if (o.tag == Result.Err) {
        return u64(o.Err) + z
    }
    return u64(o.Ok) + z
}

fn use(p: ptr<u64>, n: u64, x: u64) -> u64 {
    var acc: u64 = 0
    var r: Option<u64> = again(p, n)
    if (r.tag == Option.Some) {
        acc = r.Some
    }
    r.Some += 3
    var s: Option<u64> = r
    s = Option.Some(x)
    var q: Result<u32, u8> = parse(x, acc)
    acc = acc + weigh(n, q)
    q.Ok = u32(acc)
    var v: V = pick(acc)
    if (v.tag == V.b) {
        acc = acc + u64(v.b)
    }
    return acc + s.Some + u64(q.tag)
}
