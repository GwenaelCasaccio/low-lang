// std.math : fonctions mathématiques sans libm, un seul source pour f32 et f64.
//
//   import std.math
//   var y: f64 = exp(f64, x)                         // un nombre
//   exp_all(f32, dst, a, n)                          // dst[i] = exp(a[i]), 8 voies AVX2, 4 NEON
//   var l: f32 = log(f32, x)
//   var s: f64 = sin(f64, x)                         // cos, tanh ; exp_fast : moins précis
//
// Erreur : au plus 1 ULP (mesurée en f64 : exp 0,75, log 0,78, sin et cos 0,71, tanh 0,56 ; f32 :
// exp et log vérifiés sur leurs 2^32 valeurs ; tests/test_math.py). Le nombre et le tableau
// donnent les mêmes bits : un seul noyau, écrit une fois pour un f64 et pour un vecteur f64x4
// (paramètres V, I : le type flottant et ses bits ; full = 1 : avec les cas rares). Les cas rares
// (débordement, sous-normaux, NaN, infinis) sont choisis par select dans le noyau complet ; les
// boucles _all testent un vecteur entier (popcount d'un masque) et ne passent par le noyau complet,
// un par un, que si une voie est rare : les autres n'ont ni bornes ni select.
//
// exp : x = k ln 2 + r, |r| <= ln 2 / 2 ; e^r par Taylor (degré 13 en f64, 7 en f32), 1 + r
// ajouté sans perte (Fast2Sum), puis 2^k posé dans l'exposant (k << 52 ajouté aux bits) ; au-delà
// de 2^±1000 (2^±100 en f32), un produit de plus fait l'infini ou le sous-normal arrondi une fois.
// log : x = 2^k m, m dans [√2/2, √2[, log m = 2 atanh(f / (2 + f)) avec f = m - 1 (fdlibm), la
// série de atanh sur 10 termes en f64, 4 en f32. Un sous-normal est d'abord multiplié par 2^54.
@safety(ptr)
// --- exp ---

@inline
fn _exp64(comptime V: type, comptime I: type, comptime full: u64, x: V) -> V {
    var c: V = x                                                 // full = 0 : |x| <= 708, pas de NaN
    comptime if (full == 1) {
        c = select(x > 710.0, 710.0, x)
        c = select(c < -746.0, -746.0, c)
    }
    var t: V = fma(c, 1.4426950408889634, 6755399441055744.0)  // k dans les bits bas de t (2^52 + 2^51)
    var kd: V = t - 6755399441055744.0
    var hi: V = fma(kd, -0.6931471803691238, c)                 // ln 2 haut : 32 bits, k * haut exact
    var r: V = fma(kd, -1.9082149292705877e-10, hi)
    var d: V = hi - r
    var rlo: V = fma(kd, -1.9082149292705877e-10, d)            // ce que r a perdu en arrondissant
    var s: V = fma(r, 1.6059043836821613e-10, 2.08767569878681e-09)
    s = fma(s, r, 2.505210838544172e-08)
    s = fma(s, r, 2.755731922398589e-07)
    s = fma(s, r, 2.7557319223985893e-06)
    s = fma(s, r, 2.48015873015873e-05)
    s = fma(s, r, 0.0001984126984126984)
    s = fma(s, r, 0.001388888888888889)
    s = fma(s, r, 0.008333333333333333)
    s = fma(s, r, 0.041666666666666664)
    s = fma(s, r, 0.16666666666666666)
    s = fma(s, r, 0.5)
    var u: V = r * r
    var inner: V = fma(u, s, rlo)
    var one: V = r + 1.0
    var back: V = 1.0 - one
    var e1: V = back + r                                         // 1 + r = one + e1, exactement
    var tail: V = e1 + inner
    var res: V = one + tail
    var kb: I = bitcast(t)
    var rb: I = bitcast(res)
    var y: V
    comptime if (full == 1) {
        var low: I = select(kd < -1000.0, 1000, 0)
        var adj: I = select(kd > 1000.0, -1000, low)
        var fac: V = select(kd < -1000.0, 9.332636185032189e-302, 1.0)  // 2^-1000
        fac = select(kd > 1000.0, 1.0715086071862673e301, fac)          // 2^1000
        var kk: I = kb + adj
        var sh: I = kk << 52
        var yb: I = rb + sh
        y = bitcast(yb)
        y = y * fac
        y = select(x != x, x, y)
    } else {
        var sh0: I = kb << 52
        var yb0: I = rb + sh0
        y = bitcast(yb0)
    }
    return y
}

@inline
fn _exp32(comptime V: type, comptime I: type, comptime full: u64, x: V) -> V {
    var c: V = x                                                 // full = 0 : |x| <= 87, pas de NaN
    comptime if (full == 1) {
        c = select(x > 89.0, 89.0, x)
        c = select(c < -104.0, -104.0, c)
    }
    var t: V = fma(c, 1.4426950216293335, 12582912.0)             // 2^23 + 2^22
    var kd: V = t - 12582912.0
    var hi: V = fma(kd, -0.693145751953125, c)
    var r: V = fma(kd, -1.428606765330187e-06, hi)
    var d: V = hi - r
    var rlo: V = fma(kd, -1.428606765330187e-06, d)
    var s: V = fma(r, 0.00019841270113829523, 0.0013888889225199819)
    s = fma(s, r, 0.008333333767950535)
    s = fma(s, r, 0.0416666679084301)
    s = fma(s, r, 0.1666666716337204)
    s = fma(s, r, 0.5)
    var u: V = r * r
    var inner: V = fma(u, s, rlo)
    var one: V = r + 1.0
    var back: V = 1.0 - one
    var e1: V = back + r
    var tail: V = e1 + inner
    var res: V = one + tail
    var kb: I = bitcast(t)
    var rb: I = bitcast(res)
    var y: V
    comptime if (full == 1) {
        var low: I = select(kd < -100.0, 100, 0)
        var adj: I = select(kd > 100.0, -100, low)
        var fac: V = select(kd < -100.0, 7.888609052210118e-31, 1.0)    // 2^-100
        fac = select(kd > 100.0, 1.2676506002282294e30, fac)            // 2^100
        var kk: I = kb + adj
        var sh: I = kk << 23
        var yb: I = rb + sh
        y = bitcast(yb)
        y = y * fac
        y = select(x != x, x, y)
    } else {
        var sh0: I = kb << 23
        var yb0: I = rb + sh0
        y = bitcast(yb0)
    }
    return y
}

