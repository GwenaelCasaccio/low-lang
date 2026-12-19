// std.mem contre la glibc (#276), taille par taille :
//
//   cpu-lang bench bench/mem_glibc.cl --against --method tsc --uarch all
//
// Chaque fonction fait `turns` appels sur un bloc de n octets : un appel de 16 octets seul est
// trop court pour être chronométré. Son équivalent dans ref/mem_glibc.c appelle memcpy, memset,
// memcmp ou memchr de la glibc, choisis pour la machine au chargement. compare : deux blocs
// égaux ; find : un octet absent. Tout le bloc est donc lu.
//
// Les contrats cycles_per_iter sont simulés (cpu-lang sim) : un tour, donc un appel. vs_c est le
// rapport mesuré contre la glibc ; les seuils couvrent le bruit d'une passe à l'autre.

import std.mem

@data(n = 16, turns = 4096)
@expect(golden_cove: vs_c <= 1.2)
@expect(gracemont: vs_c <= 0.8)
@expect(neoverse_n2: vs_c <= 1.4)
fn copy_16(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 6)
    @expect(gracemont: cycles_per_iter <= 6)
    @expect(neoverse_n2: cycles_per_iter <= 6)
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 16, turns = 4096, x = 7)
@expect(golden_cove: vs_c <= 1.5)
@expect(gracemont: vs_c <= 0.9)
@expect(neoverse_n2: vs_c <= 1.7)
fn fill_16(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 7)
    @expect(gracemont: cycles_per_iter <= 8)
    @expect(neoverse_n2: cycles_per_iter <= 8)
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 16, turns = 4096, a = const(7), b = const(7))
@expect(vs_c <= 1.9)
fn compare_16(a: ptr<u8>, b: ptr<u8>, n: u64, turns: u64) -> i64 {
    var total: i64 = 0
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 10.5)
    @expect(gracemont: cycles_per_iter <= 11.5)
    @expect(neoverse_n2: cycles_per_iter <= 11.5)
    while (k < turns) {
        var r: i64 = compare(u8, a, b, n)
        total += r
        k += 1
    }
    return total
}

@data(n = 16, turns = 4096, a = const(7), x = 9)
@expect(vs_c <= 2.1)
fn find_16(a: ptr<u8>, x: u8, n: u64, turns: u64) -> u64 {
    var total: u64 = 0
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 11.5)
    // Gracemont : 9 sauts pris par appel, un bloc décodé par cycle ; 11 cycles quand aucune cible
    // n'est à cheval sur deux fenêtres de 32 o, 12 mesurés (et simulés, #555) depuis que .Lfind__u8_end0
    // l'est (les lea de folds.py ont raccourci le code devant lui)
    @expect(gracemont: cycles_per_iter <= 12.5)
    @expect(neoverse_n2: cycles_per_iter <= 11.5)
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
@expect(golden_cove: vs_c <= 1.4)
@expect(gracemont: vs_c <= 1.4)
@expect(neoverse_n2: vs_c <= 1.6)
fn copy_256(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 8)
    @expect(gracemont: cycles_per_iter <= 12.5)
    @expect(neoverse_n2: cycles_per_iter <= 19.5)
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 256, turns = 1024, x = 7)
@expect(golden_cove: vs_c <= 1.5)
@expect(gracemont: vs_c <= 1.3)
@expect(neoverse_n2: vs_c <= 1.7)
fn fill_256(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 8)
    @expect(gracemont: cycles_per_iter <= 11.5)
    @expect(neoverse_n2: cycles_per_iter <= 16.5)
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 256, turns = 1024, a = const(7), b = const(7))
@expect(vs_c <= 1.9)
fn compare_256(a: ptr<u8>, b: ptr<u8>, n: u64, turns: u64) -> i64 {
    var total: i64 = 0
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 23)
    @expect(gracemont: cycles_per_iter <= 43)
    @expect(neoverse_n2: cycles_per_iter <= 35)
    while (k < turns) {
        var r: i64 = compare(u8, a, b, n)
        total += r
        k += 1
    }
    return total
}

@data(n = 256, turns = 1024, a = const(7), x = 9)
@expect(vs_c <= 1.7)
fn find_256(a: ptr<u8>, x: u8, n: u64, turns: u64) -> u64 {
    var total: u64 = 0
    var k: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 21)
    @expect(gracemont: cycles_per_iter <= 40)
    @expect(neoverse_n2: cycles_per_iter <= 28.5)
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
@expect(vs_c <= 1.5)
fn copy_4k(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 4096, turns = 128, x = 7)
@expect(vs_c <= 1.6)
fn fill_4k(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 4096, turns = 128, a = const(7), b = const(7))
@expect(vs_c <= 1.5)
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
@expect(vs_c <= 1.5)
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
@expect(vs_c <= 1.3)
fn copy_1m(dst: ptr<u8>, src: ptr<u8>, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        copy_u8(dst, src, n)
        k += 1
    }
}

@data(n = 1048576, turns = 1, x = 7)
@expect(vs_c <= 1.3)
fn fill_1m(dst: ptr<u8>, x: u8, n: u64, turns: u64) {
    var k: u64 = 0
    while (k < turns) {
        fill(u8, dst, x, n)
        k += 1
    }
}

@data(n = 1048576, turns = 1, a = const(7), b = const(7))
@expect(vs_c <= 1.3)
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
@expect(vs_c <= 1.3)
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
