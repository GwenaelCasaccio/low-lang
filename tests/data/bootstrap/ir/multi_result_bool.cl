// A bool among multiple results: (u64, bool) returned and received, like add_overflow.
fn split(a: u64, b: u64) -> (u64, bool) {
    var c: bool = 0
    var s: u64 = 0
    s, c = add_overflow(a, b)
    return (s, c)
}

fn use(a: u64, b: u64) -> u64 {
    var s: u64 = 0
    var o: bool = 0
    s, o = split(a, b)
    if (o) {
        return 0
    }
    return s + u64(o)
}
