// std.num : des entiers en texte et du texte en entiers, sans printf (#286).
//
//   import std.num
//   var buf: [u8; 24]
//   var n: u64 = num_write_u64(&buf[0], 1234)          // "1234", 4 octets
//   var m: u64 = num_write_i64(&buf[0], x)             // "-17"
//   var (v: u64, used: u64) = num_parse_u64(s)         // "4096 + x" : 4096, 4 octets lus
//   if (used == 0) { ... }                             // pas de chiffre, ou trop grand pour u64
//   var (w: i64, k: u64) = num_parse_i64(s)            // "-17", "+17", "17"
//
// Écrire : NUM_BYTES (24) octets doivent être inscriptibles à out, quel que soit x : les chiffres
// sont écrits par 8, ce qui suit le nombre est écrasé. Aucun 0 final.
// Lire : le plus long préfixe de chiffres ; rien n'est lu au-delà de la tranche. Les espaces ne
// sont pas sautés, les zéros en tête sont permis.
//
// Huit chiffres tiennent dans un registre, un par octet. Les séparer (par 10 000, 100 puis 10) ou
// les réunir se fait sur tous à la fois, par des multiplications : ni boucle, ni table, et la
// seule branche qui dépend du nombre dit s'il a plus de 8 chiffres, puis plus de 16.
@safety(ptr)
const NUM_BYTES = 24
const _NUM_E8 = 100000000
const _NUM_ZEROS = 3472328296227680304               // "00000000"

@comptime
fn _num_pow10(k: u64) -> u64 {
    var p: u64 = 1
    for (var i: u64 = 0; i < k; i += 1) {
        p *= 10
    }
    return p
}

const _NUM_POW10: [u64; 9] = |k| _num_pow10(k)

// --- écrire ---------------------------------------------------------------------------------

// x < 10^8 : ses 8 chiffres, un par octet, le plus fort dans l'octet bas (le premier en mémoire)
@inline
fn _num_digits8(x: u64) -> u64 {
    var high: u64 = (x * 109951163) >> 40                        // x / 10000, exact jusqu'à 10^8
    var y: u64 = high + ((x - high * 10000) << 32)               // 4 chiffres et 4 chiffres
    var h: u64 = ((y * 10486) >> 20) & 545460846719              // / 100 dans chaque moitié
    var z: u64 = h + ((y - h * 100) << 16)                       // 2, 2, 2 et 2
    var t: u64 = ((z * 103) >> 10) & 4222189076152335            // / 10 dans chaque quart
    return t + ((z - t * 10) << 8)
}

// Les octets nuls au bas de m (m != 0)
@inline
fn _num_low_zero_bytes(m: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, m
    return k >> 3
}

@inline
fn _num_low_zero_bytes(m: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, m
    clz k, k
    return k >> 3
}

// x < 10^8 sans zéros en tête : 8 octets écrits, 1 à 8 comptés
@inline
fn _num_write_head(out: ptr<u8>, x: u64) -> u64 {
    var d: u64 = _num_digits8(x)
    var skip: u64 = _num_low_zero_bytes(d | 9223372036854775808)     // 0 : un chiffre, le dernier
    unsafe { var o: ptr<u64> = ptr<u64>(out) }
    o[0] = (d + _NUM_ZEROS) >> (skip * 8)
    return 8 - skip
}

@inline
fn _num_write_8(out: ptr<u8>, x: u64) {
    unsafe { var o: ptr<u64> = ptr<u64>(out) }
    o[0] = _num_digits8(x) + _NUM_ZEROS
}

// x en décimal à out ; rend le nombre de chiffres, 1 à 20.
fn num_write_u64(out: ptr<u8>, x: u64) -> u64 {
    if (x < _NUM_E8) {
        var short: u64 = _num_write_head(out, x)
        return short
    }
    return tail _num_write_long(out, x)
}

// Plus de 8 chiffres
fn _num_write_long(out: ptr<u8>, x: u64) -> u64 {
    var high: u64 = x / _NUM_E8
    var low: u64 = x - high * _NUM_E8
    if (high < _NUM_E8) {
        var n: u64 = _num_write_head(out, high)
        unsafe { _num_write_8(&out[n], low) }
        return n + 8
    }
    var top: u64 = high / _NUM_E8
    var mid: u64 = high - top * _NUM_E8
    var m: u64 = _num_write_head(out, top)
    unsafe { var rest: ptr<u8> = &out[m] }
    _num_write_8(rest, mid)
    unsafe { _num_write_8(&rest[8], low) }
    return m + 16
}

// x en décimal à out, un '-' devant s'il est négatif ; 1 à 20 octets.
fn num_write_i64(out: ptr<u8>, x: i64) -> u64 {
    var neg: u64 = u64(x) >> 63
    out[0] = '-'                                  // écrasé si x n'est pas négatif
    var abs: u64 = (u64(x) ^ (0 - neg)) + neg
    unsafe { return num_write_u64(&out[neg], abs) + neg }
}