// e^x : l'infini au-delà de 709,78 (88,72 en f32), 0 en deçà de -745,13 (-103,97), NaN gardé
fn exp(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        y = _exp32(f32, i32, 1, x)
    } else {
        y = _exp64(f64, i64, 1, x)
    }
    return y
}

// dst[i] = exp(a[i]) pour i < n (dst peut être a) : 8 (f32) ou 4 (f64) voies à la fois (4 ou 2 sur
// aarch64), le reste un par un. Un vecteur dont une voie sort de [-87, 87] ([-708, 708] en f64) ou
// est NaN passe un par un : les voies ordinaires n'ont ni bornes, ni retouche, ni select.
fn exp_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 8 <= n) {
            unsafe { var v: f32x8 = a[i] }
            var vb: i32x8 = bitcast(v)
            var ab: i32x8 = vb & 2147483647
            var av: f32x8 = bitcast(ab)
            var big: f32x8 = av > 87.0
            var nan: f32x8 = v != v
            var odd: f32x8 = big | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 8; k += 1) {
                    unsafe { dst[i + k] = exp(T, a[i + k]) }
                }
            } else {
                var w: f32x8 = _exp32(f32x8, i32x8, 0, v)
                unsafe { dst[i] = w }
            }
            i += 8
        }
    } else {
        while (i + 4 <= n) {
            unsafe { var v: f64x4 = a[i] }
            var vb: i64x4 = bitcast(v)
            var ab: i64x4 = vb & 9223372036854775807
            var av: f64x4 = bitcast(ab)
            var big: f64x4 = av > 708.0
            var nan: f64x4 = v != v
            var odd: f64x4 = big | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = exp(T, a[i + k]) }
                }
            } else {
                var w: f64x4 = _exp64(f64x4, i64x4, 0, v)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    }
    while (i < n) {
        unsafe { dst[i] = exp(T, a[i]) }
        i += 1
    }
}

fn exp_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 4 <= n) {
            unsafe { var v: f32x4 = a[i] }
            var vb: i32x4 = bitcast(v)
            var ab: i32x4 = vb & 2147483647
            var av: f32x4 = bitcast(ab)
            var big: f32x4 = av > 87.0
            var nan: f32x4 = v != v
            var odd: f32x4 = big | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = exp(T, a[i + k]) }
                }
            } else {
                var w: f32x4 = _exp32(f32x4, i32x4, 0, v)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    } else {
        while (i + 2 <= n) {
            unsafe { var v: f64x2 = a[i] }
            var vb: i64x2 = bitcast(v)
            var ab: i64x2 = vb & 9223372036854775807
            var av: f64x2 = bitcast(ab)
            var big: f64x2 = av > 708.0
            var nan: f64x2 = v != v
            var odd: f64x2 = big | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 2; k += 1) {
                    unsafe { dst[i + k] = exp(T, a[i + k]) }
                }
            } else {
                var w: f64x2 = _exp64(f64x2, i64x2, 0, v)
                unsafe { dst[i] = w }
            }
            i += 2
        }
    }
    while (i < n) {
        unsafe { dst[i] = exp(T, a[i]) }
        i += 1
    }
}


// --- exp_fast ---
//
// e^x en moins d'instructions : même réduction, un polynôme d'un degré de moins pour 1 + r tout
// entier (ni Fast2Sum ni reste), x borné sans retouche des sous-normaux ni du NaN. Au plus 3 ULP
// pour x dans [-708, 709] ([-87, 88] en f32) ; hors de là : la valeur de la borne ; NaN : non défini.

@inline
fn _exp_fast64(comptime V: type, comptime I: type, comptime full: u64, x: V) -> V {
    var c: V = x                                                 // full = 0 : x déjà dans les bornes
    comptime if (full == 1) {
        c = select(x > 709.0, 709.0, x)
        c = select(c < -708.0, -708.0, c)
    }
    var t: V = fma(c, 1.4426950408889634, 6755399441055744.0)
    var kd: V = t - 6755399441055744.0
    var hi: V = fma(kd, -0.6931471803691238, c)
    var r: V = fma(kd, -1.9082149292705877e-10, hi)
    var q: V = fma(r, 2.08767569878681e-09, 2.505210838544172e-08)
    q = fma(q, r, 2.755731922398589e-07)
    q = fma(q, r, 2.7557319223985893e-06)
    q = fma(q, r, 2.48015873015873e-05)
    q = fma(q, r, 0.0001984126984126984)
    q = fma(q, r, 0.001388888888888889)
    q = fma(q, r, 0.008333333333333333)
    q = fma(q, r, 0.041666666666666664)
    q = fma(q, r, 0.16666666666666666)
    q = fma(q, r, 0.5)
    q = fma(q, r, 1.0)
    q = fma(q, r, 1.0)
    var kb: I = bitcast(t)
    var sh: I = kb << 52
    var qb: I = bitcast(q)
    var yb: I = qb + sh
    var y: V = bitcast(yb)
    return y
}

@inline
fn _exp_fast32(comptime V: type, comptime I: type, comptime full: u64, x: V) -> V {
    var c: V = x                                                 // full = 0 : x déjà dans les bornes
    comptime if (full == 1) {
        c = select(x > 88.0, 88.0, x)
        c = select(c < -87.0, -87.0, c)
    }
    var t: V = fma(c, 1.4426950216293335, 12582912.0)
    var kd: V = t - 12582912.0
    var hi: V = fma(kd, -0.693145751953125, c)
    var r: V = fma(kd, -1.428606765330187e-06, hi)
    var q: V = fma(r, 0.0013888889225199819, 0.008333333767950535)
    q = fma(q, r, 0.0416666679084301)
    q = fma(q, r, 0.1666666716337204)
    q = fma(q, r, 0.5)
    q = fma(q, r, 1.0)
    q = fma(q, r, 1.0)
    var kb: I = bitcast(t)
    var sh: I = kb << 23
    var qb: I = bitcast(q)
    var yb: I = qb + sh
    var y: V = bitcast(yb)
    return y
}

fn exp_fast(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        y = _exp_fast32(f32, i32, 1, x)
    } else {
        y = _exp_fast64(f64, i64, 1, x)
    }
    return y
}

