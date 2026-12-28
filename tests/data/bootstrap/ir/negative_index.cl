// A negative constant index: q[-2] is 16 bytes below q. On aarch64 the displacement does not fit
// ldr's unsigned immediate: it goes to a register (orr x9, xzr, #-16) and [x8, x9].

fn f(q: ptr<u64>, n: u64) -> u64 {
    var a: u64 = q[-2]
    var b: u64 = q[-1]
    return a + b + n
}

fn g(q: ptr<u32>, i: u64) -> u32 {
    return q[i + -4] + q[i]
}
