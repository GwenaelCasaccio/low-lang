fn f(a: ptr<u64>, x: u64, n: u64) -> u64 {
    var i: u64
    var r: u64
    xor i, i
    xor ecx, ecx
    mov rax, rdi
    popcnt r, x
    add r, [a + i*8]
    add r, 1
    vzeroupper
top:
    r = [a + i*8 + 16]
    [a + 8] = r
    ud2
    inline call top
    noinline CALL top
    jmp top
    return r
}
