// un bool dans un calcul par sa conversion (u64(c), i32(d), u8(c) : son octet 0 ou 1, étendu comme un
// u8), edge += u64(c) de std.sort ; une chaîne p[i].next[j] lue dans une fonction qui a des bool.

struct Node {
    key: u64
    next: ptr<Node>
}

fn below(x: u64, y: u64) -> bool {
    return x < y
}

fn walk(p: ptr<Node>, i: u64, k: u64) -> u64 {
    var hit: bool = p[i].next[0].key == k
    var n: u64 = p[i].next[1].key + u64(hit)
    return n
}

fn main(a: ptr<u64>, n: u64, k: i32) -> u64 {
    var edge: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var c: bool = below(a[i], n)
        edge += u64(c)
        var d: bool = a[i] > 3
        var m: u64 = (n - edge) & (0 - u64(d))
        edge = edge + m + u64(c) * 2
        var w: i32 = i32(d) + k
        edge += u64(w)
        var s: u8 = u8(c)
        edge += u64(s) + u64(u16(d))
    }
    return edge
}
