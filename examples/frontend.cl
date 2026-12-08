// Le front-end : comment les instructions arrivent jusqu'au renommage.
//
// Golden Cove ne suit qu'un saut pris par cycle. Un `if` saute par-dessus son bloc
// quand la condition est fausse : si c'est le cas fréquent, chaque itération
// prend deux sauts (le if et le retour de boucle) et coûte au moins 2 cycles,
// même parfaitement prédite.
//
//   cpu-lang sim examples/frontend.cl                  # uop cache (DSB)
//   cpu-lang sim examples/frontend.cl --frontend mite  # décodeurs legacy : fenêtres de 32 octets
//
// La colonne « o » donne la taille encodée de chaque instruction (assemblée par `as`).

target x86_64 uarch golden_cove

// Tous les octets valent 200 : la condition est toujours vraie, le if ne saute jamais.
@data(n = 32768, a = const(200))
fn falls_through(a: rdi, n: rsi) {
    var i: rcx
    var c: rax
    var x: rdx

    xor ecx, ecx
    xor eax, eax
    @expect(cycles_per_iter <= 1.1)
    do {
        movzx edx, byte [a + i]
        if (x >= 128) { add c, 1 }
        add i, 1
    } while (i < n)
    ret
}

// Même données, test inversé : la condition est toujours fausse, le if saute à chaque fois.
@data(n = 32768, a = const(200))
fn jumps_over(a: rdi, n: rsi) {
    var i: rcx
    var c: rax
    var x: rdx

    xor ecx, ecx
    xor eax, eax
    @expect(cycles_per_iter >= 1.9)
    do {
        movzx edx, byte [a + i]
        if (x < 128) { add c, 1 }
        add i, 1
    } while (i < n)
    ret
}

// Déroulé deux fois : deux éléments par retour de boucle, le saut arrière est amorti.
@data(n = 32768, a = const(200))
fn jumps_over_unrolled(a: rdi, n: rsi) {
    var i: rcx
    var c: rax
    var x: rdx
    var y: r8

    xor ecx, ecx
    xor eax, eax
    do {
        movzx edx, byte [a + i]
        movzx r8d, byte [a + i + 1]
        if (x < 128) { add c, 1 }
        if (y < 128) { add c, 1 }
        add i, 2
    } while (i < n)
    ret
}
