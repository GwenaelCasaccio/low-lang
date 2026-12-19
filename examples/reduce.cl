// Réductions parallèles (#202) : s = sum(i in 0..n, threads = T) a[i] * a[i]. T blocs égaux, chacun
// réduit par la boucle vectorisée habituelle ; le résultat de chaque thread a sa propre ligne (la case
// t à 64 octets de la case t − 1), puis l'appelant combine en arbre, (p0 + p1) + (p2 + p3). Le même T
// donne le même résultat flottant d'une exécution à l'autre.
//
// Mesuré (i7-1260P, machine en partie occupée), 4 194 304 f32 (16 Mo, lus depuis la DRAM), cycles
// par appel, spawns et join compris :
//
//                 E-cores simulé / mesuré   P-cores simulé / mesuré
//   squares_2       407 183 / 2 358 733       312 485 / 1 517 518
//   squares_4       392 126 / 1 549 656       279 272 /   924 889
//
// Aucune ligne ne passe d'un thread à l'autre (co-simulation : 0 transfert). La lecture des 16 Mo
// domine ; la co-simulation ne fait pas payer la bande passante de la DRAM aux threads (#605).

import std.thread

@data(n = 4194304, a = uniform(0, 1))
fn squares_1(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    s = sum(i in 0..n) a[i] * a[i]
    return s
}

@data(n = 4194304, a = uniform(0, 1))
fn squares_2(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    s = sum(i in 0..n, threads = 2) a[i] * a[i]
    return s
}

@data(n = 4194304, a = uniform(0, 1))
fn squares_4(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    s = sum(i in 0..n, threads = 4) a[i] * a[i]
    return s
}

// (pas de @data : la co-simulation ne suit pas le max vectorisé, #605)
fn largest_4(a: ptr<u32>, n: u64) -> u32 {
    var m: u32 = 0
    m = max(i in 0..n, threads = 4) a[i]
    return m
}

test "le même résultat flottant à chaque exécution" {
    var a: [f32; 4099]
    var x: u64 = 12345
    for (var i: u64 = 0; i < 4099; i += 1) {
        x = x * 6364136223846793005 + 1442695040888963407
        var top: u64 = x >> 40
        a[i] = f32(top) * 0.0000001
    }
    var first: f32 = squares_4(&a[0], 4099)
    for (var r: u64 = 0; r < 20; r += 1) {
        var again: f32 = squares_4(&a[0], 4099)
        assert(again == first)
    }
    var two: f32 = squares_2(&a[0], 4099)
    var one: f32 = squares_1(&a[0], 4099)
    var d: f32 = two - one
    if (d < 0.0) {
        d = one - two
    }
    assert(d < 0.01)
}

test "max" {
    var b: [u32; 1000]
    for (var i: u64 = 0; i < 1000; i += 1) {
        var k: u64 = i * 7919
        b[i] = u32(k % 1000)
    }
    assert(largest_4(&b[0], 1000) == 999)
    assert(largest_4(&b[0], 3) == 919)
}
