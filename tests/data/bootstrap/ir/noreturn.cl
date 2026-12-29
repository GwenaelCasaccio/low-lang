// extern fn abort() -> noreturn: the call is (LabelOp "abort" 1 1) on x86-64, and nothing after it
// reads a variable (exprs.dead_end_calls): neither abort() nor the write() just before it count as
// calls a variable lives across, so s and n stay in caller-saved registers. aarch64 has no such
// rule: s and n go to x19, x20 there.

extern fn abort() -> noreturn
extern fn write(fd: i32, buf: ptr<u8>, n: u64) -> i64

fn note(x: u64) -> u64 {
    return x + 1
}

fn check(n: u64, k: u64) -> u64 {
    var s: u64 = n * k
    if (n > 100) {
        write(2, "trop\n", 5)
        abort()
    }
    return s + n
}

fn named(n: u64, k: u64) -> u64 {
    var s: u64 = n + k
    for (var i: u64 = 0; i < n; i += 1) {
        s += i
        if (i == 40) {
            note(s)
            write(2, "stop\n", 5)
            abort()
        }
    }
    return s
}
