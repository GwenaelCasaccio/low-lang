// @copy l[0].fns = v, @copy v = l[0].names, l[i].a = m[j].b : un champ struct tenu par valeur (exprs.struct_of)
struct V {
    ptr: u64
    len: u64
    cap: u64
}

struct L {
    k: u64
    fns: V
    names: V
}

fn put(l: ptr<L>, n: u64) {
    var nf: V
    nf.ptr = n
    nf.len = 1
    nf.cap = 2
    @copy
    l[0].fns = nf
}

fn take(l: ptr<L>) -> u64 {
    var used: V
    @copy
    used = l[0].names
    return used.len + used.cap
}

fn swap_inner(l: ptr<L>, m: ptr<L>, i: u64) {
    @copy
    l[i].names = m[i + 1].fns
}

fn whole(l: ptr<L>, m: ptr<L>) {
    @copy
    l[0] = m[2]
}
