// std.mem contre la glibc (#276), taille par taille :
//
//   cpu-lang bench bench/mem_glibc.cl --against --method tsc --uarch all
//
// Chaque fonction fait `turns` appels sur un bloc de n octets : un appel de 16 octets seul est
// trop court pour être chronométré. Son équivalent dans ref/mem_glibc.c appelle memcpy, memset,
// memcmp ou memchr de la glibc, choisis pour la machine au chargement. compare : deux blocs
// égaux ; find : un octet absent. Tout le bloc est donc lu.

import std.mem

@data(n = 16, turns = 4096)
fn copy_16(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 16, turns = 4096, x = 7)
fn fill_16(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 16, turns = 4096, a = const(7), b = const(7))
fn compare_16(a: ptr<u8>, b: ptr<u8>, n: u64, turns: u64) -> i64 {
    var total: i64 = 0
    var k: u64 = 0
    while (k < turns) {
        var r: i64 = compare(u8, a, b, n)
        total += r
        k += 1
    }
    return total
}

@data(n = 16, turns = 4096, a = const(7), x = 9)
fn find_16(a: ptr<u8>, x: u8, n: u64, turns: u64) -> u64 {
    var total: u64 = 0
    var k: u64 = 0
    while (k < turns) {
        var o: Option<u64> = find(u8, a, n, x)
        if (o.tag == Option.Some) {
            total += 1
        }
        k += 1
    }
    return total
}

@data(n = 256, turns = 1024)
fn copy_256(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 256, turns = 1024, x = 7)
fn fill_256(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 256, turns = 1024, a = const(7), b = const(7))
fn compare_256(a: ptr<u8>, b: ptr<u8>, n: u64, turns: u64) -> i64 {
    var total: i64 = 0
    var k: u64 = 0
    while (k < turns) {
        var r: i64 = compare(u8, a, b, n)
        total += r
        k += 1
    }
    return total
}

@data(n = 256, turns = 1024, a = const(7), x = 9)
fn find_256(a: ptr<u8>, x: u8, n: u64, turns: u64) -> u64 {
    var total: u64 = 0
    var k: u64 = 0
    while (k < turns) {
        var o: Option<u64> = find(u8, a, n, x)
        if (o.tag == Option.Some) {
            total += 1
        }
        k += 1
    }
    return total
}

@data(n = 4096, turns = 128)
fn copy_4k(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 4096, turns = 128, x = 7)
fn fill_4k(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 4096, turns = 128, a = const(7), b = const(7))
fn compare_4k(a: ptr<u8>, b: ptr<u8>, n: u64, turns: u64) -> i64 {
    var total: i64 = 0
    var k: u64 = 0
    while (k < turns) {
        var r: i64 = compare(u8, a, b, n)
        total += r
        k += 1
    }
    return total
}

@data(n = 4096, turns = 128, a = const(7), x = 9)
fn find_4k(a: ptr<u8>, x: u8, n: u64, turns: u64) -> u64 {
    var total: u64 = 0
    var k: u64 = 0
    while (k < turns) {
        var o: Option<u64> = find(u8, a, n, x)
        if (o.tag == Option.Some) {
            total += 1
        }
        k += 1
    }
    return total
}

@data(n = 1048576, turns = 1)
fn copy_1m(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 1048576, turns = 1, x = 7)
fn fill_1m(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 1048576, turns = 1, a = const(7), b = const(7))
fn compare_1m(a: ptr<u8>, b: ptr<u8>, n: u64, turns: u64) -> i64 {
    var total: i64 = 0
    var k: u64 = 0
    while (k < turns) {
        var r: i64 = compare(u8, a, b, n)
        total += r
        k += 1
    }
    return total
}

@data(n = 1048576, turns = 1, a = const(7), x = 9)
fn find_1m(a: ptr<u8>, x: u8, n: u64, turns: u64) -> u64 {
    var total: u64 = 0
    var k: u64 = 0
    while (k < turns) {
        var o: Option<u64> = find(u8, a, n, x)
        if (o.tag == Option.Some) {
            total += 1
        }
        k += 1
    }
    return total
}