// --- lire -----------------------------------------------------------------------------------

// Les octets de p, left restants (au moins 1) : 8, ou moins et des 0 ensuite ; rien n'est lu au-delà
@inline
fn _num_word(p: ptr<u8>, left: u64) -> u64 {
    var v: u64
    if (left >= 8) {
        unsafe { var w: ptr<u64> = ptr<u64>(p) }
        v = w[0]
    } else {
        if (left >= 4) {
            unsafe { var a: ptr<u32> = ptr<u32>(p) }
            unsafe { var b: ptr<u32> = ptr<u32>(&p[left - 4]) }
            v = u64(a[0]) | (u64(b[0]) << ((left - 4) * 8))
        } else {
            var half: u64 = left >> 1
            unsafe { v = u64(p[0]) | (u64(p[half]) << (half * 8)) }
            unsafe { v = v | (u64(p[left - 1]) << ((left - 1) * 8)) }
        }
    }
    return v
}

// t : les octets, moins '0'. Combien de chiffres au début, 0 à 8 : une retenue ne va que vers les
// octets d'après le premier qui n'en est pas un.
@inline
fn _num_leading_digits(t: u64) -> u64 {
    return _num_low_zero_bytes(((t + 8536140394893047414) | t) & 9259542123273814144)
}

// k chiffres (1 à 8) au bas de t, un par octet et le premier dans l'octet bas : leur valeur
@inline
fn _num_value(t: u64, k: u64) -> u64 {
    var d: u64 = t << (64 - k * 8)                               // des zéros devant
    d = d * 10 + (d >> 8)
    var a: u64 = (d & 1095216660735) * 4294967296000100
    var b: u64 = ((d >> 16) & 1095216660735) * 42949672960001
    return (a + b) >> 32
}

// L'entier en tête de s et le nombre d'octets lus ; 0 octet : pas de chiffre, ou il dépasse 2^64 - 1.
fn num_parse_u64(s: slice<u8>) -> (u64, u64) {
    if (s.len == 0) {
        return (0, 0)
    }
    var t: u64 = _num_word(s.ptr, s.len) ^ _NUM_ZEROS
    var k: u64 = _num_leading_digits(t)
    if (k == 0) {
        return (0, 0)
    }
    var v: u64 = _num_value(t, k)
    if (k == 8 && s.len > 8) {
        return tail _num_parse_more(s.ptr, s.len, v)
    }
    return (v, k)
}

// Les octets de p à partir de i, au moins 8 déjà lus : s'il en reste moins de 8, les 8 derniers
// de la tranche, décalés
@inline
fn _num_next_word(p: ptr<u8>, n: u64, i: u64) -> u64 {
    var left: u64 = n - i
    var skip: u64 = select(left < 8, 8 - left, 0)
    var at: u64 = i - skip
    unsafe { var w: ptr<u64> = ptr<u64>(&p[at]) }
    return w[0] >> (skip * 8)
}

// 8 chiffres lus, v leur valeur : jusqu'à 8 de plus, 16 tiennent toujours
fn _num_parse_more(p: ptr<u8>, n: u64, v: u64) -> (u64, u64) {
    var t: u64 = _num_next_word(p, n, 8) ^ _NUM_ZEROS
    var k: u64 = _num_leading_digits(t)
    if (k == 0) {
        return (v, 8)
    }
    v = v * _NUM_POW10[k] + _num_value(t, k)
    if (k == 8 && n > 16) {
        return tail _num_parse_big(p, n, v)
    }
    return (v, k + 8)
}

// 16 chiffres lus : la suite peut déborder
fn _num_parse_big(p: ptr<u8>, n: u64, v: u64) -> (u64, u64) {
    var i: u64 = 16
    while (i < n) {
        var t: u64 = _num_next_word(p, n, i) ^ _NUM_ZEROS
        var k: u64 = _num_leading_digits(t)
        if (k == 0) {
            break
        }
        var chunk: u64 = _num_value(t, k)
        var scale: u64 = _NUM_POW10[k]
        var over: u64 = mulhi(v, scale)
        v = v * scale + chunk
        if (over != 0 || v < chunk) {
            return (0, 0)
        }
        i += k
        if (k < 8) {
            break
        }
    }
    return (v, i)
}

// Pareil, un signe permis devant ; 0 octet aussi quand la valeur sort d'un i64.
fn num_parse_i64(s: slice<u8>) -> (i64, u64) {
    if (s.len == 0) {
        return (0, 0)
    }
    var c: u8 = s.ptr[0]
    var neg: u64 = select(c == '-', 1, 0)
    var sign: u64 = select(c == '+', 1, neg)
    var (v: u64, used: u64) = num_parse_u64(&s.ptr[sign], s.len - sign)
    if (used == 0 || v > 9223372036854775807 + neg) {
        return (0, 0)
    }
    return (i64((v ^ (0 - neg)) + neg), used + sign)
}
