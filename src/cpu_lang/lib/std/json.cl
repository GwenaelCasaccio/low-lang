// std.json : l'étage 1 d'un parseur JSON, les positions où commence chaque élément (#429),
// et la vérification de l'UTF-8 (#430).

import std.mem
import std.option
import std.utf8

struct JsonState {
    escaped: u64      // 1 : le premier octet du bloc suit une barre oblique inverse
    inside: u64       // tous les bits à 1 : le bloc commence dans une chaîne
    edge: u64         // 1 : l'octet d'avant n'est pas dans un nombre, true, false ou null
    bits: u64         // les positions du dernier bloc lu, pas encore écrites
    control: u64      // non nul : un caractère de contrôle dans une chaîne
    wrong: u64        // non nul : le texte n'est pas de l'UTF-8
}

// Pourquoi un texte n'est pas du JSON
enum JsonError: u8 {
    Empty              // rien que des blancs
    UnclosedString     // la dernière chaîne n'a pas de guillemet fermant
    ControlCharacter   // un octet sous 32 dans une chaîne : il s'écrit \n, \t, \u0000
    InvalidUtf8        // un octet qui n'est pas de l'UTF-8, ou un caractère coupé
}

// Deux fois chaque table de 16 (vpshufb ymm) ; puis le poids de chaque octet dans un masque (aarch64)
global _JSON_TABLES: [u8; 80] align 32 = [
    32, 100, 100, 100, 17, 100, 113, 2, 100, 9, 10, 112, 100, 13, 100, 100,     // les blancs
    32, 100, 100, 100, 17, 100, 113, 2, 100, 9, 10, 112, 100, 13, 100, 100,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 123, 44, 125, 0, 0,                       // : { , } (et [ ] avec le bit 32)
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 123, 44, 125, 0, 0,
    1, 2, 4, 8, 16, 32, 64, 128, 1, 2, 4, 8, 16, 32, 64, 128
]

// Ce que la vérification de l'UTF-8 compare (std.utf8) : 15, 224, 240 et 128, 32 fois chacun
@comptime
fn _json_limit(i: u64) -> u64 {
    if (i < 32) {
        return 15
    }
    if (i < 64) {
        return 224
    }
    if (i < 96) {
        return 240
    }
    return 128
}

global _JSON_LIMITS: [u8; 128] align 32 = |i| _json_limit(i)

// Les octets d'un vecteur lu en p : 0 s'ils sont justes à la suite des trois d'avant. La méthode de std.utf8 ;
// les tables sont relues à chaque fois : les registres restent à la boucle, qui ne voit souvent que
// de l'ASCII
@inline
fn _json_utf8(p: ptr<u8>) -> u64 for x86_64 {
    var a: u8x32 = p[0 - 1]
    var b: u8x32 = _JSON_LIMITS[0]
    var x: u8x32 = a
    var y: u8x32 = _UTF8_TABLES[0]
    vpsrld x, x, 4
    vpand x, x, b
    vpshufb x, y, x
    y = _UTF8_TABLES[32]
    vpand a, a, b
    vpshufb a, y, a
    vpand x, x, a
    y = _UTF8_TABLES[64]
    a = p[0]
    vpsrld a, a, 4
    vpand a, a, b
    vpshufb a, y, a
    vpand x, x, a
    a = p[0 - 2]
    y = _JSON_LIMITS[32]
    vpmaxub y, a, y          // 224 ou plus deux places avant : cet octet est une suite
    vpcmpeqb a, y, a
    b = p[0 - 3]
    y = _JSON_LIMITS[64]
    vpmaxub y, b, y          // 240 ou plus trois places avant : aussi
    vpcmpeqb y, y, b
    vpor a, a, y
    y = _JSON_LIMITS[96]
    vpand a, a, y
    vpcmpeqb x, x, a
    var m: u64
    vpmovmskb m, x
    return m ^ 4294967295
}

@inline
fn _json_utf8(p: ptr<u8>) -> u64 for aarch64 {
    var a: u8x16 = p[0 - 1]
    var b: u8x16 = _JSON_LIMITS[0]
    var x: u8x16 = a
    var y: u8x16 = _UTF8_TABLES[0]
    ushr x, x, 4
    tbl x, y, x
    y = _UTF8_TABLES[32]
    and a, a, b
    tbl a, y, a
    and x, x, a
    y = _UTF8_TABLES[64]
    a = p[0]
    ushr a, a, 4
    tbl a, y, a
    and x, x, a
    a = p[0 - 2]
    y = _JSON_LIMITS[32]
    cmhs a, a, y             // 224 ou plus deux places avant : cet octet est une suite
    b = p[0 - 3]
    y = _JSON_LIMITS[64]
    cmhs b, b, y             // 240 ou plus trois places avant : aussi
    orr a, a, b
    y = _JSON_LIMITS[96]
    and a, a, y
    cmeq x, x, a
    shrn x, x, 4
    var m: u64
    fmov m, x
    return m ^ 18446744073709551615
}

