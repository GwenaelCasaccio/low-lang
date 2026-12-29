// @inline: a variable or parameter of the inlined body named like a register of the other target
// (b0, s1) is renamed in each copy (inline._declared), not refused as a register.

@inline
fn mix(a: u64, s1: u64) -> u64 {
    var b0: u64 = a + s1
    var d: u64 = b0 * 3
    return d + b0
}

fn use(x: u64) -> u64 {
    var y: u64 = mix(x, 2)
    return mix(y, x) + 1
}
