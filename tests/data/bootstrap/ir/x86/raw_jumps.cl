// Jumps and calls written by hand (sema._lower_jump): `call f` of a function in registers, of a typed
// function or of an extern (LabelOp "getpid" t), a jcc or a backward jmp to a label of the function.
// A jcc means no live ranges: every pos is -1. A register named in a condition, while (rcx < k),
// is read as itself.

extern fn getpid() -> i32

fn leaf(x: rdi) {
    lea rax, [x + 1]
    ret
}

fn triple(x: u64) -> u64 {
    return x * 3
}

fn pid() {
    call getpid
    ret
}

fn find_below(n: rsi, a: rdx) {
    var i: rcx
    xor ecx, ecx
    do {
        mov rax, qword [a + i*8]
        cmp rax, 500
        jl found
        add i, 1
    } while (i < n)
found:
    mov rax, rcx
    ret
}

fn row_sum(p: rdi, k: rsi) {
    xor eax, eax
    xor ecx, ecx
    do {
        add rax, qword [p + rcx*8]
        add rcx, 1
    } while (rcx < k)
    ret
}

fn calls(n: rsi) {
    var s: r8
    xor r8d, r8d
again:
    mov rdi, n
    call leaf
    add s, rax
    mov rdi, s
    call triple
    mov s, rax
    sub n, 1
    cmp n, 0
    jne again
    mov rax, s
    ret
}

fn clipped(n: u64, k: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s = s + i * k
    }
    cmp s, 60
    jae big
    s = s + 1
big:
    return s
}
