// std.mpmc (#200) : plusieurs producteurs et consommateurs par une file bornée de 1024 cases.
// mpsc_P : P producteurs, un consommateur (mpsc_recv, sans cas) ; mpmc_P : P producteurs et P
// consommateurs. Chaque producteur envoie 1, 2, ..., m ; la somme reçue le vérifie.
//
// Mesuré (i7-1260P, cpu-lang bench examples/mpmc.cl), cycles par appel pour ≈ 20 000 messages,
// spawns et join compris ; lignes reçues par message selon la co-simulation :
//
//              E-cores simulé / mesuré   cycles / message (mesuré)   lignes / message (simulé)
//   mpsc_2        4 255 962 /  4 709 724      224                       4,8
//   mpsc_4        3 341 795 /  9 426 483      449                       6,1
//   mpsc_7        2 428 720 / 11 787 357      561                       6,4
//   mpmc_2        3 828 261 /  4 561 474      228                       6,2
//   mpmc_4        2 979 433 /  7 942 428      397                       8,9
//              P-cores simulé / mesuré
//   mpsc_2        4 286 357 /  6 428 363      306
//   mpmc_2        3 786 403 /  5 250 124      262
//
// Chaque producteur ajouté rend le message plus cher : ils se disputent la ligne de enq (le cas
// échoue, il relit) et celle des cases. La co-simulation fait l'inverse, plus rapide à plus de
// producteurs (−79 % à 7) : elle ne fait pas payer les cas qui échouent (#592). Le contrat
// contended_per_msg attend des contrats sur un scope (#596).

import std.mpmc
import std.thread

const Q = 1024

fn produce(q: ptr<Mpmc<u64, Q>>, m: u64) {
    for (var i: u64 = 1; i <= m; i += 1) {
        while (mpmc_send(u64, Q, q, i) == 0) {
            pause()
        }
    }
}

// un consommateur parmi c : reçoit m messages, leur somme dans out[0]
fn consume(q: ptr<Mpmc<u64, Q>>, m: u64, out: ptr<u64>) {
    var sum: u64 = 0
    var got: u64 = 0
    while (got < m) {
        var x: Option<u64> = mpmc_recv(u64, Q, q)
        if (x.tag == Option.Some) {
            sum += x.Some
            got += 1
        } else {
            pause()
        }
    }
    out[0] = sum
}

// le seul consommateur
fn consume_one(q: ptr<Mpmc<u64, Q>>, m: u64, out: ptr<u64>) {
    var sum: u64 = 0
    var got: u64 = 0
    while (got < m) {
        var x: Option<u64> = mpsc_recv(u64, Q, q)
        if (x.tag == Option.Some) {
            sum += x.Some
            got += 1
        } else {
            pause()
        }
    }
    out[0] = sum
}

// 2 producteurs, un consommateur, n messages en tout ; la somme dans out[0]
@data(n = 21000)
fn mpsc_2(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var q: ptr<Mpmc<u64, Q>> = ptr<Mpmc<u64, Q>>(buf)
    mpmc_init(u64, Q, q)
    var m: u64 = n / 2
    scope {
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) consume_one(q, m * 2, out)
    }
}

// 4 producteurs, un consommateur, n messages en tout ; la somme dans out[0]
@data(n = 21000)
fn mpsc_4(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var q: ptr<Mpmc<u64, Q>> = ptr<Mpmc<u64, Q>>(buf)
    mpmc_init(u64, Q, q)
    var m: u64 = n / 4
    scope {
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) consume_one(q, m * 4, out)
    }
}

// 7 producteurs, un consommateur, n messages en tout ; la somme dans out[0]
@data(n = 21000)
fn mpsc_7(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var q: ptr<Mpmc<u64, Q>> = ptr<Mpmc<u64, Q>>(buf)
    mpmc_init(u64, Q, q)
    var m: u64 = n / 7
    scope {
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) consume_one(q, m * 7, out)
    }
}

// 2 producteurs, 2 consommateurs, n messages en tout ; la somme dans out[0]
@data(n = 20000)
fn mpmc_2(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var q: ptr<Mpmc<u64, Q>> = ptr<Mpmc<u64, Q>>(buf)
    mpmc_init(u64, Q, q)
    var m: u64 = n / 2
    scope {
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) consume(q, m, &out[0])
        spawn(stack = 16384) consume(q, m, &out[8])
    }
    out[0] = out[0] + out[8]
}

// 4 producteurs, 4 consommateurs, n messages en tout ; la somme dans out[0]
@data(n = 20000)
fn mpmc_4(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var q: ptr<Mpmc<u64, Q>> = ptr<Mpmc<u64, Q>>(buf)
    mpmc_init(u64, Q, q)
    var m: u64 = n / 4
    scope {
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) produce(q, m)
        spawn(stack = 16384) consume(q, m, &out[0])
        spawn(stack = 16384) consume(q, m, &out[8])
        spawn(stack = 16384) consume(q, m, &out[16])
        spawn(stack = 16384) consume(q, m, &out[24])
    }
    out[0] = out[0] + out[8] + out[16] + out[24]
}

test "chaque message arrive une fois" {
    var buf: [u64; 2100]
    var out: [u64; 32]
    mpsc_4(&buf[0], &out[0], 40000)
    assert(out[0] == 4 * 50005000)
    mpsc_7(&buf[0], &out[0], 70000)
    assert(out[0] == 7 * 50005000)
    mpmc_4(&buf[0], &out[0], 40000)
    assert(out[0] == 4 * 50005000)
}
