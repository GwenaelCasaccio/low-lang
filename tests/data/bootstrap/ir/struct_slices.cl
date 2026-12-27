// une slice dans une struct (slices._laid_out) : { ptr, len } en mémoire, p[0].path = slice(q, n),
// lue en variable, donnée à un appel, p[0].tk[i], p[0].tk.len ; une struct par valeur dans une autre

struct Pair {
    ptr: ptr<u8>
    len: u64
}

struct Holder {
    a: u64
    src: Pair
}

fn g(p: ptr<Holder>) -> u64 {
    var n: u64 = p[0].src.len
    p[0].src.len = n + 1
    return n + u64(p[0].src.ptr[2])
}

struct Src {
    a: u64
    path: slice<u8>
    tk: slice<u64>
}

fn count(s: slice<u8>) -> u64 {
    return s.len
}

fn f(p: ptr<Src>, q: ptr<u8>, n: u64) -> u64 {
    p[0].path = slice(q, n)
    var tk: slice<u64> = p[0].tk
    var r: u64 = count(p[0].path) + tk.len + p[0].tk.len
    r += p[0].tk[1] + u64(p[0].path.ptr[0])
    p[0].tk = tk[1..]
    return r
}
