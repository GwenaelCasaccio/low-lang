// syscall(n, ...) (exprs.SYSCALL) : x86 rax, rdi, rsi, rdx, r10, r8, r9 puis syscall ; aarch64 x8, x0..x5
// puis svc #0 ; reads=[...] ; le noyau n'écrit que rax, rcx, r11 (x86) : les variables vivantes à travers

fn f1(n: u64, m: u64) -> u64 {
    var r: i64 = syscall(1, n, m, 5)
    syscall(60, n)
    var k: u64 = n + m
    syscall(39)
    return k + m
}

fn f2(a: u64, b: u64, c: u64, d: u64, e: u64, g: u64) -> u64 {
    var r: i64 = syscall(9, a, b, c, d, e, g)
    var s: i64 = syscall(9, g, e, d, c, b, a)
    return a + g
}

fn f3(n: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var r: i64 = syscall(298, i, 0, -1, t, 0)
        t += i
    }
    return t
}

fn f4(n: u64) -> i64 {
    var r: i64 = syscall(1, n, 2)
    r = syscall(3, n)
    return r
}

fn g(x: u64) -> u64 {
    return x + 1
}

fn f5(n: u64) -> u64 {
    var r: i64 = syscall(1, n, 2)
    var q: u64 = g(n)
    return q + n
}
