// Une pile sans verrou (Treiber) et la récupération par époques (std.epoch, #96).
//
// pop défait la tête par un cas, puis la retire : elle n'est libérée qu'une fois aucun thread
// épinglé ne peut plus la lire. Ici, libérer empoisonne le nœud (POISON dans sa valeur et son
// lien) et le compte : un thread qui lirait un nœud libéré verrait POISON, et le test le dirait.
//
//   cpu-lang test examples/epoch.cl     4 threads, 20 000 push et pop chacun : aucun poison lu,
//                                       tout retiré est libéré après epoch_flush
//   cpu-lang sim examples/epoch.cl      @expect(races == 0) : chaque libération vient après les
//                                       lectures du nœud (co-simulé, #93)
//
// Le coût (simulateur, Golden Cove) : un thread seul, 72 cycles par push + pop, 31 sans époques
// (≈ 41 cycles, surtout le xchg de epoch_pin). À 4 threads, c'est la ligne de la tête qui coûte :
// ils attendent des lignes 93 % du temps, 96 % déjà sans époques.
//
// Les nœuds viennent d'un tableau découpé par thread (un incrément) : la libération ne les rend
// pas, pour que le poison reste visible. Un vrai programme les rendrait à un tas ou à un pool.

import std.epoch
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
}

// free(ctx, p) de std.epoch : ctx est la pile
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

// la valeur de la tête défaite, 0 : vide ; épinglé de la lecture de la tête au retrait
fn pop(s: ptr<Stack>, e: ptr<Epoch>, me: u64) -> u64 {
    epoch_pin(e, me)
    var head: u64 = atomic_load(s[0].head, acquire)
    var got: u64 = 0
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
            epoch_retire(e, me, head, free_node)
            head = 0
        } else {
            head = atomic_load(s[0].head, acquire)
        }
    }
    epoch_unpin(e, me)
    return got
}

// un thread : rounds push puis pop, ses nœuds pris dans nodes[0..rounds]
fn worker(s: ptr<Stack>, e: ptr<Epoch>, nodes: ptr<Node>, rounds: u64) {
    var me: u64 = epoch_register(e)
    for (var i: u64 = 0; i < rounds; i += 1) {
        nodes[i].value = i + 1
        push(s, &nodes[i])
        var v: u64 = pop(s, e, me)
    }
}

fn stack_init(s: ptr<Stack>) {
    s[0].head = 0
    s[0].freed = 0
    s[0].poisoned = 0
}

// quatre threads ; rend le nombre de nœuds libérés (tous, après le flush)
@data(rounds = 1000)
fn churn_4(s: ptr<Stack>, e: ptr<Epoch>, nodes: ptr<Node>, rounds: u64) -> u64 {
    stack_init(s)
    epoch_init(e, u64(s))
    @expect(races == 0)                         // co-simulé : chaque libération après les lectures du nœud
    scope {
        spawn(stack = 16384) worker(s, e, &nodes[0], rounds)
        spawn(stack = 16384) worker(s, e, &nodes[rounds], rounds)
        spawn(stack = 16384) worker(s, e, &nodes[2 * rounds], rounds)
        spawn(stack = 16384) worker(s, e, &nodes[3 * rounds], rounds)
    }
    epoch_flush(e, free_node)
    var freed: u64 = atomic_load(s[0].freed, acquire)
    return freed
}

// un thread seul : ce que coûtent pin, unpin et retire à chaque pop
@data(rounds = 1000)
fn alone(s: ptr<Stack>, e: ptr<Epoch>, nodes: ptr<Node>, rounds: u64) -> u64 {
    stack_init(s)
    epoch_init(e, u64(s))
    worker(s, e, nodes, rounds)
    return epoch_pending(e)
}

test "4 threads : aucun nœud lu après sa libération, tous libérés" {
    var s: Stack
    var e: Epoch
    var nodes: [Node; 80000]
    var freed: u64 = churn_4(&s, &e, &nodes[0], 20000)
    assert(s.poisoned == 0)
    assert(freed == 80000)
    assert(s.head == 0)
    assert(epoch_pending(&e) == 0)
}

test "un thread : les sacs se vident en route" {
    var s: Stack
    var e: Epoch
    var nodes: [Node; 1000]
    var pending: u64 = alone(&s, &e, &nodes[0], 1000)
    assert(pending <= 3 * EPOCH_BAG)            // au plus ses trois sacs
    assert(s.freed + pending == 1000)
}
