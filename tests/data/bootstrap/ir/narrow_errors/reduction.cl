// narrow.check sees the reduction as written (Python expands it after the check)
fn weigh(a: ptr<u16>, n: u64, x: u16) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n) u64(a[i])
    var y: u16 = (x + x) >> 1
    return s + u64(y)
}
