// std.rcu : RCU à états calmes (QSBR, #97). Des lecteurs sans aucune atomique ni barrière, des
// écrivains qui attendent une période de grâce avant de libérer.
//
//   import std.rcu
//   var r: Rcu
//   rcu_init(&r)
//   un lecteur : var me: u64 = rcu_register(&r)
//       var t: ptr<Table> = ptr<Table>(atomic_load(slot[0], consume))   // mov ; ldr
//       ... lire t ...                                                   // rien de plus
//       rcu_quiescent(&r, me)        // de temps en temps, hors de toute lecture : il ne tient plus rien
//       rcu_offline(&r, me)          // avant de dormir ou de finir : l'écrivain ne l'attend plus
//   un écrivain : atomic_store(slot[0], u64(neuve), release)   // publier
//       rcu_synchronize(&r)                                   // tous les lecteurs sont passés par un état calme
//       ... libérer l'ancienne ...
//
// Le principe : un compteur global, gp, et pour chaque lecteur la valeur de gp lue à son dernier
// état calme (0 : hors ligne). rcu_synchronize avance gp, puis attend que chaque lecteur en ligne
// ait signalé un état calme après : ce qu'il lisait avant ne peut plus être tenu.
//
// Le coût :
// - lire : atomic_load(slot[0], consume), un chargement simple (mov ; ldr) que la dépendance
//   d'adresse ordonne ; aucune atomique, aucune barrière (@expect(atomics_per_iter == 0)) ;
// - un état calme : deux mov et une barrière (mfence ; stlr + dmb ish), à amortir sur beaucoup de
//   lectures ;
// - rcu_synchronize : à l'écrivain, une attente de chaque lecteur.
// Chaque lecteur a son mot sur sa ligne : signaler un état calme ne touche la ligne de personne.
//
// L'écrivain qui est aussi lecteur se met hors ligne (rcu_offline) avant rcu_synchronize, sinon
// il s'attendrait lui-même.
@safety(ptr)
const RCU_THREADS = 16         // lecteurs inscrits au plus

struct Rcu {
    gp: u64                                     // ligne 1 : la période de grâce, avancée par l'écrivain
    _g: [u64; 7]
    n: u64                                      // ligne 2 : les lecteurs inscrits
    _n: [u64; 7]
    calm: [u64; 128]                            // le lecteur k en calm[8 * k] : gp à son dernier état calme, 0 hors ligne
}

fn rcu_init(r: ptr<Rcu>) {
    r[0].gp = 1
    r[0].n = 0
    for (var k: u64 = 0; k < 128; k += 1) {
        r[0].calm[k] = 0
    }
}

/// un état calme : le lecteur me ne tient plus rien de ce qu'il a lu avant
fn rcu_quiescent(r: ptr<Rcu>, me: u64) {
    var g: u64 = atomic_load(r[0].gp, relaxed)
    atomic_store(r[0].calm[8 * me], g, release)  // ses lectures d'avant, avant ce mot
    fence()                                     // ses lectures d'après, après lui
}

/// le numéro du lecteur qui appelle, en ligne ; plus de RCU_THREADS : arrêt (ud2)
fn rcu_register(r: ptr<Rcu>) -> u64 {
    var me: u64 = atomic_add(r[0].n, 1)
    @branch(check)
    @cold
    if (me >= RCU_THREADS) {
        ud2
    }
    rcu_quiescent(r, me)
    return me
}

/// hors ligne : rcu_synchronize ne l'attend plus ; il ne lit plus rien jusqu'à rcu_online
fn rcu_offline(r: ptr<Rcu>, me: u64) {
    atomic_store(r[0].calm[8 * me], 0, release)
}

fn rcu_online(r: ptr<Rcu>, me: u64) {
    rcu_quiescent(r, me)
}

/// attendre une période de grâce : chaque lecteur en ligne est passé par un état calme après
/// l'appel. Ce qui fut défait (dépublié) avant ne peut plus être lu : on peut le libérer.
fn rcu_synchronize(r: ptr<Rcu>) {
    fence()                                     // la dépublication, avant la lecture des mots
    var old: u64 = atomic_add(r[0].gp, 1)
    var g: u64 = old + 1
    var n: u64 = atomic_load(r[0].n, acquire)
    for (var k: u64 = 0; k < n; k += 1) {
        var seen: u64 = atomic_load(r[0].calm[8 * k], acquire)
        while (seen != 0 && seen < g) {
            pause()
            seen = atomic_load(r[0].calm[8 * k], acquire)
        }
    }
}

/// la période de grâce en cours (pour les tests)
fn rcu_period(r: ptr<Rcu>) -> u64 {
    var g: u64 = atomic_load(r[0].gp, acquire)
    return g
}
