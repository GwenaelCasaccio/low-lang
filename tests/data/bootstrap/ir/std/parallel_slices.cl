// parallel for over slices: each thread gets its own sub-slices, c[a..b] and a[a..b], and runs the
// usual iterator loop on them. zip, enumerate (the index of the whole slice), zip_shortest (the
// smallest length), a filter, and a slice the body reads whole (sent as two words).

import std.thread

fn axpy_4(c: slice<f32>, a: slice<f32>, b: slice<f32>) {
    parallel(threads = 4) for (&o, x, y) in zip(c, a, b) {
        o = x * 3.0 + y
    }
}

fn ranks(out: ptr<u64>, a: slice<u64>) {
    parallel(threads = 3, split = dynamic(5)) for (i, x) in enumerate(a) {
        out[i] = x + i
    }
}

fn shortest(c: slice<u64>, a: slice<u64>) {
    parallel(threads = 4, split = guided(2)) for (&o, x) in zip_shortest(c, a) {
        o = x * 2 + 1
    }
}

fn positives(c: slice<i64>) {
    parallel(threads = 2) for &o in c if o < 0 {
        o = 0
    }
}

fn lookup(c: slice<u64>, table: slice<u64>, k: u64) {
    parallel(threads = 2) for &o in c {
        o = table[o & 7] + k
    }
}

global ga: [u64; 103]
global gout: [u64; 103]

fn main() -> i32 {
    for (var i: u64 = 0; i < 103; i += 1) {
        ga[i] = 7 * i
    }
    ranks(&gout[0], ga[..])
    shortest(gout[0..2], ga[0..3])
    positives(slice(ptr<i64>(&gout[0]), 103))
    lookup(gout[..], ga[0..8], 3)
    return i32(gout[5])
}
