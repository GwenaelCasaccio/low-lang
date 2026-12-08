// Compter les octets >= 128 : le classique « tableau trié contre aléatoire ».
// Le même code, deux contenus de tableau :
//
//   cpu-lang sim examples/branch.cl -f count_random   # ~50 % de mauvaises prédictions
//   cpu-lang sim examples/branch.cl -f count_sorted   # quasi parfait
//   cpu-lang sim examples/branch.cl -f count_declared # profil déclaré, sans données
//   cpu-lang sim examples/branch.cl -f count_cmov     # version sans branchement
//   cpu-lang sim examples/branch.cl --predictor bimodal

target x86_64 uarch golden_cove

@data(n = 32768, a = uniform(0, 255))
fn count_random(a: rdi, n: rsi) {
    var i: rcx
    var c: rax
    var x: rdx

    xor ecx, ecx
    xor eax, eax
    do {
        movzx edx, byte [a + i]
        if (x >= 128) { add c, 1 }
        add i, 1
    } while (i < n)
    ret
}

@data(n = 32768, a = sorted(0, 255))
fn count_sorted(a: rdi, n: rsi) {
    var i: rcx
    var c: rax
    var x: rdx

    xor ecx, ecx
    xor eax, eax
    do {
        movzx edx, byte [a + i]
        if (x >= 128) { add c, 1 }
        add i, 1
    } while (i < n)
    ret
}

// Sans contenu de tableau : on déclare le comportement du branchement.
@data(n = 32768)
fn count_declared(a: rdi, n: rsi) {
    var i: rcx
    var c: rax
    var x: rdx

    xor ecx, ecx
    xor eax, eax
    do {
        movzx edx, byte [a + i]
        @branch(taken = 50%)
        if (x >= 128) { add c, 1 }
        add i, 1
    } while (i < n)
    ret
}

// Sans branchement : la comparaison produit 0 ou 1 (setae), ajouté au compteur.
@data(n = 32768, a = uniform(0, 255))
fn count_cmov(a: rdi, n: rsi) {
    var i: rcx
    var c: rax
    var x: rdx
    var one: r8

    xor ecx, ecx
    xor eax, eax
    do {
        movzx edx, byte [a + i]
        xor r8d, r8d
        cmp x, 128
        setae r8b
        add c, one
        add i, 1
    } while (i < n)
    ret
}
