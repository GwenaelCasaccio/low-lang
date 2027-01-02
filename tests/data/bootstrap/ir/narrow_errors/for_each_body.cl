// narrow.check sees the for each as written
fn mix(c: ptr<u8>, a: ptr<u8>, n: u64, x: u8) {
    for i in 0..n {
        c[i] = u8((a[i] + x) >> 1)
    }
}