fn exp_fast_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 8 <= n) {
            unsafe { var v: f32x8 = a[i] }
            var vb: i32x8 = bitcast(v)
            var ab: i32x8 = vb & 2147483647
            var av: f32x8 = bitcast(ab)
            var far: f32x8 = av > 87.0                     // bornée par le chemin un par un (NaN : non défini)
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 8; k += 1) {
                    unsafe { dst[i + k] = exp_fast(T, a[i + k]) }
                }
            } else {
                var w: f32x8 = _exp_fast32(f32x8, i32x8, 0, v)
                unsafe { dst[i] = w }
            }
            i += 8
        }
    } else {
        while (i + 4 <= n) {
            unsafe { var v: f64x4 = a[i] }
            var vb: i64x4 = bitcast(v)
            var ab: i64x4 = vb & 9223372036854775807
            var av: f64x4 = bitcast(ab)
            var far: f64x4 = av > 708.0                     // bornée par le chemin un par un (NaN : non défini)
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = exp_fast(T, a[i + k]) }
                }
            } else {
                var w: f64x4 = _exp_fast64(f64x4, i64x4, 0, v)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    }
    while (i < n) {
        unsafe { dst[i] = exp_fast(T, a[i]) }
        i += 1
    }
}

fn exp_fast_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 4 <= n) {
            unsafe { var v: f32x4 = a[i] }
            var vb: i32x4 = bitcast(v)
            var ab: i32x4 = vb & 2147483647
            var av: f32x4 = bitcast(ab)
            var far: f32x4 = av > 87.0                     // bornée par le chemin un par un (NaN : non défini)
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = exp_fast(T, a[i + k]) }
                }
            } else {
                var w: f32x4 = _exp_fast32(f32x4, i32x4, 0, v)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    } else {
        while (i + 2 <= n) {
            unsafe { var v: f64x2 = a[i] }
            var vb: i64x2 = bitcast(v)
            var ab: i64x2 = vb & 9223372036854775807
            var av: f64x2 = bitcast(ab)
            var far: f64x2 = av > 708.0                     // bornée par le chemin un par un (NaN : non défini)
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 2; k += 1) {
                    unsafe { dst[i + k] = exp_fast(T, a[i + k]) }
                }
            } else {
                var w: f64x2 = _exp_fast64(f64x2, i64x2, 0, v)
                unsafe { dst[i] = w }
            }
            i += 2
        }
    }
    while (i < n) {
        unsafe { dst[i] = exp_fast(T, a[i]) }
        i += 1
    }
}

// --- log ---

@inline
fn _log64(comptime V: type, comptime I: type, comptime full: u64, x: V) -> V {
    var xs: V = x                                                // full = 0 : x normal, fini, > 0
    comptime if (full == 1) {
        var big: V = select(x < 2.2250738585072014e-308, 18014398509481984.0, 1.0)  // 2^54
        xs = x * big
    }
    var ix: I = bitcast(xs)
    var tmp: I = ix + 2638147582215219                          // + 1023 << 52 - les bits de √2/2
    var kb: I = tmp >> 52                                       // k + 1023
    var top: I = kb << 52
    var iz: I = ix - top
    iz = iz + 4607182418800017408                               // m, l'exposant de 1
    var z: V = bitcast(iz)
    var kf: I = kb + 4841369599423283200                        // 2^52 + k + 1023
    var kd0: V = bitcast(kf)
    var kd: V = kd0 - 4503599627371519.0
    comptime if (full == 1) {
        var kadj: V = select(x < 2.2250738585072014e-308, -54.0, 0.0)
        kd = kd + kadj
    }
    var f: V = z - 1.0
    var den: V = f + 2.0
    var s: V = f / den
    var zz: V = s * s
    var big_r: V = fma(zz, 0.09523809523809523, 0.10526315789473684)
    big_r = fma(big_r, zz, 0.11764705882352941)
    big_r = fma(big_r, zz, 0.13333333333333333)
    big_r = fma(big_r, zz, 0.15384615384615385)
    big_r = fma(big_r, zz, 0.18181818181818182)
    big_r = fma(big_r, zz, 0.2222222222222222)
    big_r = fma(big_r, zz, 0.2857142857142857)
    big_r = fma(big_r, zz, 0.4)
    big_r = fma(big_r, zz, 0.6666666666666666)
    big_r = big_r * zz
    var ff: V = f * f
    var hfsq: V = ff * 0.5
    var hr: V = hfsq + big_r
    var lo: V = kd * 1.9082149292705877e-10
    var part: V = fma(s, hr, lo)
    var inner: V = hfsq - part
    var m: V = inner - f
    var y: V = fma(kd, 0.6931471803691238, 0.0 - m)
    comptime if (full == 1) {
        var nanb: I = 9221120237041090560
        var nan: V = bitcast(nanb)
        var infb: I = 9218868437227405312
        var inf: V = bitcast(infb)
        var ninfb: I = -4503599627370496
        var ninf: V = bitcast(ninfb)
        y = select(x == inf, inf, y)
        y = select(x == 0.0, ninf, y)
        y = select(x >= 0.0, y, nan)                            // x < 0 ou NaN
    }
    return y
}

@inline
fn _log32(comptime V: type, comptime I: type, comptime full: u64, x: V) -> V {
    var xs: V = x                                                // full = 0 : x normal, fini, > 0
    comptime if (full == 1) {
        var big: V = select(x < 1.1754943508222875e-38, 16777216.0, 1.0)  // 2^24
        xs = x * big
    }
    var ix: I = bitcast(xs)
    var tmp: I = ix + 4913933
    var kb: I = tmp >> 23
    var top: I = kb << 23
    var iz: I = ix - top
    iz = iz + 1065353216
    var z: V = bitcast(iz)
    var kf: I = kb + 1258291200
    var kd0: V = bitcast(kf)
    var kd: V = kd0 - 8388735.0
    comptime if (full == 1) {
        var kadj: V = select(x < 1.1754943508222875e-38, -24.0, 0.0)
        kd = kd + kadj
    }
    var f: V = z - 1.0
    var den: V = f + 2.0
    var s: V = f / den
    var zz: V = s * s
    var big_r: V = fma(zz, 0.2222222222222222, 0.2857142857142857)
    big_r = fma(big_r, zz, 0.4)
    big_r = fma(big_r, zz, 0.6666666666666666)
    big_r = big_r * zz
    var ff: V = f * f
    var hfsq: V = ff * 0.5
    var hr: V = hfsq + big_r
    var lo: V = kd * 1.428606765330187e-06
    var part: V = fma(s, hr, lo)
    var inner: V = hfsq - part
    var m: V = inner - f
    var y: V = fma(kd, 0.693145751953125, 0.0 - m)
    comptime if (full == 1) {
        var nanb: I = 2143289344
        var nan: V = bitcast(nanb)
        var infb: I = 2139095040
        var inf: V = bitcast(infb)
        var ninfb: I = -8388608
        var ninf: V = bitcast(ninfb)
        y = select(x == inf, inf, y)
        y = select(x == 0.0, ninf, y)
        y = select(x >= 0.0, y, nan)
    }
    return y
}

