// std.rand : des nombres pseudo-aléatoires, xoshiro256** et PCG64, sans état caché (#290).
//
//   import std.rand
//   var r: Xoshiro = xoshiro_seed(42)          // quatre mots tirés de la graine par splitmix64
//   var x: u64 = xoshiro_next(&r)              // 64 bits
//   var f: f64 = xoshiro_f64(&r)               // dans [0, 1), 53 bits
//   var d: u64 = xoshiro_below(&r, 6)          // dans [0, 6), sans biais (Lemire)
//   xoshiro_fill(&r, a.ptr, a.len)             // un tableau, la suite de xoshiro_next
//   xoshiro_jump(&r)                           // 2^128 pas : un flux à soi pour un autre thread
//
//   var p: Pcg = pcg_seed(42)                  // PCG64 (XSL-RR 128/64) : pcg_next, pcg_f64, pcg_below
//
// L'état est une struct que l'appelant garde et passe par pointeur : deux générateurs ne se gênent
// pas, et la même graine rend la même suite sur x86-64 et aarch64. Ce ne sont pas des générateurs
// cryptographiques.
//
// xoshiro256** (Blackman et Vigna, 2018) : 4 mots d'état, une multiplication par nombre, période
// 2^256 - 1. Les mêmes sorties que xoshiro256starstar.c pour le même état.
// PCG64 (O'Neill, 2014) : un générateur congruentiel de 128 bits (deux mots : multiplication par
// mulhi), sortie xor des deux moitiés puis rotation par les 6 bits du haut. Les mêmes sorties que
// pcg64_random_r (pcg_setseq_128_xsl_rr_64) pour le même état et le même incrément.
//
// below(n) : le produit 64 x 64 -> 128 de x par n, dont la moitié haute est dans [0, n). Le bas du
// produit sous (2^64 - n) mod n trahit une valeur biaisée : on retire, une fois sur 2^64 / n au
// plus. n = 0 rend 0.
@safety(ptr)
struct Xoshiro {
    s0: u64
    s1: u64
    s2: u64
    s3: u64
}

struct Pcg {
    lo: u64  // l'état, 128 bits
    hi: u64
    inc_lo: u64  // l'incrément, impair
    inc_hi: u64
}

const RAND_GOLDEN = 11400714819323198485  // 0x9e3779b97f4a7c15
const PCG_MUL_LO = 4865540595714422341  // 0x4385df649fccf645
const PCG_MUL_HI = 2549297995355413924  // 0x2360ed051fc65da4

// splitmix64 : le mot suivant de la suite de graine, *x avancé
@inline
fn splitmix_next(x: ptr<u64>) -> u64 {
    var s: u64 = x[0] + RAND_GOLDEN
    x[0] = s
    var z: u64 = s
    z = (z ^ (z >> 30)) * 13787848793156543929
    z = (z ^ (z >> 27)) * 10723151780598845931
    return z ^ (z >> 31)
}

@inline
fn _rand_rotl(x: u64, k: u64) -> u64 {
    return (x << k) | (x >> (64 - k))
}

fn xoshiro_seed(seed: u64) -> Xoshiro {
    var g: u64 = seed
    var r: Xoshiro
    r[0].s0 = splitmix_next(&g)
    r[0].s1 = splitmix_next(&g)
    r[0].s2 = splitmix_next(&g)
    r[0].s3 = splitmix_next(&g)
    return r
}

// sur les champs mêmes : gardés en registres dans une boucle, sans copie
@inline
fn xoshiro_next(r: ptr<Xoshiro>) -> u64 {
    var m: u64 = r[0].s1 * 5
    var out: u64 = _rand_rotl(m, 7) * 9
    var t: u64 = r[0].s1 << 17
    r[0].s2 = r[0].s2 ^ r[0].s0
    r[0].s3 = r[0].s3 ^ r[0].s1
    r[0].s1 = r[0].s1 ^ r[0].s2
    r[0].s0 = r[0].s0 ^ r[0].s3
    r[0].s2 = r[0].s2 ^ t
    r[0].s3 = _rand_rotl(r[0].s3, 45)
    return out
}

// les 53 bits du haut, divisés par 2^53 : dans [0, 1), tous les multiples de 2^-53
@inline
fn _rand_unit(x: u64) -> f64 {
    var top: u64 = x >> 11
    var f: f64 = f64(top)
    return f * 0.00000000000000011102230246251565
}

