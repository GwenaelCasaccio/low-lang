// Opérations atomiques : un élément de la mémoire lu, modifié et écrit d'un seul geste, que
// les autres cœurs voient en entier ou pas du tout. Chacune est seule sur sa ligne :
//
//   atomic_add(c[i], v)            x86 : lock add [m], v       aarch64 : ldaddal v, xzr, [m]
//   old = atomic_add(c[i], v)            lock xadd [m], r (r : l'ancienne valeur)   ldaddal v, old, [m]
//   ok = cas(c[i], attendu, neuf)        lock cmpxchg [m], r (attendu dans rax) + sete
//                                        aarch64 : casal + cmp + cset
//   fence()                              mfence                aarch64 : dmb ish
//
// L'ordre est le plus strict (seq_cst) : le lock de x86 est une barrière complète, ldaddal et
// casal ont acquire + release. Le prix, sur un seul cœur, sans personne d'autre sur la ligne :
// une opération verrouillée attend que tout ce qui la précède soit fini (le store buffer
// vidé), et aucune autre ne commence avant qu'elle ait fini. Mesuré sur un i7-1260P : 18
// cycles par lock add, sur le P-core comme sur l'E-core ; mfence 39 cycles sur le P-core, 16
// sur l'E-core. Les loads d'autres cellules continuent pendant ce temps.

// un compteur partagé, incrémenté à chaque tour : 18 cycles par tour, quoi qu'on fasse autour
@data(n = 4096)
fn count_shared(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(atomics_per_iter == 1)
    @expect(bottleneck == atomiques)
    @expect(golden_cove: cycles_per_iter >= 17)   // 18 mesurés
    @expect(gracemont: cycles_per_iter >= 17)
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}

// le même compte, gardé dans un registre et publié une fois à la fin : un cycle par tour
@data(n = 4096)
fn count_batched(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    var k: u64 = 0
    @expect(atomics_per_iter <= 0.01)             // l'atomique est après la boucle
    @expect(cycles_per_iter <= 1.5)
    do {
        k += 1
        i += 1
    } while (i < n)
    atomic_add(c[0], k)
}

// deux cellules indépendantes ne vont pas plus vite : les opérations verrouillées passent
// l'une après l'autre (36 cycles), même sans lien entre elles
@data(n = 4096)
fn two_counters(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(bottleneck == atomiques)
    @expect(golden_cove: cycles_per_iter >= 34)   // 36 mesurés
    do {
        atomic_add(c[0], 1)
        atomic_add(c[8], 1)
        i += 1
    } while (i < n)
}

// un ticket : l'ancienne valeur revient (lock xadd), le tour suivant en dépend
@data(n = 4096)
fn tickets(c: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    var last: u64 = 0
    @expect(bottleneck == atomiques)
    do {
        last = atomic_add(c[0], 1)
        i += 1
    } while (i < n)
    return last
}

// une écriture puis une barrière : la valeur est visible des autres cœurs avant la suite
@data(n = 4096)
fn publish(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(bottleneck == atomiques)
    @expect(golden_cove: cycles_per_iter >= 43)   // 45 mesurés : 39 de mfence, 6 pour écrire le store
    @expect(gracemont: cycles_per_iter <= 26)     // 24 mesurés : mfence ne coûte que 16 sur l'E-core
    do {
        c[i] = i
        fence()
        i += 1
    } while (i < n)
}

// --- l'ordre ---------------------------------------------------------------------------------
// atomic_store(c[i], v, release) : les écritures d'avant sont visibles avant celle-ci ;
// atomic_load(c[i], acquire) : les lectures d'après voient ce qui précédait l'écriture lue. Sur
// x86 (TSO), chaque store garde l'ordre et chaque load acquiert : release et acquire sont un mov
// simple, gratuits. Sur aarch64 l'ordre se paie : stlr, ldapr (ldar pour seq_cst).
//
//                       x86                    aarch64
//   load relaxed        mov                    ldr
//   load acquire        mov                    ldapr
//   load seq_cst        mov                    ldar
//   store relaxed       mov                    str
//   store release       mov                    stlr
//   store seq_cst       lock xchg              stlr
//   atomic_add relaxed  lock add               ldadd   (acquire ldadda, release ldaddl)

// publier une valeur : la donnée, puis le drapeau en release. Sur x86 le même mov qu'un store
// simple (3,3 cycles mesurés dans les deux cas) ; un store seq_cst (lock xchg) coûte 22, un
// fence() 45. publishes(c before flag) le vérifie à la compilation, pour la cible : avec
// flag[0] = i, il passe sur x86 (TSO) et refuse sur aarch64
@data(n = 4096)
fn publish_release(c: ptr<u64>, flag: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(publishes(c before flag))             // flag[0] = i suffirait sur x86, pas sur aarch64
    @expect(atomics_per_iter == 1)
    do {
        c[i] = i
        atomic_store(flag[0], i, release)
        i += 1
    } while (i < n)
}

// le même drapeau en seq_cst : un load d'après ne doit pas passer devant le store. x86 ne le
// garantit qu'avec un verrou (lock xchg) ; aarch64 avec stlr, que ldar attend
@data(n = 4096)
fn publish_seq_cst(c: ptr<u64>, flag: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(golden_cove: bottleneck == atomiques)   // 22,4 mesurés : 17 de lock xchg, puis le store
    @expect(gracemont: bottleneck == atomiques)     // 19,4 : le store se superpose au lock xchg
    do {
        c[i] = i
        atomic_store(flag[0], i)
        i += 1
    } while (i < n)
}

