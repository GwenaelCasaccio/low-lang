// Une pile sans verrou (Treiber) et les pointeurs protégés (std.hazard, #98).
//
// pop protège la tête (hazard_protect), la défait par un cas, puis la retire : elle n'est
// libérée qu'une fois aucune case ne la tient. Ici, libérer empoisonne le nœud (POISON dans sa
// valeur et son lien) et le compte : un thread qui lirait un nœud libéré verrait POISON, et le
// test le dirait.
//
//   cpu-lang test examples/hazard.cl    4 threads, 20 000 push et pop chacun, dans les deux
//                                       variantes : aucun poison lu, tout est libéré ; un thread
//                                       arrêté avec un nœud protégé ne retient que lui
//   cpu-lang sim examples/hazard.cl     @expect(races == 0) : chaque libération vient après les
//                                       lectures du nœud (co-simulé, #93)
//   cpu-lang bench examples/hazard.cl -f protect_fence --method tsc --uarch all   (puis
//                                       protect_asym) : la barrière, mesurée et simulée
//
// Le coût de la barrière, par pointeur protégé : protect_fence (xchg, swpal) moins protect_asym
// (mov, str), cycles par protection, une boucle de 1000 :
//                      Golden Cove     Gracemont     Neoverse N2
//   simulé             23 - 3 = 20     22 - 4 = 18   13 - 7 = 6
//   mesuré (tsc)       24 - 3 = 21     21 - 4 = 17   (pas de machine)
// La variante membarrier paie à la place un appel au noyau par balayage (membarrier_ns, mesuré
// par clock_gettime : le simulateur ne voit pas le noyau) : ≈ 60 ns quand le thread est seul,
// ≈ 860 ns (≈ 4000 cycles) quand trois autres threads tournent, une interruption chacun. Tous
// les HAZARD_RETIRED retraits : elle gagne quand chaque retrait vient après plus de ≈ 200
// protections (des parcours qui lisent beaucoup et retirent peu), pas sur cette pile (une
// protection par retrait).
//
// Les nœuds viennent d'un tableau découpé par thread (un incrément) : la libération ne les rend
// pas, pour que le poison reste visible. Un vrai programme les rendrait à un tas ou à un pool.

import std.hazard
import std.thread

const POISON = 16045690984833335022     // 0xdeadbeefdeadbeee

struct Node {
    value: u64
    next: u64            // l'adresse du suivant, 0 : le fond
}

// la tête de la pile, puis les compteurs, chacun sur sa ligne
struct Stack {
    head: u64
    _h: [u64; 7]
    freed: u64           // nœuds libérés
    _f: [u64; 7]
    poisoned: u64        // valeurs POISON lues : des nœuds lus après leur libération
    _p: [u64; 7]
    stop: u64            // 1 : le thread arrêté repart
    _s: [u64; 7]
    ready: u64           // 1 : le thread arrêté tient son nœud
    _r: [u64; 7]
    high: u64            // le plus de nœuds en attente vus par runner
}

// free(ctx, p) de std.hazard : ctx est la pile
fn free_node(ctx: u64, p: u64) {
    var n: ptr<Node> = ptr<Node>(p)
    n[0].value = POISON
    n[0].next = POISON
    var s: ptr<Stack> = ptr<Stack>(ctx)
    atomic_add(s[0].freed, 1)
}

fn push(s: ptr<Stack>, n: ptr<Node>) {
    var at: u64 = u64(n)
    var head: u64 = atomic_load(s[0].head, acquire)
    var done: bool = 0
    while (done == 0) {
        n[0].next = head
        done = cas(s[0].head, head, at)
        if (done == 0) {
            head = atomic_load(s[0].head, acquire)
        }
    }
}

