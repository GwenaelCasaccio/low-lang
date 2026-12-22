// rc<T, biased> : le comptage biaisé (Choi, Shull, Torrellas, PACT 2018 ; std.rc, #100).
//
// Un objet partagé entre threads est souvent pris et lâché surtout par celui qui l'a créé.
// rc<T, shared> paie un atomique à chaque prise et chaque lâcher (lock add ; ldadd), même
// quand personne d'autre n'y touche. rc<T, biased> tient deux comptes dans l'en-tête du bloc :
// - le compte biaisé, celui du thread propriétaire (le créateur) : add et sub simples ;
// - le compte partagé, celui des autres threads : atomique.
// Chaque prise regarde d'abord si le thread courant est le propriétaire : l'adresse de sa
// variable tls _rc_me, une lecture de fs:0 (tpidr_el0) et une comparaison.
//
// Une référence donnée à un thread (spawn) passe au compte partagé : rc_clone(t) en argument
// prend directement une part partagée ; une variable donnée part du compte biaisé au partagé.
// Ranger un rc<T, biased> en mémoire (un champ, un tableau) est refusé : un autre thread
// pourrait le lâcher sans passer par un spawn. Quand le compte biaisé tombe à 0, le
// propriétaire le fusionne dans le partagé ; le dernier lâcher, d'où qu'il vienne, rend le bloc.
//
// - contended : le propriétaire prend et lâche la table pendant que trois autres threads en
//   font autant : à la fin, son compte est revenu à 1 ;
// - handoff : le propriétaire donne son unique référence à un thread, qui la lâche : le bloc
//   est rendu là-bas ;
// - owner_loop : la boucle du propriétaire sur un rc<Cell, shared>. explore compare les trois
//   comptages, qu'il récrit dans le type (--set rc.Cell=...) :
//
//   cpu-lang test examples/rc_biased.cl     sur x86-64 et aarch64
//   cpu-lang explore examples/rc_biased.cl -f owner_loop --set rc.Cell=local,shared,biased
//       cycles par tour (simulés ; -u gracemont, -t aarch64)   local   shared   biased
//       Golden Cove                                               13       42       13
//       Gracemont                                                 12       39       12
//       Neoverse N2                                               12       26       12
//   cpu-lang build examples/rc_biased.cl -o rc_biased && ./rc_biased
//       ns par prise + lâcher du propriétaire, i5-12600K, meilleur de 5 (rc<Table, shared>
//       pour la ligne shared : le même fichier, le type changé) :
//                        seul   1 autre   2 autres   3 autres
//       shared, P-core   10-13   58-119    92-112   127-140
//       biased, P-core     2.0      5.5       9.3      9-16
//       shared, E-core    13.5      104       163       218
//       biased, E-core     2.4       17        27        40
//   Seul, le biaisé va 5 à 6 fois plus vite ; sous contention, 10 fois sur P-core et 5 à 6 fois
//   sur E-core. Il ralentit aussi : son compte est sur la même ligne de cache que le compte
//   partagé, que les autres font passer de cœur en cœur.

import std.io
import std.rc
import std.sys
import std.thread

struct Table {
    sum: u64
    _t: [u64; 7]
}

fn keep(t: rc<Table, biased>) -> rc<Table, biased> {
    return t
}

// un autre thread : ses prises et lâchers vont au compte partagé
fn reader(t: rc<Table, biased>, rounds: u64, out: ptr<u64>) {
    var s: u64 = 0
    for (var i: u64 = 0; i < rounds; i += 1) {
        var mine: rc<Table, biased> = keep(rc_clone(t))
        s += mine[0].sum
        rc_drop(mine)
    }
    out[0] = s
    rc_drop(t)
}

// le propriétaire : les siennes au compte biaisé, sans atomique
fn owner(t: rc<Table, biased>, rounds: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < rounds; i += 1) {
        var mine: rc<Table, biased> = keep(rc_clone(t))
        s += mine[0].sum
        rc_drop(mine)
    }
    rc_drop(t)
    return s
}

