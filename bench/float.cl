// std.float (#286) contre std::from_chars, std::to_chars (libstdc++), strtod et printf (glibc) :
//
//   cpu-lang bench bench/float.cl --against --uarch all
//
// n nombres lus l'un après l'autre, 32 octets par nombre, préparés par le premier appel.
// money : "1234.56". unit : 16 ou 17 chiffres entre 0 et 1, comme un f64 tiré au hasard et écrit
// au plus court. wide : 17 chiffres et un exposant de -300 à 300. many : 25 chiffres.
// Le suffixe _strtod : le même travail, contre strtod. Le suffixe _f32 : lus en f32, contre
// std::from_chars sur un float.
//
// write_ : n f64 écrits au plus court, l'un après l'autre. money : deux décimales. unit : 53 bits au
// hasard entre 0 et 1. wide : tous les exposants. whole : des entiers de 1 à 6 chiffres. Le suffixe
// _printf : contre snprintf("%.17g"), qui se relit aussi, sans être au plus court. Le suffixe _f32 :
// les mêmes séries en f32.

import std.num
import std.float

global _READY: [u64; 1]
global _TEXT: [u8; 1048576]           // 4 séries de 8192
global _LENGTHS: [u64; 32768]
global _VALUES: [f64; 32768]          // à écrire, 4 séries
global _SINGLES: [f32; 24576]         // 3 séries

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
    for (var i: u64 = 0; i < 8192; i += 1) {
        x = x * 6364136223846793005 + 1442695040888963407
        var r: u64 = x ^ (x >> 29)
        _put(i, r % 10000, (r >> 32) % 100, 2, 0)
        _put(i + 8192, 0, r % 100000000000000000, 16 + (x >> 63), 0)
        _put(i + 16384, 1 + r % 9, r % 10000000000000000, 16, 1 + (x >> 40) % 300)
        _put(i + 24576, 1 + r % 9000000, r, 18, 0)
        _VALUES[i] = f64(i64(r % 1000000)) / 100.0
        _VALUES[i + 8192] = f64(i64(r >> 11)) / 9007199254740992.0
        var bits: ptr<u64> = ptr<u64>(&_VALUES[i + 16384])
        bits[0] = (x & 9227875636482146303) | ((1 + (r >> 20) % 2046) << 52)
        _VALUES[i + 24576] = f64(i64(r % 1000000))
        _SINGLES[i] = f32(_VALUES[i])
        _SINGLES[i + 8192] = f32(_VALUES[i + 8192])
        var single: ptr<u32> = ptr<u32>(&_SINGLES[i + 16384])
        single[0] = u32((x & 2155872255) | ((1 + (r >> 20) % 254) << 23))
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

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.85)
@expect(gracemont: vs_c <= 0.85)
@expect(neoverse_n2: vs_c <= 1.2)
fn money(n: u64) -> f64 {
    return _read(n, 0)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1.2)
@expect(gracemont: vs_c <= 1.12)
@expect(neoverse_n2: vs_c <= 1.45)
fn unit(n: u64) -> f64 {
    return _read(n, 8192)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1.05)
@expect(gracemont: vs_c <= 1.08)
@expect(neoverse_n2: vs_c <= 1.46)
fn wide(n: u64) -> f64 {
    return _read(n, 16384)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.85)
@expect(gracemont: vs_c <= 0.88)
@expect(neoverse_n2: vs_c <= 0.88)
fn many(n: u64) -> f64 {
    return _read(n, 24576)
}

fn _read_f32(n: u64, from: u64) -> f32 {
    _prepare()
    var text: ptr<u8> = &_TEXT[from * 32]
    var len: ptr<u64> = &_LENGTHS[from]
    var sum: f32 = 0.0
    for (var i: u64 = 0; i < n; i += 1) {
        var (x: f32, used: u64) = float_parse_f32(&text[i * 32], len[i])
        sum += x
    }
    return sum
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.95)
@expect(gracemont: vs_c <= 1.12)
@expect(neoverse_n2: vs_c <= 1.55)
fn money_f32(n: u64) -> f32 {
    return _read_f32(n, 0)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 1.35)
