// narrow.check sees the for each as written
fn mix(c: ptr<u8>, a: ptr<u8>, n: u64, x: u8) -> u64 {
    var k: u8 = x & 3
    for i in 0..n {
        c[i] = a[i] + k
    }
    var y: u8 = (x * 3) / 2
    return u64(y)
}
