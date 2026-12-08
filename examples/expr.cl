// Couche haut niveau : variables typées, registres choisis par l'allocateur,
// expressions traduites par des règles fixes. `cpu-lang asm` montre le code
// généré sous chaque ligne source, `cpu-lang check` montre l'allocation.
//
//   cpu-lang sim examples/expr.cl

target x86_64 uarch golden_cove

// Même boucle que examples/sum.cl, écrite avec des expressions.
fn sum(p: ptr, n: u64) {
    var i: u64 = 0
    var acc: f32x8 = 0

    @expect(cycles_per_iter <= 2.0)
    do {
        acc += [p + i*4]
        i += 8
    } while (i < n)

    vzeroupper
    ret
}

// Même calcul que dot_4acc (examples/dot.cl) : 4 accumulateurs, FMA.
fn dot(a: ptr, b: ptr, n: u64) {
    var i: u64 = 0
    var acc0: f32x8 = 0
    var acc1: f32x8 = 0
    var acc2: f32x8 = 0
    var acc3: f32x8 = 0
    var x: f32x8

    @expect(cycles_per_iter <= 4.0)
    do {
        x = [a + i*4]
        acc0 += x * [b + i*4]
        x = [a + i*4 + 32]
        acc1 += x * [b + i*4 + 32]
        x = [a + i*4 + 64]
        acc2 += x * [b + i*4 + 64]
        x = [a + i*4 + 96]
        acc3 += x * [b + i*4 + 96]
        i += 32
    } while (i < n)

    acc0 = (acc0 + acc1) + (acc2 + acc3)
    vzeroupper
    ret
}

// Entiers : hachage multiplicatif d'un tableau de u64 (i64 : comparaisons signées).
fn hash(p: ptr, n: i64) {
    var i: i64 = 0
    var h: u64 = 0
    var k: u64

    do {
        k = [p + i*8] * 0x9E3779B1
        h = (h ^ k) * 31 + (k >> 7)
        i += 1
    } while (i < n)

    ret
}