// la valeur de la tête défaite, 0 : vide ; la tête protégée dans la case 0 de me
fn pop(s: ptr<Stack>, h: ptr<Hazard>, me: u64) -> u64 {
    var got: u64 = 0
    var head: u64 = 0
    if (h[0].asym == 1) {
        head = hazard_protect_asym(h, me, 0, &s[0].head)
    } else {
        head = hazard_protect(h, me, 0, &s[0].head)
    }
    while (head != 0) {
        var n: ptr<Node> = ptr<Node>(head)
        var next: u64 = n[0].next              // le nœud lu : il ne doit pas être libéré
        if (next == POISON) {                   // il l'est : lu après sa libération
            atomic_add(s[0].poisoned, 1)
        }
        var taken: bool = cas(s[0].head, head, next)
        if (taken) {
            got = n[0].value
            if (got == POISON) {
                atomic_add(s[0].poisoned, 1)
            }
            hazard_clear(h, me, 0)
            hazard_retire(h, me, head, free_node)
            head = 0
        } else if (h[0].asym == 1) {
            head = hazard_protect_asym(h, me, 0, &s[0].head)
        } else {
            head = hazard_protect(h, me, 0, &s[0].head)
        }
    }
    hazard_clear(h, me, 0)
    return got
}

// un thread : rounds push puis pop, ses nœuds pris dans nodes[0..rounds]
fn worker(s: ptr<Stack>, h: ptr<Hazard>, nodes: ptr<Node>, rounds: u64) {
    var me: u64 = hazard_register(h)
    for (var i: u64 = 0; i < rounds; i += 1) {
        nodes[i].value = i + 1
        push(s, &nodes[i])
        var v: u64 = pop(s, h, me)
    }
}

fn stack_init(s: ptr<Stack>) {
    s[0].head = 0
    s[0].freed = 0
    s[0].poisoned = 0
    s[0].stop = 0
    s[0].ready = 0
    s[0].high = 0
}

// quatre threads ; rend le nombre de nœuds libérés (tous, après le flush)
@data(rounds = 1000, asym = 0)
fn churn_4(s: ptr<Stack>, h: ptr<Hazard>, nodes: ptr<Node>, rounds: u64, asym: u64) -> u64 {
    stack_init(s)
    hazard_init(h, u64(s), asym)
    @expect(races == 0)                         // co-simulé : chaque libération après les lectures du nœud
    scope {
        spawn(stack = 16384) worker(s, h, &nodes[0], rounds)
        spawn(stack = 16384) worker(s, h, &nodes[rounds], rounds)
        spawn(stack = 16384) worker(s, h, &nodes[2 * rounds], rounds)
        spawn(stack = 16384) worker(s, h, &nodes[3 * rounds], rounds)
    }
    hazard_flush(h, free_node)
    var freed: u64 = atomic_load(s[0].freed, acquire)
    return freed
}

// un thread qui protège la tête et s'arrête là, jusqu'à ce que stop passe à 1
fn stalled(s: ptr<Stack>, h: ptr<Hazard>, held: ptr<Node>) {
    var me: u64 = hazard_register(h)
    held[0].value = 1
    push(s, held)
    var p: u64 = hazard_protect(h, me, 0, &s[0].head)
    atomic_store(s[0].ready, 1, release)
    var go: u64 = atomic_load(s[0].stop, acquire)
    while (go == 0) {
        pause()
        go = atomic_load(s[0].stop, acquire)
    }
    if (p != 0) {
        var n: ptr<Node> = ptr<Node>(p)
        if (n[0].value == POISON) {             // toujours lisible : protégé
            atomic_add(s[0].poisoned, 1)
        }
    }
    hazard_clear(h, me, 0)
}

// pendant ce temps : rounds push et pop, le maximum de nœuds en attente noté dans s.high
fn runner(s: ptr<Stack>, h: ptr<Hazard>, nodes: ptr<Node>, rounds: u64) {
    var ready: u64 = atomic_load(s[0].ready, acquire)
    while (ready == 0) {
        pause()
        ready = atomic_load(s[0].ready, acquire)
    }
    var me: u64 = hazard_register(h)
    var first: u64 = pop(s, h, me)              // le nœud tenu, défait et retiré : il attendra
    var high: u64 = 0
    for (var i: u64 = 0; i < rounds; i += 1) {
        nodes[i].value = i + 1
        push(s, &nodes[i])
        var v: u64 = pop(s, h, me)
        var now: u64 = hazard_pending(h)
        if (now > high) {
            high = now
        }
    }
    s[0].high = high
    atomic_store(s[0].stop, 1, release)
}

