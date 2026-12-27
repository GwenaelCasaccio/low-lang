// le texte d'un return nomme kt_ptr (sema._focus : exprs._names descend dans Ref)
global BUF: [u8; 64]

fn text_of(p: ptr<u64>, k: u64) -> slice<u8> {
    return slice(&BUF[k], p[k])
}

fn word_ref(p: ptr<u64>, s: slice<u8>) -> u64 {
    return s.len + p[0]
}

fn elem(p: ptr<u64>, kind: u64) -> u64 {
    if (kind == 0) {
        return 1
    }
    var kt: slice<u8> = text_of(p, kind)
    if (kt.len < 8 || kt[kt.len - 1] != '>') {
        return 1
    }
    return word_ref(p, kt[6..kt.len - 1])
}

fn inner(p: ptr<u64>, w: u64) -> u64 {
    var t: slice<u8> = text_of(p, 3)
    return word_ref(p, t[w..t.len - 1])
}

fn plain(p: ptr<u64>) -> u64 {
    var fv: slice<u8> = text_of(p, 2)
    return word_ref(p, fv[1..fv.len])
}