// Les positions des bits à 1, plus base, à partir de out ; l'adresse d'après
@inline
fn _json_write(bits0: u64, base: u64, out: ptr<u32>) -> ptr<u32> for x86_64 {
    if (bits0 == 0) {
        return out
    }
    var count: u64 = popcount(bits0)
    var bits: u64 = bits0
    var z: u64
    var y: u64
    comptime for j in 0..8 {
        tzcnt z, bits
        lea y, [bits - 1]
        and bits, y
        z = z + base
        out[j] = u32(z)
    }
    if (count > 8) {
        comptime for j in 8..12 {
            tzcnt z, bits
            lea y, [bits - 1]
            and bits, y
            z = z + base
            out[j] = u32(z)
        }
        if (count > 12) {
            comptime for j in 12..16 {
                tzcnt z, bits
                lea y, [bits - 1]
                and bits, y
                z = z + base
                out[j] = u32(z)
            }
            if (count > 16) {
                comptime for j in 16..20 {
                    tzcnt z, bits
                    lea y, [bits - 1]
                    and bits, y
                    z = z + base
                    out[j] = u32(z)
                }
                if (count > 20) {
                    comptime for j in 20..24 {
                        tzcnt z, bits
                        lea y, [bits - 1]
                        and bits, y
                        z = z + base
                        out[j] = u32(z)
                    }
                    var j: u64 = 24
                    while (j < count) {
                        tzcnt z, bits
                        lea y, [bits - 1]
                        and bits, y
                        z = z + base
                        out[j] = u32(z)
                        j += 1
                    }
                }
            }
        }
    }
    return &out[count]
}

// aarch64 : rbit et clz à la place de tzcnt
@inline
fn _json_write(bits0: u64, base: u64, out: ptr<u32>) -> ptr<u32> for aarch64 {
    if (bits0 == 0) {
        return out
    }
    var count: u64 = popcount(bits0)
    var bits: u64 = bits0
    var z: u64
    comptime for j in 0..8 {
        rbit z, bits
        clz z, z
        bits = bits & (bits - 1)
        out[j] = u32(z + base)
    }
    if (count > 8) {
        comptime for j in 8..16 {
            rbit z, bits
            clz z, z
            bits = bits & (bits - 1)
            out[j] = u32(z + base)
        }
        var j: u64 = 16
        while (j < count) {
            rbit z, bits
            clz z, z
            bits = bits & (bits - 1)
            out[j] = u32(z + base)
            j += 1
        }
    }
    return &out[count]
}

