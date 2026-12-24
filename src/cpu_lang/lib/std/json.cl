// std.json : l'étage 1 d'un parseur JSON, les positions où commence chaque élément (#429),
// et la vérification de l'UTF-8 (#430).
@safety(ptr)
import std.alloc
import std.float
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
    Structure          // un signe manque ou n'est pas à sa place, ou le texte continue après la fin
    TooDeep            // plus de 1023 tableaux et objets l'un dans l'autre
    BadString          // un échappement qui n'existe pas, ou un demi-codet seul
    BadNumber          // 01, 1., .5, +1, 1e400...
    BigInteger         // un entier qui ne tient pas dans 64 bits
    BadWord            // ni true, ni false, ni null
    NoMemory           // le tas a refusé
    Schema             // json_object : une clé du schéma manque, ou une valeur n'a pas son type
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
    unsafe { var a: u8x32 = p[0 - 1] }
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
    unsafe { a = p[0 - 2] }
    y = _JSON_LIMITS[32]
    vpmaxub y, a, y          // 224 ou plus deux places avant : cet octet est une suite
    vpcmpeqb a, y, a
    unsafe { b = p[0 - 3] }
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
    unsafe { var a: u8x16 = p[0 - 1] }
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
    unsafe { a = p[0 - 2] }
    y = _JSON_LIMITS[32]
    cmhs a, a, y             // 224 ou plus deux places avant : cet octet est une suite
    unsafe { b = p[0 - 3] }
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

