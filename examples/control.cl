// Flot de contrôle : appels, sauts libres, comparaisons signées.
//
//   cpu-lang sim examples/control.cl -t 0

target x86_64 uarch golden_cove

// rax = x*x + 1. Ne touche que rax : l'appelant n'a rien à sauvegarder
// (convention locale, explicite ; l'ABI System V supposerait rcx, rdx, rsi, r8... écrasés).
fn square_plus_one(x: rdi) {
    mov rax, rdi
    imul rax, rdi
    add rax, 1
    ret
}

// Un appel par élément : call et ret sont deux sauts pris de plus par itération,
// et l'adresse de retour fait un aller-retour par la pile (écriture puis load).
@data(n = 4096, a = uniform(0, 1000))
fn sum_with_call(n: rsi, a: rdx) {
    var i: rcx
    var s: r8

    xor ecx, ecx
    xor r8d, r8d
    do {
        mov rdi, qword [a + i*8]
        call square_plus_one
        add s, rax
        add i, 1
    } while (i < n)
    mov rax, r8
    ret
}

// Le même calcul, recopié dans la boucle.
@data(n = 4096, a = uniform(0, 1000))
fn sum_inlined(n: rsi, a: rdx) {
    var i: rcx
    var s: r8

    xor ecx, ecx
    xor r8d, r8d
    do {
        mov rdi, qword [a + i*8]
        mov rax, rdi
        imul rax, rdi
        add rax, 1
        add s, rax
        add i, 1
    } while (i < n)
    mov rax, r8
    ret
}

// Sortie anticipée : un saut vers un label placé après la boucle.
// Le tableau décroît (1000, 999, ...) : on sort à i = 501.
@data(n = 4096, a = ramp(1000, -1))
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

// Compte à rebours : `signed` est indispensable. En non signé, i >= 0 est toujours vrai.
@data(n = 1000)
fn countdown(n: rsi, a: rdx) {
    var i: rcx

    mov rcx, rsi
    sub rcx, 1
    do {
        add qword [a + i*8], 1
        sub i, 1
    } while (signed i >= 0)
    ret
}
