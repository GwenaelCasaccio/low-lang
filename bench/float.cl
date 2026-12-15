// std.float (#286) contre std::from_chars (libstdc++) et strtod (glibc) :
//
//   cpu-lang bench bench/float.cl --against --uarch all
//
// n nombres lus l'un après l'autre, 32 octets par nombre, préparés par le premier appel.
// money : "1234.56". unit : 16 ou 17 chiffres entre 0 et 1, comme un f64 tiré au hasard et écrit
// au plus court. wide : 17 chiffres et un exposant de -300 à 300. many : 25 chiffres.
// Le suffixe _strtod : le même travail, contre strtod.

import std.num
import std.float

global _READY: [u64; 1]
global _TEXT: [u8; 262144]           // 4 séries de 2048
global _LENGTHS: [u64; 8192]

fn _put(k: u64, whole: u64, part: u64, digits: u64, exp: u64) {
    var p: ptr<u8> = &_TEXT[k * 32]
    var n: u64 = num_write_u64(p, whole)
    p[n] = '.'
    n += 1
    for (var i: u64 = 0; i < digits; i += 1) {
        var at: u64 = n + digits - 1 - i
        p[at] = u8(48 + part % 10)
        part = part / 10
    }
    n += digits
    if (exp != 0) {
        p[n] = 'e'
        p[n + 1] = '-'
        n += 1 + (exp & 1)
        var m: u64 = num_write_u64(&p[n], exp)
        n += m
    }
    p[n] = 0
    _LENGTHS[k] = n
}

fn _prepare() {
    if (_READY[0] != 0) {
        return
    }
    _READY[0] = 1
    var x: u64 = 1
    for (var i: u64 = 0; i < 2048; i += 1) {
        x = x * 6364136223846793005 + 1442695040888963407
        var r: u64 = x ^ (x >> 29)
        _put(i, r % 10000, (r >> 32) % 100, 2, 0)
        _put(i + 2048, 0, r % 100000000000000000, 16 + (x >> 63), 0)
        _put(i + 4096, 1 + r % 9, r % 10000000000000000, 16, 1 + (x >> 40) % 300)
        _put(i + 6144, 1 + r % 9000000, r, 18, 0)
    }
}

fn _read(n: u64, from: u64) -> f64 {
    _prepare()
    var text: ptr<u8> = &_TEXT[from * 32]
    var len: ptr<u64> = &_LENGTHS[from]
    var sum: f64 = 0.0
    for (var i: u64 = 0; i < n; i += 1) {
        var (x: f64, used: u64) = float_parse(&text[i * 32], len[i])
        sum += x
    }
    return sum
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.95)
@expect(gracemont: vs_c <= 1.05)
@expect(neoverse_n2: vs_c <= 3)
fn money(n: u64) -> f64 {
    return _read(n, 0)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 1.35)
@expect(gracemont: vs_c <= 1.3)
@expect(neoverse_n2: vs_c <= 3)
fn unit(n: u64) -> f64 {
    return _read(n, 2048)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 1.5)
@expect(gracemont: vs_c <= 1.4)
@expect(neoverse_n2: vs_c <= 3)
fn wide(n: u64) -> f64 {
    return _read(n, 4096)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 1.05)
@expect(gracemont: vs_c <= 1)
@expect(neoverse_n2: vs_c <= 3)
fn many(n: u64) -> f64 {
    return _read(n, 6144)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 3)
fn money_strtod(n: u64) -> f64 {
    return _read(n, 0)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 3)
fn unit_strtod(n: u64) -> f64 {
    return _read(n, 2048)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 3)
fn wide_strtod(n: u64) -> f64 {
    return _read(n, 4096)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 3)
fn many_strtod(n: u64) -> f64 {
    return _read(n, 6144)
}