// ln x : -inf en 0, NaN pour x < 0
fn log(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        y = _log32(f32, i32, 1, x)
    } else {
        y = _log64(f64, i64, 1, x)
    }
    return y
}


// dst[i] = log(a[i]) : comme exp_all ; un vecteur dont une voie est nulle, négative, sous-normale,
// infinie ou NaN passe un par un.
fn log_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 8 <= n) {
            unsafe { var v: f32x8 = a[i] }
            var low: f32x8 = v < 1.1754943508222875e-38                       // 0, négatif, sous-normal, -inf
            var high: f32x8 = v > 3.4028234663852886e38                      // +inf
            var nan: f32x8 = v != v
            var lh: f32x8 = low | high
            var odd: f32x8 = lh | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 8; k += 1) {
                    unsafe { dst[i + k] = log(T, a[i + k]) }
                }
            } else {
                var w: f32x8 = _log32(f32x8, i32x8, 0, v)
                unsafe { dst[i] = w }
            }
            i += 8
        }
    } else {
        while (i + 4 <= n) {
            unsafe { var v: f64x4 = a[i] }
            var low: f64x4 = v < 2.2250738585072014e-308                       // 0, négatif, sous-normal, -inf
            var high: f64x4 = v > 1.7976931348623157e308                      // +inf
            var nan: f64x4 = v != v
            var lh: f64x4 = low | high
            var odd: f64x4 = lh | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = log(T, a[i + k]) }
                }
            } else {
                var w: f64x4 = _log64(f64x4, i64x4, 0, v)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    }
    while (i < n) {
        unsafe { dst[i] = log(T, a[i]) }
        i += 1
    }
}

fn log_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 4 <= n) {
            unsafe { var v: f32x4 = a[i] }
            var low: f32x4 = v < 1.1754943508222875e-38                       // 0, négatif, sous-normal, -inf
            var high: f32x4 = v > 3.4028234663852886e38                      // +inf
            var nan: f32x4 = v != v
            var lh: f32x4 = low | high
            var odd: f32x4 = lh | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = log(T, a[i + k]) }
                }
            } else {
                var w: f32x4 = _log32(f32x4, i32x4, 0, v)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    } else {
        while (i + 2 <= n) {
            unsafe { var v: f64x2 = a[i] }
            var low: f64x2 = v < 2.2250738585072014e-308                       // 0, négatif, sous-normal, -inf
            var high: f64x2 = v > 1.7976931348623157e308                      // +inf
            var nan: f64x2 = v != v
            var lh: f64x2 = low | high
            var odd: f64x2 = lh | nan
            @cold
            if (popcount(odd) != 0) {
                for (var k: u64 = 0; k < 2; k += 1) {
                    unsafe { dst[i + k] = log(T, a[i + k]) }
                }
            } else {
                var w: f64x2 = _log64(f64x2, i64x2, 0, v)
                unsafe { dst[i] = w }
            }
            i += 2
        }
    }
    while (i < n) {
        unsafe { dst[i] = log(T, a[i]) }
        i += 1
    }
}


// --- sin, cos ---
//
// x = n π/2 + r, |r| <= π/4, r gardé en deux flottants (r + rl) : jusqu'à 2^20, π/2 en trois
// parties (Cody et Waite) et n * P2 retranché sans perte (son produit exact, puis TwoSum) ;
// au-delà, les bits de 2/π (Payne et Hanek) : 4 mots de 64 bits multipliés par la mantisse,
// x 2/π modulo 4 à 128 bits près (le pire cas des f64, 6381956970095103 * 2^797, laisse
// r ~ 2^-61 : il en reste 60 justes). sin r et cos r par Taylor (jusqu'à r^17 et r^18), le
// quart de tour n mod 4 choisit l'un ou l'autre et le signe, par les bits.

// 2/π en binaire : 0.A2F9836E4E441529 FC2757D1F534DDC0 ... (20 mots, assez pour 2^1024)
const _MATH_2_PI: [u64; 20] = [
    11743562013128004905, 18169587780923219392, 15808362127397457985, 18325537948574664033,
    13196794004601950944, 452944820249399836, 18311050168422213438, 16754012890938950788,
    16833452818741296705, 4148332274289687028, 11278244420634880059, 2303758334597371919,
    17235013589178936607, 7869616827067468215, 5712322887342352941, 8441921394348257659,
    4397547296490951402, 7780917995555872008, 6197850593633725355, 17352294737506481693
]

@inline
fn _ksin(comptime V: type, r: V, rl: V) -> V {
    var z: V = r * r
    var p: V = fma(z, 2.8114572543455206e-15, -7.647163731819816e-13)
    p = fma(p, z, 1.6059043836821613e-10)
    p = fma(p, z, -2.505210838544172e-08)
    p = fma(p, z, 2.7557319223985893e-06)
    p = fma(p, z, -0.0001984126984126984)
    p = fma(p, z, 0.008333333333333333)
    p = fma(p, z, -0.16666666666666666)
    var v: V = z * r
    var hz: V = z * -0.5
    var corr: V = fma(hz, rl, rl)                              // rl cos r, à r^2 près
    var tail: V = fma(v, p, corr)
    var y: V = r + tail
    y = select(r == 0.0, r, y)                                 // sin -0 = -0
    return y
}

