// std.epoch : récupération par époques (EBR, #96), l'autre façon de libérer ce qu'une structure
// sans verrou a retiré (crossbeam-epoch), sans compter les références.
//
//   import std.epoch
//   var e: Epoch
//   epoch_init(&e, ctx)                       // ctx : ce que reçoit la fonction de libération
//   chaque thread : var me: u64 = epoch_register(&e)
//   une opération : epoch_pin(&e, me) ; ... lire, défaire des liens ... ; epoch_unpin(&e, me)
//   un nœud défait (plus atteignable) : epoch_retire(&e, me, u64(p), free)   // free(ctx, p) plus tard
//   à la fin, plus personne d'épinglé : epoch_flush(&e, free)
//
// L'époque globale avance de 1 quand tous les threads épinglés l'ont vue. Un thread épinglé à
// l'époque g ne lit que des nœuds encore atteignables à g, ou retirés à g ou g - 1 : un nœud
// retiré à l'époque x n'est libéré qu'une fois la globale à x + 2. Chaque thread a trois sacs,
// un par époque modulo 3 : quand la globale arrive à g, le sac g mod 3 tient ce qui fut retiré à
// g - 3 ou avant, libérable. Un sac plein fait avancer l'époque (et attend qu'elle avance : un
// thread épinglé à l'époque d'avant doit d'abord finir son opération).
//
// Le coût :
// - épingler : une écriture par opération, pas par pointeur (atomic_swap seq_cst : xchg sur
//   x86-64, swpal sur aarch64 ; une barrière complète, la lecture des nœuds ne passe pas avant) ;
// - désépingler : une écriture release (un mov, un stlr) ;
// - retirer : une écriture dans le sac ; tous les EPOCH_BAG retraits, un passage sur les threads.
// Chaque thread a son mot sur sa ligne (lue par ceux qui font avancer l'époque), et ses sacs
// sur une autre, à lui seul : épingler ni retirer ne font voyager la ligne d'un autre.
//
// free est une fonction `fn f(ctx: u64, p: u64)`, donnée à la compilation : son appel est recopié.
@safety(ptr)
const EPOCH_THREADS = 16       // threads inscrits au plus
const EPOCH_BAG = 64           // nœuds retirés par sac, par thread

struct Epoch {
    global: u64                                 // ligne 1 : l'époque, avancée par cas
    _g: [u64; 7]
    n: u64                                      // ligne 2 : les threads inscrits
    ctx: u64                                    // donné à free
    _c: [u64; 6]
    locals: [u64; 128]                          // le mot du thread k en locals[8 * k] : (g << 1) | 1 épinglé, 0 sinon
    own: [u64; 128]                             // le thread k, sa ligne à lui : own[8 * k + j] l'époque de son sac j, own[8 * k + 4 + j] ses nœuds
    bags: [u64; 3072]                           // EPOCH_BAG nœuds par sac
}

fn epoch_init(e: ptr<Epoch>, ctx: u64) {
    e[0].global = 0
    e[0].n = 0
    e[0].ctx = ctx
    for (var k: u64 = 0; k < 128; k += 1) {
        e[0].locals[k] = 0
    }
    for (var w: u64 = 0; w < 128; w += 1) {
        e[0].own[w] = 0
    }
}

/// le numéro du thread qui appelle, pour pin, unpin, retire ; plus de EPOCH_THREADS : arrêt (ud2)
fn epoch_register(e: ptr<Epoch>) -> u64 {
    var me: u64 = atomic_add(e[0].n, 1)
    @branch(check)
    @cold
    if (me >= EPOCH_THREADS) {
        ud2
    }
    return me
}

/// épingler : les nœuds lus jusqu'à unpin ne seront pas libérés
fn epoch_pin(e: ptr<Epoch>, me: u64) {
    var g: u64 = atomic_load(e[0].global, relaxed)
    var mark: u64 = (g << 1) | 1
    var old: u64 = atomic_swap(e[0].locals[8 * me], mark)
}

fn epoch_unpin(e: ptr<Epoch>, me: u64) {
    atomic_store(e[0].locals[8 * me], 0, release)
}

