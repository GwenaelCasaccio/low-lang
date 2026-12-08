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

// Même calcul que dot_4acc (examples/dot.cl) : U accumulateurs, FMA.
// `comptime for` recopie le corps U fois ; acc#k devient acc0, acc1...
fn dot(a: ptr, b: ptr, n: u64) {
    comptime U = 4
    var i: u64 = 0
    var x: f32x8
    comptime for k in 0..U {
        var acc#k: f32x8 = 0
    }

    @expect(cycles_per_iter <= 4.0)
    do {
        comptime for k in 0..U {
            x = [a + i*4 + k*32]
            acc#k += x * [b + i*4 + k*32]
        }
        i += 8 * U
    } while (i < n)

    comptime for k in 1..U {
        acc0 += acc#k
    }
    vzeroupper
    ret
}

// Le même produit scalaire, déclaratif : on écrit le calcul, la boucle est générée.
// i compte les éléments, le type de s (f32x8) donne 8 éléments par pas, unroll le nombre
// d'accumulateurs indépendants (U, paramètre de planification) ; s reçoit 8 sommes partielles.
//   cpu-lang explore examples/expr.cl -f dot_sum --set U=1,2,4,6,8 --per "8*U"
fn dot_sum(a: ptr, b: ptr, n: u64) {
    comptime U = 4
    var s: f32x8
    @expect(cycles_per_iter <= 4.0)
    s = sum(i in 0..n, unroll = U) [a + i*4] * [b + i*4]
    vzeroupper
    ret
}

// Le même calcul avec 8 accumulateurs : la latence des FMA est masquée, les 3 ports
// de load limitent (comme dot_8acc). Une ligne suffit : U est un paramètre de dot.
//   cpu-lang explore examples/expr.cl -f dot --set U=1,2,4,8,12 --per "8*U"
@expect(cycles_per_iter <= 5.5)
schedule dot8 = dot(U = 8)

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
