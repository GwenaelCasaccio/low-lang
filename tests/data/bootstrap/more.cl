struct MapSlot(comptime K: type, comptime V: type) { k: K, v: V }

@opt(flatten(it))
fn f(comptime T: type, c: slice<u64>, n: u64, it: ptr<u64>, m: u64) -> u64 {
    var s: u64 = 0
    parallel(threads = 2) for &o in c if o < 0 {
        o = 0
    }
    for &o in c if o > 3 {
        o = 1
    }
    comptime for f in fields(T) {
        s += 1
    }
    s = size_of(MapSlot<u64, u64>) + 1
    sstack {
        s += 1
    }
    return s
}

fn g(comptime T: type, n: u64) -> u64 {
    @threaded
    @expect(dispatch_instrs <= 9)
    while (n > 0) {
        match (n) {
            0 => {
                return 1
            }
            else => {
                return 2
            }
        }
    }
    return 0
}

fn h(c: ptr<u64>, n: u64) {
    comptime U = 2
    @expect(golden_cove: cycles_per_element <= 0.105)
    @expect(gracemont: vector_bits == 256)
    for i in 0..n, unroll = U {
        c[i] = 1
    }
    @expect(golden_cove: cycles_per_element <= 0.105)
    for i in 0..n {
        c[i] = 1
    }
}

struct It { p: ptr<f32>, v: f32 }

fn k(it: ptr<It>, i: u64, on: u64, x: f64, y: f64) -> f64 {
    it[0].v = masked(it[0].p[i], on)
    return fma(x, y, 1.0)
}