@inline
fn _kcos(comptime V: type, r: V, rl: V) -> V {
    var z: V = r * r
    var p: V = fma(z, -1.5619206968586225e-16, 4.779477332387385e-14)
    p = fma(p, z, -1.1470745597729725e-11)
    p = fma(p, z, 2.08767569878681e-09)
    p = fma(p, z, -2.755731922398589e-07)
    p = fma(p, z, 2.48015873015873e-05)
    p = fma(p, z, -0.001388888888888889)
    p = fma(p, z, 0.041666666666666664)
    var hz: V = z * 0.5
    var w: V = 1.0 - hz
    var lost: V = 1.0 - w
    lost = lost - hz                                           // ce que w a perdu (fdlibm)
    var zz: V = z * z
    var rr: V = r * rl
    var q: V = fma(zz, p, 0.0 - rr)
    var tail: V = lost + q
    var y: V = w + tail
    return y
}

// le quart de tour : n impair échange sin et cos, n mod 4 dans {2, 3} change le signe (cos : n + 1)
@inline
fn _quarter(comptime V: type, comptime I: type, s: V, c: V, n: I, shift: I) -> V {
    var q: I = n + shift
    var odd: I = q & 1
    var m: I = 0 - odd
    var sb: I = bitcast(s)
    var cb: I = bitcast(c)
    var diff: I = sb ^ cb
    diff = diff & m
    var vb: I = sb ^ diff
    var half: I = q & 2
    var sign: I = half << 62
    vb = vb ^ sign
    var y: V = bitcast(vb)
    return y
}

// |x| < 2^20 (au-delà, n * P1 ne serait plus exact) ; shift 0 : sin, 1 : cos
@inline
fn _trig64(comptime V: type, comptime I: type, x: V, shift: I) -> V {
    var t: V = fma(x, 0.6366197723675814, 6755399441055744.0)
    var nd: V = t - 6755399441055744.0
    var a: V = fma(nd, -1.5707963267948966, x)                // exact : x et n P1 au même grain
    var p: V = nd * 6.123233995736766e-17
    var pe: V = fma(nd, 6.123233995736766e-17, 0.0 - p)      // l'erreur exacte du produit
    var b: V = a - p
    var v: V = b - a
    var bv: V = b - v
    var e1: V = a - bv
    var e2: V = 0.0 - p
    e2 = e2 - v
    var e: V = e1 + e2                                         // a - p = b + e, exactement
    var lo: V = e - pe
    var rlo: V = fma(nd, 1.4973849048591698e-33, lo)
    var r: V = b + rlo
    var rd: V = b - r
    var rl: V = rd + rlo
    r = select(nd == 0.0, x, r)                                // n = 0 : r = x, -0 compris
    var s: V = _ksin(V, r, rl)
    var c: V = _kcos(V, r, rl)
    var n: I = bitcast(t)
    var y: V = _quarter(V, I, s, c, n, shift)
    return y
}

// 64 bits de la mantisse fois 2/π, à partir du bit o (L : cinq mots, le plus faible d'abord)
@inline
fn _math_bits(l: ptr<u64>, o: u64) -> u64 {
    var k: u64 = o >> 6
    var sh: u64 = o & 63
    unsafe { var low: u64 = l[k] >> sh }
    unsafe { var up: u64 = l[k + 1] }
    var back: u64 = 64 - sh
    var high: u64 = up << (back & 63)
    high = select(sh == 0, 0, high)
    return low | high
}

// |x| >= 2^20 : Payne et Hanek
fn _trig_big(x: f64, shift: i64) -> f64 {
    var b: u64 = bitcast(x)
    var e: u64 = (b >> 52) & 2047
    if (e == 2047) {
        return x - x                                           // inf ou NaN : NaN
    }
    var m: u64 = (b & 4503599627370495) | 4503599627370496
    var big_e: u64 = e - 1075 + 64                             // E + 64 : E >= -32 au-dessus de 2^20
    var j0: u64 = 0
    if (big_e >= 66 + 64) {
        j0 = (big_e - 66) >> 6                                 // les mots d'avant ne font que des multiples de 4
    }
    var l: [u64; 6]
    var w3: u64 = _MATH_2_PI[j0 + 3]
    var w2: u64 = _MATH_2_PI[j0 + 2]
    var w1: u64 = _MATH_2_PI[j0 + 1]
    var w0: u64 = _MATH_2_PI[j0]
    var h3: u64 = mulhi(m, w3)
    var h2: u64 = mulhi(m, w2)
    var h1: u64 = mulhi(m, w1)
    var h0: u64 = mulhi(m, w0)
    l[0] = m * w3
    var p2: u64 = m * w2
    var p1: u64 = m * w1
    var p0: u64 = m * w0
    var c: bool = 0
    var s1: u64 = 0
    s1, c = add_overflow(h3, p2)
    l[1] = s1
    var s2: u64 = h2 + u64(c)
    var c2: bool = 0
    s2, c2 = add_overflow(s2, p1)
    l[2] = s2
    var s3: u64 = h1 + u64(c2)
    var c3: bool = 0
    s3, c3 = add_overflow(s3, p0)
    l[3] = s3
    l[4] = h0 + u64(c3)
    l[5] = 0
    var bpos: u64 = 64 * j0 + 256 + 64 - big_e                 // la virgule : 64 (j0 + 4) - E
    var q: u64 = _math_bits(&l[0], bpos) & 3
    var fh: u64 = _math_bits(&l[0], bpos - 64)
    var fl: u64 = _math_bits(&l[0], bpos - 128)
    if (fh >> 63 == 1) {                                       // au moins 1/2 : un quart de plus, f - 1
        q = q + 1
    }
    var fs: i64 = i64(fh)                                      // f = fs:fl * 2^-128, signé
    var top: i64 = fs & -2048
    var rest: u64 = u64(fs - top)
    var fhd: f64 = f64(top) * 5.421010862427522e-20            // 2^-64, exact : 53 bits au plus
    var low53: u64 = fl >> 11
    var lowd: f64 = f64(rest) * 9007199254740992.0 + f64(low53)
    var fld: f64 = lowd * 6.018531076210112e-36                // 2^-117
    var sh: f64 = fhd + fld
    var sl: f64 = fhd - sh
    sl = sl + fld
    var rh: f64 = sh * 1.5707963267948966
    var rl: f64 = fma(sh, 1.5707963267948966, 0.0 - rh)
    rl = fma(sh, 6.123233995736766e-17, rl)
    rl = fma(sl, 1.5707963267948966, rl)
    var r: f64 = rh + rl
    var rd: f64 = rh - r
    var rlo: f64 = rd + rl
    var n: i64 = i64(q)
    if (b >> 63 == 1) {
        r = 0.0 - r
        rlo = 0.0 - rlo
        n = 4 - n
    }
    var sn: f64 = _ksin(f64, r, rlo)
    var cs: f64 = _kcos(f64, r, rlo)
    var y: f64 = _quarter(f64, i64, sn, cs, n, shift)
    return y
}

