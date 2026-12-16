// std.num (#286) contre std::to_chars et std::from_chars (libstdc++) :
//
//   cpu-lang bench bench/num.cl --against --uarch all
//
// n entiers préparés par le premier appel, écrits l'un après l'autre, ou lus dans leur texte.
// short : 1 à 4 chiffres. eight : 8 chiffres, toujours. mixed : 1 à 20 chiffres, une longueur
// imprévisible. long : 17 à 20 chiffres.

import std.num

global _READY: [u64; 1]
global _VALUES: [u64; 8192]          // 4 séries de 2048
global _TEXT: [u8; 196608]           // 24 octets par entier
global _LENGTHS: [u64; 8192]
global _OUT: [u8; 65536]

fn _prepare() {
    if (_READY[0] != 0) {
        return
    }
    _READY[0] = 1
    var x: u64 = 1
    for (var i: u64 = 0; i < 2048; i += 1) {
        x = x * 6364136223846793005 + 1442695040888963407
        var r: u64 = x ^ (x >> 29)
        var bits: u64 = (x >> 58) & 63
        _VALUES[i] = r % 10000
        _VALUES[i + 2048] = 10000000 + r % 90000000
        _VALUES[i + 4096] = r >> bits
        _VALUES[i + 6144] = r | 9223372036854775808
    }
    for (var k: u64 = 0; k < 8192; k += 1) {
        _LENGTHS[k] = num_write_u64(&_TEXT[k * 24], _VALUES[k])
    }
}

fn _write(n: u64, from: u64) -> u64 {
    _prepare()
    var v: ptr<u64> = &_VALUES[from]
    var out: ptr<u8> = &_OUT[0]
    var at: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        at += num_write_u64(&out[at], v[i])
    }
    return at
}

fn _read(n: u64, from: u64) -> u64 {
    _prepare()
    var text: ptr<u8> = &_TEXT[from * 24]
    var len: ptr<u64> = &_LENGTHS[from]
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var (x: u64, used: u64) = num_parse_u64(&text[i * 24], len[i])
        sum += x + used
    }
    return sum
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 1.2)
@expect(gracemont: vs_c <= 1.2)
@expect(neoverse_n2: vs_c <= 0.81)
fn write_short(n: u64) -> u64 {
    return _write(n, 0)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.85)
@expect(gracemont: vs_c <= 0.95)
@expect(neoverse_n2: vs_c <= 0.74)
fn write_eight(n: u64) -> u64 {
    return _write(n, 2048)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 1.1)
@expect(gracemont: vs_c <= 1.15)
@expect(neoverse_n2: vs_c <= 1.03)
fn write_mixed(n: u64) -> u64 {
    return _write(n, 4096)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.9)
@expect(gracemont: vs_c <= 1.05)
@expect(neoverse_n2: vs_c <= 0.96)
fn write_long(n: u64) -> u64 {
    return _write(n, 6144)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 1.35)
@expect(gracemont: vs_c <= 1.5)
@expect(neoverse_n2: vs_c <= 1.64)
fn read_short(n: u64) -> u64 {
    return _read(n, 0)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.8)
@expect(gracemont: vs_c <= 1.35)
@expect(neoverse_n2: vs_c <= 0.81)
fn read_eight(n: u64) -> u64 {
    return _read(n, 2048)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 0.95)
@expect(gracemont: vs_c <= 1.25)
@expect(neoverse_n2: vs_c <= 1.45)
fn read_mixed(n: u64) -> u64 {
    return _read(n, 4096)
}

@data(n = 2048, keep = 1)
@expect(golden_cove: vs_c <= 1)
@expect(gracemont: vs_c <= 1.25)
@expect(neoverse_n2: vs_c <= 1.05)
fn read_long(n: u64) -> u64 {
    return _read(n, 6144)
}
