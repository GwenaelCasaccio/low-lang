// Une table lue très souvent, changée rarement : std.rcu (#97).
//
// Trois lecteurs cherchent dans la table publiée, sans atomique ni barrière : chaque recherche
// relit le pointeur par atomic_load(slot[0], consume), un mov (ldr sur aarch64). Tous les 64 tours,
// un état calme. L'écrivain construit la table suivante dans l'autre tampon, la publie, attend
// la période de grâce (rcu_synchronize), puis empoisonne l'ancienne : un lecteur qui la lirait
// encore verrait POISON, et le test le dirait.
//
//   cpu-lang test examples/rcu.cl     aucun POISON lu, sur x86-64 et aarch64
//   cpu-lang sim examples/rcu.cl      la boucle des lecteurs : @expect(atomics_per_iter == 0) ;
//                                     @expect(races == 0) sur le scope (co-simulé, #93)

import std.rcu
import std.thread

const POISON = 16045690984833335022     // 0xdeadbeefdeadbeee
const ENTRIES = 64

struct Shared {
    slot: u64            // la table publiée : son adresse
    _s: [u64; 7]
    stop: u64            // 1 : les lecteurs finissent
    _t: [u64; 7]
    bad: u64             // POISON lus : des lectures après la libération
    _b: [u64; 7]
    found: u64           // recherches faites, tous les lecteurs
    _f: [u64; 7]
}

// 64 recherches dans la table publiée ; rend le nombre de POISON vus. Ni atomique, ni barrière :
// le chargement consume est un mov.
@data(rounds = 64)
fn lookups(sh: ptr<Shared>, key: u64, rounds: u64) -> u64 {
    var bad: u64 = 0
    @expect(atomics_per_iter == 0)
    for (var i: u64 = 0; i < rounds; i += 1) {
        var at: u64 = atomic_load(sh[0].slot, consume)
        var t: ptr<u64> = ptr<u64>(at)
        var v: u64 = t[(key + i) & (ENTRIES - 1)]
        if (v == POISON) {
            bad += 1
        }
    }
    return bad
}

fn reader(r: ptr<Rcu>, sh: ptr<Shared>, seed: u64) {
    var me: u64 = rcu_register(r)
    var bad: u64 = 0
    var done: u64 = 0
    var turns: u64 = 0
    var key: u64 = seed
    while (done == 0) {
        bad += lookups(sh, key, 64)
        key += 17
        turns += 1
        rcu_quiescent(r, me)                     // il ne tient plus la table
        done = atomic_load(sh[0].stop, acquire)
    }
    rcu_offline(r, me)
    atomic_add(sh[0].bad, bad)
    var looked: u64 = turns * 64
    atomic_add(sh[0].found, looked)
}

// updates nouvelles tables, dans deux tampons à tour de rôle
fn writer(r: ptr<Rcu>, sh: ptr<Shared>, tables: ptr<u64>, updates: u64) {
    for (var u: u64 = 1; u <= updates; u += 1) {
        var fresh: ptr<u64> = &tables[(u & 1) * ENTRIES]
        var old: ptr<u64> = &tables[((u + 1) & 1) * ENTRIES]
        for (var i: u64 = 0; i < ENTRIES; i += 1) {
            fresh[i] = u
        }
        var at: u64 = u64(fresh)
        atomic_store(sh[0].slot, at, release)    // publier
        rcu_synchronize(r)                       // plus aucun lecteur ne tient l'ancienne
        for (var j: u64 = 0; j < ENTRIES; j += 1) {
            old[j] = POISON
        }
    }
    atomic_store(sh[0].stop, 1, release)
}

fn shared_init(sh: ptr<Shared>, tables: ptr<u64>) {
    for (var i: u64 = 0; i < 2 * ENTRIES; i += 1) {
        tables[i] = 0
    }
    sh[0].slot = u64(&tables[0])                 // le tampon 0 ; la mise à jour 1 écrit le 1
    sh[0].stop = 0
    sh[0].bad = 0
    sh[0].found = 0
}

// trois lecteurs, un écrivain ; rend les POISON lus
@data(updates = 30)
fn table_4(r: ptr<Rcu>, sh: ptr<Shared>, tables: ptr<u64>, updates: u64) -> u64 {
    rcu_init(r)
    shared_init(sh, tables)
    @expect(races == 0)                          // co-simulé : chaque empoisonnement après les lectures
    scope {
        spawn(stack = 16384) reader(r, sh, 1)
        spawn(stack = 16384) reader(r, sh, 2)
        spawn(stack = 16384) reader(r, sh, 3)
        spawn(stack = 16384) writer(r, sh, tables, updates)
    }
    var bad: u64 = atomic_load(sh[0].bad, acquire)
    return bad
}

test "3 lecteurs, 2000 tables : aucune lue après sa libération" {
    var r: Rcu
    var sh: Shared
    var tables: [u64; 128]
    assert(table_4(&r, &sh, &tables[0], 2000) == 0)
    assert(sh.found > 0)
    assert(rcu_period(&r) == 2001)
}

test "un écrivain sans lecteur n'attend personne" {
    var r: Rcu
    rcu_init(&r)
    var me: u64 = rcu_register(&r)
    rcu_offline(&r, me)
    rcu_synchronize(&r)
    rcu_synchronize(&r)
    assert(rcu_period(&r) == 3)
}