fn _sin64(x: f64) -> f64 {
    var b: u64 = bitcast(x)
    @cold
    if ((b & 9223372036854775807) >= 4697254411347427328) {  // |x| >= 2^20, inf, NaN
        return tail _trig_big(x, 0)
    }
    var y: f64 = _trig64(f64, i64, x, 0)
    return y
}

fn _cos64(x: f64) -> f64 {
    var b: u64 = bitcast(x)
    @cold
    if ((b & 9223372036854775807) >= 4697254411347427328) {
        return tail _trig_big(x, 1)
    }
    var y: f64 = _trig64(f64, i64, x, 1)
    return y
}

// sin x, au plus 1 ULP sur tous les f64 (un f32 : calculé en f64, arrondi une fois)
fn sin(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        var w: f64 = f64(x)
        var r: f64 = _sin64(w)
        y = f32(r)
    } else {
        y = _sin64(x)
    }
    return y
}

fn cos(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        var w: f64 = f64(x)
        var r: f64 = _cos64(w)
        y = f32(r)
    } else {
        y = _cos64(x)
    }
    return y
}

// dst[i] = sin(a[i]) : f64 en 4 voies, une voie au-delà de 2^20 (ou infinie) fait passer ses
// voisines une par une (Payne et Hanek) ; f32 un par un, calculé en f64
fn sin_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 8) {
        while (i + 4 <= n) {
            unsafe { var v: f64x4 = a[i] }
            var vb: i64x4 = bitcast(v)
            var ab: i64x4 = vb & 9223372036854775807
            var av: f64x4 = bitcast(ab)
            var far: f64x4 = av >= 1048576.0
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = sin(T, a[i + k]) }
                }
            } else {
                var w: f64x4 = _trig64(f64x4, i64x4, v, 0)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    }
    while (i < n) {
        unsafe { dst[i] = sin(T, a[i]) }
        i += 1
    }
}

// dst[i] = sin(a[i]) : f64 en 2 voies, une voie au-delà de 2^20 (ou infinie) fait passer ses
// voisines une par une (Payne et Hanek) ; f32 un par un, calculé en f64
fn sin_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 8) {
        while (i + 2 <= n) {
            unsafe { var v: f64x2 = a[i] }
            var vb: i64x2 = bitcast(v)
            var ab: i64x2 = vb & 9223372036854775807
            var av: f64x2 = bitcast(ab)
            var far: f64x2 = av >= 1048576.0
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 2; k += 1) {
                    unsafe { dst[i + k] = sin(T, a[i + k]) }
                }
            } else {
                var w: f64x2 = _trig64(f64x2, i64x2, v, 0)
                unsafe { dst[i] = w }
            }
            i += 2
        }
    }
    while (i < n) {
        unsafe { dst[i] = sin(T, a[i]) }
        i += 1
    }
}

// dst[i] = cos(a[i]) : f64 en 4 voies, une voie au-delà de 2^20 (ou infinie) fait passer ses
// voisines une par une (Payne et Hanek) ; f32 un par un, calculé en f64
fn cos_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 8) {
        while (i + 4 <= n) {
            unsafe { var v: f64x4 = a[i] }
            var vb: i64x4 = bitcast(v)
            var ab: i64x4 = vb & 9223372036854775807
            var av: f64x4 = bitcast(ab)
            var far: f64x4 = av >= 1048576.0
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 4; k += 1) {
                    unsafe { dst[i + k] = cos(T, a[i + k]) }
                }
            } else {
                var w: f64x4 = _trig64(f64x4, i64x4, v, 1)
                unsafe { dst[i] = w }
            }
            i += 4
        }
    }
    while (i < n) {
        unsafe { dst[i] = cos(T, a[i]) }
        i += 1
    }
}

// dst[i] = cos(a[i]) : f64 en 2 voies, une voie au-delà de 2^20 (ou infinie) fait passer ses
// voisines une par une (Payne et Hanek) ; f32 un par un, calculé en f64
fn cos_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 8) {
        while (i + 2 <= n) {
            unsafe { var v: f64x2 = a[i] }
            var vb: i64x2 = bitcast(v)
            var ab: i64x2 = vb & 9223372036854775807
            var av: f64x2 = bitcast(ab)
            var far: f64x2 = av >= 1048576.0
            @cold
            if (popcount(far) != 0) {
                for (var k: u64 = 0; k < 2; k += 1) {
                    unsafe { dst[i + k] = cos(T, a[i + k]) }
                }
            } else {
                var w: f64x2 = _trig64(f64x2, i64x2, v, 1)
                unsafe { dst[i] = w }
            }
            i += 2
        }
    }
    while (i < n) {
        unsafe { dst[i] = cos(T, a[i]) }
        i += 1
    }
}

// --- tanh ---
//
// |x| < 1/4 : x + x^3 P(x^2), Taylor jusqu'à x^21 ; sinon 1 - 2 / (e^2|x| + 1) en deux flottants :
// e^2|x| et son reste (le noyau de exp, sans rien perdre de 1 + r), le quotient corrigé par son
// reste (fma), puis 1 - t sans perte (Fast2Sum). Mesuré : 0,56 ULP. Les deux chemins, puis select.

