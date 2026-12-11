// Le front-end : comment les instructions arrivent jusqu'au renommage.
//
// Un `if` saute par-dessus son bloc quand la condition est fausse : si c'est le cas
// fréquent, chaque itération prend deux sauts (le if et le retour de boucle). Depuis
// l'uop cache, Golden Cove ne suit qu'un saut pris par cycle : au moins 2 cycles par
// itération, même parfaitement prédite. Ces boucles-ci sont petites : le LSD les
// rejoue depuis l'IDQ, et là deux sauts pris par cycle passent (exécutés sur p0 et
// p6), mais un seul retour de boucle (mesuré : jumps_over 1.07 cycle par itération,
// jumps_over_unrolled 1.6 ; une boucle de 1 à 6 uops, 1.01 cycle par tour).
//
//   cpu-lang sim examples/frontend.cl                  # LSD (boucles rejouées)
//   cpu-lang sim examples/frontend.cl --frontend dsb   # uop cache : un saut pris par cycle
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
    @expect(golden_cove: cycles_per_iter <= 1.1)  // LSD ; depuis l'uop cache (--frontend dsb) : 2
    @expect(gracemont: cycles_per_iter >= 1.9)    // pas de LSD : un saut pris par cycle (mesuré 2,01)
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
