// Variants for a core (variants.select): `for golden_cove` beats `for x86_64`, which beats no `for`.
// A definition chosen for the core warns about what the hybrid sibling (Gracemont) would have run.
// Schedules have variants too.

fn mix(x: u64) -> u64 for golden_cove {
    return x * 3
}

fn mix(x: u64) -> u64 for x86_64 {
    return x * 5
}

fn mix(x: u64) -> u64 {
    return x * 7
}

fn only_p(x: u64) -> u64 for golden_cove {
    return x + 1
}

fn small(x: u64) -> u64 for gracemont {
    return x + 2
}

fn small(x: u64) -> u64 {
    return x + 3
}

fn wide(x: u64) -> u64 for golden_cove, neoverse_n2 {
    return x + 4
}

fn wide(x: u64) -> u64 for gracemont {
    return x + 5
}

fn total(a: ptr<u64>, n: u64) -> u64 {
    comptime U = 2
    var s: u64
    s = sum(i in 0..n, unroll = U) a[i]
    return s
}

schedule tuned = total(U = 4) for golden_cove
schedule tuned = total(U = 3)

@expect(cycles_per_element <= 1.0)
schedule fast = total(U = 8) for aarch64, golden_cove
