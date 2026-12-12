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

// Une fonction appelée qui contient sa propre boucle : somme d'une ligne de k éléments.
// La boucle simulée est celle de sum_rows ; chaque itération exécute la boucle de row_sum.
fn row_sum(p: rdi, k: rsi) {
    xor eax, eax
    xor ecx, ecx
    do {
        add rax, qword [p + rcx*8]
        add rcx, 1
    } while (rcx < k)
    ret
}

@data(rows = 64, k = 16, m = uniform(0, 1000))
fn sum_rows(m: rdx, rows: r8, k: r9) {
    var r: r10
    var s: r11
    xor r10d, r10d
    xor r11d, r11d
    do {
        mov rdi, m
        mov rsi, k
        call row_sum
        add s, rax
        add m, 128
        add r, 1
    } while (r < rows)
    ret
}

// Recopié par le compilateur : @inline remplace chaque `call` par le corps de la fonction,
// sans son ret, ce que sum_inlined fait à la main. Mesuré (i7-1260P, P-core) : 2,75 c/itér.
// par l'appel, 1,65 recopié (1,57 à la main ; simulé 3,0 et 1,17).
@inline
fn square_plus_one_copied(x: rdi) {
    mov rax, rdi
    imul rax, rdi
    add rax, 1
    ret
}

@data(n = 4096, a = uniform(0, 1000))
fn sum_with_inline(n: rsi, a: rdx) {
    var i: rcx
    var s: r8

    xor ecx, ecx
    xor r8d, r8d
    @expect(calls_per_iter == 0)
    @expect(cycles_per_iter <= 1.3)
    do {
        mov rdi, qword [a + i*8]
        call square_plus_one_copied
        add s, rax
        add i, 1
    } while (i < n)
    mov rax, r8
    ret
}
