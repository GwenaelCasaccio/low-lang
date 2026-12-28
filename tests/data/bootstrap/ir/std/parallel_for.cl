// parallel for (#201): the loop cut between threads, written as a scope of spawns and one
// function __parL_f per loop (parallel.rewrite). The words args[]: lo, hi, the thread count, the
// next-block cell, then each variable the body takes, sorted by name (integers converted from
// u64, pointers). static: one block of ceil(len / T) per thread; dynamic(C): blocks of C taken
// by atomic_add; guided(C): (what is left) / 2T, at least C, taken by a cas. id = t names the
// thread number; stack = sets each thread's stack; `for i in lo..hi` is counted the same way.

import std.thread

fn squares(out: ptr<u64>, n: u64) {
    parallel(threads = 4) for (var i: u64 = 0; i < n; i += 1) {
        out[i] = i * i
    }
}

fn scaled(out: ptr<u64>, a: ptr<u64>, n: u64, k: u32, w: i16) {
    parallel(threads = 3, split = dynamic(8)) for (var i: u64 = 1; i < n; i += 1) {
        out[i] = a[i] * u64(k) + u64(w)
    }
}

fn triangle(out: ptr<u64>, n: u64, th: u64) {
    parallel(threads = th, split = guided(4), id = t, stack = 32768) for i in 0..n {
        var s: u64 = 0
        for (var j: u64 = 0; j < i; j += 1) {
            s += j ^ i
        }
        out[i] = s + t * 0
    }
}

fn twice(out: ptr<u64>, n: u64) {
    if (n > 4) {
        parallel(threads = 2, split = static) for (var i: u64 = 0; i < n; i += 1) {
            out[i] = i + 1
        }
    }
    var m: u64 = n / 2
    parallel(threads = 2, split = dynamic(1)) for i in 0..m {
        out[i] += 1
    }
}

test "parallel for" {
    var out: [u64; 64]
    var a: [u64; 64]
    for (var i: u64 = 0; i < 64; i += 1) {
        a[i] = i
        out[i] = 0
    }
    squares(&out[0], 64)
    assert(out[7] == 49)
    scaled(&out[0], &a[0], 64, 3, 2)
    assert(out[5] == 17)
    triangle(&out[0], 64, 4)
    assert(out[1] == 1)
    twice(&out[0], 64)
    assert(out[3] == 5)
    assert(out[40] == 41)
}