// Les positions des bits à 1, plus base, à partir de out ; l'adresse d'après. Six écrites sans test,
// puis deux par deux : un bloc de 64 o a souvent de 4 à 10 signes (apache : 25 % en ont 4, de 11 à 13 %
// chacun de 6 à 10), et un seul seuil (8 d'abord, puis 4 par 4) se trompait au moins une fois sur cinq.
// Des tests rapprochés se prédisent l'un l'autre : sur Gracemont, 939 000 sauts mal prédits sur apache
// → 600 000, l'étape 1 à 1,10 de simdjson au lieu de 1,15 (Golden Cove : 1,04 → 1,01)
@inline
fn _json_write(bits0: u64, base: u64, out: ptr<u32>) -> ptr<u32> for x86_64 {
    if (bits0 == 0) {
        return out
    }
    var count: u64 = popcount(bits0)
    var bits: u64 = bits0
    var z: u64
    var y: u64
    comptime for j in 0..6 {
        tzcnt z, bits
        lea y, [bits - 1]
        and bits, y
        z = z + base
        unsafe { out[j] = u32(z) }
    }
    if (count > 6) {
        comptime for j in 6..8 {
            tzcnt z, bits
            lea y, [bits - 1]
            and bits, y
            z = z + base
            unsafe { out[j] = u32(z) }
        }
        if (count > 8) {
            comptime for j in 8..10 {
                tzcnt z, bits
                lea y, [bits - 1]
                and bits, y
                z = z + base
                unsafe { out[j] = u32(z) }
            }
            if (count > 10) {
                comptime for j in 10..12 {
                    tzcnt z, bits
                    lea y, [bits - 1]
                    and bits, y
                    z = z + base
                    unsafe { out[j] = u32(z) }
                }
                if (count > 12) {
                    comptime for j in 12..14 {
                        tzcnt z, bits
                        lea y, [bits - 1]
                        and bits, y
                        z = z + base
                        unsafe { out[j] = u32(z) }
                    }
                    if (count > 14) {
                        comptime for j in 14..16 {
                            tzcnt z, bits
                            lea y, [bits - 1]
                            and bits, y
                            z = z + base
                            unsafe { out[j] = u32(z) }
                        }
                        if (count > 16) {
                            comptime for j in 16..18 {
                                tzcnt z, bits
                                lea y, [bits - 1]
                                and bits, y
                                z = z + base
                                unsafe { out[j] = u32(z) }
                            }
                            if (count > 18) {
                                comptime for j in 18..20 {
                                    tzcnt z, bits
                                    lea y, [bits - 1]
                                    and bits, y
                                    z = z + base
                                    unsafe { out[j] = u32(z) }
                                }
                                if (count > 20) {
                                    comptime for j in 20..22 {
                                        tzcnt z, bits
                                        lea y, [bits - 1]
                                        and bits, y
                                        z = z + base
                                        unsafe { out[j] = u32(z) }
                                    }
                                    if (count > 22) {
                                        comptime for j in 22..24 {
                                            tzcnt z, bits
                                            lea y, [bits - 1]
                                            and bits, y
                                            z = z + base
                                            unsafe { out[j] = u32(z) }
                                        }
                                        var j: u64 = 24
                                        while (j < count) {
                                            tzcnt z, bits
                                            lea y, [bits - 1]
                                            and bits, y
                                            z = z + base
                                            unsafe { out[j] = u32(z) }
                                            j += 1
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    unsafe { return &out[count] }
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
        unsafe { out[j] = u32(z + base) }
    }
    if (count > 8) {
        comptime for j in 8..16 {
            rbit z, bits
            clz z, z
            bits = bits & (bits - 1)
            unsafe { out[j] = u32(z + base) }
        }
        var j: u64 = 16
        while (j < count) {
            rbit z, bits
            clz z, z
            bits = bits & (bits - 1)
            unsafe { out[j] = u32(z + base) }
            j += 1
        }
    }
    unsafe { return &out[count] }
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
        unsafe { var v0: u8x32 = p[i + 64] }
        unsafe { var v1: u8x32 = p[i + 96] }
        out = _json_write(bits, i, out)   // les positions du bloc d'avant, pendant que les masques se calculent
        comptime for b in 0..2 {
            var t#b: u8x32
        }
        var lo: u64
        var hi: u64

        // l'UTF-8 ne se vérifie que si un octet du bloc, ou des trois d'avant, n'est pas de l'ASCII
        unsafe { t0 = p[i + 61] }
        vpor t0, t0, v0
        vpor t0, t0, v1
        vpmovmskb lo, t0
        if (lo != 0) {
            unsafe { var bad: u64 = _json_utf8(&p[i + 64]) | _json_utf8(&p[i + 96]) }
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
            unsafe { var v#b: u8x16 = p[i + 64 + b * 16] }
            var t#b: u8x16
            var k#b: u8x16
        }
        out = _json_write(bits, i, out)

        // l'UTF-8 ne se vérifie que si un octet du bloc, ou des trois d'avant, n'est pas de l'ASCII
        unsafe { t0 = p[i + 61] }
        orr t1, v0, v1
        orr t2, v2, v3
        orr t0, t0, t1
        orr t0, t0, t2
        ushr t0, t0, 7
        var some: u64
        addp t0, t0, t0
        fmov some, t0
        if (some != 0) {
            unsafe { var bad: u64 = _json_utf8(&p[i + 64]) | _json_utf8(&p[i + 80]) }
            unsafe { bad = bad | _json_utf8(&p[i + 96]) | _json_utf8(&p[i + 112]) }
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
// La longueur de s sans un caractère coupé à la fin, comme trim_partial_utf8 de simdjson
fn _json_whole(s: slice<u8>) -> u64 {
    var n: u64 = s.len
    var k: u64 = 1
    while (k <= 3 && k <= n) {
        var c: u64 = u64(s[n - k])
        if (c >= 256 - (128 >> k)) {                 // 192, 224, 240 : un début de k + 1 octets ou plus
            return n - k
        }
        k += 1
    }
    return n
}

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
        unsafe { end = ptr<u32>(_json_blocks(&room[32], 0 - 64, 0, end, &st)) }
        unsafe { end = ptr<u32>(_json_blocks(s.ptr, 0, whole - 64, end, &st)) }
        fill(u8, &room[32], 32, 64)
        copy_u8(&room[29], &s.ptr[whole - 3], 3)
    }
    copy_u8(&room[32], &s.ptr[whole], s.len - whole)
    unsafe { end = ptr<u32>(_json_blocks(ptr<u8>(u64(&room[32]) - whole), whole - 64, whole, end, &st)) }
    end = _json_write(st.bits, whole, end)
    // l'ordre de simdjson : un caractère de contrôle, puis l'UTF-8, puis la chaîne pas fermée
    if (st.control != 0) {
        return Result.Err(JsonError.ControlCharacter)
    }
    if (st.wrong != 0) {
        var good: bool = 0
        if (st.inside != 0) {                        // pas fermée : un caractère coupé à la fin ne compte pas
            var kept: u64 = _json_whole(s)
            good = utf8_valid(slice(s.ptr, kept))
        }
        if (!good) {
            return Result.Err(JsonError.InvalidUtf8)
        }
    }
    if (st.inside != 0) {
        return Result.Err(JsonError.UnclosedString)
    }
    if (u64(end) == u64(out)) {
        return Result.Err(JsonError.Empty)
    }
    return Result.Ok((u64(end) - u64(out)) >> 2)
}

// --- l'étage 2 : la bande ---------------------------------------------------------------------
// Un mot de 64 bits par élément, son genre dans l'octet du haut, au format de simdjson :
//   r        début : la longueur de la bande ; fin : 0
//   { [      la place d'après le } ou le ] (32 bits), et le nombre d'éléments (24 bits, plafonné)
//   } ]      la place du { ou du [
//   "        où commence la chaîne dans text : sa longueur (u32), ses octets, un 0
//   l u d    i64, u64, f64 : la valeur est le mot suivant
//   t f n    true, false, null

struct JsonDoc {
    tape: ptr<u64>
    text: ptr<u8>
    marks: ptr<u32>
    room: u64          // le plus long texte que ces trois tableaux acceptent
    len: u64           // les mots écrits dans tape
}

@comptime
fn _json_escape_of(c: u64) -> u64 {
    if (c == '"' || c == 92 || c == '/') {
        return c
    }
    if (c == 'b') {
        return 8
    }
    if (c == 'f') {
        return 12
    }
    if (c == 'n') {
        return 10
    }
    if (c == 'r') {
        return 13
    }
    if (c == 't') {
        return 9
    }
    return 0
}

@comptime
fn _json_hex_of(c: u64) -> u64 {
    if (c >= '0' && c <= '9') {
        return c - '0'
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10
    }
    return 255
}

// Le chiffre hexadécimal c, décalé de s bits ; pas un chiffre : 4294901760 (des bits au-dessus de
// 65535, que le OR des quatre garde)
@comptime
fn _json_hex_at(c: u64, s: u64) -> u64 {
    var h: u64 = _json_hex_of(c)
    if (h > 15) {
        return 4294901760
    }
    return h << s
}

// 1 : cet octet peut suivre un nombre ou un mot
@comptime
fn _json_ends_of(c: u64) -> u64 {
    if (c == ' ' || c == 9 || c == 10 || c == 13) {
        return 1
    }
    if (c == ',' || c == ':' || c == '[' || c == ']' || c == '{' || c == '}') {
        return 1
    }
    return 0
}

const _JSON_ESCAPE: [u8; 256] = |i| _json_escape_of(i)
// Quatre tables à la suite (une seule adresse de base) : l'octet i du chiffre de rang j (12, 8, 4, 0)
const _JSON_HEX: [u32; 1024] = |i| _json_hex_at(i & 255, 12 - 4 * (i >> 8))
const _JSON_ENDS: [u8; 256] = |i| _json_ends_of(i)

@inline
fn _json_step() -> u64 for x86_64 {
    return 32
}

@inline
fn _json_step() -> u64 for aarch64 {
    return 16
}

// La place du premier bit d'un masque de _json_special
@inline
fn _json_first(m: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, m
    return k
}

@inline
fn _json_first(m: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, m
    clz k, k
    return k >> 2
}

// Copie un vecteur de src vers dst ; ses guillemets et ses barres obliques inverses
@comptime
fn _json_special_of(i: u64) -> u64 {
    if (i < 32) {
        return 34
    }
    return 92
}

// 32 guillemets, puis 32 barres obliques inverses
global _JSON_SPECIALS: [u8; 64] align 32 = |i| _json_special_of(i)

@inline
fn _json_special(src: ptr<u8>, dst: ptr<u8>) -> (u64, u64) for x86_64 {
    var v: u8x32 = src[0]
    dst[0] = v
    var quotes: u8x32
    var bars: u8x32
    vpcmpeqb quotes, v, [_JSON_SPECIALS]          // les constantes lues par la comparaison même
    vpcmpeqb bars, v, [_JSON_SPECIALS + 32]
    var q: u64
    var b: u64
    vpmovmskb q, quotes
    vpmovmskb b, bars
    return (q, b)
}

@inline
fn _json_special(src: ptr<u8>, dst: ptr<u8>) -> (u64, u64) for aarch64 {
    var quotes: u8x16 = _JSON_SPECIALS[0]
    var bars: u8x16 = _JSON_SPECIALS[32]
    var v: u8x16 = src[0]
    dst[0] = v
    cmeq quotes, quotes, v
    cmeq bars, bars, v
    shrn quotes, quotes, 4
    shrn bars, bars, 4
    var q: u64
    var b: u64
    fmov q, quotes
    fmov b, bars
    return (q, b)
}

// Quatre chiffres hexadécimaux ; 65536 ou plus si l'un n'en est pas un (des tables déjà décalées,
// comme simdjson : quatre lectures et trois OR)
@inline
fn _json_hex4(p: ptr<u8>) -> u64 {
    var h: u64 = u64(_JSON_HEX[p[0]])
    unsafe { h |= u64(_JSON_HEX[256 + u64(p[1])]) }
    unsafe { h |= u64(_JSON_HEX[512 + u64(p[2])]) }
    unsafe { h |= u64(_JSON_HEX[768 + u64(p[3])]) }
    return h
}

// Cinq \uXXXX de suite (30 octets), tous de trois octets en UTF-8 (de U+1000 à U+FFFF, sauf
// U+D000..U+DFFF) : décodés d'un coup, 15 octets écrits (16 : un de trop, que la suite recouvre).
// Les chiffres sont placés là où sortent leurs octets (pshufb / tbl de deux vecteurs), puis lus ; un
// octet UTF-8 se fait de deux chiffres décalés (par table) : E0 | n0, 80 | n1 << 2 | n2 >> 2,
// 80 | (n2 & 3) << 4 | n3. Sinon (un autre échappement, un chiffre faux, un caractère court ou un
// demi-codet), rien n'est écrit et le chemin d'un échappement à la fois le lit.
// 32 octets se lisent en src : le bloc qui y a mené en avait 64 devant lui.
global _JSON_U5: [u8; 368] align 16 = [
    2, 3, 4, 8, 9, 10, 14, 15, 128, 128, 128, 128, 128, 128, 128, 128,  // chiffres d0 d1 d2, de A
    128, 128, 128, 128, 128, 128, 128, 128, 0, 4, 5, 6, 10, 11, 12, 128,  // de B
    128, 4, 5, 128, 10, 11, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128,  // chiffres d2 d3, de A
    128, 128, 128, 128, 128, 128, 128, 0, 1, 128, 6, 7, 128, 12, 13, 128,  // de B
    0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 60,  // n << 2
    0, 16, 32, 48, 0, 16, 32, 48, 0, 16, 32, 48, 0, 16, 32, 48,  // (n & 3) << 4
    0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3,  // n >> 2
    224, 128, 128, 224, 128, 128, 224, 128, 128, 224, 128, 128, 224, 128, 128, 0,  // E0 80 80
    255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 0,  // 1er octet
    0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0,  // 2e
    0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0,  // 3e
    92, 117, 92, 117, 0, 0, 92, 117, 92, 117, 0, 0, 92, 117, 0, 0,   // \u de A (0, 6, 12) et de B (2, 8)
    48, 48, 48, 48, 48, 48, 48, 48, 48, 48, 48, 48, 48, 48, 48, 48,  // '0'
    32, 32, 32, 32, 32, 32, 32, 32, 32, 32, 32, 32, 32, 32, 32, 32,  // 32
    97, 97, 97, 97, 97, 97, 97, 97, 97, 97, 97, 97, 97, 97, 97, 97,  // 'a'
    9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9,  // 9
    5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5,  // 5
    10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10,  // 10
    13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13,  // 13
    0, 0, 255, 255, 255, 255, 0, 0, 255, 255, 255, 255, 0, 0, 255, 255,  // A : sans importance hors des \u
    255, 255, 0, 0, 255, 255, 255, 255, 0, 0, 255, 255, 255, 255, 255, 255,  // B : de même
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 255,  // d0 d1 d2 : l'octet 15
    255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255    /// d2 d3 : les 1ers octets et le 15e
]

@inline
fn _json_unicode5(src: ptr<u8>, dst: ptr<u8>) -> u64 for x86_64 {
    var a0: u8x16 = src[0]
    unsafe { var b0: u8x16 = src[16] }
    var x: u8x16 = _JSON_U5[0]
    var y: u8x16 = _JSON_U5[16]
    vpshufb x, a0, x
    vpshufb y, b0, y
    vpor x, x, y                      // les chiffres d0 d1 d2 de chaque caractère
    var z: u8x16 = _JSON_U5[32]
    var w: u8x16 = _JSON_U5[48]
    vpshufb z, a0, z
    vpshufb w, b0, w
    vpor z, z, w                      // d2 d3
    var k: u8x16 = _JSON_U5[176]
    var all: u8x16
    vpcmpeqb a0, a0, k                // les \u à leur place
    vpcmpeqb b0, b0, k
    k = _JSON_U5[304]
    vpor a0, a0, k
    k = _JSON_U5[320]
    vpor b0, b0, k
    vpand all, a0, b0
    var zero: u8x16 = _JSON_U5[192]
    var low: u8x16 = _JSON_U5[208]
    var a: u8x16 = _JSON_U5[224]
    var nine: u8x16 = _JSON_U5[240]
    var five: u8x16 = _JSON_U5[256]
    var ten: u8x16 = _JSON_U5[272]
    var n0: u8x16
    var n1: u8x16
    var l: u8x16
    var e: u8x16
    var f: u8x16
    vpsubb n0, x, zero                // un chiffre : n0 <= 9 ; une lettre : (x | 32) - 'a' <= 5
    vpor l, x, low
    vpsubb l, l, a
    vpminub e, n0, nine
    vpcmpeqb e, e, n0
    vpminub f, l, five
    vpcmpeqb f, f, l
    vpor e, e, f
    k = _JSON_U5[336]
    vpor e, e, k
    vpand all, all, e
    vpaddb l, l, ten
    vpminub n0, n0, l                 // la valeur : la plus petite des deux lectures
    vpsubb n1, z, zero
    vpor l, z, low
    vpsubb l, l, a
    vpminub e, n1, nine
    vpcmpeqb e, e, n1
    vpminub f, l, five
    vpcmpeqb f, f, l
    vpor e, e, f
    k = _JSON_U5[352]
    vpor e, e, k
    vpand all, all, e
    vpaddb l, l, ten
    vpminub n1, n1, l
    k = _JSON_U5[288]
    vpcmpeqb e, n0, k                 // n0 == 13 : un demi-codet ; n0 == 0 : moins de trois octets
    vpsubb f, ten, ten
    vpcmpeqb f, n0, f
    vpor e, e, f
    var m0: u8x16 = _JSON_U5[128]
    vpand e, e, m0
    vpandn all, e, all
    var m: u64
    vpmovmskb m, all
    if (m != 65535) {
        return 0
    }
    var r: u8x16 = _JSON_U5[64]
    vpshufb r, r, n0
    var m1: u8x16 = _JSON_U5[144]
    vpand r, r, m1                     // n1 << 2, au 2e octet
    var s: u8x16 = _JSON_U5[96]
    vpshufb s, s, n1
    vpand s, s, m1                     // n2 >> 2, au 2e octet
    vpor r, r, s
    var m2: u8x16 = _JSON_U5[160]
    s = _JSON_U5[80]
    vpshufb s, s, n0
    vpand s, s, m2                     // (n2 & 3) << 4, au 3e octet
    vpor r, r, s
    vpand n1, n1, m2                   // n3, au 3e octet
    vpor r, r, n1
    vpand n0, n0, m0                   // n0, au 1er octet
    vpor r, r, n0
    k = _JSON_U5[112]
    vpor r, r, k
    dst[0] = r
    return 1
}

@inline
fn _json_unicode5(src: ptr<u8>, dst: ptr<u8>) -> u64 for aarch64 {
    var a0: u8x16 = src[0]
    unsafe { var b0: u8x16 = src[16] }
    var x: u8x16 = _JSON_U5[0]
    var y: u8x16 = _JSON_U5[16]
    tbl x, a0, x
    tbl y, b0, y
    orr x, x, y                       // les chiffres d0 d1 d2 de chaque caractère
    var z: u8x16 = _JSON_U5[32]
    var w: u8x16 = _JSON_U5[48]
    tbl z, a0, z
    tbl w, b0, w
    orr z, z, w                       // d2 d3
    var k: u8x16 = _JSON_U5[176]
    var all: u8x16
    cmeq a0, a0, k                    // les \u à leur place
    cmeq b0, b0, k
    k = _JSON_U5[304]
    orr a0, a0, k
    k = _JSON_U5[320]
    orr b0, b0, k
    and all, a0, b0
    var zero: u8x16 = _JSON_U5[192]
    var low: u8x16 = _JSON_U5[208]
    var a: u8x16 = _JSON_U5[224]
    var nine: u8x16 = _JSON_U5[240]
    var five: u8x16 = _JSON_U5[256]
    var ten: u8x16 = _JSON_U5[272]
    var n0: u8x16 = x - zero          // un chiffre : n0 <= 9 ; une lettre : (x | 32) - 'a' <= 5
    var n1: u8x16 = z - zero
    var l: u8x16
    var e: u8x16
    var f: u8x16
    orr l, x, low
    l = l - a
    cmhs e, nine, n0
    cmhs f, five, l
    orr e, e, f
    k = _JSON_U5[336]
    orr e, e, k
    and all, all, e
    l = l + ten
    umin n0, n0, l                    // la valeur : la plus petite des deux lectures
    orr l, z, low
    l = l - a
    cmhs e, nine, n1
    cmhs f, five, l
    orr e, e, f
    k = _JSON_U5[352]
    orr e, e, k
    and all, all, e
    l = l + ten
    umin n1, n1, l
    k = _JSON_U5[288]
    cmeq e, n0, k                     // n0 == 13 : un demi-codet ; n0 == 0 : moins de trois octets
    f = ten - ten
    cmeq f, n0, f
    orr e, e, f
    var m0: u8x16 = _JSON_U5[128]
    and e, e, m0
    mvn e, e
    and all, all, e
    shrn all, all, 4
    var m: u64
    fmov m, all
    if (m != 18446744073709551615) {
        return 0
    }
    var r: u8x16 = _JSON_U5[64]
    tbl r, r, n0
    var m1: u8x16 = _JSON_U5[144]
    and r, r, m1                       // n1 << 2, au 2e octet
    var s: u8x16 = _JSON_U5[96]
    tbl s, s, n1
    and s, s, m1                       // n2 >> 2, au 2e octet
    orr r, r, s
    var m2: u8x16 = _JSON_U5[160]
    s = _JSON_U5[80]
    tbl s, s, n0
    and s, s, m2                       // (n2 & 3) << 4, au 3e octet
    orr r, r, s
    and n1, n1, m2                     // n3, au 3e octet
    orr r, r, n1
    and n0, n0, m0                     // n0, au 1er octet
    orr r, r, n0
    k = _JSON_U5[112]
    orr r, r, k
    dst[0] = r
    return 1
}

// \uXXXX en src, ou deux de suite pour un caractère au-delà de U+FFFF : les octets lus (6 ou 12) et
// écrits ; 0 lu : refusé
@inline
fn _json_unicode(src: ptr<u8>, dst: ptr<u8>) -> (u64, u64) {
    unsafe { var c: u64 = _json_hex4(&src[2]) }
    if (c >= 65536) {
        return (0, 0)
    }
    if (c >= 55296 && c < 57344) {
        if (c >= 56320 || unsafe { src[6] } != 92 || unsafe { src[7] } != 'u') {
            return (0, 0)
        }
        unsafe { var low: u64 = _json_hex4(&src[8]) }
        if (low < 56320 || low >= 57344) {
            return (0, 0)
        }
        c = ((c - 55296) << 10) + (low - 56320) + 65536
        unsafe { var w4: ptr<u32> = ptr<u32>(dst) }
        w4[0] = u32(2155905264 | (c >> 18) | (c >> 12 & 63) << 8 | (c >> 6 & 63) << 16 | (c & 63) << 24)
        return (12, 4)
    }
    if (c < 128) {
        dst[0] = u8(c)
        return (6, 1)
    }
    // un seul mot écrit : 32 octets au moins suivent dst (la copie par vecteurs les écrit déjà)
    unsafe { var w: ptr<u32> = ptr<u32>(dst) }
    if (c < 2048) {
        w[0] = u32(32960 | (c >> 6) | (c & 63) << 8)
        return (6, 2)
    }
    w[0] = u32(8421600 | (c >> 12) | (c >> 6 & 63) << 8 | (c & 63) << 16)
    return (6, 3)
}

// La chaîne dont le contenu commence en src, sans échappements en dst ; l'adresse d'après son dernier
// octet, 0 si un échappement est refusé. L'étage 1 a vu son guillemet fermant. Au-delà de last, le
// texte se lit hop octets plus loin, dans une copie suivie d'espaces
fn _json_string(src: ptr<u8>, dst: ptr<u8>, last: u64, hop: u64) -> u64 {
    while (1) {
        if (u64(src) > last) {
            unsafe { src = ptr<u8>(u64(src) + hop) }
            last = 0 - 1
        }
        var (q: u64, b: u64) = _json_special(src, dst)
        if (((q - 1) & b) == 0 && q != 0) {          // un guillemet, aucune barre avant lui
            return u64(dst) + _json_first(q)
        }
        if (b == 0) {
            unsafe { src = &src[_json_step()] }
            unsafe { dst = &dst[_json_step()] }
        } else {
            var k: u64 = _json_first(b)
            unsafe { src = &src[k] }
            unsafe { dst = &dst[k] }
            // les échappements qui se suivent (\u3010\u30a2...) : l'un après l'autre, sans classer un
            // bloc à chaque fois ; avant last, les 12 octets d'un échappement se lisent sans risque
            var again: u64 = 1
            while (again != 0) {
                var five: u64 = 0
                if (unsafe { src[1] } == 'u' && unsafe { src[24] } == 92) {   // cinq de suite peut-être : d'un coup
                    five = _json_unicode5(src, dst)
                }
                if (five != 0) {
                    unsafe { src = &src[30] }
                    unsafe { dst = &dst[15] }
                } else if (unsafe { src[1] } == 'u') {
                    var (read: u64, wrote: u64) = _json_unicode(src, dst)
                    if (read == 0) {
                        return 0
                    }
                    unsafe { src = &src[read] }
                    unsafe { dst = &dst[wrote] }
                } else {
                    unsafe { var c: u8 = _JSON_ESCAPE[src[1]] }
                    if (c == 0) {
                        return 0
                    }
                    dst[0] = c
                    unsafe { src = &src[2] }
                    unsafe { dst = &dst[1] }
                }
                again = 0
                if (u64(src) <= last) {
                    if (src[0] == 92) {
                        again = 1
                    }
                }
            }
        }
    }
    return 0
}

// Le nombre en p, suivi d'un octet qui n'est pas un chiffre ; n octets se lisent. Deux mots écrits en
// tape ; 0, ou l'erreur (plus 1)
fn _json_number(p: ptr<u8>, n: u64, tape: ptr<u64>) -> u64 {
    var neg: u64 = select(p[0] == '-', 1, 0)
    var i: u64 = neg
    var w: u64 = 0
    unsafe { var d: u64 = u64(p[i]) - 48 }
    while (d <= 9) {
        w = w * 10 + d
        i += 1
        unsafe { d = u64(p[i]) - 48 }
    }
    var digits: u64 = i - neg
    if (digits == 0 || (unsafe { p[neg] } == '0' && digits != 1)) {
        return 1 + u64(JsonError.BadNumber)
    }
    if (unsafe { p[i] } == '.' || (unsafe { p[i] } | 32) == 'e') {
        return tail _json_real(p, n, tape, i, w, neg)
    }
    if (digits >= 19) {
        // 20 chiffres tiennent s'ils commencent par 1 et n'ont pas débordé ; 19 toujours, sauf le signe
        if (digits > 20 || (digits == 20 && (neg != 0 || p[0] != '1' || w <= 9223372036854775807))) {
            return 1 + u64(JsonError.BigInteger)
        }
        if (neg != 0 && w > 9223372036854775808) {
            return 1 + u64(JsonError.BigInteger)
        }
    }
    var kind: u64 = 7782220156096217088              // 'l'
    if (neg == 0 && w > 9223372036854775807) {
        kind = 8430738502437568512                   // 'u'
    }
    tape[0] = kind
    unsafe { tape[1] = (w ^ (0 - neg)) + neg }
    if (_JSON_ENDS[unsafe { p[i] }] == 0) {
        return 1 + u64(JsonError.BadNumber)
    }
    return 0
}

// Un point ou un e en i ; les chiffres d'avant valent w
fn _json_real(p: ptr<u8>, n: u64, tape: ptr<u64>, i: u64, w: u64, neg: u64) -> u64 {
    var q: i64 = 0
    var digits: u64 = i - neg
    var d: u64
    if (unsafe { p[i] } == '.') {
        i += 1
        var first: u64 = i
        if (i + 8 <= n) {
            unsafe { var t: u64 = _float_load(&p[i]) ^ 3472328296227680304 }
            if ((((t + 8536140394893047414) | t) & 9259542123273814144) == 0) {
                w = w * 100000000 + _float_value8(t)
                i += 8
            }
        }
        unsafe { d = u64(p[i]) - 48 }
        while (d <= 9) {
            w = w * 10 + d
            i += 1
            unsafe { d = u64(p[i]) - 48 }
        }
        if (i == first) {
            return 1 + u64(JsonError.BadNumber)
        }
        digits += i - first
        q = i64(first) - i64(i)
    }
    if ((unsafe { p[i] } | 32) == 'e') {
        i += 1
        unsafe { var minus: u64 = select(p[i] == '-', 1, 0) }
        if (unsafe { p[i] } == '-' || unsafe { p[i] } == '+') {
            i += 1
        }
        var from: u64 = i
        var x: u64 = 0
        unsafe { d = u64(p[i]) - 48 }
        while (d <= 9) {
            if (x < 100000000000000000) {            // au-delà, l'infini ou zéro de toute façon
                x = x * 10 + d
            }
            i += 1
            unsafe { d = u64(p[i]) - 48 }
        }
        if (i == from) {
            return 1 + u64(JsonError.BadNumber)
        }
        q += i64((x ^ (0 - minus)) + minus)
    }
    if (_JSON_ENDS[unsafe { p[i] }] == 0) {
        return 1 + u64(JsonError.BadNumber)
    }
    var bits: u64
    if (digits > 19) {
        unsafe { var (v: f64, used: u64) = float_parse(slice(p, i)) }
        bits = _float_to_bits(v)
    } else {
        var (u: f64, same: u64) = _float_make(w, q, i, neg)
        bits = _float_to_bits(u)
    }
    if ((bits << 1) == 18437736874454810624) {       // l'infini
        return 1 + u64(JsonError.BadNumber)
    }
    tape[0] = 7205759403792793600                    // 'd'
    unsafe { tape[1] = bits }
    return 0
}

// Un point en dot, après les chiffres d'un entier v (sans zéro de tête) : la plupart des réels de
// JSON (0.696468466152, -65.613616999999977) se lisent ici, sans appel. Au plus room chiffres après
// le point (19 en tout), pas d'exposant : une seule division, exacte (Clinger), sous 2^53 ; au-delà,
// l'arrondi exact. dot a 64 octets lisibles (l'élément commence avant edge, ou dans far). Le réel dans
// w[0..2] et l'octet d'après dans _JSON_ENDS ; 0 : à _json_number, qui récrit w
@inline
fn _json_short_real(dot: ptr<u8>, room: u64, v: u64, neg: u64, w: ptr<u64>) -> u8 {
    var f: u64 = 1
    unsafe { var t: u64 = _float_load(&dot[1]) ^ 3472328296227680304 }
    if ((((t + 8536140394893047414) | t) & 9259542123273814144) == 0) {
        v = v * 100000000 + _float_value8(t)
        f = 9
    }
    unsafe { var d: u64 = u64(dot[f]) - 48 }
    while (d <= 9) {
        v = v * 10 + d
        f += 1
        unsafe { d = u64(dot[f]) - 48 }
    }
    if (f == 1 || f - 1 > room) {                    // f - 1 chiffres après le point
        return 0
    }
    w[0] = 7205759403792793600                       // 'd'
    var y: f64 = f64(i64(v)) / _FLOAT_POW10[f - 1]
    var bits: u64 = _float_to_bits(y)
    @cold
    if (v >= 9007199254740992) {                     // 17 chiffres et plus : l'arrondi exact
        bits = _json_exact(v, 1 - i64(f))
    }
    unsafe { w[1] = bits | (neg << 63) }
    unsafe { return _JSON_ENDS[dot[f]] }
}

// v * 10^q, v au moins 2^53 et q de -19 à 0 : le f64 le plus proche, par std.float (Eisel-Lemire)
fn _json_exact(v: u64, q: i64) -> u64 {
    return _float_bits(v, q)
}

// true, false ou null en p : son genre, 0 si c'est autre chose
@inline
fn _json_word(p: ptr<u8>) -> u64 {
    unsafe { var o: ptr<u32> = ptr<u32>(p) }
    var w: u32 = o[0]
    unsafe { var four: u8 = _JSON_ENDS[p[4]] }
    unsafe { var five: u8 = _JSON_ENDS[p[5]] }
    unsafe { var e: u8 = p[4] }
    var kind: u64 = 0                                // un seul return (voir _json_quick)
    if (w == 1702195828 && four != 0) {
        kind = 't'
    } else if (w == 1819047278 && four != 0) {
        kind = 'n'
    } else if (w == 1936482662 && e == 'e' && five != 0) {
        kind = 'f'
    }
    return kind
}

// La chaîne qui commence en src (après son guillemet), au bout de text : sa longueur, ses octets, un 0.
// La place d'après, 0 si un échappement est refusé
fn _json_put(src: ptr<u8>, out: ptr<u8>, last: u64, hop: u64) -> u64 {
    unsafe { var end: u64 = _json_string(src, &out[4], last, hop) }
    if (end == 0) {
        return 0
    }
    unsafe { var size: ptr<u32> = ptr<u32>(out) }
    size[0] = u32(end - u64(out) - 4)
    unsafe { var zero: ptr<u8> = ptr<u8>(end) }
    zero[0] = 0
    return end + 1
}

// Une chaîne courte en src : un vecteur, son guillemet avant toute barre oblique inverse. Copiée au bout
// de text (longueur, octets, 0) : la place d'après ; 0 sinon, et _json_put la prend
@inline
fn _json_quick(src: ptr<u8>, out: ptr<u8>, last: u64) -> u64 {
    // un seul return : mis en ligne dans la boucle de _json_tape, son résultat y est écrit à chaque
    // passage, et ne vit pas d'un tour à l'autre (exprs.live_ranges)
    var next: u64 = 0
    if (u64(src) <= last) {
        next = _json_short(src, out)
    }
    return next
}

// _json_quick quand src est avant last, déjà vu
@inline
fn _json_short(src: ptr<u8>, out: ptr<u8>) -> u64 {
    var next: u64 = 0
    unsafe { var (q: u64, b: u64) = _json_special(src, &out[4]) }
    if (((q - 1) & b) == 0 && q != 0) {
        var len: u64 = _json_first(q)
        unsafe { var size: ptr<u32> = ptr<u32>(out) }
        size[0] = u32(len)
        unsafe { out[4 + len] = 0 }
        unsafe { next = u64(&out[5 + len]) }
    }
    return next
}

// La fin de la bande : toutes les positions lues (m à end), le 'r' final, et au début sa longueur
@inline
// (un seul return : mis en ligne dans la boucle, voir _json_quick)
fn _json_tape_done(m: ptr<u32>, end: ptr<u32>, w: ptr<u64>, tape: ptr<u64>) -> u64 {
    var len: u64 = 9223372036854775808 + u64(JsonError.Structure)
    if (u64(m) == u64(end)) {
        w[0] = 8214565720323784704                   // 'r'
        len = ((u64(w) - u64(tape)) >> 3) + 1
        tape[0] = 8214565720323784704 | len
    }
    return len
}

// La bande du texte p[0..n], dont les n_marks positions sont dans doc.marks. far[pos] : le même texte
// pour ses 64 derniers octets, suivis d'espaces ; un élément qui commence là s'y lit. Rend la longueur
// de la bande, ou 2^63 plus l'erreur. Le chemin de chaque élément n'appelle rien : les chaînes longues
// ou échappées, les nombres qui ne sont pas de petits entiers et les erreurs sont dans des blocs @cold
@hot(p, m, w, out, depth, array, pos0)   // pos#tail, b#tail : une par copie de la boucle (b0 est p)
fn _json_tape(p: ptr<u8>, n: u64, n_marks: u64, doc: ptr<JsonDoc>, far: ptr<u8>) -> u64 {
    var open: [u64; 1024]          // par niveau ouvert : la place de son { ou [, plus 2^63 pour un tableau
    var counts: [u64; 1024]
    var tape: ptr<u64> = doc[0].tape
    var marks: ptr<u32> = doc[0].marks
    var text: ptr<u8> = doc[0].text
    var out: ptr<u8> = text
    var tag: u64 = 2449958197289549824 - u64(text)   // + out : 34 << 56 et la place de la chaîne
    var edge: u64 = select(n < 64, 0, n - 64)        // à partir de là, un élément se lit dans far
    var last: u64 = select(n < 64, 0, u64(p) + n - 64)
    var hop: u64 = u64(far) - u64(p)
    unsafe { var w: ptr<u64> = &tape[1] }                       // le mot suivant de la bande
    var m: ptr<u32> = marks                          // la position suivante
    var depth: u64 = 0
    var count: u64 = 0
    var array: u64 = 9223372036854775808            // 2^63 : le niveau ouvert est un tableau, ou le niveau 0
    unsafe { marks[n_marks] = u32(n) }                          // après le dernier élément : un espace
    unsafe { marks[n_marks + 1] = u32(n) }                      // m[3] lu en tête de la boucle principale
    unsafe { marks[n_marks + 2] = u32(n) }
    unsafe { marks[n_marks + 3] = u32(n) }
    // deux copies de la boucle : la principale (tail = 0) lit tout dans p, ses quatre positions
    // suivantes avant edge, sans autre test ; la fin (tail = 1, les 64 derniers octets) dans far
    comptime for tail in 0..2 {
        while (1) {
            comptime if (tail == 0) {                    // les quatre positions suivantes avant edge : tout se lit dans p
                if (u64(unsafe { m[3] }) >= edge) {
                    break
                }
            }
            var pos#tail: u64 = u64(m[0])
            unsafe { m = &m[1] }
            var b#tail: ptr<u8> = p                           // ici p (une copie, son registre), ou far à la fin
            if (array == 0) {                            // dans un objet : une clé et ses deux-points
                comptime if (tail == 1) {
                    if (pos#tail >= edge) {
                        b#tail = far
                    }
                }
                @cold
                if (unsafe { b#tail[pos#tail] } != '"') {
                    return 9223372036854775808 + u64(JsonError.Structure)
                }
                w[0] = u64(out) + tag                  // 34 << 56 | (out - text)
                unsafe { w = &w[1] }
                comptime if (tail == 0) {
                    unsafe { var key#tail: u64 = _json_short(&p[pos#tail + 1], out) }
                } else {
                    unsafe { var key#tail: u64 = _json_quick(&p[pos#tail + 1], out, last) }
                }
                @cold
                if (key#tail == 0) {
                    unsafe { key#tail = _json_put(&p[pos#tail + 1], out, last, hop) }
                    if (key#tail == 0) {
                        return 9223372036854775808 + u64(JsonError.BadString)
                    }
                }
                unsafe { out = ptr<u8>(key#tail) }
                pos#tail = u64(m[0])
                comptime if (tail == 1) {
                    if (pos#tail >= edge) {
                        b#tail = far
                    }
                }
                @cold
                if (unsafe { b#tail[pos#tail] } != ':') {
                    return 9223372036854775808 + u64(JsonError.Structure)
                }
                unsafe { pos#tail = u64(m[1]) }
                unsafe { m = &m[2] }
            }
            comptime if (tail == 1) {
                if (pos#tail >= edge) {
                    b#tail = far
                }
            }
            unsafe { var c#tail: u64 = u64(b#tail[pos#tail]) }
            if (c#tail == '"') {
                w[0] = u64(out) + tag                  // 34 << 56 | (out - text)
                unsafe { w = &w[1] }
                comptime if (tail == 0) {
                    unsafe { var then#tail: u64 = _json_short(&p[pos#tail + 1], out) }
                } else {
                    unsafe { var then#tail: u64 = _json_quick(&p[pos#tail + 1], out, last) }
                }
                @cold
                if (then#tail == 0) {
                    unsafe { then#tail = _json_put(&p[pos#tail + 1], out, last, hop) }
                    if (then#tail == 0) {
                        return 9223372036854775808 + u64(JsonError.BadString)
                    }
                }
                unsafe { out = ptr<u8>(then#tail) }
            } else if (c#tail - 48 <= 9 || c#tail == '-' || (c#tail < 48 && depth != 0)) {
                // dans un tableau ou un objet, simdjson lit comme un nombre tout ce qui est sous '0' (+1, .5, ,)
                // Ici, un entier de 1 à 18 chiffres sans zéro de tête ; le reste dans _json_number
                // peu de variables : le chemin des entiers n'a que les registres que laissent les @hot.
                // pos avance au premier chiffre, le signe se relit dans c
                comptime if (tail == 0) {
                    pos#tail += select(c#tail == '-', 1, 0)
                    var v#tail: u64 = 0
                    var i#tail: u64 = 0
                    unsafe { var d#tail: u64 = u64(b#tail[pos#tail]) - 48 }
                    while (d#tail <= 9) {
                        v#tail = v#tail * 10 + d#tail
                        i#tail += 1
                        unsafe { d#tail = u64(b#tail[pos#tail + i#tail]) - 48 }
                    }
                    w[0] = 7782220156096217088               // 'l'
                    unsafe { w[1] = select(c#tail == '-', 0 - v#tail, v#tail) }
                    // de 1 à 18 chiffres (i - 1 < 18 ; sans chiffre, i - 1 = 2^64 - 1) ; un zéro de tête
                    // seulement seul (0) : sinon (i - 1) << 5 dépasse 18
                    var span#tail: u64 = i#tail - 1
                    if (unsafe { b#tail[pos#tail] } == '0') {
                        span#tail = span#tail << 5
                    }
                    var ends#tail: u64 = 0                        // 0 : _json_number relit l'élément
                    if (span#tail < 18) {
                        unsafe { ends#tail = u64(_JSON_ENDS[b#tail[pos#tail + i#tail]]) }
                        if (unsafe { b#tail[pos#tail + i#tail] } == '.') {
                            unsafe { ends#tail = _json_short_real(&b#tail[pos#tail + i#tail], 19 - i#tail, v#tail, select(c#tail == '-', 1, 0), w) }
                        }
                    }
                } else {                                     // la fin du texte : tout dans _json_number
                    pos#tail += select(c#tail == '-', 1, 0)
                    var ends#tail: u64 = 0
                }
                @cold
                if (ends#tail == 0) {
                    pos#tail -= select(c#tail == '-', 1, 0)
                    unsafe { var bad#tail: u64 = _json_number(&b#tail[pos#tail], n - pos#tail, w) }
                    if (bad#tail != 0) {
                        return 9223372036854775807 + bad#tail
                    }
                }
                unsafe { w = &w[2] }
            } else if (c#tail == '{' || c#tail == '[') {
                var next#tail: u64 = u64(m[0])
                comptime if (tail == 1) {
                    if (next#tail >= edge) {
                        b#tail = far
                    }
                }
                var at#tail: u64 = (u64(w) - u64(tape)) >> 3
                if (u64(unsafe { b#tail[next#tail] }) == c#tail + 2) {
                    w[0] = (c#tail << 56) | (at#tail + 2)
                    unsafe { w[1] = ((c#tail + 2) << 56) | at#tail }
                    unsafe { w = &w[2] }
                    unsafe { m = &m[1] }
                } else {
                    open[depth] = at#tail | array
                    counts[depth] = count
                    depth += 1
                    @cold
                    if (depth >= 1024) {
                        return 9223372036854775808 + u64(JsonError.TooDeep)
                    }
                    unsafe { w = &w[1] }
                    count = 1
                    array = select(c#tail == '[', 9223372036854775808, 0)
                    continue
                }
            } else {
                unsafe { var atom#tail: u64 = _json_word(&b#tail[pos#tail]) }
                @cold
                if (atom#tail == 0) {
                    if (c#tail == 't' || c#tail == 'f' || c#tail == 'n') {
                        return 9223372036854775808 + u64(JsonError.BadWord)
                    }
                    return 9223372036854775808 + u64(JsonError.Structure)
                }
                w[0] = atom#tail << 56
                unsafe { w = &w[1] }
            }
            @cold
            if (depth == 0) {                            // un document fait d'une seule valeur
                unsafe { return _json_tape_done(m, &marks[n_marks], w, tape) }
            }
            while (1) {                                  // une virgule, ou la fin d'un ou de plusieurs niveaux
                pos#tail = u64(m[0])
                unsafe { m = &m[1] }
                var e#tail: ptr<u8> = p                       // la position peut passer edge, même dans la boucle principale
                if (pos#tail >= edge) {
                    e#tail = far
                }
                unsafe { c#tail = u64(e#tail[pos#tail]) }
                if (c#tail == ',') {
                    count += 1
                    break
                }
                @cold
                if (c#tail != select(array != 0, 93, 125)) {
                    return 9223372036854775808 + u64(JsonError.Structure)
                }
                depth -= 1
                var start#tail: u64 = open[depth]
                array = start#tail & 9223372036854775808
                start#tail = start#tail ^ array
                w[0] = (c#tail << 56) | start#tail
                unsafe { w = &w[1] }
                var after#tail: u64 = (u64(w) - u64(tape)) >> 3
                var head#tail: u64 = ((c#tail - 2) << 56) | after#tail   // en deux : moins de temporaires
                unsafe { tape[start#tail] = head#tail | (min(count, 16777215) << 32) }
                count = counts[depth]
                @cold
                if (depth == 0) {                        // la fin rendue ici : après une virgule, pas de
                    unsafe { return _json_tape_done(m, &marks[n_marks], w, tape) }   // second test de depth
                }
            }
        }
    }
    unsafe { return _json_tape_done(m, &marks[n_marks], w, tape) }
}

fn json_init(d: ptr<JsonDoc>) {
    d[0].room = 0
    d[0].len = 0
}

fn json_free(d: ptr<JsonDoc>, h: ptr<Heap>) {
    if (d[0].room != 0) {
        dealloc(u64, h, d[0].tape, d[0].room + 8)
        dealloc(u8, h, d[0].text, d[0].room * 2 + 320)
        dealloc(u32, h, d[0].marks, d[0].room + 16)
    }
    d[0].room = 0
    d[0].len = 0
}

/// place pour un texte de n octets au plus ; faux si le tas refuse
fn json_reserve(d: ptr<JsonDoc>, h: ptr<Heap>, n: u64) -> bool {
    if (n <= d[0].room) {
        return 1
    }
    json_free(d, h)
    var a: Option<ptr<u64>> = alloc(u64, h, n + 8)
    var b: Option<ptr<u8>> = alloc(u8, h, n * 2 + 320)
    var c: Option<ptr<u32>> = alloc(u32, h, n + 16)
    if (a.tag == Option.Some && b.tag == Option.Some && c.tag == Option.Some) {
        d[0].tape = a.Some
        d[0].text = b.Some
        d[0].marks = c.Some
        d[0].room = n
        return 1
    }
    if (a.tag == Option.Some) {
        dealloc(u64, h, a.Some, n + 8)
    }
    if (b.tag == Option.Some) {
        dealloc(u8, h, b.Some, n * 2 + 320)
    }
    if (c.tag == Option.Some) {
        dealloc(u32, h, c.Some, n + 16)
    }
    return 0
}

/// lit s, dont les positions sont faites (json_index dans d.marks) : écrit la bande et les chaînes
fn json_build(d: ptr<JsonDoc>, s: slice<u8>, n_marks: u64) -> Result<u64, JsonError> {
    var ending: [u8; 160]
    var kept: u64 = min(s.len, 64)
    fill(u8, &ending[0], 32, 160)
    copy_u8(&ending[0], &s.ptr[s.len - kept], kept)
    unsafe { var far: ptr<u8> = ptr<u8>(u64(&ending[0]) - (s.len - kept)) }
    var marks: ptr<u32> = d[0].marks
    var first: u8 = s[marks[0]]
    unsafe { var last: u8 = s[marks[n_marks - 1]] }
    if ((first == '{' && last != '}') || (first == '[' && last != ']')) {
        return Result.Err(JsonError.Structure)
    }
    var r: u64
    var digit: u64 = u64(first) - 48
    if ((digit <= 9 || first == '-') && (n_marks > 1 || s.len > 64)) {
        // un nombre à la racine se lit, comme dans simdjson, jusqu'à la position suivante : dans une
        // copie suivie d'espaces. Seul, rien ne le termine
        var end: u64 = s.len
        if (n_marks > 1) {
            unsafe { end = u64(marks[1]) }
        }
        var copied: ptr<u8> = &d[0].text[0]
        copy_u8(copied, s.ptr, end)
        unsafe { fill(u8, &copied[end], 32, 64) }
        r = _json_tape(copied, end + 64, n_marks, d, far)
    } else {
        r = _json_tape(s.ptr, s.len, n_marks, d, far)
    }
    if (r >= 9223372036854775808) {
        var e: JsonError = u8(r - 9223372036854775808)
        return Result.Err(e)
    }
    d[0].len = r
    return Result.Ok(r)
}

/// lit le texte s en entier : la bande dans d.tape, les chaînes dans d.text ; rend la longueur de la
/// bande, ou ce qui ne va pas. d se réutilise d'un texte à l'autre
fn json_parse(d: ptr<JsonDoc>, h: ptr<Heap>, s: slice<u8>) -> Result<u64, JsonError> {
    var ok: bool = json_reserve(d, h, s.len)
    if (!ok) {
        return Result.Err(JsonError.NoMemory)
    }
    var n: u64 = json_index(s, d[0].marks)?
    return tail json_build(d, s, n)
}

// --- JSON Lines : un document par ligne, lu par plusieurs threads ---------------------------------
// json_split_lines coupe le texte en parts aux fins de ligne, une par thread ; chaque thread lit les
// documents de la sienne avec json_next_line, dans son JsonDoc et son Heap (rien n'est partagé) :
//
//   fn work(p: ptr<u8>, from: u64, to: u64, d: ptr<JsonDoc>, h: ptr<Heap>, out: ptr<u64>) {
//       var it: JsonLines
//       json_lines_init(&it, slice(&p[from], to - from))
//       var r: Result<u64, JsonError> = json_next_line(&it, d, h)
//       while (r.tag == Result.Ok && r.Ok != 0) {
//           ...                                   // le document de la ligne r.Ok est dans d
//           r = json_next_line(&it, d, h)
//       }
//   }
//
//   var k: u64 = json_split_lines(s, 4, &cuts[0])            // cuts : k + 1 positions
//   scope {
//       for (var t: u64 = 0; t < k; t += 1) {
//           spawn(stack = 65536) work(s.ptr, cuts[t], cuts[t + 1], &docs[t], &heaps[t], &out[t])
//       }
//   }

struct JsonLines {
    at: ptr<u8>        // le texte pas encore lu
    left: u64          // ses octets
    line: u64          // la dernière ligne lue, comptée à partir de 1 dans la part
}

/// s en n parts au plus (n >= 1), de tailles proches, coupées juste après un '\n' : la part t va de
/// cuts[t] à cuts[t + 1] ; rend k, le nombre de parts (cuts reçoit k + 1 positions, de 0 à s.len).
/// Une ligne n'est jamais coupée ; une part n'est jamais vide (k = 0 si s est vide).
fn json_split_lines(s: slice<u8>, n: u64, cuts: ptr<u64>) -> u64 {
    var k: u64 = 0
    var from: u64 = 0
    cuts[0] = 0
    while (from < s.len) {
        var to: u64 = s.len
        if (k + 1 < n) {
            var aim: u64 = max((k + 1) * s.len / n, from)
            var rest: slice<u8> = slice(&s.ptr[aim], s.len - aim)
            var at: u64
            at = find(x in rest) x == '\n'
            to = min(aim + at + 1, s.len)
        }
        k += 1
        unsafe { cuts[k] = to }
        from = to
    }
    return k
}

/// it lira les lignes de s
fn json_lines_init(it: ptr<JsonLines>, s: slice<u8>) {
    it[0].at = s.ptr
    it[0].left = s.len
    it[0].line = 0
}

/// le document de la ligne suivante dans d (les lignes vides sont passées) : Ok(son numéro) ; Ok(0)
/// quand il n'y en a plus. Une erreur : it[0].line est sa ligne.
fn json_next_line(it: ptr<JsonLines>, d: ptr<JsonDoc>, h: ptr<Heap>) -> Result<u64, JsonError> {
    unsafe { var rest: slice<u8> = slice(it[0].at, it[0].left) }
    while (rest.len != 0) {
        var at: u64
        at = find(x in rest) x == '\n'
        var line: slice<u8> = slice(rest.ptr, at)
        var next: u64 = min(at + 1, rest.len)
        rest = slice(&rest.ptr[next], rest.len - next)
        it[0].at = rest.ptr
        it[0].left = rest.len
        it[0].line += 1
        if (at != 0) {
            var r: Result<u64, JsonError> = json_parse(d, h, line)
            if (r.tag != Result.Ok) {
                return Result.Err(r.Err)
            }
            return Result.Ok(it[0].line)
        }
    }
    return Result.Ok(0)
}

// --- lecture selon un schéma (#433) -----------------------------------------------------------
// Sans bande : un curseur avance sur les positions de l'étage 1 (UTF-8 et chaînes vérifiés partout)
// et lit les valeurs qu'on lui demande. json_object(T, ...) est fait à la compilation pour la struct
// T : chaque champ nomme une clé, dans l'ordre du document ; les autres clés sont sautées. Une valeur
// sautée n'est vérifiée que par ses crochets, comme dans l'interface On-Demand de simdjson.

/// une chaîne lue, sans ses échappements (dans d.text)
struct JsonStr {
    at: ptr<u8>
    len: u64
}

/// un curseur (json_open) ; err : 0, ou l'erreur plus 1
struct JsonCursor {
    p: ptr<u8>
    len: u64
    marks: ptr<u32>
    k: u64             // la position suivante
    edge: u64          // à partir de là, un élément se lit dans far
    near: u64          // les positions d'avant celle-ci se lisent dans le texte même
    far: ptr<u8>
    last: u64
    hop: u64
    out: ptr<u8>       // la suite de d.text, pour les chaînes
    after: u64         // 1 : une valeur vient d'être lue, une virgule ou une fin doit suivre
    err: u64
}

/// prépare la lecture de s par c : l'étage 1 ; le curseur est sur la première valeur
fn json_open(c: ptr<JsonCursor>, d: ptr<JsonDoc>, h: ptr<Heap>, s: slice<u8>) -> Result<u64, JsonError> {
    var ok: bool = json_reserve(d, h, s.len)
    if (!ok) {
        return Result.Err(JsonError.NoMemory)
    }
    var marks: ptr<u32> = d[0].marks
    var n: u64 = json_index(s, marks)?
    unsafe { marks[n] = u32(s.len) }                        // après la dernière : la fin, lue comme un espace
    var first: u8 = s[marks[0]]
    unsafe { var last: u8 = s[marks[n - 1]] }
    if ((first == '{' && last != '}') || (first == '[' && last != ']')) {
        return Result.Err(JsonError.Structure)
    }
    var ending: ptr<u8> = d[0].text              // 160 octets : les 64 derniers du texte, puis des espaces
    var kept: u64 = min(s.len, 64)
    fill(u8, ending, 32, 160)
    copy_u8(ending, &s.ptr[s.len - kept], kept)
    c[0].p = s.ptr
    c[0].len = s.len
    c[0].marks = marks
    c[0].k = 0
    c[0].edge = s.len - kept
    var near: u64 = n
    while (near != 0 && u64(unsafe { marks[near - 1] }) >= s.len - kept) {
        near -= 1
    }
    c[0].near = near
    unsafe { c[0].far = ptr<u8>(u64(ending) - (s.len - kept)) }
    c[0].last = select(s.len < 64, 0, u64(s.ptr) + s.len - 64)
    c[0].hop = u64(c[0].far) - u64(s.ptr)
    unsafe { c[0].out = &ending[160] }
    c[0].after = 0
    c[0].err = 0
    return Result.Ok(n)
}

/// l'erreur du curseur, s'il en a une
fn json_error(c: ptr<JsonCursor>) -> Result<u64, JsonError> {
    if (c[0].err == 0) {
        return Result.Ok(0)
    }
    var e: JsonError = u8(c[0].err - 1)
    return Result.Err(e)
}

// La première erreur reste ; rend faux
fn _json_fail(c: ptr<JsonCursor>, e: JsonError) -> bool {
    if (c[0].err == 0) {
        c[0].err = 1 + u64(e)
    }
    return 0
}

// Où se lit l'élément de la position pos
@inline
fn _json_from(c: ptr<JsonCursor>, pos: u64) -> ptr<u8> {
    var b: ptr<u8> = c[0].p
    if (pos >= c[0].edge) {
        b = c[0].far
    }
    return b
}

@inline
fn _json_head(c: ptr<JsonCursor>) -> u8 {
    unsafe { var pos: u64 = u64(c[0].marks[c[0].k]) }
    var b: ptr<u8> = _json_from(c, pos)
    unsafe { return b[pos] }
}

@comptime
fn _json_nest_of(c: u64) -> i64 {
    if (c == '{' || c == '[') {
        return 1
    }
    if (c == '}' || c == ']') {
        return -1
    }
    return 0
}

// ce qu'un signe change à la profondeur : +1 s'il ouvre, -1 s'il ferme
const _JSON_NEST: [i8; 256] = |i| _json_nest_of(i)

/// passe la valeur sous le curseur
fn json_skip(c: ptr<JsonCursor>) -> bool {
    var marks: ptr<u32> = c[0].marks
    var k: u64 = c[0].k
    var sign: u8 = _json_head(c)
    k += 1
    if (sign == '{' || sign == '[') {
        var depth: u64 = 1
        var p: ptr<u8> = c[0].p
        var near: u64 = c[0].near
        while (k < near) {                       // le texte même : une table, pas de branche par signe
            unsafe { var d: i64 = i64(_JSON_NEST[p[marks[k]]]) }
            k += 1
            depth += u64(d)                      // +1, -1 ou 0 (modulo 2^64)
            if (depth == 0) {
                break
            }
        }
        while (depth != 0) {                     // la fin du texte, dans sa copie
            unsafe { var pos: u64 = u64(marks[k]) }
            if (pos >= c[0].len) {
                return _json_fail(c, JsonError.Structure)
            }
            var b: ptr<u8> = _json_from(c, pos)
            unsafe { var e: i64 = i64(_JSON_NEST[b[pos]]) }
            k += 1
            depth += u64(e)
        }
    } else if (sign == '}' || sign == ']' || sign == ',' || sign == ':') {
        return _json_fail(c, JsonError.Structure)
    }
    c[0].k = k
    c[0].after = 1
    return 1
}

// La clé en p[pos] (son guillemet) est-elle name ? Écrite sans échappement
@inline
fn _json_key_is(c: ptr<JsonCursor>, pos: u64, name: slice<u8>) -> bool {
    var b: ptr<u8> = _json_from(c, pos)
    unsafe { var q: ptr<u8> = &b[pos + 1] }
    var i: u64 = 0
    while (i < name.len) {
        if (unsafe { q[i] } != name[i]) {
            return 0
        }
        i += 1
    }
    unsafe { var end: bool = q[i] == '"' }
    return end
}

/// dans un objet : passe les clés jusqu'à name, le curseur sur sa valeur ; faux si l'objet finit avant
/// (le curseur reste sur sa fin)
fn json_find(c: ptr<JsonCursor>, name: slice<u8>) -> bool {
    var marks: ptr<u32> = c[0].marks
    var k: u64 = c[0].k
    var after: u64 = c[0].after
    while (1) {
        unsafe { var pos: u64 = u64(marks[k]) }
        var b: ptr<u8> = _json_from(c, pos)
        unsafe { var sign: u8 = b[pos] }
        if (sign == '}') {
            c[0].k = k
            c[0].after = after
            return 0
        }
        if (after != 0) {
            if (sign != ',') {
                return _json_fail(c, JsonError.Structure)
            }
            k += 1
            unsafe { pos = u64(marks[k]) }
            b = _json_from(c, pos)
            unsafe { sign = b[pos] }
        }
        if (sign != '"') {
            return _json_fail(c, JsonError.Structure)
        }
        var same: bool = _json_key_is(c, pos, name)
        unsafe { pos = u64(marks[k + 1]) }
        b = _json_from(c, pos)
        if (unsafe { b[pos] } != ':') {
            return _json_fail(c, JsonError.Structure)
        }
        k += 2
        if (same) {
            c[0].k = k
            c[0].after = 0
            return 1
        }
        unsafe { pos = u64(marks[k]) }
        b = _json_from(c, pos)
        unsafe { sign = b[pos] }
        if (sign == '{' || sign == '[') {
            c[0].k = k
            var skipped: bool = json_skip(c)
            if (!skipped) {
                return 0
            }
            k = c[0].k
        } else {                                 // une valeur simple : sa seule position
            if (sign == '}' || sign == ']' || sign == ',' || sign == ':') {
                return _json_fail(c, JsonError.Structure)
            }
            k += 1
        }
        after = 1
    }
    return 0
}

/// entre dans l'objet sous le curseur
fn json_enter(c: ptr<JsonCursor>) -> bool {
    if (_json_head(c) != '{') {
        return _json_fail(c, JsonError.Schema)
    }
    c[0].k += 1
    c[0].after = 0
    return 1
}

/// passe le reste de l'objet, sa fin comprise
fn json_leave(c: ptr<JsonCursor>) -> bool {
    var none: slice<u8> = "\""                     // aucune clé ne s'écrit ainsi sans échappement
    var found: bool = json_find(c, none)
    if (c[0].err != 0) {
        return 0
    }
    c[0].k += 1
    c[0].after = 1
    return 1
}

/// entre dans le tableau sous le curseur ; json_next avant chaque élément
fn json_array(c: ptr<JsonCursor>) -> bool {
    if (_json_head(c) != '[') {
        return _json_fail(c, JsonError.Schema)
    }
    c[0].k += 1
    c[0].after = 0
    return 1
}

/// le curseur sur l'élément suivant du tableau ; faux à sa fin (passée) ou après une erreur
fn json_next(c: ptr<JsonCursor>) -> bool {
    if (c[0].err != 0) {
        return 0
    }
    var sign: u8 = _json_head(c)
    if (sign == ']') {
        c[0].k += 1
        c[0].after = 1
        return 0
    }
    if (c[0].after != 0) {
        if (sign != ',') {
            return _json_fail(c, JsonError.Structure)
        }
        c[0].k += 1
        c[0].after = 0
    }
    return 1
}

// Le nombre, le mot ou la chaîne sous le curseur : son genre ('l', 'u', 'd', 't', 'f', 'n', '"'), sa
// valeur dans slot ; 0 après une erreur. Une chaîne n'est pas lue
fn _json_scalar(c: ptr<JsonCursor>, slot: ptr<u64>) -> u64 {
    unsafe { var pos: u64 = u64(c[0].marks[c[0].k]) }
    var b: ptr<u8> = _json_from(c, pos)
    unsafe { var sign: u64 = u64(b[pos]) }
    var kind: u64 = sign
    if (sign - 48 <= 9 || sign == '-') {
        unsafe { var bad: u64 = _json_number(&b[pos], c[0].len + 64 - pos, slot) }
        if (bad != 0) {
            var e: JsonError = u8(bad - 1)
            return u64(_json_fail(c, e))
        }
        kind = slot[0] >> 56
    } else if (sign == 't' || sign == 'f' || sign == 'n') {
        unsafe { kind = _json_word(&b[pos]) }
        if (kind == 0) {
            return u64(_json_fail(c, JsonError.BadWord))
        }
    } else if (sign != '"') {
        return u64(_json_fail(c, JsonError.Schema))
    }
    if (kind != '"') {
        c[0].k += 1
        c[0].after = 1
    }
    return kind
}

/// un entier positif
fn json_u64(c: ptr<JsonCursor>) -> u64 {
    var slot: [u64; 2]
    var kind: u64 = _json_scalar(c, &slot[0])
    if (kind == 'u' || (kind == 'l' && i64(slot[1]) >= 0)) {
        return slot[1]
    }
    var failed: bool = _json_fail(c, JsonError.Schema)
    return 0
}

/// un entier positif, ou null
fn json_u64_or_null(c: ptr<JsonCursor>) -> Option<u64> {
    var slot: [u64; 2]
    var kind: u64 = _json_scalar(c, &slot[0])
    if (kind == 'n') {
        return Option.None
    }
    if (kind == 'u' || (kind == 'l' && i64(slot[1]) >= 0)) {
        return Option.Some(slot[1])
    }
    var failed: bool = _json_fail(c, JsonError.Schema)
    return Option.None
}

/// un entier
fn json_i64(c: ptr<JsonCursor>) -> i64 {
    var slot: [u64; 2]
    var kind: u64 = _json_scalar(c, &slot[0])
    if (kind == 'l') {
        return i64(slot[1])
    }
    var failed: bool = _json_fail(c, JsonError.Schema)
    return 0
}

/// un nombre
fn json_f64(c: ptr<JsonCursor>) -> f64 {
    var slot: [u64; 2]
    var kind: u64 = _json_scalar(c, &slot[0])
    if (kind == 'd') {
        return _float_of_bits(slot[1])
    }
    if (kind == 'l') {
        return f64(i64(slot[1]))
    }
    if (kind == 'u') {
        return f64(slot[1])
    }
    var failed: bool = _json_fail(c, JsonError.Schema)
    return 0.0
}

/// true ou false
fn json_bool(c: ptr<JsonCursor>) -> bool {
    var slot: [u64; 2]
    var kind: u64 = _json_scalar(c, &slot[0])
    if (kind == 't') {
        return 1
    }
    if (kind != 'f') {
        var failed: bool = _json_fail(c, JsonError.Schema)
    }
    return 0
}

/// une chaîne
fn json_text(c: ptr<JsonCursor>) -> JsonStr {
    var r: JsonStr
    r.at = c[0].out
    r.len = 0
    unsafe { var pos: u64 = u64(c[0].marks[c[0].k]) }
    var b: ptr<u8> = _json_from(c, pos)
    if (unsafe { b[pos] } != '"') {
        var failed: bool = _json_fail(c, JsonError.Schema)
        return r
    }
    unsafe { var src: ptr<u8> = &c[0].p[pos + 1] }
    var out: ptr<u8> = c[0].out
    var then: u64 = _json_quick(src, out, c[0].last)
    if (then == 0) {
        then = _json_put(src, out, c[0].last, c[0].hop)
        if (then == 0) {
            var bad: bool = _json_fail(c, JsonError.BadString)
            return r
        }
    }
    unsafe { var size: ptr<u32> = ptr<u32>(out) }
    unsafe { r.at = &out[4] }
    r.len = u64(size[0])
    unsafe { c[0].out = ptr<u8>(then) }
    c[0].k += 1
    c[0].after = 1
    return r
}

/// l'objet sous le curseur, dans out : chaque champ de T nomme une clé, dans l'ordre du document ; les
/// autres clés sont passées. Un champ est un u64, un i64, un f64, un bool, une JsonStr, un Option<u64>
/// (null : None) ou une struct, un objet lu de même. Faux si le document ne suit pas le schéma
fn json_object(comptime T: type, c: ptr<JsonCursor>, out: ptr<T>) -> bool {
    var entered: bool = json_enter(c)
    if (!entered) {
        return 0
    }
    comptime for f in fields(T) {
        var found#f: bool = json_find(c, name_of(f))
        if (found#f == 0) {
            return _json_fail(c, JsonError.Schema)
        }
        comptime if (type_of(f) == u64) {
            field(out, f) = json_u64(c)
        } else if (type_of(f) == i64) {
            field(out, f) = json_i64(c)
        } else if (type_of(f) == f64) {
            field(out, f) = json_f64(c)
        } else if (type_of(f) == bool) {
            field(out, f) = json_bool(c)
        } else if (type_of(f) == JsonStr) {
            field(out, f) = json_text(c)
        } else if (type_of(f) == Option<u64>) {
            field(out, f) = json_u64_or_null(c)
        } else {
            var inner#f: bool = json_object(type_of(f), c, &field(out, f))
        }
        if (c[0].err != 0) {
            return 0
        }
    }
    return json_leave(c)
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
            unsafe { out[n] = u32(i) }
            n += 1
            ready = 1
        } else if (c == 32 || c == 9 || c == 10 || c == 13) {
            ready = 1
        } else {
            if (ready) {
                unsafe { out[n] = u32(i) }
                n += 1
            }
            inside = quote
            ready = 0
        }
        i += 1
    }
    if (control) {
        return Result.Err(JsonError.ControlCharacter)
    }
    var good: bool = _json_naive_utf8(s)
    if (!good && inside) {
        var kept: u64 = _json_whole(s)
        good = _json_naive_utf8(slice(s.ptr, kept))
    }
    if (!good) {
        return Result.Err(JsonError.InvalidUtf8)
    }
    if (inside) {
        return Result.Err(JsonError.UnclosedString)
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
        unsafe { var same: bool = _json_same(slice(&text[0], i)) }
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

// --- tests de l'étage 2 ---------------------------------------------------------------------------

// Des morceaux de JSON : les 6 signes, 30 bonnes valeurs, puis 14 mauvaises
const _JSON_PIECES: [u8; 504] = [123, 125, 91, 93, 44, 58, 34, 97, 34, 34, 92, 110, 34, 34, 92, 117, 48, 48, 101, 57,
    34, 34, 92, 117, 100, 56, 51, 100, 92, 117, 100, 101, 48, 48, 34, 48, 45, 48, 49, 46,
    53, 45, 49, 50, 101, 45, 51, 49, 56, 52, 52, 54, 55, 52, 52, 48, 55, 51, 55, 48,
    57, 53, 53, 49, 54, 49, 53, 45, 57, 50, 50, 51, 51, 55, 50, 48, 51, 54, 56, 53,
    52, 55, 55, 53, 56, 48, 56, 116, 114, 117, 101, 102, 97, 108, 115, 101, 110, 117, 108, 108,
    34, 195, 169, 226, 130, 172, 34, 49, 69, 43, 50, 48, 46, 49, 101, 49, 34, 97, 98, 99,
    100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117, 118, 119,
    120, 121, 122, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 65, 66, 67, 68, 69, 70, 71,
    72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 34,
    49, 101, 45, 52, 48, 48, 50, 46, 50, 50, 53, 48, 55, 51, 56, 53, 56, 53, 48, 55,
    50, 48, 49, 49, 101, 45, 51, 48, 56, 57, 48, 48, 55, 49, 57, 57, 50, 53, 52, 55,
    52, 48, 57, 57, 51, 34, 116, 97, 98, 92, 116, 104, 101, 114, 101, 32, 92, 34, 113, 117,
    111, 116, 101, 100, 92, 34, 32, 97, 110, 100, 32, 92, 92, 32, 115, 108, 97, 115, 104, 32,
    92, 47, 32, 101, 110, 100, 34, 123, 34, 107, 34, 58, 91, 49, 44, 50, 44, 123, 34, 122,
    34, 58, 110, 117, 108, 108, 125, 93, 125, 51, 46, 49, 52, 49, 53, 57, 50, 54, 53, 51,
    53, 56, 57, 55, 57, 51, 50, 51, 56, 52, 54, 50, 54, 52, 51, 51, 56, 51, 50, 55,
    57, 45, 49, 46, 55, 57, 55, 54, 57, 51, 49, 51, 52, 56, 54, 50, 51, 49, 53, 55,
    101, 51, 48, 56, 34, 92, 117, 48, 48, 48, 48, 92, 117, 48, 48, 49, 102, 92, 117, 50,
    48, 97, 99, 34, 123, 125, 91, 93, 123, 34, 97, 34, 32, 58, 32, 34, 98, 34, 44, 32,
    34, 99, 34, 58, 91, 32, 93, 125, 52, 50, 57, 52, 57, 54, 55, 50, 57, 54, 45, 49,
    34, 92, 117, 100, 56, 51, 100, 34, 34, 92, 120, 34, 49, 101, 52, 48, 48, 49, 56, 52,
    52, 54, 55, 52, 52, 48, 55, 51, 55, 48, 57, 53, 53, 49, 54, 49, 54, 45, 57, 50,
    50, 51, 51, 55, 50, 48, 51, 54, 56, 53, 52, 55, 55, 53, 56, 48, 57, 48, 49, 49,
    46, 45, 46, 53, 116, 114, 117, 110, 117, 108, 108, 108, 32, 10, 49, 50, 51, 52, 53, 54,
    55, 56, 57, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 48, 49, 50, 51, 52, 53, 54,
    55, 56, 57, 48]
const _JSON_STARTS: [u16; 51] = [0, 1, 2, 3, 4, 5, 6, 9, 13, 21, 35, 36, 38, 41, 47, 67, 87, 91, 96, 100,
    107, 111, 116, 180, 186, 209, 225, 267, 289, 321, 344, 364, 366, 368, 388, 398, 400, 408, 412, 417,
    437, 457, 459, 461, 462, 464, 467, 472, 473, 474, 504]

@inline
fn _json_next(x: u64) -> u64 {
    return x * 6364136223846793005 + 1442695040888963407
}

// Un document au hasard dans text : sa longueur, et l'état du hasard. Le banc contre simdjson fait la
// même suite (jb/rnd.h)
fn _json_random(text: ptr<u8>, x0: u64) -> (u64, u64) {
    var x: u64 = _json_next(x0)
    var count: u64 = x >> 58
    var list: u64 = (x >> 40) & 3
    var all: u64 = 50
    var good: u64 = 30
    var others: u64 = 44
    var n: u64 = 0
    if (list != 0) {
        text[0] = '['
        n = 1
    }
    var j: u64 = 0
    while (j < count) {
        x = _json_next(x)
        var q: u64 = x >> 33
        var at: u64 = q % all
        if (list != 0) {
            if (((x >> 30) & 7) != 0) {
                at = 6 + q % good
            } else {
                at = 6 + q % others
            }
            if (j != 0) {
                unsafe { text[n] = ',' }
                n += 1
            }
        }
        var k: u64 = u64(_JSON_STARTS[at])
        var stop: u64 = u64(_JSON_STARTS[at + 1])
        while (k < stop) {
            unsafe { text[n] = _JSON_PIECES[k] }
            n += 1
            k += 1
        }
        j += 1
    }
    if (list != 0) {
        unsafe { text[n] = ']' }
        n += 1
    }
    x = _json_next(x)
    if ((x >> 62) == 0 && n != 0) {
        var spot: u64 = x >> 20
        spot = spot % n
        unsafe { text[spot] = u8(x >> 8) }
    }
    return (n, x)
}

@inline
fn _json_fold(h: u64, w: u64) -> u64 {
    return (h ^ w) * 1099511628211
}

// La bande et les chaînes de d, ou l'erreur, en un nombre
fn _json_sum(d: ptr<JsonDoc>, r: Result<u64, JsonError>) -> u64 {
    if (r.tag != Result.Ok) {
        return 100 + u64(r.Err)
    }
    var tape: ptr<u64> = d[0].tape
    var text: ptr<u8> = d[0].text
    var h: u64 = 14695981039346656037
    var n: u64 = r.Ok
    var i: u64 = 0
    while (i < n) {
        unsafe { var w: u64 = tape[i] }
        var k: u64 = w >> 56
        h = _json_fold(h, w)
        if (k == 'l' || k == 'u' || k == 'd') {
            i += 1
            unsafe { h = _json_fold(h, tape[i]) }
        } else if (k == '"') {
            var off: u64 = w & 72057594037927935
            unsafe { var size: ptr<u32> = ptr<u32>(&text[off]) }
            var b: u64 = 0
            var len: u64 = u64(size[0])
            while (b < len) {
                unsafe { h = _json_fold(h, u64(text[off + 4 + b])) }
                b += 1
            }
        }
        i += 1
    }
    return h
}

// La somme de count documents au hasard
fn _json_random_sum(seed: u64, count: u64) -> u64 {
    var text: [u8; 4096]
    var h: Heap
    var ok: bool = heap_init(&h, 1 << 26)
    var d: JsonDoc
    json_init(&d)
    var x: u64 = seed
    var total: u64 = 0
    var k: u64 = 0
    while (k < count) {
        var (n: u64, y: u64) = _json_random(&text[0], x)
        x = y
        unsafe { var r: Result<u64, JsonError> = json_parse(&d, &h, slice(&text[0], n)) }
        var one: u64 = _json_sum(&d, r)
        total = _json_fold(total, one)
        k += 1
    }
    json_free(&d, &h)
    return total
}

// Le mot k de la bande de s, ou l'erreur (100 + son numéro)
fn _json_word_of(s: slice<u8>, k: u64) -> u64 {
    var h: Heap
    var ok: bool = heap_init(&h, 1 << 24)
    var d: JsonDoc
    json_init(&d)
    var r: Result<u64, JsonError> = json_parse(&d, &h, s)
    var w: u64 = 0
    if (r.tag == Result.Ok) {
        unsafe { w = d.tape[k] }
    } else {
        w = 100 + u64(r.Err)
    }
    json_free(&d, &h)
    return w
}

test "la bande d'un petit texte" {
    var s: slice<u8> = "{\"a\":[1,-2.5,\"x\\n\",true,null]}"
    var w: u64 = _json_word_of(s, 0)
    assert(w == (114 << 56) | 14)
    w = _json_word_of(s, 1)
    assert(w == (123 << 56) | (1 << 32) | 13)
    w = _json_word_of(s, 2)
    assert(w == 34 << 56)
    w = _json_word_of(s, 3)
    assert(w == (91 << 56) | (5 << 32) | 12)
    w = _json_word_of(s, 4)
    assert(w == 108 << 56)
    w = _json_word_of(s, 5)
    assert(w == 1)
    w = _json_word_of(s, 7)
    assert(w == 13836183955189006336)            // -2.5
    w = _json_word_of(s, 8)
    assert(w == (34 << 56) | 6)
    w = _json_word_of(s, 9)
    assert(w == 116 << 56)
    w = _json_word_of(s, 11)
    assert(w == (93 << 56) | 3)
    w = _json_word_of(s, 12)
    assert(w == (125 << 56) | 1)
    w = _json_word_of(s, 13)
    assert(w == 114 << 56)
}

// La chaîne du mot k de la bande de s a-t-elle les n octets de want ?
fn _json_text_is(s: slice<u8>, k: u64, want: ptr<u8>, n: u64) -> bool {
    var h: Heap
    var ok: bool = heap_init(&h, 1 << 24)
    var d: JsonDoc
    json_init(&d)
    var r: Result<u64, JsonError> = json_parse(&d, &h, s)
    var same: bool = r.tag == Result.Ok
    if (same) {
        unsafe { var at: u64 = d.tape[k] & 4294967295 }
        unsafe { var size: ptr<u32> = ptr<u32>(u64(d.text) + at) }
        same = u64(size[0]) == n
        var i: u64 = 0
        while (same && i < n) {
            unsafe { same = d.text[at + 4 + i] == want[i] }
            i += 1
        }
    }
    json_free(&d, &h)
    return same
}

const _JSON_RUN: [u8; 7] = [195, 169, 10, 227, 128, 144, 92]          // é \n 【 \\
const _JSON_PAIR: [u8; 7] = [195, 169, 240, 159, 152, 128, 65]        // é, une paire, A

test "des échappements à la suite" {
    assert(_json_text_is("[\"\\u00e9\\n\\u3010\\\\\"]", 2, _JSON_RUN, 7))
    assert(_json_text_is("[\"\\u00e9\\ud83d\\ude00\\u0041\"]", 2, _JSON_PAIR, 7))
    var w: u64 = _json_word_of("[\"\\u00e9\\q\"]", 0)               // refusé après un bon
    assert(w == 106)
    w = _json_word_of("[\"\\u00e9\\u12G4\"]", 0)
    assert(w == 106)
    // quarante é au bout d'un long texte : les derniers se lisent dans la copie, après last
    var text: [u8; 300]
    var e: [u8; 80]
    text[0] = '['
    text[1] = '"'
    var i: u64 = 0
    while (i < 40) {
        text[2 + 6 * i] = 92
        text[3 + 6 * i] = 'u'
        text[4 + 6 * i] = '0'
        text[5 + 6 * i] = '0'
        text[6 + 6 * i] = 'e'
        text[7 + 6 * i] = '9'
        e[2 * i] = 195
        e[2 * i + 1] = 169
        i += 1
    }
    text[242] = '"'
    text[243] = ']'
    assert(_json_text_is(slice(&text[0], 244), 2, &e[0], 80))
}

const _JSON_RUN12: [u8; 36] = [227, 129, 130, 227, 130, 162, 228, 184, 128, 239, 191, 189, 225, 128, 128, 236, 191, 191, 238, 128, 128, 234, 175, 141, 227, 129, 130, 227, 130, 162, 228, 184, 128, 226, 130, 172]
const _JSON_RUNPAIR: [u8; 19] = [227, 129, 130, 227, 129, 130, 227, 129, 130, 227, 129, 130, 240, 159, 152, 128, 227, 129, 130]
const _JSON_RUNSHORT: [u8; 18] = [227, 129, 130, 227, 129, 130, 195, 169, 227, 129, 130, 227, 129, 130, 227, 129, 130, 65]
const _JSON_RUN0800: [u8; 18] = [227, 129, 130, 224, 160, 128, 227, 129, 130, 227, 129, 130, 227, 129, 130, 227, 129, 130]
const _JSON_RUNNL: [u8; 18] = [227, 129, 130, 227, 129, 130, 227, 129, 130, 227, 129, 130, 10, 97, 98, 227, 129, 130]

test "cinq \\uXXXX et plus d'un coup, et ce qui les arrête" {
    assert(_json_text_is("[\"\\u3042\\u30A2\\u4e00\\uFFFD\\u1000\\uCFFF\\uE000\\uABCD\\u3042\\u30a2\\u4E00\\u20AC\"]", 2, _JSON_RUN12, 36))
    assert(_json_text_is("[\"\\u3042\\u3042\\u3042\\u3042\\ud83d\\ude00\\u3042\"]", 2, _JSON_RUNPAIR, 19))
    assert(_json_text_is("[\"\\u3042\\u3042\\u00e9\\u3042\\u3042\\u3042\\u0041\"]", 2, _JSON_RUNSHORT, 18))
    assert(_json_text_is("[\"\\u3042\\u0800\\u3042\\u3042\\u3042\\u3042\"]", 2, _JSON_RUN0800, 18))
    assert(_json_text_is("[\"\\u3042\\u3042\\u3042\\u3042\\nab\\u3042\"]", 2, _JSON_RUNNL, 18))
    var w: u64 = _json_word_of("[\"\\u3042\\u3042\\u3042\\u30G2\\u3042\"]", 0)
    assert(w == 106)
    w = _json_word_of("[\"\\u3042\\u3042\\u3042\\u3042\\udc00\\u3042\"]", 0)
    assert(w == 106)
    // cinquante あ au bout d'un long texte : les derniers se lisent dans la copie, après last
    var text: [u8; 320]
    var e: [u8; 150]
    text[0] = '['
    text[1] = '"'
    var i: u64 = 0
    while (i < 50) {
        text[2 + 6 * i] = 92
        text[3 + 6 * i] = 'u'
        text[4 + 6 * i] = '3'
        text[5 + 6 * i] = '0'
        text[6 + 6 * i] = '4'
        text[7 + 6 * i] = '2'
        e[3 * i] = 227
        e[3 * i + 1] = 129
        e[3 * i + 2] = 130
        i += 1
    }
    text[302] = '"'
    text[303] = ']'
    assert(_json_text_is(slice(&text[0], 304), 2, &e[0], 150))
}

test "les erreurs de l'étage 2" {
    var w: u64 = _json_word_of("[1,]", 0)
    assert(w == 104)
    w = _json_word_of("{\"a\" 1}", 0)
    assert(w == 104)
    w = _json_word_of("[1] 2", 0)
    assert(w == 104)
    w = _json_word_of("[\"\\q\"]", 0)
    assert(w == 106)
    w = _json_word_of("[\"\\ud800\"]", 0)
    assert(w == 106)
    w = _json_word_of("[01]", 0)
    assert(w == 107)
    w = _json_word_of("[+1]", 0)
    assert(w == 107)
    w = _json_word_of("1e400", 0)
    assert(w == 107)
    w = _json_word_of("18446744073709551616", 0)
    assert(w == 108)
    w = _json_word_of("-9223372036854775809", 0)
    assert(w == 108)
    w = _json_word_of("[tru]", 0)
    assert(w == 109)
    w = _json_word_of("-0", 1)
    assert(w == 108 << 56)
    w = _json_word_of("18446744073709551615", 1)
    assert(w == 117 << 56)
}

test "les entiers du chemin court : signe, zéro de tête, 18 et 19 chiffres" {
    // [ v ] : 'r', '[', 'l', la valeur, ']'
    var w: u64 = _json_word_of("[0]", 3)
    assert(w == 0)
    w = _json_word_of("[-7]", 3)
    assert(w == 0 - 7)
    w = _json_word_of("[123456789012345678]", 3)
    assert(w == 123456789012345678)
    w = _json_word_of("[-123456789012345678]", 3)
    assert(w == 0 - 123456789012345678)
    w = _json_word_of("[1234567890123456789]", 3)
    assert(w == 1234567890123456789)
    w = _json_word_of("{\"a\":-0}", 4)
    assert(w == 0)
    w = _json_word_of("[0,10,-0,9]", 9)
    assert(w == 9)
    w = _json_word_of("[-]", 0)
    assert(w == 107)
    w = _json_word_of("[-01]", 0)
    assert(w == 107)
    w = _json_word_of("[00]", 0)
    assert(w == 107)
    w = _json_word_of("[1a]", 0)
    assert(w == 107)
}

test "comme simdjson, sur des documents au hasard" {
    var sum: u64 = _json_random_sum(1, 2000)
    assert(sum == 14376617735923705846)
}

// Un tableau de réels séparés par une virgule : chacun dans la bande, bit pour bit comme float_parse
fn _json_reals_agree(s: slice<u8>) -> bool {
    var h: Heap
    var made: bool = heap_init(&h, 1 << 24)
    var d: JsonDoc
    json_init(&d)
    var r: Result<u64, JsonError> = json_parse(&d, &h, s)
    var same: bool = r.tag == Result.Ok
    var k: u64 = 2                                   // 'r', '[', puis deux mots par réel
    var at: u64 = 1
    while (same && at < s.len) {
        var (x: f64, got: u64) = float_parse(slice(&s.ptr[at], s.len - at))
        unsafe { var kind: u64 = d.tape[k] >> 56 }
        var bits: u64 = _float_to_bits(x)
        unsafe { var value: u64 = d.tape[k + 1] }
        if (got == 0 || kind != 'd' || value != bits) {
            same = r.tag != Result.Ok
        }
        k += 2
        at += got + 1
    }
    json_free(&d, &h)
    return same
}

test "les réels du chemin court de la bande, et ceux à ses bords" {
    // 7, 8 et 12 chiffres après le point ; 16 chiffres sous 2^53, puis 2^53 ; 17 et 19 chiffres
    // (l'arrondi exact) ; 20 chiffres et les exposants (_json_number)
    assert(_json_reals_agree("[0.5,-0.0,1.0,0.1234567,0.12345678,0.696468466152,123.456]"))
    assert(_json_reals_agree("[900719925474099.1,900719925474099.2,-900719925474099.3]"))
    assert(_json_reals_agree("[-65.613616999999977,0.30000000000000004,123456789012345678.9]"))
    assert(_json_reals_agree("[0.1234567890123456789,-1.7976931348623157,9.999999999999999]"))
    assert(_json_reals_agree("[1234567890123456789.5,0.12345678901234567891,2.5e3,-1.5E-7,0.0e0]"))
}

test "JSON Lines : les parts coupées aux fins de ligne" {
    var cuts: [u64; 9]
    var s: slice<u8> = "[1]\n[22]\n[333]\n[4444]\n"              // 4, 5, 6 et 7 octets
    var k: u64 = json_split_lines(s, 2, &cuts[0])
    assert(k == 2)
    assert(cuts[0] == 0)
    assert(cuts[1] == 15)
    assert(cuts[2] == 22)
    k = json_split_lines(s, 8, &cuts[0])                         // plus de parts que de lignes
    assert(k == 4)
    assert(cuts[1] == 4)
    assert(cuts[2] == 9)
    assert(cuts[3] == 15)
    assert(cuts[4] == 22)
    k = json_split_lines(s, 1, &cuts[0])
    assert(k == 1)
    assert(cuts[1] == 22)
    var last: slice<u8> = "[1]\n[2]"                             // sans '\n' au bout
    k = json_split_lines(last, 2, &cuts[0])
    assert(k == 2)
    assert(cuts[1] == 4)
    assert(cuts[2] == 7)
    var none: slice<u8> = ""
    k = json_split_lines(none, 4, &cuts[0])
    assert(k == 0)
    assert(cuts[0] == 0)
}

test "JSON Lines : les documents l'un après l'autre, les lignes vides passées, l'erreur et sa ligne" {
    var h: Heap
    var made: bool = heap_init(&h, 1 << 24)
    var d: JsonDoc
    json_init(&d)
    var it: JsonLines
    json_lines_init(&it, "[1,2]\n\n{\"a\":3}\r\n[x]\n[4]")
    var r: Result<u64, JsonError> = json_next_line(&it, &d, &h)
    assert(r.tag == Result.Ok)
    assert(r.Ok == 1)
    var one: u64 = d.tape[3]
    var two: u64 = d.tape[5]
    assert(one == 1)
    assert(two == 2)
    r = json_next_line(&it, &d, &h)
    assert(r.tag == Result.Ok)
    assert(r.Ok == 3)
    r = json_next_line(&it, &d, &h)
    assert(r.tag == Result.Err)
    assert(it.line == 4)
    r = json_next_line(&it, &d, &h)
    assert(r.tag == Result.Ok)
    assert(r.Ok == 5)
    r = json_next_line(&it, &d, &h)
    assert(r.tag == Result.Ok)
    assert(r.Ok == 0)
    json_free(&d, &h)
}

// --- tests de la lecture selon un schéma ----------------------------------------------------------

struct _JsonUser {
    id: u64
    screen_name: JsonStr
}

struct _JsonTweet {
    id: u64
    text: JsonStr
    in_reply_to_status_id: Option<u64>
    user: _JsonUser
    score: f64
    ok: bool
}

// Les tweets du tableau "statuses" de s : une somme de ce qui est lu, ou l'erreur (100 + son numéro)
fn _json_tweets(s: slice<u8>) -> u64 {
    var h: Heap
    var made: bool = heap_init(&h, 1 << 24)
    var d: JsonDoc
    json_init(&d)
    var c: JsonCursor
    var r: Result<u64, JsonError> = json_open(&c, &d, &h, s)
    var sum: u64 = 0
    if (r.tag == Result.Ok) {
        var a: bool = json_enter(&c)
        var b: bool = json_find(&c, "statuses")
        if (!b) {
            var e: bool = _json_fail(&c, JsonError.Schema)
        }
        var g: bool = json_array(&c)
        while (json_next(&c)) {
            var t: _JsonTweet
            var read: bool = json_object(_JsonTweet, &c, &t)
            if (read) {
                sum = sum * 31 + t.id * 1000 + t.user.id * 100 + t.text.len * 10 + t.user.screen_name.len
                sum = sum * 31 + u64(t.text.at[0]) + u64(t.score * 4.0) + u64(t.ok)
                if (t.in_reply_to_status_id.tag == Option.Some) {
                    sum = sum * 31 + t.in_reply_to_status_id.Some
                }
            }
        }
        r = json_error(&c)
    }
    json_free(&d, &h)
    if (r.tag != Result.Ok) {
        return 100 + u64(r.Err)
    }
    return sum
}

test "un schéma : les clés voulues, dans l'ordre, les autres passées" {
    var s: slice<u8> = "{\"meta\": [1, {\"statuses\": 2}], \"statuses\": [{\"id\": 5, \"text\": \"a\\nb\", \"extra\": [1, {\"x\": [2]}], \"in_reply_to_status_id\": null, \"user\": {\"id\": 7, \"screen_name\": \"bob\", \"more\": true}, \"score\": 2.5, \"ok\": true, \"tail\": {}}, {\"id\": 18446744073709551615, \"text\": \"\\u00e9\", \"in_reply_to_status_id\": 9, \"user\": {\"name\": \"x\", \"id\": 1, \"screen_name\": \"\"}, \"score\": 1, \"ok\": false}], \"after\": null}"
    var sum: u64 = _json_tweets(s)
    var want: u64 = 5 * 1000 + 7 * 100 + 3 * 10 + 3
    want = want * 31 + 97 + 10 + 1
    want = want * 31 + 18446744073709551615 * 1000 + 100 + 2 * 10 + 0
    want = want * 31 + 195 + 4 + 0
    want = want * 31 + 9
    assert(sum == want)
}

test "un document qui ne suit pas le schéma est refusé" {
    var n: u64 = _json_tweets("{\"statuses\": [{\"id\": 5, \"text\": \"a\"}]}")
    assert(n == 111)                                          // Schema : in_reply_to_status_id manque
    n = _json_tweets("{\"statuses\": [{\"id\": -5}]}")
    assert(n == 111)                                          // un entier négatif pour un u64
    n = _json_tweets("{\"statuses\": [{\"text\": \"a\", \"id\": 5}]}")
    assert(n == 111)                                          // l'ordre du schéma
    n = _json_tweets("{\"statuses\": 3}")
    assert(n == 111)
    n = _json_tweets("{\"other\": []}")
    assert(n == 111)
    n = _json_tweets("{\"statuses\": [{\"id\" 5}]}")
    assert(n == 104)                                          // Structure
    n = _json_tweets("{\"statuses\": [{\"id\": 05}]}")
    assert(n == 107)                                          // BadNumber
    n = _json_tweets("{\"statuses\": [] \"x\": 1}")
    assert(n == 0)                                            // la suite n'est pas lue, comme On-Demand
}

test "un long document : les valeurs passées se lisent dans le texte, la fin dans sa copie" {
    var s: slice<u8> = "{\"skip\": [[1, 2, [3, {\"a\": [4, 5, 6]}]], {\"b\": {\"c\": [7, 8, 9, 10, 11, 12, 13, 14]}}, \"0123456789abcdefghijklmnopqrstuvwxyz\"], \"statuses\": [{\"id\": 5, \"text\": \"t\", \"x\": {\"deep\": [[[[1]]]], \"more\": [1, 2, 3, 4, 5, 6, 7, 8]}, \"in_reply_to_status_id\": 1, \"user\": {\"id\": 2, \"screen_name\": \"abcdefghijklmnopqrstuvwxyz\"}, \"score\": 0, \"ok\": false, \"rest\": [{\"z\": [1, [2, [3]]]}]}]}"
    var sum: u64 = _json_tweets(s)
    var want: u64 = 5 * 1000 + 2 * 100 + 1 * 10 + 26
    want = want * 31 + 116 + 0 + 0
    want = want * 31 + 1
    assert(sum == want)
}
