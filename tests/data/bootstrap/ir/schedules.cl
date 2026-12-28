// Schedules (comptime.expand): `schedule g = f(U = 8)` adds a copy of f whose leading comptime
// constants take the given values, after every other function. The schedule's loop contracts
// replace those of the innermost loops, not those of a generated remainder.

fn total(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 2
    var s: u64
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

fn dot(a: ptr<f32>, x: ptr<f32>, n: u64) -> f32 {
    comptime U = 4
    var r: f32
    r = sum(i in 0..n, unroll = U) a[i] * x[i]
    return r
}

@same_as(scale)
fn scaled(a: ptr<u64>, n: u64) {
    comptime K = 3
    comptime S = 1
    var i: u64 = 0
    @expect(cycles_per_iter <= 4.0)
    do {
        var j: u64 = 0
        do {
            a[i + j] = a[i + j] * K + S
            j += 1
        } while (j < 4)
        i += 4
    } while (i < n)
}

fn scale(a: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        a[i] = a[i] * 3 + 1
        i += 1
    } while (i < n)
}

schedule total4 = total(U = 4)

@expect(cycles_per_iter <= 2.5)
schedule dot8 = dot(U = 8)

@expect(cycles_per_iter <= 3.0)
@expect(golden_cove: bottleneck == ports)
schedule scaled5 = scaled(K = 5)

schedule scaled_both = scaled(S = 7, K = 2)
