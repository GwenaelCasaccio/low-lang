// std.math : fonctions mathématiques sans libm, un seul source pour f32 et f64.
//
//   import std.math
//   var y: f64 = exp(f64, x)                         // un nombre
//   exp_all(f32, dst, a, n)                          // dst[i] = exp(a[i]), 8 voies AVX2, 4 NEON
//   var l: f32 = log(f32, x)
//
// Erreur : au plus 1 ULP (mesurée : exp 0,75, log 0,78 en f64 ; f32 vérifié sur ses 2^32
// valeurs, tests/test_math.py). Le nombre et le tableau donnent les mêmes bits : un seul noyau,
// écrit une fois pour un f64 et pour un vecteur f64x4 (paramètres V, I : le type flottant et ses
// bits). Pas de branche : les cas rares (débordement, sous-normaux, NaN, infinis) sont choisis par
// select, voie par voie.
//
// exp : x = k ln 2 + r, |r| <= ln 2 / 2 ; e^r par Taylor (degré 13 en f64, 7 en f32), 1 + r
// ajouté sans perte (Fast2Sum), puis 2^k posé dans l'exposant (k << 52 ajouté aux bits) ; au-delà
// de 2^±1000 (2^±100 en f32), un produit de plus fait l'infini ou le sous-normal arrondi une fois.
// log : x = 2^k m, m dans [√2/2, √2[, log m = 2 atanh(f / (2 + f)) avec f = m - 1 (fdlibm), la
// série de atanh sur 10 termes en f64, 4 en f32. Un sous-normal est d'abord multiplié par 2^54.

// --- exp ---

@inline
fn _exp64(comptime V: type, comptime I: type, x: V) -> V {
    var c: V = select(x > 710.0, 710.0, x)
    c = select(c < -746.0, -746.0, c)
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
    var low: I = select(kd < -1000.0, 1000, 0)
    var adj: I = select(kd > 1000.0, -1000, low)
    var fac: V = select(kd < -1000.0, 9.332636185032189e-302, 1.0)  // 2^-1000
    fac = select(kd > 1000.0, 1.0715086071862673e301, fac)          // 2^1000
    var kk: I = kb + adj
    var sh: I = kk << 52
    var rb: I = bitcast(res)
    var yb: I = rb + sh
    var y: V = bitcast(yb)
    y = y * fac
    y = select(x != x, x, y)
    return y
}

@inline
fn _exp32(comptime V: type, comptime I: type, x: V) -> V {
    var c: V = select(x > 89.0, 89.0, x)
    c = select(c < -104.0, -104.0, c)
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
    var low: I = select(kd < -100.0, 100, 0)
    var adj: I = select(kd > 100.0, -100, low)
    var fac: V = select(kd < -100.0, 7.888609052210118e-31, 1.0)    // 2^-100
    fac = select(kd > 100.0, 1.2676506002282294e30, fac)            // 2^100
    var kk: I = kb + adj
    var sh: I = kk << 23
    var rb: I = bitcast(res)
    var yb: I = rb + sh
    var y: V = bitcast(yb)
    y = y * fac
    y = select(x != x, x, y)
    return y
}

// e^x : l'infini au-delà de 709,78 (88,72 en f32), 0 en deçà de -745,13 (-103,97), NaN gardé
fn exp(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        y = _exp32(f32, i32, x)
    } else {
        y = _exp64(f64, i64, x)
    }
    return y
}

// dst[i] = exp(a[i]) pour i < n (dst peut être a) : 8 (f32) ou 4 (f64) voies à la fois, le reste un par un
fn exp_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 8 <= n) {
            var v: f32x8 = a[i]
            var w: f32x8 = _exp32(f32x8, i32x8, v)
            dst[i] = w
            i += 8
        }
    } else {
        while (i + 4 <= n) {
            var v: f64x4 = a[i]
            var w: f64x4 = _exp64(f64x4, i64x4, v)
            dst[i] = w
            i += 4
        }
    }
    while (i < n) {
        dst[i] = exp(T, a[i])
        i += 1
    }
}

fn exp_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 4 <= n) {
            var v: f32x4 = a[i]
            var w: f32x4 = _exp32(f32x4, i32x4, v)
            dst[i] = w
            i += 4
        }
    } else {
        while (i + 2 <= n) {
            var v: f64x2 = a[i]
            var w: f64x2 = _exp64(f64x2, i64x2, v)
            dst[i] = w
            i += 2
        }
    }
    while (i < n) {
        dst[i] = exp(T, a[i])
        i += 1
    }
}

