// var p: ptr<T> = ptr<T>(a) : une copie (exprs._copies), p prend le registre de a qui meurt là ;
// ptr<T>(...) n'est aucune instruction (exprs.Lowerer.indexed)
fn w6(a0: u64, a1: u64) {
    var p: ptr<u64> = ptr<u64>(a0)
    p[0] = a1
}

fn moved(a: u64, n: u64) -> u64 {
    var q: ptr<u32> = ptr<u32>(a + 8)
    q[n] = 1
    return u64(q[0])
}
