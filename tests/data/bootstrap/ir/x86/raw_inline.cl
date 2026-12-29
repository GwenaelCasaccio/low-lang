// `call f`, f an @inline function written in registers: its body without the final ret replaces the
// call, x: rdi becomes rdi and its own variables are renamed (square.1.t). A register read before
// the declaration that names it is reported under the register's name (sema.owner is bound at the
// declaration), here r10 read by twice before square's copy declares t.

@inline
fn twice(x: rdi) {
    add r10, x
    lea rax, [x + x]
    ret
}

@inline
fn square(x: rdi) {
    var t: r10
    mov t, x
    imul t, x
    mov rax, t
    ret
}

fn sum_squares(n: rsi, a: rdx) {
    var i: rcx
    var s: r8
    xor ecx, ecx
    xor r8d, r8d
    do {
        mov rdi, qword [a + i*8]
        call twice
        add s, rax
        call square
        add s, rax
        add i, 1
    } while (i < n)
    mov rax, r8
    ret
}

fn late(n: rsi) {
    mov rax, r11
    var k: r11
    mov k, n
    add rax, k
    ret
}
