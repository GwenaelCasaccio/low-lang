// std.mpmc : Mpmc<T, N>, une file bornée à plusieurs producteurs et consommateurs (#200, la file
// bornée de D. Vyukov).
//
//   var q: Mpmc<u64, 1024>                     // N cases, une puissance de 2
//   mpmc_init(u64, 1024, &q)
//   producteurs : if (mpmc_send(u64, 1024, &q, x) == 0) { ... }   // 0 : pleine, rien d'écrit
//   consommateurs : var m: Option<u64> = mpmc_recv(u64, 1024, &q) // None : vide
//   un seul consommateur (MPSC) : mpsc_recv, sans cas
//
// Chaque case a son numéro de séquence : seq == pos, elle attend le message pos ; seq == pos + 1,
// il y est. Un producteur lit la position d'écriture, prend sa case par un cas (un autre a pu la
// prendre avant : il relit), écrit le message, puis la séquence (release). Un consommateur fait de
// même avec la position de lecture, et rend la case pour le tour suivant (seq = pos + N). Les deux
// positions sont sur deux lignes à part ; les producteurs se disputent la première, les
// consommateurs la seconde. L'anneau commence à une adresse multiple de 64.
@safety(ptr)
import std.option

struct Mpmc(comptime T: type, comptime N: u64) {
    enq: u64                     // ligne 1 : la prochaine position écrite (les producteurs)
    _p: [u64; 7]
    deq: u64                     // ligne 2 : la prochaine position lue (les consommateurs)
    _q: [u64; 7]
    seqs: [u64; N]               // le numéro de séquence de chaque case
    slots: [T; N]
}

fn mpmc_init(comptime T: type, comptime N: u64, q: ptr<Mpmc<T, N>>) {
    comptime assert(N > 1 && (N & (N - 1)) == 0, "Mpmc<T, N> : N est une puissance de 2")
    q[0].enq = 0
    q[0].deq = 0
    for (var i: u64 = 0; i < N; i += 1) {
        q[0].seqs[i] = i
    }
}

/// un producteur : x dans la case suivante ; 0 si la file est pleine
fn mpmc_send(comptime T: type, comptime N: u64, q: ptr<Mpmc<T, N>>, x: T) -> bool {
    var pos: u64 = atomic_load(q[0].enq, relaxed)
    var taken: bool = 0
    while (taken == 0) {
        var k: u64 = pos & (N - 1)
        var seq: u64 = atomic_load(q[0].seqs[k], acquire)
        var dif: i64 = i64(seq - pos)
        if (dif == 0) {
            var next: u64 = pos + 1
            taken = cas(q[0].enq, pos, next, relaxed)
            if (taken == 0) {
                pos = atomic_load(q[0].enq, relaxed)
            }
        } else {
            if (dif < 0) {
                return 0
            }
            pos = atomic_load(q[0].enq, relaxed)
        }
    }
    var at: u64 = pos & (N - 1)
    q[0].slots[at] = x
    var filled: u64 = pos + 1
    atomic_store(q[0].seqs[at], filled, release)
    return 1
}

/// un consommateur parmi plusieurs : le message suivant, ou None si la file est vide
fn mpmc_recv(comptime T: type, comptime N: u64, q: ptr<Mpmc<T, N>>) -> Option<T> {
    var pos: u64 = atomic_load(q[0].deq, relaxed)
    var taken: bool = 0
    while (taken == 0) {
        var k: u64 = pos & (N - 1)
        var seq: u64 = atomic_load(q[0].seqs[k], acquire)
        var dif: i64 = i64(seq - (pos + 1))
        if (dif == 0) {
            var next: u64 = pos + 1
            taken = cas(q[0].deq, pos, next, relaxed)
            if (taken == 0) {
                pos = atomic_load(q[0].deq, relaxed)
            }
        } else {
            if (dif < 0) {
                return Option.None
            }
            pos = atomic_load(q[0].deq, relaxed)
        }
    }
    var at: u64 = pos & (N - 1)
    var x: T = q[0].slots[at]
    var free: u64 = pos + N
    atomic_store(q[0].seqs[at], free, release)
    return Option.Some(x)
}

/// le seul consommateur (MPSC) : comme mpmc_recv, sans cas (personne ne lui dispute deq)
fn mpsc_recv(comptime T: type, comptime N: u64, q: ptr<Mpmc<T, N>>) -> Option<T> {
    var pos: u64 = q[0].deq
    var at: u64 = pos & (N - 1)
    var seq: u64 = atomic_load(q[0].seqs[at], acquire)
    if (seq != pos + 1) {
        return Option.None
    }
    var x: T = q[0].slots[at]
    q[0].deq = pos + 1
    var free: u64 = pos + N
    atomic_store(q[0].seqs[at], free, release)
    return Option.Some(x)
}

test "mpmc : dans l'ordre, pleine puis vide" {
    var q: Mpmc<u64, 4>
    mpmc_init(u64, 4, &q)
    for (var r: u64 = 0; r < 3; r += 1) {
        for (var i: u64 = 0; i < 4; i += 1) {
            assert(mpmc_send(u64, 4, &q, 10 * r + i))
        }
        assert(mpmc_send(u64, 4, &q, 99) == 0)
        for (var j: u64 = 0; j < 4; j += 1) {
            var m: Option<u64> = Option.None
            if (r == 1) {
                m = mpsc_recv(u64, 4, &q)
            } else {
                m = mpmc_recv(u64, 4, &q)
            }
            assert(m.tag == Option.Some)
            assert(m.Some == 10 * r + j)
        }
        var none: Option<u64> = mpmc_recv(u64, 4, &q)
        assert(none.tag == Option.None)
    }
}