// --- log ---

@inline
fn _log64(comptime V: type, comptime I: type, x: V) -> V {
    var big: V = select(x < 2.2250738585072014e-308, 18014398509481984.0, 1.0)  // 2^54
    var kadj: V = select(x < 2.2250738585072014e-308, -54.0, 0.0)
    var xs: V = x * big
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
    kd = kd + kadj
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
    var nanb: I = 9221120237041090560
    var nan: V = bitcast(nanb)
    var infb: I = 9218868437227405312
    var inf: V = bitcast(infb)
    var ninfb: I = -4503599627370496
    var ninf: V = bitcast(ninfb)
    y = select(x == inf, inf, y)
    y = select(x == 0.0, ninf, y)
    y = select(x >= 0.0, y, nan)                                // x < 0 ou NaN
    return y
}

@inline
fn _log32(comptime V: type, comptime I: type, x: V) -> V {
    var big: V = select(x < 1.1754943508222875e-38, 16777216.0, 1.0)  // 2^24
    var kadj: V = select(x < 1.1754943508222875e-38, -24.0, 0.0)
    var xs: V = x * big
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
    kd = kd + kadj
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
    var nanb: I = 2143289344
    var nan: V = bitcast(nanb)
    var infb: I = 2139095040
    var inf: V = bitcast(infb)
    var ninfb: I = -8388608
    var ninf: V = bitcast(ninfb)
    y = select(x == inf, inf, y)
    y = select(x == 0.0, ninf, y)
    y = select(x >= 0.0, y, nan)
    return y
}

// ln x : -inf en 0, NaN pour x < 0
fn log(comptime T: type, x: T) -> T {
    var y: T
    comptime if (size_of(T) == 4) {
        y = _log32(f32, i32, x)
    } else {
        y = _log64(f64, i64, x)
    }
    return y
}

// dst[i] = log(a[i]) pour i < n (dst peut être a) : 8 (f32) ou 4 (f64) voies à la fois, le reste un par un
fn log_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for x86_64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 8 <= n) {
            var v: f32x8 = a[i]
            var w: f32x8 = _log32(f32x8, i32x8, v)
            dst[i] = w
            i += 8
        }
    } else {
        while (i + 4 <= n) {
            var v: f64x4 = a[i]
            var w: f64x4 = _log64(f64x4, i64x4, v)
            dst[i] = w
            i += 4
        }
    }
    while (i < n) {
        dst[i] = log(T, a[i])
        i += 1
    }
}

fn log_all(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64) for aarch64 {
    var i: u64 = 0
    comptime if (size_of(T) == 4) {
        while (i + 4 <= n) {
            var v: f32x4 = a[i]
            var w: f32x4 = _log32(f32x4, i32x4, v)
            dst[i] = w
            i += 4
        }
    } else {
        while (i + 2 <= n) {
            var v: f64x2 = a[i]
            var w: f64x2 = _log64(f64x2, i64x2, v)
            dst[i] = w
            i += 2
        }
    }
    while (i < n) {
        dst[i] = log(T, a[i])
        i += 1
    }
}

// --- instances mesurées contre la libm de glibc (ref/math.c : expf, exp, logf, log ; gcc -O3
// -ffast-math en fait des appels vectoriels à libmvec) ; dst.compare = 0 : l'arrondi peut différer
// d'un ULP, la précision est vérifiée par tests/test_math.py ---

@data(n = 4096, a = uniform(-80, 80), dst.compare = 0)
fn exp_all_f32(dst: ptr<f32>, a: ptr<f32>, n: u64) {
    exp_all(f32, dst, a, n)
}

@data(n = 4096, a = uniform(-700, 700), dst.compare = 0)
fn exp_all_f64(dst: ptr<f64>, a: ptr<f64>, n: u64) {
    exp_all(f64, dst, a, n)
}

@data(n = 4096, a = uniform(1, 100000), dst.compare = 0)
fn log_all_f32(dst: ptr<f32>, a: ptr<f32>, n: u64) {
    log_all(f32, dst, a, n)
}

@data(n = 4096, a = uniform(1, 100000), dst.compare = 0)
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