@inline
fn xoshiro_f64(r: ptr<Xoshiro>) -> f64 {
    var x: u64 = xoshiro_next(r)
    return _rand_unit(x)
}

@inline
fn xoshiro_below(r: ptr<Xoshiro>, n: u64) -> u64 {
    var x: u64 = xoshiro_next(r)
    var lo: u64 = x * n
    @cold                                       // une fois sur 2^64 / n au plus
    if (lo < n) {
        var neg: u64 = 0 - n
        var floor: u64 = neg % n
        while (lo < floor) {
            x = xoshiro_next(r)
            lo = x * n
        }
    }
    var top: u64 = mulhi(x, n)
    return top
}

// 2^128 pas d'un coup : de quoi donner à chaque flux une suite à lui
fn xoshiro_jump(r: ptr<Xoshiro>) {
    var t0: u64 = 0
    var t1: u64 = 0
    var t2: u64 = 0
    var t3: u64 = 0
    var jump: [u64; 4]
    jump[0] = 1733541517147835066
    jump[1] = 15395012609548302636
    jump[2] = 12202545078643706282
    jump[3] = 4155657270789760540
    for (var w: u64 = 0; w < 4; w += 1) {
        var bits: u64 = jump[w]
        for (var b: u64 = 0; b < 64; b += 1) {
            var bit: u64 = (bits >> b) & 1
            if (bit != 0) {
                t0 = t0 ^ r[0].s0
                t1 = t1 ^ r[0].s1
                t2 = t2 ^ r[0].s2
                t3 = t3 ^ r[0].s3
            }
            var skip: u64 = xoshiro_next(r)
        }
    }
    r[0].s0 = t0
    r[0].s1 = t1
    r[0].s2 = t2
    r[0].s3 = t3
}

// n nombres de r, la suite même de xoshiro_next. Quatre flux entrelacés (xoshiro_jump) ne vont
// pas plus vite en scalaire : un tour est borné par le front-end, pas par sa chaîne, et 16 mots
// d'état ne tiennent pas en registres sur x86-64 (mesuré, en C aussi). En voies, il faudrait des
// décalages de vecteurs d'entiers, que le langage n'a pas encore (#628)
fn xoshiro_fill(r: ptr<Xoshiro>, out: ptr<u64>, n: u64) {
    var a: Xoshiro
    a.s0 = r[0].s0
    a.s1 = r[0].s1
    a.s2 = r[0].s2
    a.s3 = r[0].s3
    @expect(golden_cove: cycles_per_iter <= 3)
    @expect(gracemont: cycles_per_iter <= 3.8)
    @expect(neoverse_n2: cycles_per_iter <= 4)
    for (var i: u64 = 0; i < n; i += 1) {
        unsafe { out[i] = xoshiro_next(&a) }
    }
    r[0].s0 = a.s0
    r[0].s1 = a.s1
    r[0].s2 = a.s2
    r[0].s3 = a.s3
}

// un pas du générateur congruentiel : état * PCG_MUL + inc, sur 128 bits
// la retenue du bas par select (cmov, csel) : un branchement serait pris une fois sur deux, au hasard
@inline
fn _pcg_step(p: ptr<Pcg>) {
    var lo: u64 = p[0].lo
    var nhi: u64 = mulhi(lo, PCG_MUL_LO)
    nhi += lo * PCG_MUL_HI
    nhi += p[0].hi * PCG_MUL_LO
    var nlo: u64 = lo * PCG_MUL_LO
    var sum: u64 = nlo + p[0].inc_lo
    var carry: u64 = select(sum < nlo, 1, 0)
    nhi += p[0].inc_hi
    p[0].lo = sum
    p[0].hi = nhi + carry
}

// pcg64_srandom_r(state, seq) : l'incrément est 2 seq + 1
fn pcg_init(state_lo: u64, state_hi: u64, seq_lo: u64, seq_hi: u64) -> Pcg {
    var p: Pcg
    p[0].lo = 0
    p[0].hi = 0
    p[0].inc_lo = (seq_lo << 1) | 1
    p[0].inc_hi = (seq_hi << 1) | (seq_lo >> 63)
    _pcg_step(&p)
    var lo: u64 = p[0].lo + state_lo
    var carry: u64 = 0
    if (lo < state_lo) {
        carry = 1
    }
    p[0].lo = lo
    p[0].hi = p[0].hi + state_hi + carry
    _pcg_step(&p)
    return p
}

