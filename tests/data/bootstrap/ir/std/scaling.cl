// @data(t = scaling(1, 2, 4)) and @expect(scaling(4) >= 1.5) (#203): the parameter that sets the
// number of threads and the speedup the co-simulation checks. Neither changes the IR (sema._scaling
// only checks them): the function is lowered as without them.

import std.thread

@data(n = 4096, t = scaling(1, 2, 4))
@expect(scaling(4) >= 1.5)
fn spread(a: ptr<u64>, n: u64, t: u64) {
    parallel(threads = t) for (var i: u64 = 0; i < n; i += 1) {
        a[i] = i * 3
    }
}

@data(n = 1024, t = scaling(1, 2))
@expect(scaling(2) > 1.2)
@expect(vs_c <= 2.0)
fn halves(a: ptr<u64>, n: u64, t: u64) {
    parallel(threads = t, split = dynamic(64)) for i in 0..n {
        a[i] += 1
    }
}

test "scaling" {
    var a: [u64; 64]
    spread(&a[0], 64, 2)
    halves(&a[0], 64, 2)
    assert(a[5] == 16)
}
