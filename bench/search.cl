// std.search (#280) contre libstdc++ : std::lower_bound, std::partition, std::unique,
// std::reverse, std::rotate.
//
//   cpu-lang bench bench/search.cl --against --uarch all
//
// search_* : 32768 (8192 pour 16 Mio) recherches de clés au hasard dans un tableau trié de n u32 (4 Kio, 256 Kio, 16 Mio).
// Moins de clés, et les prédicteurs apprennent les sauts de std::lower_bound d'un appel à l'autre.
// Les autres copient src dans a d'abord, des deux côtés : chaque appel part du même tableau.

import std.mem
import std.search

@data(n = 1024, a = ramp(0, 4194304), keys.len = 32768, keys = uniform(0, 4294967295))
@expect(vs_c <= 0.8)
fn search_1k(a: ptr<u32>, n: u64, keys: slice<u32>) -> u64 {
    var total: u64 = 0
    var i: u64 = 0
    while (i < keys.len) {
        var x: u32 = keys[i]
        total += lower_bound(u32, a, n, x)
        i += 1
    }
    return total
}

@data(n = 65536, a = ramp(0, 65536), keys.len = 32768, keys = uniform(0, 4294967295))
@expect(vs_c <= 0.8)
fn search_64k(a: ptr<u32>, n: u64, keys: slice<u32>) -> u64 {
    var total: u64 = 0
    var i: u64 = 0
    while (i < keys.len) {
        var x: u32 = keys[i]
        total += lower_bound(u32, a, n, x)
        i += 1
    }
    return total
}

@data(n = 4194304, a = ramp(0, 1024), keys.len = 8192, keys = uniform(0, 4294967295))
@expect(golden_cove: vs_c <= 0.9)
@expect(gracemont: vs_c <= 0.9)
@expect(neoverse_n2: vs_c <= 1.3)   // 0,76 à 1,10 en CI, à code égal : la mémoire y est partagée
fn search_4m(a: ptr<u32>, n: u64, keys: slice<u32>) -> u64 {
    var total: u64 = 0
    var i: u64 = 0
    while (i < keys.len) {
        var x: u32 = keys[i]
        total += lower_bound(u32, a, n, x)
        i += 1
    }
    return total
}

@data(n = 16384, src = uniform(0, 1000), a.compare = 0)
@expect(vs_c <= 0.8)
fn partition_u32(src: ptr<u32>, a: ptr<u32>, n: u64) -> u64 {
    copy(u32, a, src, n)
    return partition(u32, a, n, |x| x < 500)
}

// Des répétitions régulières : le branchement de la version C est bien prédit, elle gagne
@data(n = 16384, src = sorted(0, 8000), a.compare = 0)
@expect(vs_c <= 1.9)
fn unique_u32(src: ptr<u32>, a: ptr<u32>, n: u64) -> u64 {
    copy(u32, a, src, n)
    return unique(u32, a, n)
}

@data(n = 16384, src = uniform(0, 1))
@expect(vs_c <= 0.8)
fn unique_random_u32(src: ptr<u32>, a: ptr<u32>, n: u64) -> u64 {
    copy(u32, a, src, n)
    return unique(u32, a, n)
}

@data(n = 16384, src = ramp(0, 1))
@expect(vs_c <= 1.3)
fn reverse_u32(src: ptr<u32>, a: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    reverse(u32, a, n)
}

@data(n = 16384, src = ramp(0, 1))
@expect(vs_c <= 1.3)
fn rotate_u32(src: ptr<u32>, a: ptr<u32>, n: u64) {
    copy(u32, a, src, n)
    rotate(u32, a, n, 5000)
}
