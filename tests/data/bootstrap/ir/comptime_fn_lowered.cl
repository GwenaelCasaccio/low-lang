// A @comptime function is also an ordinary function: lowered like any other.
@comptime
fn pow10(k: u64) -> u64 {
    var p: u64 = 1
    for (var i: u64 = 0; i < k; i += 1) {
        p *= 10
    }
    return p
}

const POW10: [u64; 6] = |k| pow10(k)

fn scaled(x: u64, k: u64) -> u64 {
    return x * POW10[k] + pow10(k)
}