// un thread arrêté tient un nœud, un autre tourne : rend le maximum de nœuds en attente, borné
// par HAZARD_RETIRED et pas par rounds (avec des époques, un thread épinglé arrêté retiendrait tout)
fn bounded(s: ptr<Stack>, h: ptr<Hazard>, nodes: ptr<Node>, rounds: u64) -> u64 {
    stack_init(s)
    hazard_init(h, u64(s), 0)
    scope {
        spawn(stack = 16384) stalled(s, h, &nodes[rounds])
        spawn(stack = 16384) runner(s, h, nodes, rounds)
    }
    return s[0].high
}

// la barrière seule : rounds protections de la même tête, avec barrière (xchg, swpal)
@data(rounds = 1000)
fn protect_fence(s: ptr<Stack>, h: ptr<Hazard>, rounds: u64) -> u64 {
    var sum: u64 = 0
    for (var i: u64 = 0; i < rounds; i += 1) {
        sum += hazard_protect(h, 0, 0, &s[0].head)
    }
    return sum
}

// sans barrière : rounds protections de la variante membarrier (un mov, un str)
@data(rounds = 1000)
fn protect_asym(s: ptr<Stack>, h: ptr<Hazard>, rounds: u64) -> u64 {
    var sum: u64 = 0
    for (var i: u64 = 0; i < rounds; i += 1) {
        sum += hazard_protect_asym(h, 0, 0, &s[0].head)
    }
    return sum
}

// ce que paie un balayage de la variante : membarrier, rounds fois ; rend les nanosecondes par
// appel (mesurées par clock_gettime : le simulateur ne voit pas le noyau), 0 si le noyau refuse
fn membarrier_ns(rounds: u64) -> u64 {
    var ts: [i64; 2]
    var r: i64 = sys_membarrier(MEMBARRIER_CMD_REGISTER_PRIVATE_EXPEDITED, 0)
    var t0: i64 = sys_clock_gettime(CLOCK_MONOTONIC, &ts[0])
    var start: i64 = ts[0] * 1000000000 + ts[1]
    for (var i: u64 = 0; i < rounds; i += 1) {
        r |= sys_membarrier(MEMBARRIER_CMD_PRIVATE_EXPEDITED, 0)
    }
    var t1: i64 = sys_clock_gettime(CLOCK_MONOTONIC, &ts[0])
    var end: i64 = ts[0] * 1000000000 + ts[1]
    if (r != 0) {
        return 0
    }
    var spent: u64 = u64(end - start)
    var per: u64 = spent / rounds
    return per
}

test "4 threads, barrière : aucun nœud lu après sa libération, tous libérés" {
    var s: Stack
    var h: Hazard
    var nodes: [Node; 80000]
    var freed: u64 = churn_4(&s, &h, &nodes[0], 20000, 0)
    assert(s.poisoned == 0)
    assert(freed == 80000)
    assert(s.head == 0)
    assert(hazard_pending(&h) == 0)
}

test "4 threads, membarrier : aucun nœud lu après sa libération, tous libérés" {
    var s: Stack
    var h: Hazard
    var nodes: [Node; 80000]
    var freed: u64 = churn_4(&s, &h, &nodes[0], 20000, 1)
    assert(s.poisoned == 0)
    assert(freed == 80000)
    assert(s.head == 0)
}

test "un thread arrêté ne retient que son nœud : l'attente reste bornée" {
    var s: Stack
    var h: Hazard
    var nodes: [Node; 10001]
    var high: u64 = bounded(&s, &h, &nodes[0], 10000)
    assert(high < HAZARD_RETIRED)
    assert(s.poisoned == 0)
    assert(s.freed + hazard_pending(&h) == 10001)
    hazard_flush(&h, free_node)
    assert(s.freed == 10001)
}

test "membarrier : accepté par le noyau, quelques microsecondes" {
    var ns: u64 = membarrier_ns(100)
    assert(ns > 0)
}