// Les blocs de p[i0 + 64..n + 64]. Les positions d'un bloc s'écrivent au tour d'après : celles du
// bloc qui précède p[i0 + 64] sont dans st.bits, celles du dernier y restent. Rend l'adresse d'après
// la dernière écrite. Le contrat : un tour lit 64 octets, ici sans aucun élément à écrire.
@data(i0 = 0, n = 4096, p.offset = 0, p = const(97), st = const(0))
fn _json_blocks(p: ptr<u8>, i0: u64, n: u64, out: ptr<u32>, st: ptr<JsonState>) -> u64 for x86_64 {
    var blanks: u8x32 = _JSON_TABLES[0]
    var ops: u8x32 = _JSON_TABLES[32]
    var c: u8 = 34
    var quotes: u8x32 = splat(c)
    c = 92
    var bars: u8x32 = splat(c)
    c = 32
    var case: u8x32 = splat(c)
    c = 31
    var top: u8x32 = splat(c)
    var ones: u8x16
    vpcmpeqb ones, ones, ones
    var escaped: u64 = st[0].escaped
    var inside: u64 = st[0].inside
    var edge: u64 = st[0].edge
    var i: u64 = i0
    var bits: u64 = st[0].bits
    @expect(golden_cove: cycles_per_iter <= 16.5)
    @expect(gracemont: cycles_per_iter <= 25)
    while (i != n) {
        var v0: u8x32 = p[i + 64]
        var v1: u8x32 = p[i + 96]
        out = _json_write(bits, i, out)   // les positions du bloc d'avant, pendant que les masques se calculent
        comptime for b in 0..2 {
            var t#b: u8x32
        }
        var lo: u64
        var hi: u64

        // l'UTF-8 ne se vérifie que si un octet du bloc, ou des trois d'avant, n'est pas de l'ASCII
        t0 = p[i + 61]
        vpor t0, t0, v0
        vpor t0, t0, v1
        vpmovmskb lo, t0
        if (lo != 0) {
            var bad: u64 = _json_utf8(&p[i + 64]) | _json_utf8(&p[i + 96])
            if (bad != 0) {
                st[0].wrong = bad
            }
        }

        // les caractères échappés : après un nombre impair de barres obliques inverses
        comptime for b in 0..2 { vpcmpeqb t#b, v#b, bars }
        var bar: u64
        vpmovmskb bar, t0
        vpmovmskb hi, t1
        hi = hi << 32
        bar = bar | hi
        var esc: u64 = escaped
        escaped = 0
        if (bar != 0) {
            var odd: u64 = 0xAAAAAAAAAAAAAAAA
            var first: u64 = bar & (esc ^ 0xFFFFFFFFFFFFFFFF)
            var code: u64 = (((first << 1) | odd) - first) ^ odd
            esc = code ^ (bar | esc)
            escaped = (code & bar) >> 63
        }

        // les guillemets, puis ce qu'ils entourent
        comptime for b in 0..2 { vpcmpeqb t#b, v#b, quotes }
        var quote: u64
        vpmovmskb quote, t0
        vpmovmskb hi, t1
        hi = hi << 32
        quote = quote | hi
        andn quote, esc, quote
        var x: u8x16
        var in: u64
        vmovq x, quote
        vpclmulqdq x, x, ones, 0
        vmovq in, x
        in = in ^ inside
        inside = u64(i64(in) >> 63)

        // un caractère de contrôle dans une chaîne est une erreur
        comptime for b in 0..2 {
            vpminub t#b, v#b, top
            vpcmpeqb t#b, t#b, v#b
        }
        vpmovmskb lo, t0
        vpmovmskb hi, t1
        hi = hi << 32
        lo = lo | hi
        lo = lo & in
        if (lo != 0) {
            st[0].control = lo
        }
        in = in ^ quote           // le guillemet ouvrant compte, pas celui qui ferme

        // les blancs et { } [ ] : ,
        comptime for b in 0..2 {
            vpshufb t#b, blanks, v#b
            vpcmpeqb t#b, t#b, v#b
        }
        var blank: u64
        vpmovmskb blank, t0
        vpmovmskb hi, t1
        hi = hi << 32
        blank = blank | hi
        comptime for b in 0..2 {
            vpshufb t#b, ops, v#b
            vpor v#b, v#b, case
            vpcmpeqb t#b, t#b, v#b
        }
        var op: u64
        vpmovmskb op, t0
        vpmovmskb hi, t1
        hi = hi << 32
        op = op | hi

        // un élément commence à chaque signe, et à chaque autre octet qui n'en suit pas un semblable
        quote = quote | op | blank
        bits = (quote << 1) | edge
        edge = quote >> 63
        andn bits, blank, bits
        bits = bits | op
        andn bits, in, bits
        i += 64
    }
    st[0].bits = bits
    st[0].escaped = escaped
    st[0].inside = inside
    st[0].edge = edge
    return u64(out)
}

// La même boucle, quatre vecteurs de 16 octets par bloc. NEON n'a pas de movemask : chaque octet
// garde son poids (1, 2, 4 ... 128), et trois addp en font un bit par octet
@data(i0 = 0, n = 4096, p.offset = 0, p = const(97), st = const(0))
fn _json_blocks(p: ptr<u8>, i0: u64, n: u64, out: ptr<u32>, st: ptr<JsonState>) -> u64 for aarch64 {
    var blanks: u8x16 = _JSON_TABLES[0]
    var ops: u8x16 = _JSON_TABLES[32]
    var weights: u8x16 = _JSON_TABLES[64]
    var c: u8 = 34
    var quotes: u8x16 = splat(c)
    c = 92
    var bars: u8x16 = splat(c)
    c = 32
    var case: u8x16 = splat(c)
    c = 15
    var low: u8x16 = splat(c)
    var escaped: u64 = st[0].escaped
    var inside: u64 = st[0].inside
    var edge: u64 = st[0].edge
    var i: u64 = i0
    var bits: u64 = st[0].bits
    while (i != n) {
        comptime for b in 0..4 {
            var v#b: u8x16 = p[i + 64 + b * 16]
            var t#b: u8x16
            var k#b: u8x16
        }
        out = _json_write(bits, i, out)

        // l'UTF-8 ne se vérifie que si un octet du bloc, ou des trois d'avant, n'est pas de l'ASCII
        t0 = p[i + 61]
        orr t1, v0, v1
        orr t2, v2, v3
        orr t0, t0, t1
        orr t0, t0, t2
        ushr t0, t0, 7
        var some: u64
        addp t0, t0, t0
        fmov some, t0
        if (some != 0) {
            var bad: u64 = _json_utf8(&p[i + 64]) | _json_utf8(&p[i + 80])
            bad = bad | _json_utf8(&p[i + 96]) | _json_utf8(&p[i + 112])
            if (bad != 0) {
                st[0].wrong = bad
            }
        }

        comptime for b in 0..4 { cmeq t#b, v#b, bars }
        comptime for b in 0..4 { and t#b, t#b, weights }
        addp t0, t0, t1
        addp t2, t2, t3
        addp t0, t0, t2
        addp t0, t0, t0
        var bar: u64
        fmov bar, t0
        var esc: u64 = escaped
        escaped = 0
        if (bar != 0) {
            var odd: u64 = 0xAAAAAAAAAAAAAAAA
            var first: u64 = bar & (esc ^ 0xFFFFFFFFFFFFFFFF)
            var code: u64 = (((first << 1) | odd) - first) ^ odd
            esc = code ^ (bar | esc)
            escaped = (code & bar) >> 63
        }

        comptime for b in 0..4 { cmeq t#b, v#b, quotes }
        comptime for b in 0..4 { and t#b, t#b, weights }
        addp t0, t0, t1
        addp t2, t2, t3
        addp t0, t0, t2
        addp t0, t0, t0
        var quote: u64
        fmov quote, t0
        quote = quote ^ (quote & esc)       // sans les échappés
        var in: u64
        fmov t0, quote
        cmeq t1, t1, t1
        pmull t0, t0, t1
        fmov in, t0
        in = in ^ inside
        inside = u64(i64(in) >> 63)

        comptime for b in 0..4 { cmhi t#b, case, v#b }
        comptime for b in 0..4 { and t#b, t#b, weights }
        addp t0, t0, t1
        addp t2, t2, t3
        addp t0, t0, t2
        addp t0, t0, t0
        var lo: u64
        fmov lo, t0
        lo = lo & in
        if (lo != 0) {
            st[0].control = lo
        }
        in = in ^ quote

        // tbl rend 0 au-delà de 15 : l'indice est le quartet bas (vpshufb le fait seul)
        comptime for b in 0..4 {
            and k#b, v#b, low
            tbl t#b, blanks, k#b
            tbl k#b, ops, k#b
            cmeq t#b, t#b, v#b
            orr v#b, v#b, case
            cmeq k#b, k#b, v#b
        }
        comptime for b in 0..4 { and t#b, t#b, weights }
        addp t0, t0, t1
        addp t2, t2, t3
        addp t0, t0, t2
        addp t0, t0, t0
        var blank: u64
        fmov blank, t0
        comptime for b in 0..4 { and k#b, k#b, weights }
        addp k0, k0, k1
        addp k2, k2, k3
        addp k0, k0, k2
        addp k0, k0, k0
        var op: u64
        fmov op, k0

        quote = quote | op | blank
        bits = (quote << 1) | edge
        edge = quote >> 63
        bits = bits ^ (bits & blank)
        bits = bits | op
        bits = bits ^ (bits & in)
        i += 64
    }
    st[0].bits = bits
    st[0].escaped = escaped
    st[0].inside = inside
    st[0].edge = edge
    return u64(out)
}

/// écrit dans out la position de chaque signe { } [ ] : , et du premier octet de chaque chaîne (son
/// guillemet), nombre, true, false ou null ; rend leur nombre. out : s.len + 16 places.
/// L'UTF-8 est vérifié. Le reste ne l'est pas : ni l'ordre des éléments, ni ce que sont les nombres.
fn json_index(s: slice<u8>, out: ptr<u32>) -> Result<u64, JsonError> {
    var st: JsonState
    st.escaped = 0
    st.inside = 0
    st.edge = 1
    st.bits = 0
    st.control = 0
    st.wrong = 0
    // Le premier bloc et le dernier passent par un tampon d'espaces : rien n'est lu hors du texte.
    // Le dernier est là même vide : il voit un caractère coupé par la fin
    var room: [u8; 96]
    var whole: u64 = s.len & (0 - 64)
    var end: ptr<u32> = out
    fill(u8, &room[0], 32, 96)
    if (whole != 0) {
        copy_u8(&room[32], s.ptr, 64)
        end = ptr<u32>(_json_blocks(&room[32], 0 - 64, 0, end, &st))
        end = ptr<u32>(_json_blocks(s.ptr, 0, whole - 64, end, &st))
        fill(u8, &room[32], 32, 64)
        copy_u8(&room[29], &s.ptr[whole - 3], 3)
    }
    copy_u8(&room[32], &s.ptr[whole], s.len - whole)
    end = ptr<u32>(_json_blocks(ptr<u8>(u64(&room[32]) - whole), whole - 64, whole, end, &st))
    end = _json_write(st.bits, whole, end)
    if (st.wrong != 0) {
        return Result.Err(JsonError.InvalidUtf8)
    }
    if (st.inside != 0) {
        return Result.Err(JsonError.UnclosedString)
    }
    if (st.control != 0) {
        return Result.Err(JsonError.ControlCharacter)
    }
    if (u64(end) == u64(out)) {
        return Result.Err(JsonError.Empty)
    }
    return Result.Ok((u64(end) - u64(out)) >> 2)
}

// --- tests -----------------------------------------------------------------------------------

// Le texte est de l'UTF-8 : chaque caractère est décodé, et sa valeur regardée
fn _json_naive_utf8(s: slice<u8>) -> bool {
    var i: u64 = 0
    while (i < s.len) {
        var c: u64 = u64(s[i])
        var more: u64 = 0          // les octets de suite attendus
        var least: u64 = 0         // la plus petite valeur qui a droit à cette longueur
        if (c >= 240) {
            more = 3
            least = 65536
            c = c & 15
        } else if (c >= 224) {
            more = 2
            least = 2048
            c = c & 15
        } else if (c >= 192) {
            more = 1
            least = 128
            c = c & 31
        } else if (c >= 128) {
            return 0
        }
        if (i + more >= s.len) {
            return 0
        }
        var k: u64 = 0
        while (k < more) {
            k += 1
            var d: u64 = u64(s[i + k])
            if (d < 128 || d >= 192) {
                return 0
            }
            c = c * 64 + (d & 63)
        }
        if (c < least || c > 1114111 || (c >= 55296 && c < 57344)) {
            return 0
        }
        if (more == 3 && s[i] >= 248) {
            return 0
        }
        i += more + 1
    }
    return 1
}

// La définition, octet par octet. Une barre oblique inverse échappe l'octet suivant, même hors d'une
// chaîne (où elle n'a rien à faire : l'étage 2 la refuse)
fn _json_naive(s: slice<u8>, out: ptr<u32>) -> Result<u64, JsonError> {
    var good: bool = _json_naive_utf8(s)
    if (!good) {
        return Result.Err(JsonError.InvalidUtf8)
    }
    var inside: bool = 0
    var escapes: bool = 0      // l'octet d'avant échappe celui-ci
    var ready: bool = 1         // l'octet d'avant n'est pas dans un nombre ou un mot
    var control: bool = 0
    var n: u64 = 0
    var i: u64 = 0
    while (i < s.len) {
        var c: u8 = s[i]
        var quote: bool = 0
        if (escapes) {
            escapes = 0
        } else {
            quote = c == 34
            escapes = c == 92
        }
        if (inside) {
            if (c < 32) {
                control = 1
            }
            if (quote) {
                inside = 0
                ready = 1
            }
        } else if (c == 44 || c == 58 || c == 91 || c == 93 || c == 123 || c == 125) {
            out[n] = u32(i)
            n += 1
            ready = 1
        } else if (c == 32 || c == 9 || c == 10 || c == 13) {
            ready = 1
        } else {
            if (ready) {
                out[n] = u32(i)
                n += 1
            }
            inside = quote
            ready = 0
        }
        i += 1
    }
    if (inside) {
        return Result.Err(JsonError.UnclosedString)
    }
    if (control) {
        return Result.Err(JsonError.ControlCharacter)
    }
    if (n == 0) {
        return Result.Err(JsonError.Empty)
    }
    return Result.Ok(n)
}

// Le même résultat que la version naïve : le compte et les positions, ou l'erreur (100 + son numéro)
fn _json_code(r: Result<u64, JsonError>) -> u64 {
    if (r.tag == Result.Ok) {
        return 1000 + r.Ok
    }
    return 100 + u64(r.Err)
}

fn _json_same(s: slice<u8>) -> bool {
    var a: [u32; 528]
    var b: [u32; 528]
    var r: Result<u64, JsonError> = json_index(s, &a[0])
    var x: u64 = _json_code(r)
    var q: Result<u64, JsonError> = _json_naive(s, &b[0])
    var y: u64 = _json_code(q)
    if (x != y) {
        return 0
    }
    var i: u64 = 1000
    while (i < x) {
        if (a[i - 1000] != b[i - 1000]) {
            return 0
        }
        i += 1
    }
    return 1
}

// Des textes au hasard de 0 à 519 octets, faits de ces 16 octets ; 200 y devient un caractère de 2, 3
// ou 4 octets. spoil : un octet est ensuite changé. Le nombre de différences
const _JSON_LETTERS: [u8; 16] = [34, 92, 123, 125, 91, 44, 58, 32, 10, 97, 49, 200, 34, 92, 32, 98]
// é, U+07FF, €, U+D7FF, U+10348 et U+10FFFF, 4 places chacun
const _JSON_WIDE: [u8; 24] = [195, 169, 0, 0, 223, 191, 0, 0, 226, 130, 172, 0, 237, 159, 191, 0,
                              240, 144, 141, 136, 244, 143, 191, 191]
const _JSON_WIDTH: [u8; 6] = [2, 2, 3, 3, 4, 4]

fn _json_check(some: u64, seed: u64, spoil: bool) -> u64 {
    var text: [u8; 528]
    var bad: u64 = 0
    var x: u64 = seed
    var n: u64 = 0
    while (n < 520) {
        var i: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var k: u64 = x >> 60
            if ((x >> 40 & 255) >= some) {      // surtout des lettres : peu d'erreurs, de longues chaînes
                k = 9
            }
            var width: u64 = 1
            text[i] = _JSON_LETTERS[k]
            if (k == 11) {
                var w: u64 = x >> 32 & 255
                w = w % 6
                width = u64(_JSON_WIDTH[w])
                var m: u64 = 0
                while (m < width) {
                    text[i + m] = _JSON_WIDE[w * 4 + m]
                    m += 1
                }
            }
            i += width
        }
        if (spoil && i != 0) {
            var at: u64 = x >> 33
            at = at % i
            text[at] = u8(x >> 25)
        }
        var same: bool = _json_same(slice(&text[0], i))
        if (same == 0) {
            bad += 1
        }
        n += 1
    }
    return bad
}

fn _json_text(s: slice<u8>) -> u64 {
    var out: [u32; 528]
    var r: Result<u64, JsonError> = json_index(s, &out[0])
    return _json_code(r)
}

fn _json_at(s: slice<u8>, k: u64) -> u64 {
    var out: [u32; 528]
    var r: Result<u64, JsonError> = json_index(s, &out[0])
    var n: u64 = _json_code(r)
    return u64(out[k])
}

test "les positions d'un petit texte" {
    var n: u64 = _json_text("{\"a\": [1, true]}")
    assert(n == 1009)
    n = _json_at("{\"a\": [1, true]}", 6)
    assert(n == 10)
    n = _json_text("  -2.5e3 ")
    assert(n == 1001)
}

test "les erreurs" {
    var n: u64 = _json_text("")
    assert(n == 100)
    n = _json_text(" \n ")
    assert(n == 100)
    n = _json_text("[\"abc")
    assert(n == 101)
    n = _json_text("[\"abc\\\"]")
    assert(n == 101)
    n = _json_text("[\"a\tc\"]")
    assert(n == 102)
    n = _json_text("\"é€\"")
    assert(n == 1001)
}

test "comme la définition, sur des textes au hasard" {
    var bad: u64 = _json_check(256, 1, 0)
    assert(bad == 0)
    bad = _json_check(40, 2, 0)
    assert(bad == 0)
    bad = _json_check(8, 3, 0)
    assert(bad == 0)
}

test "un octet changé donne la même erreur que la définition" {
    var bad: u64 = _json_check(256, 4, 1)
    assert(bad == 0)
    bad = _json_check(40, 5, 1)
    assert(bad == 0)
    bad = _json_check(8, 6, 1)
    assert(bad == 0)
}
