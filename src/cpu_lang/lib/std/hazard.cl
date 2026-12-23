// std.hazard : pointeurs protégés (hazard pointers, #98 ; std::hazard_pointer de C++26), la
// troisième façon de libérer ce qu'une structure sans verrou a retiré, quand la mémoire en
// attente doit rester bornée.
//
//   import std.hazard
//   var h: Hazard
//   hazard_init(&h, ctx, 0)                   // 1 : la variante membarrier (plus bas)
//   chaque thread : var me: u64 = hazard_register(&h)
//   lire un nœud : var p: u64 = hazard_protect(&h, me, 0, &s[0].head)   // la case 0 de me
//                  ... lire p ... ; hazard_clear(&h, me, 0)
//   un nœud défait (plus atteignable) : hazard_retire(&h, me, u64(p), free)   // free(ctx, p) plus tard
//   à la fin, plus personne ne lit : hazard_flush(&h, free)
//
// Chaque thread a HAZARD_SLOTS cases, sur sa ligne. Protéger, c'est écrire l'adresse lue dans
// une case, puis relire la source : si elle n'a pas changé, le nœud était encore atteignable
// après l'écriture de la case, et tout balayage qui suit la voit. Un thread qui retire range le
// nœud dans sa liste ; tous les HAZARD_RETIRED retraits, il balaie : il lit les cases de tous
// les threads et libère ce qu'aucune ne tient.
//
// Face aux époques (std.epoch) : un thread arrêté au milieu d'une opération ne tient que ses
// HAZARD_SLOTS nœuds, pas tout ce qui fut retiré depuis. Chaque thread garde au plus
// HAZARD_RETIRED nœuds en attente, quoi que fassent les autres : la mémoire en attente est
// bornée (HAZARD_THREADS × HAZARD_RETIRED nœuds). Le prix est payé par pointeur, pas par
// opération.
//
// Le coût :
// - protéger : une écriture et une barrière store-load par pointeur (atomic_swap seq_cst : xchg
//   sur x86-64, swpal sur aarch64 ; sans elle, la relecture de la source passerait avant
//   l'écriture de la case, et un balayage pourrait ne pas la voir) ;
// - effacer : une écriture release (un mov, un stlr) ;
// - retirer : une écriture dans la liste ; tous les HAZARD_RETIRED retraits, un balayage
//   (HAZARD_THREADS × HAZARD_SLOTS cases lues, puis chaque nœud cherché parmi elles).
//
// La variante membarrier (hazard_init(&h, ctx, 1), puis hazard_protect_asym) : la barrière
// change de côté. Protéger n'est plus qu'une écriture (un mov, un str) ; le balayage, rare, fait
// faire une barrière à chaque processeur qui fait tourner un thread du processus
// (sys_membarrier, une interruption à chacun : ≈ 1 µs à quatre threads, payée tous les
// HAZARD_RETIRED retraits ; elle gagne quand on protège bien plus qu'on ne retire, chiffres dans
// examples/hazard.cl). Les deux variantes ne se mélangent pas dans un domaine.
//
// free est une fonction `fn f(ctx: u64, p: u64)`, donnée à la compilation : son appel est recopié.
@safety(ptr)
import std.sys

const HAZARD_THREADS = 16      // threads inscrits au plus
const HAZARD_SLOTS = 2         // pointeurs protégés à la fois, par thread
const HAZARD_RETIRED = 64      // retraits avant un balayage, par thread : au moins 2 × 16 × 2,
                               // un balayage libère toujours la moitié de la liste

struct Hazard {
    n: u64                                      // ligne 1 : les threads inscrits
    ctx: u64                                    // donné à free
    asym: u64                                   // 1 : variante membarrier
    _c: [u64; 5]
    slots: [u64; 128]                           // la case j du thread k en slots[8 * k + j] : sa ligne
    own: [u64; 128]                             // own[8 * k] : les nœuds de la liste du thread k, sa ligne à lui
    retired: [u64; 1024]                        // HAZARD_RETIRED nœuds par thread
}

/// asym : 1 pour la variante membarrier (le processus s'y inscrit ; refusée par le noyau : arrêt, ud2)
fn hazard_init(h: ptr<Hazard>, ctx: u64, asym: u64) {
    h[0].n = 0
    h[0].ctx = ctx
    h[0].asym = asym
    for (var k: u64 = 0; k < 128; k += 1) {
        h[0].slots[k] = 0
    }
    for (var w: u64 = 0; w < 128; w += 1) {
        h[0].own[w] = 0
    }
    if (asym == 1) {
        var r: i64 = sys_membarrier(MEMBARRIER_CMD_REGISTER_PRIVATE_EXPEDITED, 0)
        @branch(check)
        @cold
        if (r != 0) {
            ud2
        }
    }
}

