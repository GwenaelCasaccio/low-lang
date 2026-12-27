// &s[t[i]] : l'indice lu en mémoire calculé d'abord (conditions.calls, Ref) ; une vue d'un tableau
// global repliée par views.fold puis par views.globals_at (dans cet ordre, sema.lower_function)

global tab: [u64; 16]

fn pick(s: ptr<u8>, t: ptr<u64>, i: u64) -> u64 {
    var x: u64 = u64(s[t[i + 1]])
    var q: ptr<u8> = &s[t[i]]
    q = &s[t[i + 2]]
    return x + u64(q)
}

fn token(src: slice<u8>, tk: slice<u64>, i: u64) -> u64 {
    var tok: slice<u8> = src[tk[i + 1]..tk[i + 2]]
    var n: u64 = 0
    for (var j: u64 = 0; j < tok.len; j += 1) {
        n += u64(tok[j])
    }
    return n
}

fn second(r: u64) -> u64 {
    var q: ptr<u64> = &tab[1]
    var unused: ptr<u64> = &tab[0]
    return r + q[0] + q[2]
}

fn rest(k: u64) -> u64 {
    var b: slice<u64> = tab[2..]
    return b.len + b[k]
}

// &p[0].nodes : une struct tenue par valeur dans une autre, son adresse seule
struct Run {
    data: ptr<u64>
    len: u64
}

struct Holder {
    tag: u64
    nodes: Run
}

fn node_at(h: ptr<Holder>, id: u64) -> u64 {
    var r: ptr<Run> = &h[0].nodes
    var d: ptr<u64> = r[0].data
    return d[id]
}
