// functions written in instructions: parameters and variables pinned to registers, vectors (ymm:
// vzeroupper before ret), do/while and if on registers, @branch, implicit ret; warnings (a register
// read before it is written, a callee-saved register written without being saved)
fn sum(p: rdi, n: rsi) {
    var i: rcx
    var acc: rax
    xor eax, eax
    xor ecx, ecx
    do {
        add acc, qword [p + i*8]
        add i, 1
    } while (i < n)
    ret
}

fn dot(a: rdi, b: rsi, n: rdx) {
    var i: rcx
    var x: ymm0
    var y: ymm1
    xor ecx, ecx
    vxorps x, x, x
    do {
        vmovups y, [a + i*4]
        vfmadd231ps x, y, [b + i*4]
        add i, 8
    } while (i < n)
    vmovups [a], x
}

fn flags(a: rdi, n: rsi) {
    var i: rcx
    xor ecx, ecx
    do {
        @branch(pattern = "TTN")
        if (i >= 128) {
            add i, 1
        }
        @branch(taken = 12%)
        if (i == 3) {
            break
        }
        add i, 1
    } while (signed i < n)
    ret
}

fn careless(p: rdi) {
    var i: rax
    add i, 1
    mov rbx, i
    tzcnt rdx, i
    ret
}