/// l'époque avance si chaque thread épinglé l'a vue ; 1 : avancée (par lui ou un autre)
fn epoch_try_advance(e: ptr<Epoch>) -> bool {
    var g: u64 = atomic_load(e[0].global, acquire)
    var n: u64 = atomic_load(e[0].n, acquire)
    for (var k: u64 = 0; k < n; k += 1) {
        var mark: u64 = atomic_load(e[0].locals[8 * k], acquire)
        if ((mark & 1) == 1) {
            if ((mark >> 1) != g) {
                return 0
            }
        }
    }
    var next: u64 = g + 1
    var moved: bool = cas(e[0].global, g, next)
    if (moved == 0) {
        var now: u64 = atomic_load(e[0].global, acquire)
        if (now != g) {
            return 1                            // un autre l'a avancée
        }
        return 0
    }
    return 1
}

// le sac j du thread me vidé : free sur chacun de ses nœuds
fn _epoch_empty(e: ptr<Epoch>, me: u64, j: u64, comptime free: fn(u64, u64)) {
    var at: u64 = 8 * me + 4 + j
    var c: u64 = e[0].own[at]
    var first: u64 = (3 * me + j) * EPOCH_BAG
    for (var i: u64 = 0; i < c; i += 1) {
        free(e[0].ctx, e[0].bags[first + i])
    }
    e[0].own[at] = 0
}

// le sac de l'époque g, vidé s'il tient des nœuds d'une époque d'avant (g - 3 ou moins) ; rend
// le nombre de ses nœuds
fn _epoch_bag(e: ptr<Epoch>, me: u64, g: u64, comptime free: fn(u64, u64)) -> u64 {
    var j: u64 = g % 3
    var at: u64 = 8 * me + j
    if (e[0].own[at] != g) {
        _epoch_empty(e, me, j, free)
        e[0].own[at] = g
    }
    return e[0].own[at + 4]
}

/// p n'est plus atteignable (défait de la structure) : libéré par free(ctx, p) quand plus aucun
/// thread épinglé ne peut le lire. À appeler épinglé.
fn epoch_retire(e: ptr<Epoch>, me: u64, p: u64, comptime free: fn(u64, u64)) {
    var g: u64 = atomic_load(e[0].global, acquire)
    var c: u64 = _epoch_bag(e, me, g, free)
    // plein : l'époque doit avancer. Épinglé à g, elle ne va pas au-delà de g + 1 (ce thread ne l'a
    // pas vue) ; le sac de g + 1 tient ce qui fut retiré à g - 2, libérable. p y est rangé plus
    // tard qu'il ne fut retiré : libéré plus tard, jamais plus tôt. Pas de nouvel épinglage : les
    // nœuds lus à g par cette opération doivent survivre.
    while (c == EPOCH_BAG) {
        var moved: bool = epoch_try_advance(e)
        var now: u64 = atomic_load(e[0].global, acquire)
        if (now == g) {
            pause()                             // un thread épinglé à g - 1 : il finira son opération
            continue
        }
        g = now
        c = _epoch_bag(e, me, g, free)
    }
    var j: u64 = g % 3
    e[0].bags[(3 * me + j) * EPOCH_BAG + c] = p
    e[0].own[8 * me + 4 + j] = c + 1
    if (c + 1 == EPOCH_BAG / 2) {               // à mi-sac : tenter d'avancer, sans attendre
        var tried: bool = epoch_try_advance(e)
    }
}

/// tout libérer : plus aucun thread ne doit être épinglé (après le join)
fn epoch_flush(e: ptr<Epoch>, comptime free: fn(u64, u64)) {
    for (var k: u64 = 0; k < EPOCH_THREADS; k += 1) {
        for (var j: u64 = 0; j < 3; j += 1) {
            _epoch_empty(e, k, j, free)
        }
    }
}

/// nœuds retirés pas encore libérés (tous les threads)
fn epoch_pending(e: ptr<Epoch>) -> u64 {
    var total: u64 = 0
    for (var k: u64 = 0; k < EPOCH_THREADS; k += 1) {
        total += e[0].own[8 * k + 4] + e[0].own[8 * k + 5] + e[0].own[8 * k + 6]
    }
    return total
}
