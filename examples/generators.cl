// Générateurs sans pile (docs/conception-coroutines.md) : ni async ni ordonnanceur.
//
// - for (x in g(...)) : le corps du générateur est copié dans la boucle. total coûte ce
//   que coûte total_by_hand (@same_as le vérifie), et l'assembleur dit « fusionné ».
// - next(&g) : la frame vit chez l'appelant (layout la montre, champ par champ, avec la raison
//   de chacun) ; chaque next est un appel, un saut indirect par l'état, et les variables qui
//   traversent un yield rechargées. merge entrelace deux générateurs : ce qu'une boucle
//   fusionnée ne sait pas faire.
//
//   cpu-lang asm examples/generators.cl
//   cpu-lang layout examples/generators.cl
//   cpu-lang sim examples/generators.cl --uarch all

target x86_64 uarch golden_cove

import std.option

// les éléments de a[0..n] au-dessus de seuil
gen fn above(a: ptr<u64>, n: u64, seuil: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        var v: u64 = a[i]
        if (v > seuil) {
            yield v
        }
        i += 1
    }
}

@data(n = 4096, a = uniform(0, 1000))
@same_as(total_by_hand)
fn total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (x in above(a, n, 500)) {
        s += x
    }
    return s
}

fn total_by_hand(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var v: u64 = a[i]
        if (v > 500) {
            s += v
        }
        i += 1
    }
    return s
}

gen fn each(a: ptr<u64>, n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        yield a[i]
        i += 1
    }
}

// fusionne deux suites triées dans out : deux générateurs repris tour à tour
@data(n = 1024, a = uniform(0, 1000000), b = uniform(0, 1000000))
fn merge(a: ptr<u64>, b: ptr<u64>, n: u64, out: ptr<u64>) -> u64 {
    var ga: each.frame = each(a, n)
    var gb: each.frame = each(b, n)
    var x: Option<u64> = next(&ga)
    var y: Option<u64> = next(&gb)
    var k: u64 = 0
    while (x.tag == Option.Some) {
        if (y.tag == Option.None) {
            out[k] = x.Some
            x = next(&ga)
        } else {
            if (x.Some <= y.Some) {
                out[k] = x.Some
                x = next(&ga)
            } else {
                out[k] = y.Some
                y = next(&gb)
            }
        }
        k += 1
    }
    while (y.tag == Option.Some) {
        out[k] = y.Some
        y = next(&gb)
        k += 1
    }
    return k
}

global A: [u64; 5] = [1, 4, 6, 9, 700]
global B: [u64; 4] = [2, 3, 8, 600]
global OUT: [u64; 9]

test "générateurs : fusion et next" {
    assert(total(A, 5) == 700)
    assert(total(B, 4) == 600)
    assert(merge(A, B, 4, OUT) == 8)
    assert(OUT[0] == 1)
    assert(OUT[1] == 2)
    assert(OUT[3] == 4)
    assert(OUT[5] == 8)
    assert(OUT[6] == 9)
    assert(OUT[7] == 600)
}
