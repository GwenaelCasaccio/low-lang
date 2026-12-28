// for i in lo..hi, unroll = U { c[i] = e } one element per turn (comptime.elementwise): 8 and 16-bit
// elements, a 64-bit product; each assignment through i.v (c[i] += e: c[i] + e), shifted by k, the rest
// through i.e, tail = none with a constant end.

fn mix(c: ptr<u8>, a: ptr<u8>, b: ptr<u8>, n: u64) {
    for i in 0..n {
        c[i] = a[i] + b[i]
        c[i] += 1
    }
}

fn mul(c: ptr<u64>, a: ptr<u64>, n: u64) {
    for i in 0..n, unroll = 2 {
        c[i] = a[i] * a[i]
    }
}

fn scale(c: ptr<i16>, a: ptr<i16>, k: i16, n: u64) {
    for j in 0..n, unroll = 3 {
        c[j] = a[j] * k - 2
    }
}

fn exact(c: ptr<u8>, a: ptr<u8>) {
    for q in 0..64, unroll = 4, tail = none {
        c[q] ^= a[q]
    }
}

// unroll = U, U a comptime constant at the head of the function: its value
fn named(c: ptr<u8>, a: ptr<u8>, n: u64) {
    comptime U = 2
    for i in 0..n, unroll = U {
        c[i] = a[i] + 3
    }
}