// lire le drapeau en acquire, puis la donnée : sur x86 deux mov
@data(n = 4096)
fn consume_acquire(c: ptr<u64>, flag: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    var s: u64 = 0
    @expect(atomics_per_iter == 1)
    do {
        var f: u64 = atomic_load(flag[0], acquire)
        var x: u64 = c[i]
        s += x + f
        i += 1
    } while (i < n)
    return s
}

// un compteur de statistiques, relaxed : aucun ordre demandé. x86 ne sait faire que lock add ;
// aarch64 a ldadd, sans barrière
@data(n = 4096)
fn count_relaxed(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(atomics_per_iter == 1)
    do {
        atomic_add(c[0], 1, relaxed)
        i += 1
    } while (i < n)
}

// lire, calculer, remplacer si personne n'a écrit entre-temps (cas) : la boucle de retry
// s'arrête au premier essai tant qu'aucun autre cœur ne touche la cellule
fn add_twice(c: ptr<u64>) -> u64 {
    var old: u64 = 0
    var ok: bool = 0
    do {
        old = c[0]
        var new: u64 = old * 2
        ok = cas(c[0], old, new)
    } while (ok == 0)
    return old
}

// --- plusieurs cœurs ------------------------------------------------------------------------
// @data(threads = 4) : 4 cœurs exécutent la même boucle au même rythme ; c.stride = k : le cœur
// t sur c + t*k octets (sans stride : la même cellule). `cpu-lang bench` les lance vraiment sur
// 4 cœurs (un thread par cœur, une barrière avant chaque appel) et mesure le cœur 0.
//
// Une opération verrouillée prend la ligne au cœur qui l'a écrite (≈30 cycles de transfert),
// puis s'exécute ; les cœurs passent l'un après l'autre : chacun attend 4 × (18 + 33) cycles.

// le compteur partagé : un seul pour 4 cœurs
@data(n = 4096, threads = 4)
fn shared_by_4(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(races_per_iter == 0)                  // disputée, mais atomique : pas de course
    @expect(contended_per_iter >= 0.9)
    @expect(bottleneck == atomiques)
    @expect(golden_cove: cycles_per_iter >= 150)
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}

// le même compteur, avec un += simple : plus rapide (1,4 cycle mesuré, chaque cœur relit sa propre
// valeur dans son store buffer), mais faux. Deux cœurs lisent la même valeur, ajoutent 1,
// écrivent : un incrément est perdu. races_per_iter le voit, le conseil nomme la ligne
@data(n = 4096, threads = 4)
fn racy_by_4(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(races_per_iter >= 0.9)                // shared_by_4 : races_per_iter == 0
    @expect(atomics_per_iter == 0)
    do {
        c[0] += 1
        i += 1
    } while (i < n)
}

// une cellule par cœur, mais dans la même ligne (8 o d'écart) : le même prix, la ligne voyage
@data(n = 4096, threads = 4, c.stride = 8)
fn same_line_4(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(contended_per_iter >= 0.9)
    @expect(golden_cove: cycles_per_iter >= 150)
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}

// une ligne par cœur (64 o d'écart) : chacun garde la sienne, 18 cycles comme seul
@data(n = 4096, threads = 4, c.stride = 64)
fn own_line_4(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(own_lines)                            // vérifié à la compilation : stride 64, c[0] dedans
    @expect(contended_per_iter == 0)
    @expect(golden_cove: cycles_per_iter <= 25)
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}

// lire, ajouter, cas, recommencer si un autre cœur a écrit entre-temps : la ligne vient deux fois
// (le load, puis le cas), et une partie des cas échoue et recommence (285 à 655 cycles mesurés
// sur 4 P-cores, 391 simulés)
@data(n = 4096, threads = 4, c = uniform(0, 0))
fn cas_by_4(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    var ok: bool = 0
    var old: u64 = 0
    @expect(contended_per_iter >= 0.9)
    @expect(races_per_iter == 0)                  // le load de c[0] est simple, mais aucun store simple
    do {
        do {
            old = c[0]
            var new: u64 = old + 1
            ok = cas(c[0], old, new)
        } while (ok == 0)
        i += 1
    } while (i < n)
}

test "atomic_add rend l'ancienne valeur" {
    var c: [u64; 16]
    c[0] = 5
    c[8] = 0
    assert(tickets(c, 3) == 7)
    assert(c[0] == 8)
    two_counters(c, 2)
    assert(c[0] == 10)
    assert(c[8] == 2)
    count_batched(c, 6)
    assert(c[0] == 16)
}

test "atomic_load, atomic_store et les ordres" {
    var c: [u64; 16]
    var f: [u64; 8]
    publish_release(c, f, 3)
    assert(f[0] == 2)
    assert(c[2] == 2)
    publish_seq_cst(c, f, 5)
    assert(f[0] == 4)
    assert(consume_acquire(c, f, 3) == 15)
    c[0] = 0
    count_relaxed(c, 7)
    assert(c[0] == 7)
}

test "cas remplace la valeur attendue" {
    var c: [u64; 1]
    c[0] = 21
    assert(add_twice(c) == 21)
    assert(c[0] == 42)
}
