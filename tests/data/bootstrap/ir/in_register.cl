// @expect(in_register(a, b)), before fn or before a loop: checked after the allocation, each name
// in a register for the whole function. It does not change the code.

@expect(in_register(i, s))
fn total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += a[i]
        i += 1
    } while (i < n)
    return s
}

fn scan(a: ptr<u32>, n: u64, k: u32) -> u64 {
    var hits: u64 = 0
    var i: u64 = 0
    @expect(in_register(hits, i, a))
    @expect(cycles_per_iter <= 3)
    do {
        if (a[i] == k) {
            hits += 1
        }
        i += 1
    } while (i < n)
    return hits
}

@expect(in_register(x))
fn mix(x: f64, y: f64) -> f64 {
    var t: f64 = x * y
    return t + x
}
