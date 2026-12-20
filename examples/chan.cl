// std.chan (#199) : un producteur et un consommateur, chacun sur son cœur, par un anneau de 1024
// cases. La position n'est publiée que tous les B messages : la ligne de la tête ou de la queue
// passe d'un cœur à l'autre ≈ 2 / B fois par message, les cases une fois toutes les 8 (64 o).
//
// Mesuré (i7-1260P, cpu-lang bench examples/chan.cl), cycles par appel pour 20 000 messages,
// spawns et join compris ; lignes reçues par message selon la co-simulation :
//
//            P-cores simulé / mesuré     E-cores simulé / mesuré     lignes / message (simulé)
//   B = 1        412 790 / 1 527 811          477 128 / 281 292         0,24
//   B = 4        410 290 /   856 521          474 128 / 288 077         0,24
//   B = 16       409 665 /   473 533          473 378 / 285 211         0,19
//   B = 64       409 609 /   463 780          473 291 / 284 775         0,14
//
// Entre deux P-cores, publier par lots divise le temps par 3,3 (≈ 72 cycles par message avec
// B = 1, ≈ 19 avec B = 16). Deux E-cores d'un même groupe partagent leur L2 : la ligne y passe
// pour presque rien, B ne change rien. La co-simulation ne voit pas encore l'effet du lot (#518).
// Le contrat @expect(transfers_per_msg <= x, per = n) devant chaque scope (#596) borne les lignes
// reçues par message : cpu-lang sim et cpu-lang test le vérifient sur la co-simulation.

import std.chan
import std.thread

// n messages (1 à n) ; ceux qui ne passent pas, l'anneau plein, sont réessayés
fn produce_1(c: ptr<Chan<u64, 1024, 1>>, n: u64) {
    for (var i: u64 = 1; i <= n; i += 1) {
        while (chan_send(u64, 1024, 1, c, i) == 0) {
            pause()
        }
    }
    chan_flush(u64, 1024, 1, c)
}

// la somme des n messages dans out[0]
fn consume_1(c: ptr<Chan<u64, 1024, 1>>, n: u64, out: ptr<u64>) {
    var sum: u64 = 0
    var got: u64 = 0
    while (got < n) {
        var m: Option<u64> = chan_recv(u64, 1024, 1, c)
        if (m.tag == Option.Some) {
            sum += m.Some
            got += 1
        } else {
            pause()
        }
    }
    out[0] = sum
}

@data(n = 20000)
fn pipe_1(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var c: ptr<Chan<u64, 1024, 1>> = ptr<Chan<u64, 1024, 1>>(buf)
    chan_init(u64, 1024, 1, c)
    @expect(transfers_per_msg <= 0.25, per = n)  // 0,24 simulé
    scope {
        spawn(stack = 16384) produce_1(c, n)
        spawn(stack = 16384) consume_1(c, n, out)
    }
}

// n messages (1 à n) ; ceux qui ne passent pas, l'anneau plein, sont réessayés
fn produce_4(c: ptr<Chan<u64, 1024, 4>>, n: u64) {
    for (var i: u64 = 1; i <= n; i += 1) {
        while (chan_send(u64, 1024, 4, c, i) == 0) {
            pause()
        }
    }
    chan_flush(u64, 1024, 4, c)
}

// la somme des n messages dans out[0]
fn consume_4(c: ptr<Chan<u64, 1024, 4>>, n: u64, out: ptr<u64>) {
    var sum: u64 = 0
    var got: u64 = 0
    while (got < n) {
        var m: Option<u64> = chan_recv(u64, 1024, 4, c)
        if (m.tag == Option.Some) {
            sum += m.Some
            got += 1
        } else {
            pause()
        }
    }
    out[0] = sum
}

@data(n = 20000)
fn pipe_4(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var c: ptr<Chan<u64, 1024, 4>> = ptr<Chan<u64, 1024, 4>>(buf)
    chan_init(u64, 1024, 4, c)
    @expect(transfers_per_msg <= 0.25, per = n)  // 0,24 simulé
    scope {
        spawn(stack = 16384) produce_4(c, n)
        spawn(stack = 16384) consume_4(c, n, out)
    }
}

// n messages (1 à n) ; ceux qui ne passent pas, l'anneau plein, sont réessayés
fn produce_16(c: ptr<Chan<u64, 1024, 16>>, n: u64) {
    for (var i: u64 = 1; i <= n; i += 1) {
        while (chan_send(u64, 1024, 16, c, i) == 0) {
            pause()
        }
    }
    chan_flush(u64, 1024, 16, c)
}

// la somme des n messages dans out[0]
fn consume_16(c: ptr<Chan<u64, 1024, 16>>, n: u64, out: ptr<u64>) {
    var sum: u64 = 0
    var got: u64 = 0
    while (got < n) {
        var m: Option<u64> = chan_recv(u64, 1024, 16, c)
        if (m.tag == Option.Some) {
            sum += m.Some
            got += 1
        } else {
            pause()
        }
    }
    out[0] = sum
}

@data(n = 20000)
fn pipe_16(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var c: ptr<Chan<u64, 1024, 16>> = ptr<Chan<u64, 1024, 16>>(buf)
    chan_init(u64, 1024, 16, c)
    @expect(transfers_per_msg <= 0.2, per = n)  // 0,19 simulé
    scope {
        spawn(stack = 16384) produce_16(c, n)
        spawn(stack = 16384) consume_16(c, n, out)
    }
}

// n messages (1 à n) ; ceux qui ne passent pas, l'anneau plein, sont réessayés
fn produce_64(c: ptr<Chan<u64, 1024, 64>>, n: u64) {
    for (var i: u64 = 1; i <= n; i += 1) {
        while (chan_send(u64, 1024, 64, c, i) == 0) {
            pause()
        }
    }
    chan_flush(u64, 1024, 64, c)
}

// la somme des n messages dans out[0]
fn consume_64(c: ptr<Chan<u64, 1024, 64>>, n: u64, out: ptr<u64>) {
    var sum: u64 = 0
    var got: u64 = 0
    while (got < n) {
        var m: Option<u64> = chan_recv(u64, 1024, 64, c)
        if (m.tag == Option.Some) {
            sum += m.Some
            got += 1
        } else {
            pause()
        }
    }
    out[0] = sum
}

@data(n = 20000)
fn pipe_64(buf: ptr<u64>, out: ptr<u64>, n: u64) {
    var c: ptr<Chan<u64, 1024, 64>> = ptr<Chan<u64, 1024, 64>>(buf)
    chan_init(u64, 1024, 64, c)
    @expect(transfers_per_msg <= 0.15, per = n)  // 0,14 simulé
    scope {
        spawn(stack = 16384) produce_64(c, n)
        spawn(stack = 16384) consume_64(c, n, out)
    }
}

test "chaque message arrive une fois, dans l'ordre de la somme" {
    var buf: [u64; 1100]
    var out: [u64; 8]
    pipe_1(&buf[0], &out[0], 100000)
    assert(out[0] == 5000050000)
    pipe_16(&buf[0], &out[0], 100000)
    assert(out[0] == 5000050000)
    pipe_64(&buf[0], &out[0], 99999)
    assert(out[0] == 4999950000)
}
