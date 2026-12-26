// @safety(ptr), des opérations sur pointeur que unsafes.py ne compte pas comme brutes, hors de unsafe :
// ptr<T>(0), ptr<u8>(q) d'une adresse (pas élargie), ptr<u8>(b[0].data) d'un champ pointeur ;
// p: ptr<T> { p.len >= n }, jamais écrit : une origine connue, p[i] est un élément de p.block ;
// t[1] et t[..] d'un tableau local ; aucun avertissement, la même IR.

@safety(ptr)

struct Box {
    data: ptr<u32>
    len: u64
}

fn byte0(q: ptr<u8>) -> u8 {
    unsafe { var b: u8 = q[1] }
    return b + q[0]
}

fn first(p: ptr<u32> { p.len >= n }, n: u64, i: u64) -> u32 {
    var z: ptr<u64> = ptr<u64>(0)
    return p[i] + u32(byte0(ptr<u8>(p)))
}

fn bytes(b: ptr<Box>, i: u64) -> u8 {
    var q: ptr<u8> = ptr<u8>(b[0].data)
    var t: [u32; 4]
    t[1] = u32(i)
    return q[0] + u8(t[1])
}
