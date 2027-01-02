// Les bits d'un littéral flottant, comme Python (float(texte), struct.pack) : partagé par ir.cl
// (ses constantes) et optproof.cl (les littéraux d'une preuve, #931 P7). Des u64 seulement, aucun
// type flottant. Un littéral refusé met FL_ERR (le premier refus) et rend 0 ;
// l'appelant décide (ir.cl : unsupported, rc 3, son texte dans fl_refuse ; optproof.cl : un arrêt).

global FL_ERR: u64 = 0                    // 0, ou le refus : 1 hors de portée, 2 trop grand, 3 trop petit,
                                          // 4 sous-normal, 5 plus de 19 chiffres, 6 inf/nan, 7 une autre
                                          // forme, 8 trop grand pour un f32, 9 f32 sous-normal

fn fl_fail(code: u64) -> u64 {
    if (FL_ERR == 0) {
        FL_ERR = code
    }
    return 0
}

// --- les bits d'un littéral flottant (float(texte), struct.pack) ---------------------------------
//
// le texte (le repr de Python) vaut D × 10^E, D sur 64 bits ; le f64 le plus proche (à égalité, le
// pair), calculé sur de grands entiers : des chiffres de 32 bits, le poids faible d'abord. Un
// sous-normal, l'infini : refusés.

fn fl_big_mul(a: ptr<u64>, n: u64, m: u64) -> u64 {
    var carry: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        var x: u64 = a[k] * m + carry
        a[k] = x & 0xFFFFFFFF
        carry = x >> 32
    }
    if (carry != 0) {
        if (n == 48) {
            return fl_fail(1)
        }
        a[n] = carry
        return n + 1
    }
    return n
}

fn big_bits(a: ptr<u64>, n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    var top: u64 = a[n - 1]
    var b: u64 = 0
    while (top != 0) {
        b += 1
        top = top >> 1
    }
    return 32 * (n - 1) + b
}

fn big_bit(a: ptr<u64>, n: u64, k: u64) -> u64 {
    if (k / 32 >= n) {
        return 0
    }
    return (a[k / 32] >> (k % 32)) & 1
}

// a <<= s, du haut vers le bas (chaque chiffre lit ceux d'en dessous, pas encore écrits)
fn fl_big_shl(a: ptr<u64>, n: u64, s: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    var limbs: u64 = s / 32
    var bits: u64 = s % 32
    var m: u64 = n + limbs + 1
    if (m > 48) {
        return fl_fail(1)
    }
    var k: u64 = m
    while (k > 0) {
        k -= 1
        var v: u64 = 0
        if (k >= limbs && k - limbs < n) {
            v = (a[k - limbs] << bits) & 0xFFFFFFFF
        }
        if (bits != 0 && k >= limbs + 1 && k - limbs - 1 < n) {
            v = v | (a[k - limbs - 1] >> (32 - bits))
        }
        a[k] = v
    }
    while (m > 0 && a[m - 1] == 0) {
        m -= 1
    }
    return m
}

// a < b : 0 ; a == b : 1 ; a > b : 2 (sans chiffre nul en tête)
fn big_cmp(a: ptr<u64>, an: u64, b: ptr<u64>, bn: u64) -> u64 {
    if (an != bn) {
        if (an < bn) {
            return 0
        }
        return 2
    }
    var k: u64 = an
    while (k > 0) {
        k -= 1
        if (a[k] != b[k]) {
            if (a[k] < b[k]) {
                return 0
            }
            return 2
        }
    }
    return 1
}

// a -= b (a >= b)
fn big_sub(a: ptr<u64>, an: u64, b: ptr<u64>, bn: u64) -> u64 {
    var borrow: u64 = 0
    for (var k: u64 = 0; k < an; k += 1) {
        var y: u64 = borrow
        if (k < bn) {
            y += b[k]
        }
        if (a[k] >= y) {
            a[k] = a[k] - y
            borrow = 0
        } else {
            a[k] = a[k] + 0x100000000 - y
            borrow = 1
        }
    }
    while (an > 0 && a[an - 1] == 0) {
        an -= 1
    }
    return an
}

fn bit_length(x: u64) -> u64 {
    var b: u64 = 0
    while (x != 0) {
        b += 1
        x = x >> 1
    }
    return b
}