// la somme lue par les quatre, et le compte à la fin (1, en milliards)
fn contended(h: ptr<Heap>, rounds: u64) -> u64 {
    var t: rc<Table, biased> = rc_new(Table, h)
    t[0].sum = 1
    var parts: [u64; 4]
    scope {
        spawn(stack = 16384) reader(rc_clone(t), rounds, &parts[0])
        spawn(stack = 16384) reader(rc_clone(t), rounds, &parts[1])
        spawn(stack = 16384) reader(rc_clone(t), rounds, &parts[2])
        parts[3] = owner(rc_clone(t), rounds)
    }
    var n: u64 = rc_count(t)
    rc_drop(t)
    return parts[0] + parts[1] + parts[2] + parts[3] + n * 1000000000
}

fn handoff(h: ptr<Heap>) -> u64 {
    var t: rc<Table, biased> = rc_new(Table, h)
    t[0].sum = 7
    var got: u64 = 0
    scope {
        spawn(stack = 16384) reader(t, 3, &got)
    }
    return got
}

// --- explore : la boucle du propriétaire, seule -------------------------------------------

struct Cell {
    sum: u64
    _c: [u64; 7]
}

fn keep_cell(c: rc<Cell, shared>) -> rc<Cell, shared> {
    return c
}

@data(n = 1000)
fn owner_loop(n: u64) -> u64 {
    var mem: [u64; 512]
    var h: Heap
    var ok: bool = heap_init_in(&h, ptr<u8>(&mem[0]), 4096)
    var c: rc<Cell, shared> = rc_new(Cell, &h)
    c[0].sum = 1
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var mine: rc<Cell, shared> = keep_cell(rc_clone(c))
        s += mine[0].sum
        rc_drop(mine)
    }
    rc_drop(c)
    return s
}

// --- la mesure : ns pour 1000 prises + lâchers du propriétaire ------------------------------

fn now() -> u64 {
    var ts: [i64; 2]
    var r: i64 = sys_clock_gettime(CLOCK_MONOTONIC, &ts[0])
    return u64(ts[0]) * 1000000000 + u64(ts[1])
}

fn timed(t: rc<Table, biased>, rounds: u64) -> u64 {
    var t0: u64 = now()
    var s: u64 = owner(t, rounds)
    var t1: u64 = now()
    return (t1 - t0) * 1000 / rounds + s * 0
}

fn measured(h: ptr<Heap>, rounds: u64, others: u64) -> u64 {
    var t: rc<Table, biased> = rc_new(Table, h)
    t[0].sum = 1
    var parts: [u64; 3]
    var ns: u64 = 0
    scope {
        if (others > 0) {
            spawn(stack = 16384) reader(rc_clone(t), 4 * rounds, &parts[0])
        }
        if (others > 1) {
            spawn(stack = 16384) reader(rc_clone(t), 4 * rounds, &parts[1])
        }
        if (others > 2) {
            spawn(stack = 16384) reader(rc_clone(t), 4 * rounds, &parts[2])
        }
        ns = timed(rc_clone(t), rounds)
    }
    rc_drop(t)
    return ns
}

fn main() -> i32 {
    var h: Heap
    var ok: bool = heap_init(&h, 1 << 20)
    for (var others: u64 = 0; others < 4; others += 1) {
        var best: u64 = 18446744073709551615
        for (var k: u64 = 0; k < 5; k += 1) {
            var ns: u64 = measured(&h, 1000000, others)
            if (ns < best) {
                best = ns
            }
        }
        ok = print("biased, ns pour 1000 prises + lâchers du propriétaire, autres threads ")
        ok = print_u64(others)
        ok = print("  ")
        ok = print_u64(best)
    }
    return 0
}

test "le propriétaire et trois autres : le compte revient à 1" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    assert(contended(&h, 10000) == 1000040000)
}

test "donné à un thread, le bloc est rendu là-bas" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    assert(handoff(&h) == 21)
}
