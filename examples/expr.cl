// Couche haut niveau : variables typées, registres choisis par l'allocateur,
// expressions traduites par des règles fixes. `cpu-lang asm` montre le code
// généré sous chaque ligne source, `cpu-lang check` montre l'allocation.
//
//   cpu-lang sim examples/expr.cl

target x86_64 uarch golden_cove

import dot   // dot_4acc, écrit à la main : la référence de dot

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
// @same_as(dot_4acc) : sim et bench le vérifient, mêmes cycles que la version à la main.
@same_as(dot_4acc)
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

// Le même produit scalaire, déclaratif : on écrit le calcul, les boucles sont générées.
// a[i] : élément i d'un pointeur typé (ptr<f32> : [a + i*4]). s est un f32 : la boucle
// principale avance de 8 floats (ymm) × U accumulateurs indépendants (U, paramètre de
// planification) ; les accumulateurs sont combinés, puis sommés entre voies (hsum) ; les
// n mod 8U derniers éléments passent par une boucle de reste scalaire.
//   cpu-lang explore examples/expr.cl -f dot_sum --set U=1,2,4,6,8
@data(n = 1000)
fn dot_sum(a: ptr<f32>, b: ptr<f32>, n: u64) {
    comptime U = 4
    var s: f32
    @expect(cycles_per_iter <= 4.0)
    s = sum(i in 0..n, unroll = U) a[i] * b[i]
    vzeroupper
    ret
}

// Plus grand élément : vmaxps (latence 4, ports 0 et 1) demande 8 accumulateurs ; on part
// du premier élément diffusé dans toutes les voies (splat), puis hmax et reste en vmaxss.
//   cpu-lang explore examples/expr.cl -f peak --set U=1,4,8,10
@data(n = 1000)
fn peak(a: ptr<f32>, n: u64) {
    comptime U = 8
    var s: f32
    @expect(cycles_per_iter <= 4.0)
    s = max(i in 0..n, unroll = U) a[i]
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

// Élément par élément : chaque élément de c est calculé indépendamment ; le corps passe par
// un registre visible (i.v), le reste en scalaire. Hypothèse : c ne recouvre ni a ni b.
//   cpu-lang explore examples/expr.cl -f mul --set U=1,2,4,8
@data(n = 1000)
fn mul(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    comptime U = 2
    for i in 0..n, unroll = U {
        c[i] = a[i] * b[i]
    }
    vzeroupper
    ret
}

// Compter : vcmpps donne un masque (-1 où a[i] > b[i]) ; via = lanes le soustrait de compteurs
// vectoriels (vpsubd, ports 0/1/5), via = popcnt passe par vmovmskps + popcnt (ports 0 et 1).
//   cpu-lang explore examples/expr.cl -f above --set U=1,2,4
@data(n = 1000)
fn above(a: ptr<f32>, b: ptr<f32>, n: u64) {
    comptime U = 4
    var k: u64
    @expect(golden_cove: bottleneck == frontend)   // sim --uarch all : chaque contrat sur son cœur
    @expect(gracemont: bottleneck == ports)
    k = count(i in 0..n, unroll = U) a[i] > b[i]
    mov rax, k
    vzeroupper
    ret
}
