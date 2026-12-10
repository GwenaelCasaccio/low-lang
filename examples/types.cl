// Types entiers étroits, conversions, division.
//
// - u8, u16, u32, i8, i16, i32, bool : une valeur est tenue étendue à 64 bits dans son registre
//   (zéros pour un non signé, signe pour un signé). Lire un u8 depuis la mémoire, c'est movzx ;
//   un i32, movsxd. Calculer en u32 se fait avec les registres 32 bits (add eax, ecx) : écrire
//   eax met déjà à zéro la moitié haute, rien à ajouter. u8, u16 et les signés demandent un
//   movzx / movsx après le calcul.
// - Élargir est gratuit (u64(x) d'un u8 : aucune instruction) ; rétrécir s'écrit : u8(x).
// - f32(i) : vxorps puis vcvtsi2ss (sans le vxorps, la conversion attendrait l'ancienne valeur
//   du registre : elle n'écrit que la voie basse). i64(f) : vcvttss2si, tronque comme C.
// - a / b sur des entiers : div lit rdx:rax et écrit rax et rdx ; l'allocateur les laisse
//   libres là où une division a lieu. Le diviseur n'est pas pipeliné : une division toutes les
//   6 à 10 cycles, 12 à 18 cycles de latence. Par une puissance de deux non signée : shr / and.
//
//   cpu-lang sim examples/types.cl -t 0

// somme d'octets : movzx par élément, accumulateur u64
@data(n = 4096, a = uniform(0, 255))
fn sum_bytes(a: ptr<u8>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += a[i]
        i += 1
    } while (i < n)
    return s
}

// moyenne d'entiers signés 32 bits : movsxd par élément, une conversion et une division à la fin
@data(n = 4096, a = uniform(0, 1000))
fn mean(a: ptr<i32>, n: u64) -> f32 {
    var s: i64 = 0
    var i: u64 = 0
    do {
        s += a[i]
        i += 1
    } while (i < n)
    var m: f32 = f32(s) / f32(n)
    return m
}

// nombre de chiffres décimaux : chaque tour attend la division du précédent. Par la constante
// 10 : une multiplication par 0xCCCCCCCCCCCCCCCD et un décalage (mul + shr, 5 cycles par tour)
@data(x = 1000000000000000000)
fn digits(x: u64) -> u64 {
    var d: u64 = 0
    do {
        x = x / 10
        d += 1
    } while (x != 0)
    return d
}

// le même dans une base inconnue à la compilation : div, 15 cycles par tour
@data(x = 1000000000000000000, base = 10)
fn digits_in(x: u64, base: u64) -> u64 {
    var d: u64 = 0
    do {
        x = x / base
        d += 1
    } while (x != 0)
    return d
}

// x / 8 et x % 8 non signés : shr et and, pas de div
fn split8(x: u64) -> u64 {
    var q: u64 = x / 8
    var r: u64 = x % 8
    return q * 100 + r
}

// diviser chaque élément : vdivss occupe le diviseur 4 cycles ; multiplier par l'inverse, 1 vmulss
@data(n = 4096, a = uniform(1, 100), k = 3)
fn scale_div(a: ptr<f32>, n: u64, k: f32) {
    var i: u64 = 0
    do {
        a[i] = a[i] / k
        i += 1
    } while (i < n)
}

@data(n = 4096, a = uniform(1, 100), k = 3)
fn scale_mul(a: ptr<f32>, n: u64, k: f32) {
    var one: u64 = 1
    var inv: f32 = f32(one) / k
    var i: u64 = 0
    do {
        a[i] = a[i] * inv
        i += 1
    } while (i < n)
}

// saturation d'un i32 dans [0, 255], résultat u8 ; vrai si x tenait déjà
fn clamp_u8(x: i32) -> u8 {
    var r: i32 = x
    if (r < 0) { r = 0 }
    if (r > 255) { r = 255 }
    return u8(r)
}

fn fits_u8(x: i32) -> bool {
    var lo: bool = x >= 0
    var hi: bool = x <= 255
    return lo & hi
}
