global BASE: u64 = 10

fn apply(comptime f: fn(u64) -> u64, x: u64) -> u64 {
    return f(x)
}

fn add_base(x: u64) -> u64 {
    var k: u64 = BASE
    return apply(|y| [k] y + k, x)
}
