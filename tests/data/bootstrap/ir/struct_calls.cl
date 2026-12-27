struct V2 {
    x: i64
    y: i64
}

fn dot(a: V2, b: V2) -> i64 {
    return a.x * b.x + a.y * b.y
}

fn mid(a: V2, b: V2) -> V2 {
    var m: V2
    m.x = a.x + b.x
    m.y = a.y - b.y
    return m
}

fn bump(a: V2, k: i64) -> i64 {
    a.x = a.x + k
    return a.x + a.y
}

fn use(p: ptr<V2>, k: i64) -> i64 {
    var u: V2
    u.x = k
    u.y = 3
    var w: V2 = mid(u, p[1])
    u = mid(u, w)
    mid(w, u)
    @copy
    p[2] = mid(w, p[0])
    return dot(u, w) + bump(w, k) + dot(p[0], p[1])
}
