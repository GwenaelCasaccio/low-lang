// @opt(lftr) (optinduct._Counters.without) : un pas négatif (i += -1 : strength_reduce écrit
// ik += -k modulo 2^64, aucun produit ne suit : la boucle reste) et une borne négative (i < -5 :
// le test devient ik < -5 * k, une constante négative)

@opt(try(strength_reduce), try(lftr))
fn down(a: ptr<u8>) -> u64 {
    var t: u64 = 0
    var i: u64 = 5
    while (i < 1000) {
        t += u64(a[i * 24])
        i += -1
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn down_two(a: ptr<u8>, n: u64) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < n) {
        t += u64(a[i * 40])
        i += -2
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn below(a: ptr<u8>) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < -5) {
        t += u64(a[i * 24])
        i += 1
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn below_eq(a: ptr<u8>) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i <= -1000000) {
        t += u64(a[i * 24])
        i += 3
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn below_narrow(a: ptr<u8>) -> u64 {
    var t: u64 = 0
    var i: u32 = 0
    while (i < -7) {
        t += u64(a[i * 24])
        i += 1
    }
    return t
}

@opt(try(strength_reduce), try(lftr))
fn below_far(a: ptr<u8>) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < -384307168202282325) {
        t += u64(a[i * 24])
        i += 1
    }
    return t
}
