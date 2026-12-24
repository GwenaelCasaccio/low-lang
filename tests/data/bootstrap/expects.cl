@expect(scaling(4) >= 1.5)
@expect(in_register(a, b))
fn f(a: u64, b: u64) -> u64 {
    var t: u64 = 0
    @expect(atomics_per_iter == 1)
    @expect(golden_cove: cycles_per_iter <= 2)
    @expect(carried(t) <= 3)
    @expect(vectorized)
    while (t < a) {
        t += b
    }
    return t
}

fn g(a: u64) -> u64 {
    var t: u64 = 0
    @expect(bottleneck == ports)
    @expect(transfers_per_msg <= 0.2, per = a)
    @carries(t)
    for (var i: u64 = 0; i < a; i += 1) {
        t += i
    }
    @expect(y < 20000000000000000)
    @expect(z >= 0.00120)
    @expect(publishes(data before flag))
    do {
        t += 1
    } while (t < 5)
    return t
}
