// syscall(n, ...) with computed arguments: each one is typed by itself (exprs._variadic_params,
// Lowerer.source_type): a string is a u64 (its address), p[i] its element, u32(x) its
// conversion, a + b its wider operand; all of them go to the kernel's registers.

fn named(q: ptr<u64>, n: u64) -> i64 {
    return syscall(319, "lignes", n & 1)
}

fn mixed(q: ptr<u64>, w: ptr<u32>, n: u64) -> i64 {
    var t: u64 = n >> 2
    var r: i64 = syscall(8, i32(q[n & 3]), t + 1, 0)
    r = r + syscall(1, u32(w[0]), "x", u64(w[1]) + t)
    return r
}