// l'état et la suite tirés de la graine par splitmix64
fn pcg_seed(seed: u64) -> Pcg {
    var g: u64 = seed
    var a: u64 = splitmix_next(&g)
    var b: u64 = splitmix_next(&g)
    var c: u64 = splitmix_next(&g)
    var d: u64 = splitmix_next(&g)
    return pcg_init(a, b, c, d)
}

@inline
fn pcg_next(p: ptr<Pcg>) -> u64 {
    _pcg_step(p)
    var hi: u64 = p[0].hi
    var x: u64 = hi ^ p[0].lo
    var k: u64 = hi >> 58
    return (x >> k) | (x << ((64 - k) & 63))
}

@inline
fn pcg_f64(p: ptr<Pcg>) -> f64 {
    var x: u64 = pcg_next(p)
    return _rand_unit(x)
}

@inline
fn pcg_below(p: ptr<Pcg>, n: u64) -> u64 {
    var x: u64 = pcg_next(p)
    var lo: u64 = x * n
    @cold                                       // une fois sur 2^64 / n au plus
    if (lo < n) {
        var neg: u64 = 0 - n
        var floor: u64 = neg % n
        while (lo < floor) {
            x = pcg_next(p)
            lo = x * n
        }
    }
    var top: u64 = mulhi(x, n)
    return top
}

test "xoshiro256** : les sorties de la référence" {
    var r: Xoshiro
    r.s0 = 1
    r.s1 = 2
    r.s2 = 3
    r.s3 = 4
    assert(xoshiro_next(&r) == 11520)
    assert(xoshiro_next(&r) == 0)
    assert(xoshiro_next(&r) == 1509978240)
    assert(xoshiro_next(&r) == 1215971899390074240)
}

test "PCG64 : les sorties de pcg64_srandom_r(42, 54)" {
    var p: Pcg = pcg_init(42, 0, 54, 0)
    assert(pcg_next(&p) == 9705778491962043240)
    assert(pcg_next(&p) == 1370407407632858425)
    assert(pcg_next(&p) == 11774395822783136600)
    var q: Pcg = pcg_seed(42)
    assert(pcg_next(&q) == 16021905521437134002)
    assert(pcg_next(&q) == 11119440567189958216)
}

test "splitmix64 : les sorties de la référence" {
    var g: u64 = 1234567
    assert(splitmix_next(&g) == 6457827717110365317)
    assert(splitmix_next(&g) == 3203168211198807973)
    assert(splitmix_next(&g) == 9817491932198370423)
}

test "below : dans l'intervalle, et chaque valeur sortie" {
    var r: Xoshiro = xoshiro_seed(7)
    var seen: [u64; 6]
    for (var k: u64 = 0; k < 6; k += 1) {
        seen[k] = 0
    }
    for (var i: u64 = 0; i < 600; i += 1) {
        var d: u64 = xoshiro_below(&r, 6)
        assert(d < 6)
        seen[d] += 1
    }
    for (var j: u64 = 0; j < 6; j += 1) {
        assert(seen[j] > 60)
    }
    assert(xoshiro_below(&r, 1) == 0)
    assert(xoshiro_below(&r, 0) == 0)
    var p: Pcg = pcg_seed(7)
    for (var m: u64 = 0; m < 100; m += 1) {
        var e: u64 = pcg_below(&p, 1000)
        assert(e < 1000)
    }
}

test "f64 : dans [0, 1)" {
    var r: Xoshiro = xoshiro_seed(3)
    var s: f64 = 0.0
    for (var i: u64 = 0; i < 1000; i += 1) {
        var f: f64 = xoshiro_f64(&r)
        assert(f >= 0.0)
        assert(f < 1.0)
        s += f
    }
    assert(s > 450.0)
    assert(s < 550.0)
}

test "fill : la suite de next ; jump : celle de la référence" {
    var r: Xoshiro = xoshiro_seed(11)
    var a: [u64; 10]
    xoshiro_fill(&r, &a[0], 10)
    var q: Xoshiro = xoshiro_seed(11)
    for (var k: u64 = 0; k < 10; k += 1) {
        assert(a[k] == xoshiro_next(&q))
    }
    assert(r.s0 == q.s0)
    assert(r.s3 == q.s3)
    var b: Xoshiro = xoshiro_seed(11)
    xoshiro_jump(&b)
    assert(xoshiro_next(&b) == 35109889632992780)       // xoshiro256starstar.c : jump() puis next()
    assert(xoshiro_next(&b) == 5646185226124480238)
}
