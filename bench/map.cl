// std.map (#282) contre std::unordered_map (libstdc++) :
//
//   cpu-lang bench bench/map.cl --against --uarch all
//
// La table est remplie une fois, au premier appel (keep = 1 : les globales gardent leur valeur),
// de clés quelconques (splitmix64, la même suite de chaque côté ; son calcul est compris dans
// les deux temps) ; les recherches suivent un ordre mélangé. hit_* : clés présentes, miss_* :
// absentes. small : 3 500 clés pour 4 096 cases (85 %), tout tient en L2 ; large : 400 000 clés
// pour 524 288 cases (76 %), 8,5 Mio. miss_fresh : small, sans répéter les clés. fill : remplir une table vide, croissance comprise.
// churn : retirer une clé, en ajouter une autre.

import std.map

global _READY: [u64; 3]
global _HEAPS: [Heap; 3]
global _MAPS: [Map<u64, u64>; 3]

fn _key(i: u64) -> u64 {
    var z: u64 = (i + 1) * 11400714819323198485
    z = (z ^ (z >> 30)) * 13787848793156543929
    z = (z ^ (z >> 27)) * 10723151780598845931
    return z ^ (z >> 31)
}

// La table which, remplie de n clés au premier appel, avec la place pour room
fn _table(which: u64, n: u64, room: u64) -> ptr<Map<u64, u64>> {
    var m: ptr<Map<u64, u64>> = &_MAPS[which]
    if (_READY[which] == 0) {
        _READY[which] = 1
        heap_init(&_HEAPS[which], 1 << 28)
        map_init(u64, u64, m)
        map_reserve(u64, u64, m, &_HEAPS[which], room)
        for (var i: u64 = 0; i < n; i += 1) {
            var k: u64 = _key(i)
            map_put_or_exit(u64, u64, m, &_HEAPS[which], k, i)
        }
    }
    return m
}

fn _look(m: ptr<Map<u64, u64>>, n: u64, mask: u64, from: u64) -> u64 {
    var s: u64 = 0
    var x: u64 = 1
    for (var i: u64 = 0; i < n; i += 1) {
        x = (x * 5 + 12345) & mask
        var k: u64 = _key(x + from)
        var o: Option<u64> = map_get(u64, u64, m, k)
        if (o.tag == Option.Some) {
            s += o.Some
        }
    }
    return s
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1.1)
@expect(gracemont: vs_c <= 0.9)
@expect(neoverse_n2: vs_c <= 1.09)
fn hit_small(n: u64) -> u64 {
    var m: ptr<Map<u64, u64>> = _table(0, 3500, 3500)
    return _look(m, n, 2047, 0)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1.1)
@expect(gracemont: vs_c <= 0.95)
@expect(neoverse_n2: vs_c <= 1.08)
fn miss_small(n: u64) -> u64 {
    var m: ptr<Map<u64, u64>> = _table(0, 3500, 3500)
    return _look(m, n, 2047, 1000000)
}

// La même table, des clés absentes qui ne se répètent pas pendant l'appel : le prédicteur de
// branchements n'apprend pas leur suite, comme il apprend les 2 048 de miss_small.
@data(n = 65536, keep = 1)
@expect(vs_c <= 0.8)
fn miss_fresh(n: u64) -> u64 {
    var m: ptr<Map<u64, u64>> = _table(0, 3500, 3500)
    return _look(m, n, 262143, 1000000)
}

// 1 700 clés pour 4 096 cases (42 %) : presque aucun groupe n'est plein
@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1.15)
@expect(gracemont: vs_c <= 1)
@expect(neoverse_n2: vs_c <= 1.1)
fn miss_half(n: u64) -> u64 {
    var m: ptr<Map<u64, u64>> = _table(2, 1700, 3500)
    return _look(m, n, 2047, 1000000)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.8)
@expect(gracemont: vs_c <= 0.8)
@expect(neoverse_n2: vs_c <= 1.05)
fn hit_large(n: u64) -> u64 {
    var m: ptr<Map<u64, u64>> = _table(1, 400000, 400000)
    return _look(m, n, 262143, 0)
}

@data(n = 8192, keep = 1)
@expect(vs_c <= 0.8)
fn miss_large(n: u64) -> u64 {
    var m: ptr<Map<u64, u64>> = _table(1, 400000, 400000)
    return _look(m, n, 262143, 1000000)
}

@data(n = 1700, mem.len = 131072, mem.compare = 0)
@expect(golden_cove: vs_c <= 0.6)
@expect(gracemont: vs_c <= 0.6)
@expect(neoverse_n2: vs_c <= 0.57)
fn fill_u64(mem: slice<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var m: Map<u64, u64>
    map_init(u64, u64, &m)
    for (var i: u64 = 0; i < n; i += 1) {
        var k: u64 = _key(i)
        map_put_or_exit(u64, u64, &m, &h, k, i)
    }
    var len: u64 = m.len
    map_free(u64, u64, &m, &h)
    return len
}

@data(n = 4096, mem.len = 131072, mem.compare = 0)
@expect(golden_cove: vs_c <= 0.6)
@expect(gracemont: vs_c <= 0.6)
@expect(neoverse_n2: vs_c <= 0.51)
fn churn_u64(mem: slice<u64>, n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(mem.ptr), mem.len * 8)
    var m: Map<u64, u64>
    map_init(u64, u64, &m)
    for (var i: u64 = 0; i < 1000; i += 1) {
        var k: u64 = _key(i)
        map_put_or_exit(u64, u64, &m, &h, k, i)
    }
    for (var j: u64 = 0; j < n; j += 1) {
        var old: u64 = _key(j)
        var new: u64 = _key(j + 1000)
        map_del(u64, u64, &m, old)
        map_put_or_exit(u64, u64, &m, &h, new, j)
    }
    var len: u64 = m.len
    map_free(u64, u64, &m, &h)
    return len
}