/// le numéro du thread qui appelle, pour protect, clear, retire ; plus de HAZARD_THREADS : arrêt (ud2)
fn hazard_register(h: ptr<Hazard>) -> u64 {
    var me: u64 = atomic_add(h[0].n, 1)
    @branch(check)
    @cold
    if (me >= HAZARD_THREADS) {
        ud2
    }
    return me
}

/// l'adresse dans src[0], protégée dans la case slot de me : pas libérée avant hazard_clear (ou
/// une autre protection dans la même case). 0 si src[0] vaut 0.
fn hazard_protect(h: ptr<Hazard>, me: u64, slot: u64, src: ptr<u64>) -> u64 {
    var p: u64 = atomic_load(src[0], acquire)
    while (1) {
        var old: u64 = atomic_swap(h[0].slots[8 * me + slot], p)    // écriture et barrière store-load
        var again: u64 = atomic_load(src[0], acquire)
        @branch(taken = 0.99)                   // la source a rarement changé entre-temps
        if (again == p) {
            return p
        }
        p = again
    }
    return p
}

/// hazard_protect sans barrière, pour un domaine de la variante membarrier (hazard_init(.., 1)) :
/// la barrière est faite par le balayage, sur chaque processeur
fn hazard_protect_asym(h: ptr<Hazard>, me: u64, slot: u64, src: ptr<u64>) -> u64 {
    var p: u64 = atomic_load(src[0], acquire)
    while (1) {
        atomic_store(h[0].slots[8 * me + slot], p, relaxed)          // un mov : membarrier ordonne
        var again: u64 = atomic_load(src[0], acquire)
        @branch(taken = 0.99)                   // la source a rarement changé entre-temps
        if (again == p) {
            return p
        }
        p = again
    }
    return p
}

/// la case slot de me ne protège plus rien
fn hazard_clear(h: ptr<Hazard>, me: u64, slot: u64) {
    atomic_store(h[0].slots[8 * me + slot], 0, release)
}

/// libérer ce que la liste de me tient et qu'aucune case ne protège ; rend le nombre de nœuds gardés
fn hazard_scan(h: ptr<Hazard>, me: u64, comptime free: fn(u64, u64)) -> u64 {
    // les retraits (des cas, défaits de la structure) avant la lecture des cases
    if (h[0].asym == 1) {
        var r: i64 = sys_membarrier(MEMBARRIER_CMD_PRIVATE_EXPEDITED, 0)
    } else {
        fence()
    }
    var seen: [u64; 32]
    var m: u64 = 0
    var n: u64 = atomic_load(h[0].n, acquire)
    for (var k: u64 = 0; k < n; k += 1) {
        for (var j: u64 = 0; j < HAZARD_SLOTS; j += 1) {
            var p: u64 = atomic_load(h[0].slots[8 * k + j], acquire)
            if (p != 0) {
                seen[m] = p
                m += 1
            }
        }
    }
    var first: u64 = me * HAZARD_RETIRED
    var c: u64 = h[0].own[8 * me]
    var kept: u64 = 0
    for (var i: u64 = 0; i < c; i += 1) {
        var q: u64 = h[0].retired[first + i]
        var held: bool = 0
        for (var s: u64 = 0; s < m; s += 1) {
            if (seen[s] == q) {
                held = 1
            }
        }
        if (held) {
            h[0].retired[first + kept] = q
            kept += 1
        } else {
            free(h[0].ctx, q)
        }
    }
    h[0].own[8 * me] = kept
    return kept
}

/// p n'est plus atteignable (défait de la structure) : libéré par free(ctx, p) quand plus aucune
/// case ne le protège. La liste pleine, un balayage.
fn hazard_retire(h: ptr<Hazard>, me: u64, p: u64, comptime free: fn(u64, u64)) {
    var c: u64 = h[0].own[8 * me]
    h[0].retired[me * HAZARD_RETIRED + c] = p
    c += 1
    h[0].own[8 * me] = c
    if (c == HAZARD_RETIRED) {
        var kept: u64 = hazard_scan(h, me, free)
    }
}

/// tout libérer : plus aucun thread ne doit lire (après le join)
fn hazard_flush(h: ptr<Hazard>, comptime free: fn(u64, u64)) {
    for (var k: u64 = 0; k < HAZARD_THREADS; k += 1) {
        var c: u64 = h[0].own[8 * k]
        for (var i: u64 = 0; i < c; i += 1) {
            free(h[0].ctx, h[0].retired[k * HAZARD_RETIRED + i])
        }
        h[0].own[8 * k] = 0
    }
}

/// nœuds retirés pas encore libérés (tous les threads)
fn hazard_pending(h: ptr<Hazard>) -> u64 {
    var total: u64 = 0
    for (var k: u64 = 0; k < HAZARD_THREADS; k += 1) {
        total += h[0].own[8 * k]
    }
    return total
}
