// A 16-byte struct copied with @copy in a function whose vectors hold xmm0 to xmm2: the copy
// goes through the first xmm no variable of the function holds (fn.temp), here xmm3.
struct Str {
    at: ptr<u8>
    len: u64
}

fn pick(p: ptr<u8>, d: ptr<Str>, e: ptr<Str>) -> u64 {
    var v: u8x32 = p[0]
    var w: u8x32 = p[32]
    var q: u8x32
    vpcmpeqb q, v, w
    var m: u64
    vpmovmskb m, q
    @copy
    d[0] = e[0]
    return m
}
