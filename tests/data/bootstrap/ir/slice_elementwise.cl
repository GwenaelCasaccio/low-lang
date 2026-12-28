// Element-wise for loops over slices (comptime.elementwise): the elements of a slice<T> are read
// as those of a ptr<T>, as Python does after slices.rewrite.

fn mix(c: slice<u8>, a: slice<u8>) {
    for i in 0..c.len {
        c[i] = a[i] ^ 7
    }
}

fn scale(c: slice<u16>, d: slice<u16>, k: u16) {
    for i in 1..d.len, unroll = 2 {
        d[i] = c[i] * k + d[i]
    }
}