// les bits du f64 le plus proche de d × 10^e10 (e10 : un i64 dans un u64), signe neg
fn fl_f64_of(d: u64, e10: u64, neg: u64) -> u64 {
    if (d == 0) {
        return neg << 63
    }
    var x: [u64; 48]
    var b: [u64; 48]
    var t: [u64; 48]
    x[0] = d & 0xFFFFFFFF
    x[1] = d >> 32
    var xn: u64 = 2
    if (x[1] == 0) {
        xn = 1
    }
    var q: u64 = 0
    var sticky: u64 = 0
    var e2: i64 = 0
    var e: i64 = i64(e10)
    if (e >= 0) {
        if (e > 400) {
            return fl_fail(2)
        }
        for (var j: i64 = 0; j < e; j += 1) {
            xn = fl_big_mul(&x[0], xn, 10)
        }
        var len: u64 = big_bits(&x[0], xn)
        if (len > 56) {
            for (var k: u64 = 0; k < 56; k += 1) {
                q = (q << 1) | big_bit(&x[0], xn, len - 1 - k)
            }
            for (var k2: u64 = 0; k2 + 56 < len; k2 += 1) {
                sticky = sticky | big_bit(&x[0], xn, k2)
            }
            e2 = i64(len - 56)
        } else {
            q = x[0]
            if (xn == 2) {
                q = q | (x[1] << 32)
            }
        }
    } else {
        var kk: i64 = 0 - e
        if (kk > 400) {
            return fl_fail(3)
        }
        b[0] = 1
        var bn: u64 = 1
        for (var j2: i64 = 0; j2 < kk; j2 += 1) {
            bn = fl_big_mul(&b[0], bn, 10)
        }
        var nb: u64 = big_bits(&x[0], xn)
        var bb: u64 = big_bits(&b[0], bn)
        var s: u64 = 0
        if (bb + 56 > nb) {
            s = bb + 56 - nb
        }
        xn = fl_big_shl(&x[0], xn, s)
        var bit: u64 = 58
        while (bit > 0) {
            bit -= 1
            for (var j3: u64 = 0; j3 < bn; j3 += 1) {
                t[j3] = b[j3]
            }
            var tn: u64 = fl_big_shl(&t[0], bn, bit)
            if (big_cmp(&x[0], xn, &t[0], tn) != 0) {
                xn = big_sub(&x[0], xn, &t[0], tn)
                q = q | (1 << bit)
            }
        }
        if (xn != 0) {
            sticky = 1
        }
        e2 = 0 - i64(s)
    }
    var m: u64 = bit_length(q)
    if (m > 53) {
        var drop: u64 = m - 53
        var rem: u64 = q & ((1 << drop) - 1)
        var half: u64 = 1 << (drop - 1)
        q = q >> drop
        e2 += i64(drop)
        if (rem > half || (rem == half && (sticky != 0 || (q & 1) == 1))) {
            q += 1
        }
        if (q == (1 << 53)) {
            q = q >> 1
            e2 += 1
        }
    } else if (m < 53) {
        q = q << (53 - m)
        e2 -= i64(53 - m)
    }
    var be: i64 = e2 + 52 + 1023
    if (be >= 2047) {
        return fl_fail(2)
    }
    if (be <= 0) {
        return fl_fail(4)
    }
    return (neg << 63) | (u64(be) << 52) | (q & ((1 << 52) - 1))
}

// le repr d'un flottant (1.5, 2e+16, 1e-05, -0.5) : ses bits de f64
fn fl_f64_bits_of(s: slice<u8>) -> u64 {
    var neg: u64 = 0
    var k: u64 = 0
    if (s.len > 0 && s[0] == '-') {
        neg = 1
        k = 1
    }
    var d: u64 = 0
    var nd: u64 = 0
    var e: i64 = 0
    var point: u64 = 0
    while (k < s.len && s[k] != 'e' && s[k] != 'E') {
        var cc: u8 = s[k]
        if (cc == '.') {
            point = 1
        } else if (cc >= '0' && cc <= '9') {
            if (d != 0 || cc != '0') {
                nd += 1
            }
            if (nd > 19) {
                return fl_fail(5)
            }
            d = d * 10 + u64(cc) - 48
            if (point == 1) {
                e -= 1
            }
        } else if (cc != '_') {
            return fl_fail(6)
        }
        k += 1
    }
    if (k < s.len) {
        k += 1
        var eneg: u64 = 0
        if (k < s.len && (s[k] == '-' || s[k] == '+')) {
            if (s[k] == '-') {
                eneg = 1
            }
            k += 1
        }
        var x: i64 = 0
        while (k < s.len) {
            if (s[k] < '0' || s[k] > '9' || x > 10000) {
                return fl_fail(7)
            }
            x = x * 10 + i64(s[k]) - 48
            k += 1
        }
        if (eneg == 1) {
            x = 0 - x
        }
        e += x
    }
    return fl_f64_of(d, u64(e), neg)
}

// struct.pack("<f", x) : le f32 le plus proche du f64 (à égalité, le pair)
fn fl_f32_bits_of(b: u64) -> u64 {
    var neg: u64 = b >> 63
    var be: u64 = (b >> 52) & 0x7FF
    if (be == 0) {
        return neg << 31
    }
    var mant: u64 = (b & ((1 << 52) - 1)) | (1 << 52)
    var e32: i64 = i64(be) - 1023 + 127
    var q: u64 = mant >> 29
    var rem: u64 = mant & ((1 << 29) - 1)
    var half: u64 = 1 << 28
    if (rem > half || (rem == half && (q & 1) == 1)) {
        q += 1
    }
    if (q == (1 << 24)) {
        q = q >> 1
        e32 += 1
    }
    if (e32 >= 255) {
        return fl_fail(8)
    }
    if (e32 <= 0) {
        return fl_fail(9)
    }
    return (neg << 31) | (u64(e32) << 23) | (q & 0x7FFFFF)
}