@expect(gracemont: vs_c <= 1.35)
@expect(neoverse_n2: vs_c <= 1.7)
fn unit_f32(n: u64) -> f32 {
    return _read_f32(n, 8192)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 0.35)
fn money_strtod(n: u64) -> f64 {
    return _read(n, 0)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 0.35)
fn unit_strtod(n: u64) -> f64 {
    return _read(n, 8192)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 0.35)
fn wide_strtod(n: u64) -> f64 {
    return _read(n, 16384)
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.35)
@expect(gracemont: vs_c <= 0.35)
@expect(neoverse_n2: vs_c <= 0.35)
fn many_strtod(n: u64) -> f64 {
    return _read(n, 24576)
}

fn _write(n: u64, from: u64) -> u64 {
    _prepare()
    var v: ptr<f64> = &_VALUES[from]
    var text: [u8; 32]
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        sum += float_write(&text[0], v[i])
    }
    return sum
}

@data(n = 8192, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.6)
@expect(gracemont: vs_c <= 0.68)
@expect(neoverse_n2: vs_c <= 0.62)
fn write_money(n: u64) -> u64 {
    return _write(n, 0)
}

@data(n = 2048, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.2)
@expect(gracemont: vs_c <= 0.25)
@expect(neoverse_n2: vs_c <= 0.25)
fn write_money_printf(n: u64) -> u64 {
    return _write(n, 0)
}

@data(n = 8192, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.65)
@expect(gracemont: vs_c <= 0.76)
@expect(neoverse_n2: vs_c <= 0.68)
fn write_unit(n: u64) -> u64 {
    return _write(n, 8192)
}

@data(n = 2048, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.2)
@expect(gracemont: vs_c <= 0.25)
@expect(neoverse_n2: vs_c <= 0.25)
fn write_unit_printf(n: u64) -> u64 {
    return _write(n, 8192)
}

@data(n = 8192, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.75)
@expect(gracemont: vs_c <= 0.82)
@expect(neoverse_n2: vs_c <= 0.9)
fn write_wide(n: u64) -> u64 {
    return _write(n, 16384)
}

@data(n = 2048, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.2)
@expect(gracemont: vs_c <= 0.25)
@expect(neoverse_n2: vs_c <= 0.25)
fn write_wide_printf(n: u64) -> u64 {
    return _write(n, 16384)
}

@data(n = 8192, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.45)
@expect(gracemont: vs_c <= 0.47)
@expect(neoverse_n2: vs_c <= 0.49)
fn write_whole(n: u64) -> u64 {
    return _write(n, 24576)
}

@data(n = 2048, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.2)
@expect(gracemont: vs_c <= 0.25)
@expect(neoverse_n2: vs_c <= 0.25)
fn write_whole_printf(n: u64) -> u64 {
    return _write(n, 24576)
}

fn _write_f32(n: u64, from: u64) -> u64 {
    _prepare()
    var v: ptr<f32> = &_SINGLES[from]
    var text: [u8; 32]
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        sum += float_write_f32(&text[0], v[i])
    }
    return sum
}

@data(n = 8192, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.66)
@expect(gracemont: vs_c <= 0.8)
@expect(neoverse_n2: vs_c <= 1.4)
fn write_money_f32(n: u64) -> u64 {
    return _write_f32(n, 0)
}

@data(n = 8192, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.56)
@expect(gracemont: vs_c <= 0.74)
@expect(neoverse_n2: vs_c <= 1.3)
fn write_unit_f32(n: u64) -> u64 {
    return _write_f32(n, 8192)
}

@data(n = 8192, keep = 1, compare = 0)
@expect(golden_cove: vs_c <= 0.64)
@expect(gracemont: vs_c <= 0.84)
@expect(neoverse_n2: vs_c <= 1.4)
fn write_wide_f32(n: u64) -> u64 {
    return _write_f32(n, 16384)
}
