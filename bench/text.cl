// std.text et std.utf8 (#285) contre la glibc (memmem, memchr) et un décodeur UTF-8 en C.
//
//   cpu-lang bench bench/text.cl --against --method tsc --uarch all --reps 3
//
// find_far : 64 Kio de lettres au hasard, un mot absent : tout est lu. split_short : des morceaux
// de 8 octets en moyenne ; split_long : de 256. Les textes UTF-8 sont faits sur place, des deux
// côtés : utf8_ascii tout en ASCII, utf8_mixed une lettre sur quatre accentuée.

import std.mem
import std.text
import std.utf8

@data(s.len = 65536, s = uniform(97, 122), what.len = 8, what = const(113))
@expect(vs_c <= 1.0)
fn find_far(s: slice<u8>, what: slice<u8>) -> u64 {
    return text_find(s, what)
}

@data(s.len = 65536, s = uniform(0, 7), c = 3)
@expect(vs_c <= 0.9)
fn split_short(s: slice<u8>, c: u8) -> u64 {
    var total: u64 = 0
    for (w in text_split(s, c)) {
        total = (total ^ w.len) * 31
    }
    return total
}

@data(s.len = 65536, s = uniform(0, 255), c = 3)
@expect(golden_cove: vs_c <= 2.0)   // memchr avance de 128 octets par tour
@expect(gracemont: vs_c <= 1.4)
@expect(neoverse_n2: vs_c <= 2.0)
fn split_long(s: slice<u8>, c: u8) -> u64 {
    var total: u64 = 0
    for (w in text_split(s, c)) {
        total = (total ^ w.len) * 31
    }
    return total
}

@data(s.len = 65536, s = uniform(97, 122))
@expect(vs_c <= 0.7)
fn utf8_ascii(s: slice<u8>) -> u64 {
    var ok: bool = utf8_valid(s)
    return u64(ok)
}

// p[4k], p[4k + 1] : é
fn _accents(p: ptr<u8>, n: u64) {
    var i: u64 = 0
    while (i + 1 < n) {
        p[i] = 195
        p[i + 1] = 169
        i += 4
    }
}

@data(n = 65536, p = const(97))
@expect(vs_c <= 0.7)
fn utf8_mixed(p: ptr<u8>, n: u64) -> u64 {
    _accents(p, n)
    var ok: bool = utf8_valid(slice(p, n))
    return u64(ok)
}

@data(s.len = 65536, s = uniform(97, 122))
@expect(vs_c <= 0.7)
fn utf8_length(s: slice<u8>) -> u64 {
    return utf8_count(s)
}
