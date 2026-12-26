fn ref(a: u64) -> u64 {
    return a + 1
}

@same_as(ref)
@align_loops(32)
fn f(a: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < a; i += 1) {
        s += i
    }
    return s + 1
}
