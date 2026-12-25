// defer dans des fonctions écrites : les instructions copiées avant le ret écrit et à la fin

fn a() {
    defer {
        add rax, 1
        mov [rdi + 8], rax
    }
    xor rax, rax
    test rdi, rdi
    mov rcx, rdi
    ret
}

fn b() {
    defer {
        inc rcx
    }
    mov rax, rcx
}
