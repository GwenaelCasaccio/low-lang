// An atomic in a @cold block is not a call: the fence stays, the call to h saves around itself.
fn h(a: u64) {
    unsafe { var c: ptr<u64> = ptr<u64>(a) }
    c[1] = 0
}

fn f(c: ptr<u64>, a: u64) {
    unsafe { var n: u64 = rc_dec(c[0], shared) }
    @cold
    if (n == 0) {
        fence(acquire)
        h(a)
    }
}