@inline
fn _tanh64(comptime V: type, comptime I: type, x: V) -> V {
    var x_bits: I = bitcast(x)
    var abs_bits: I = x_bits & 9223372036854775807
    var sign_bit: I = x_bits ^ abs_bits                                        // le bit de signe
    var mag: V = bitcast(abs_bits)
    var z: V = mag * mag
    var p: V = fma(z, 9.691537956929451e-05, -0.00023912911424355248)
    p = fma(p, z, 0.000590027440945586)
    p = fma(p, z, -0.0014558343870513183)
    p = fma(p, z, 0.003592128036572481)
    p = fma(p, z, -0.008863235529902197)
    p = fma(p, z, 0.021869488536155203)
    p = fma(p, z, -0.05396825396825397)
    p = fma(p, z, 0.13333333333333333)
    p = fma(p, z, -0.3333333333333333)
    var az: V = mag * z
    var small: V = fma(az, p, mag)
    var c: V = select(mag > 20.0, 20.0, mag)                     // au-delà, tanh vaut 1 à l'arrondi
    c = c + c
    var t: V = fma(c, 1.4426950408889634, 6755399441055744.0)
    var kd: V = t - 6755399441055744.0
    var hi: V = fma(kd, -0.6931471803691238, c)
    var r: V = fma(kd, -1.9082149292705877e-10, hi)
    var d: V = hi - r
    var rlo: V = fma(kd, -1.9082149292705877e-10, d)
    var s: V = fma(r, 1.6059043836821613e-10, 2.08767569878681e-09)
    s = fma(s, r, 2.505210838544172e-08)
    s = fma(s, r, 2.755731922398589e-07)
    s = fma(s, r, 2.7557319223985893e-06)
    s = fma(s, r, 2.48015873015873e-05)
    s = fma(s, r, 0.0001984126984126984)
    s = fma(s, r, 0.001388888888888889)
    s = fma(s, r, 0.008333333333333333)
    s = fma(s, r, 0.041666666666666664)
    s = fma(s, r, 0.16666666666666666)
    s = fma(s, r, 0.5)
    var u: V = r * r
    var inner: V = fma(u, s, rlo)
    var one: V = r + 1.0
    var back: V = 1.0 - one
    var e1: V = back + r
    var tail: V = e1 + inner
    var res: V = one + tail
    var rd: V = one - res
    var res_lo: V = rd + tail                                  // e^r = res + res_lo
    var kb: I = bitcast(t)
    var sc: I = kb + 1023
    sc = sc << 52
    var scale: V = bitcast(sc)                                 // 2^k, k <= 58
    var eh: V = res * scale
    var el: V = res_lo * scale
    var den_hi: V = eh + 1.0
    var den_d: V = eh - den_hi
    den_d = den_d + 1.0
    var den_lo: V = den_d + el                                        // e^2|x| + 1 = den_hi + den_lo
    var q_hi: V = 2.0 / den_hi
    var nth: V = 0.0 - q_hi
    var rem: V = fma(nth, den_hi, 2.0)
    var tdl: V = q_hi * den_lo
    rem = rem - tdl
    var half: V = q_hi * 0.5
    var q_lo: V = rem * half                                     // 2 / (den_hi + den_lo) = q_hi + q_lo
    var sv: V = 1.0 - q_hi
    var er: V = 1.0 - sv
    er = er - q_hi
    var e2: V = er - q_lo
    var large: V = sv + e2
    var y: V = select(mag < 0.25, small, large)
    var yb: I = bitcast(y)
    yb = yb | sign_bit
    var out: V = bitcast(yb)
    return out
}

// tanh x, au plus 1 ULP (un f32 : calculé en f64, arrondi une fois)
fn tanh(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        var w: f64 = f64(x)
        var r: f64 = _tanh64(f64, i64, w)
        y = f32(r)
    } else {
        y = _tanh64(f64, i64, x)
    }
    return y
}

// dst[i] = tanh(a[i]) : f64 en 4 voies, f32 un par un (calculé en f64)
fn tanh_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 8) {
        while (i + 4 <= n) {
            unsafe { var v: f64x4 = a[i] }
            var w: f64x4 = _tanh64(f64x4, i64x4, v)
            unsafe { dst[i] = w }
            i += 4
        }
    }
    while (i < n) {
        unsafe { dst[i] = tanh(T, a[i]) }
        i += 1
    }
}

// dst[i] = tanh(a[i]) : f64 en 2 voies, f32 un par un (calculé en f64)
fn tanh_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 8) {
        while (i + 2 <= n) {
            unsafe { var v: f64x2 = a[i] }
            var w: f64x2 = _tanh64(f64x2, i64x2, v)
            unsafe { dst[i] = w }
            i += 2
        }
    }
    while (i < n) {
        unsafe { dst[i] = tanh(T, a[i]) }
        i += 1
    }
}

// --- instances mesurées contre la libm de glibc (ref/math.c : expf, exp, logf, log, sin, cos, tanh ; gcc -O3
// -ffast-math en fait des appels vectoriels à libmvec) ; dst.compare = 0 : l'arrondi peut différer
// d'un ULP, la précision est vérifiée par tests/test_math.py ---

@data(n = 4096, a = uniform(-80, 80), dst.compare = 0)
@expect(golden_cove: vs_c <= 2.0)
@expect(gracemont: vs_c <= 3.7)
@expect(neoverse_n2: vs_c <= 3.5)
fn exp_all_f32(dst: ptr<f32>, a: ptr<f32>, n: u64) {
    exp_all(f32, dst, a, n)
}

@data(n = 4096, a = uniform(-80, 80), dst.compare = 0)
@expect(golden_cove: vs_c <= 1.05)
@expect(gracemont: vs_c <= 3.2)
fn exp_fast_all_f32(dst: ptr<f32>, a: ptr<f32>, n: u64) {
    exp_fast_all(f32, dst, a, n)
}

@data(n = 4096, a = uniform(-700, 700), dst.compare = 0)
@expect(golden_cove: vs_c <= 1.65)
@expect(gracemont: vs_c <= 4.0)
@expect(neoverse_n2: vs_c <= 5.6)
fn exp_all_f64(dst: ptr<f64>, a: ptr<f64>, n: u64) {
    exp_all(f64, dst, a, n)
}

@data(n = 4096, a = uniform(-700, 700), dst.compare = 0)
@expect(golden_cove: vs_c <= 1.25)
@expect(gracemont: vs_c <= 3.8)
fn exp_fast_all_f64(dst: ptr<f64>, a: ptr<f64>, n: u64) {
    exp_fast_all(f64, dst, a, n)
}

@data(n = 4096, a = uniform(-20, 20), dst.compare = 0)
@expect(golden_cove: vs_c <= 2.9)
@expect(gracemont: vs_c <= 5.6)
@expect(neoverse_n2: vs_c <= 6.6)
fn sin_all_f64(dst: ptr<f64>, a: ptr<f64>, n: u64) {
    sin_all(f64, dst, a, n)
}

