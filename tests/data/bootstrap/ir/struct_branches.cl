struct V {
    data: ptr<u64>
    len: u64
    cap: u64
}

fn grow(v: ptr<V>, x: u64) {
    v[0].cap = v[0].cap + x
}

fn fill(d: ptr<u64>, n: u64) -> u64 {
    var v: V
    v.data = d
    v.len = 0
    v.cap = 4
    for (var i: u64 = 0; i < n; i += 1) {
        @branch(taken = 10%)
        if (v.len == v.cap) {
            grow(&v, i)
        } else {
            v.data[v.len] = i
            v.len += 1
        }
        match (i & 3) {
            0 => { v.cap = v.cap + 1 }
            1, 2 => { v.len = v.len ^ 1 }
            else => { v.len = v.len + 0 }
        }
    }
    return v.len + v.cap
}
