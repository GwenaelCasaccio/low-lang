target x86_64 uarch golden_cove

@data(n = 16384, a = uniform(0, 255), b = a, b.offset = 8, t = scaling(1, 2, 4), z = normal(-3, 2))
@inline
@hot(pc, op)
@align_loops(32)
fn f(a: ptr<u8>, b: ptr<u8>, n: u64) -> u64 {
    return n
}

@overflow(check)
@bounds(check)
@unsafe
fn g(n: u64) -> u64 {
    return n + 1
}

@trusted("raison")
@same_as(g)
@comptime
fn h(n: u64) -> u64 {
    return n
}

@entry
fn _start() {
}