@data(n = 4096, a = uniform(-20, 20), dst.compare = 0)
@expect(golden_cove: vs_c <= 2.9)
@expect(gracemont: vs_c <= 5.6)
@expect(neoverse_n2: vs_c <= 6.0)
fn cos_all_f64(dst: ptr<f64>, a: ptr<f64>, n: u64) {
    cos_all(f64, dst, a, n)
}

@data(n = 4096, a = uniform(-5, 5), dst.compare = 0)
@expect(golden_cove: vs_c <= 1.75)
@expect(gracemont: vs_c <= 4.6)
@expect(neoverse_n2: vs_c <= 1.6)
fn tanh_all_f64(dst: ptr<f64>, a: ptr<f64>, n: u64) {
    tanh_all(f64, dst, a, n)
}

@data(n = 4096, a = uniform(1, 100000), dst.compare = 0)
@expect(golden_cove: vs_c <= 1.4)
@expect(gracemont: vs_c <= 3.0)
@expect(neoverse_n2: vs_c <= 3.1)
fn log_all_f32(dst: ptr<f32>, a: ptr<f32>, n: u64) {
    log_all(f32, dst, a, n)
}

@data(n = 4096, a = uniform(1, 100000), dst.compare = 0)
@expect(golden_cove: vs_c <= 1.3)
@expect(gracemont: vs_c <= 3.5)
@expect(neoverse_n2: vs_c <= 4.9)
fn log_all_f64(dst: ptr<f64>, a: ptr<f64>, n: u64) {
    log_all(f64, dst, a, n)
}

// --- tests ---

test "exp, valeurs exactes et bornes" {
    var one: f64 = exp(f64, 0.0)
    assert(one == 1.0)
    var e: f64 = exp(f64, 1.0)
    assert(e == 2.718281828459045)
    var big: f64 = exp(f64, 709.0)
    assert(big == 8.218407461554972e307)
    var tiny: f64 = exp(f64, -740.0)
    assert(tiny == 4.2e-322)
    var over: f64 = exp(f64, 710.0)
    var under: f64 = exp(f64, -746.0)
    assert(under == 0.0)
    var ratio: f64 = 1.0 / over
    assert(ratio == 0.0)
    var ef: f32 = exp(f32, 1.0)
    assert(ef == 2.7182817)
    var hf: f32 = exp(f32, -100.0)
    assert(hf == 3.783505853677006e-44)
}

test "en voies : les mêmes bits qu'un par un" {
    var a: [f64; 7]
    var b: [f64; 7]
    var c: [f32; 11]
    var d: [f32; 11]
    for (var k: u64 = 0; k < 7; k += 1) {
        a[k] = f64(k) * 1.37 - 3.0
    }
    for (var j: u64 = 0; j < 11; j += 1) {
        c[j] = f32(j) * 0.71 + 0.01
    }
    exp_all(f64, &b[0], &a[0], 7)
    log_all(f32, &d[0], &c[0], 11)
    for (var p: u64 = 0; p < 7; p += 1) {
        var one: f64 = exp(f64, a[p])
        var got: f64 = b[p]
        assert(got == one)
    }
    for (var q: u64 = 0; q < 11; q += 1) {
        var lone: f32 = log(f32, c[q])
        var lgot: f32 = d[q]
        assert(lgot == lone)
    }
}

test "sin, cos" {
    var s0: f64 = sin(f64, 0.0)
    assert(s0 == 0.0)
    var s1: f64 = sin(f64, 1.0)
    assert(s1 == 0.8414709848078965)
    var c1: f64 = cos(f64, 1.0)
    assert(c1 == 0.5403023058681398)
    var spi: f64 = sin(f64, 3.141592653589793)
    assert(spi == 1.2246467991473532e-16)
    var big: f64 = sin(f64, 1e22)
    assert(big == -0.8522008497671888)
    var worst: f64 = cos(f64, 5.319372648326541e255)           // 6381956970095103 * 2^797 : r ~ 2^-61
    assert(worst == -4.687165924254628e-19)
    var cb: f64 = cos(f64, -1e300)
    assert(cb == -0.5753861119575491)
    var sf: f32 = sin(f32, 100.0)
    assert(sf == -0.50636566)
    var a: [f64; 9]
    var b: [f64; 9]
    var c: [f64; 9]
    for (var k: u64 = 0; k < 9; k += 1) {
        a[k] = f64(k) * 0.9 - 3.7
    }
    a[5] = 1e22                                                // sa voie et ses voisines une par une
    sin_all(f64, &b[0], &a[0], 9)
    cos_all(f64, &c[0], &a[0], 9)
    for (var j: u64 = 0; j < 9; j += 1) {
        var bs: f64 = b[j]
        var os: f64 = sin(f64, a[j])
        assert(bs == os)
        var bc: f64 = c[j]
        var oc: f64 = cos(f64, a[j])
        assert(bc == oc)
    }
}

test "tanh" {
    var z: f64 = tanh(f64, 0.0)
    assert(z == 0.0)
    var h: f64 = tanh(f64, 0.5)
    assert(h == 0.46211715726000974)
    var n: f64 = tanh(f64, -0.1)
    assert(n == -0.09966799462495582)
    var one: f64 = tanh(f64, 30.0)
    assert(one == 1.0)
    var f: f32 = tanh(f32, 1.0)
    assert(f == 0.7615942)
    var a: [f64; 7]
    var b: [f64; 7]
    for (var k: u64 = 0; k < 7; k += 1) {
        a[k] = f64(k) * 0.3 - 1.0
    }
    tanh_all(f64, &b[0], &a[0], 7)
    for (var j: u64 = 0; j < 7; j += 1) {
        var got: f64 = b[j]
        var lone: f64 = tanh(f64, a[j])
        assert(got == lone)
    }
}

test "log, valeurs exactes et bornes" {
    var z: f64 = log(f64, 1.0)
    assert(z == 0.0)
    var l2: f64 = log(f64, 2.0)
    assert(l2 == 0.6931471805599453)
    var lt: f64 = log(f64, 1e-310)
    assert(lt == -713.8013788281542)
    var mz: f64 = log(f64, 0.0)
    var inv: f64 = 1.0 / mz
    assert(inv == 0.0)
    var neg: f64 = log(f64, -1.0)
    assert(neg != neg)
    var lf: f32 = log(f32, 10.0)
    assert(lf == 2.3025851)
}
