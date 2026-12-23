// std.utf8 : vérifier qu'un texte est de l'UTF-8, et compter ses caractères (#285).
//
//   import std.utf8
//   var ok: bool = utf8_valid(s)                  // s : slice<u8>
//   var n: u64 = utf8_count(s)                    // les points de code d'un texte valide
//
// La méthode de Keiser et Lemire (« Validating UTF-8 in less than one instruction per byte ») : trois
// tables de 16 octets, lues par les moitiés de deux octets voisins, donnent chacune les erreurs
// encore possibles ; leur « et » ne laisse que les vraies. Un bloc tout ASCII, précédé d'ASCII, ne
// demande qu'un test. Aucun branchement ne dépend des caractères.
@safety(ptr)
import std.mem

// Les erreurs, un bit chacune :
//   1 suite manquante, 2 suite en trop, 4 forme trop longue sur 3 octets, 8 au-delà de U+10FFFF,
//   16 demi-codet (U+D800..DFFF), 32 trop longue sur 2, 64 trop longue sur 4 ou au-delà, 128 deux suites
// Chaque table est écrite deux fois : une par moitié d'un ymm.
global _UTF8_TABLES: [u8; 96] align 32 = [
    2, 2, 2, 2, 2, 2, 2, 2, 128, 128, 128, 128, 33, 1, 21, 73,                    // octet d'avant, haut
    2, 2, 2, 2, 2, 2, 2, 2, 128, 128, 128, 128, 33, 1, 21, 73,
    231, 163, 131, 131, 139, 203, 203, 203, 203, 203, 203, 203, 203, 219, 203, 203,  // octet d'avant, bas
    231, 163, 131, 131, 139, 203, 203, 203, 203, 203, 203, 203, 203, 219, 203, 203,
    1, 1, 1, 1, 1, 1, 1, 1, 230, 174, 186, 186, 1, 1, 1, 1,                       // octet, haut
    1, 1, 1, 1, 1, 1, 1, 1, 230, 174, 186, 186, 1, 1, 1, 1
]

// Les blocs de p[0..n] sont justes ; n est un multiple du bloc, et p[-3..0] se lit
@data(n = 4096, p.offset = 32, p = uniform(97, 122))
fn _utf8_blocks(p: ptr<u8>, n: u64, tables: ptr<u8>) -> bool for x86_64 {
    unsafe { var p1: ptr<u8> = ptr<u8>(u64(p) - 1) }
    unsafe { var p2: ptr<u8> = ptr<u8>(u64(p) - 2) }
    unsafe { var p3: ptr<u8> = ptr<u8>(u64(p) - 3) }
    var high1: u8x32 = tables[0]
    unsafe { var low1: u8x32 = tables[32] }
    unsafe { var high0: u8x32 = tables[64] }
    var c15: u8 = 15
    var c128: u8 = 128
    var c224: u8 = 224
    var c240: u8 = 240
    var nibble: u8x32 = splat(c15)
    var top: u8x32 = splat(c128)
    var three: u8x32 = splat(c224)
    var four: u8x32 = splat(c240)
    var i: u64 = 0
    while (i < n) {
        unsafe { var v: u8x32 = p[i] }
        unsafe { var d: u8x32 = p3[i] }
        var m: u64
        var t: u8x32
        vpor t, v, d
        vpmovmskb m, t
        if (m != 0) {
            unsafe { var a: u8x32 = p1[i] }
            unsafe { var b: u8x32 = p2[i] }
            var x: u8x32
            var y: u8x32
            var z: u8x32
            vpsrld x, a, 4
            vpand x, x, nibble
            vpshufb x, high1, x
            vpand y, a, nibble
            vpshufb y, low1, y
            vpand x, x, y
            vpsrld z, v, 4
            vpand z, z, nibble
            vpshufb z, high0, z
            vpand x, x, z
            vpmaxub y, b, three      // b >= 224 : le 2e octet d'après est une suite
            vpcmpeqb y, y, b
            vpmaxub z, d, four       // d >= 240 : le 3e aussi
            vpcmpeqb z, z, d
            vpor y, y, z
            vpand y, y, top
            vpcmpeqb x, x, y         // une suite attendue et « deux suites » vont ensemble
            vpmovmskb m, x
            if (m != 4294967295) {
                return 0
            }
        }
        i += 32
    }
    return 1
}

@data(n = 4096, p.offset = 32, p = uniform(97, 122))
fn _utf8_blocks(p: ptr<u8>, n: u64, tables: ptr<u8>) -> bool for aarch64 {
    unsafe { var p1: ptr<u8> = ptr<u8>(u64(p) - 1) }
    unsafe { var p2: ptr<u8> = ptr<u8>(u64(p) - 2) }
    unsafe { var p3: ptr<u8> = ptr<u8>(u64(p) - 3) }
    var high1: u8x16 = tables[0]
    unsafe { var low1: u8x16 = tables[32] }
    unsafe { var high0: u8x16 = tables[64] }
    var c15: u8 = 15
    var c128: u8 = 128
    var c224: u8 = 224
    var c240: u8 = 240
    var nibble: u8x16 = splat(c15)
    var top: u8x16 = splat(c128)
    var three: u8x16 = splat(c224)
    var four: u8x16 = splat(c240)
    var i: u64 = 0
    while (i < n) {
        unsafe { var v: u8x16 = p[i] }
        unsafe { var d: u8x16 = p3[i] }
        var m: u64
        var t: u8x16
        orr t, v, d
        cmhs t, t, top
        shrn t, t, 4
        fmov m, t
        if (m != 0) {
            unsafe { var a: u8x16 = p1[i] }
            unsafe { var b: u8x16 = p2[i] }
            var x: u8x16
            ushr x, a, 4
            tbl x, high1, x
            and a, a, nibble
            tbl a, low1, a
            and x, x, a
            ushr t, v, 4
            tbl t, high0, t
            and x, x, t
            cmhs b, b, three         // b >= 224 : le 2e octet d'après est une suite
            cmhs d, d, four          // d >= 240 : le 3e aussi
            orr b, b, d
            and b, b, top
            cmeq x, x, b             // une suite attendue et « deux suites » vont ensemble
            shrn x, x, 4
            fmov m, x
            if (m != 18446744073709551615) {
                return 0
            }
        }
        i += 16
    }
    return 1
}

@inline
fn _utf8_block() -> u64 for x86_64 {
    return 32
}

@inline
fn _utf8_block() -> u64 for aarch64 {
    return 16
}

// Le premier et le dernier bloc passent par un tampon de zéros : rien n'est lu hors du texte, et un
// caractère coupé par la fin est suivi d'un zéro, donc refusé
@data(s.len = 4096, s = uniform(97, 122))
fn utf8_valid(s: slice<u8>) -> bool {
    var room: [u8; 72]
    var tables: ptr<u8> = &_UTF8_TABLES[0]
    var step: u64 = _utf8_block()
    fill(u8, &room[0], 0, 72)
    if (s.len < step) {
        copy_u8(&room[3], s.ptr, s.len)
        return _utf8_blocks(&room[3], step, tables)
    }
    copy_u8(&room[3], s.ptr, step)
    var ok: bool = _utf8_blocks(&room[3], step, tables)
    if (!ok) {
        return 0
    }
    var whole: u64 = (s.len & (0 - step)) - step
    ok = _utf8_blocks(&s.ptr[step], whole, tables)
    if (!ok) {
        return 0
    }
    var done: u64 = step + whole
    fill(u8, &room[0], 0, 72)
    copy_u8(&room[0], &s.ptr[done - 3], s.len - done + 3)
    return _utf8_blocks(&room[3], step, tables)
}

// Dans un bloc, les octets qui commencent un caractère (tous sauf 128 à 191, soit -128 à -65)
@inline
fn _utf8_starts(p: ptr<u8>) -> u64 for x86_64 {
    var c191: u8 = 191
    var w: u8x32 = splat(c191)
    var v: u8x32 = p[0]
    var m: u64
    vpcmpgtb v, v, w
    vpmovmskb m, v
    return popcount(m)
}

@inline
fn _utf8_starts(p: ptr<u8>) -> u64 for aarch64 {
    var c191: u8 = 191
    var w: u8x16 = splat(c191)
    var v: u8x16 = p[0]
    var m: u64
    cmgt v, v, w
    shrn v, v, 4
    fmov m, v
    var n: u64 = popcount(m)     // 4 bits par octet
    return n >> 2
}

@data(s.len = 4096, s = uniform(97, 122))
fn utf8_count(s: slice<u8>) -> u64 {
    var n: u64 = 0
    var i: u64 = 0
    var step: u64 = _utf8_block()
    while (i + step <= s.len) {
        n += _utf8_starts(&s.ptr[i])
        i += step
    }
    while (i < s.len) {
        var c: u8 = s[i] & 192
        var starts: bool = c != 128
        n += u64(starts)
        i += 1
    }
    return n
}

// --- tests ----------------------------------------------------------------------------------

// Un décodeur octet par octet, d'après la table 3-7 d'Unicode
fn _slow_valid(p: ptr<u8>, n: u64) -> bool {
    var i: u64 = 0
    while (i < n) {
        unsafe { var c: u64 = u64(p[i]) }
        var more: u64 = 0
        var lo: u64 = 128
        var hi: u64 = 191
        if (c >= 128) {
            if (c < 194 || c > 244) {
                return 0
            }
            more = 1
            if (c >= 224) {
                more = 2
            }
            if (c >= 240) {
                more = 3
            }
            if (c == 224) {
                lo = 160
            }
            if (c == 237) {
                hi = 159
            }
            if (c == 240) {
                lo = 144
            }
            if (c == 244) {
                hi = 143
            }
        }
        if (i + more >= n) {
            return 0
        }
        var k: u64 = 1
        while (k <= more) {
            unsafe { var d: u64 = u64(p[i + k]) }
            if (d < lo || d > hi) {
                return 0
            }
            lo = 128
            hi = 191
            k += 1
        }
        i += more + 1
    }
    return 1
}

// Toutes les suites de 3 octets de bord (edge : les valeurs où une règle change), à chaque place autour
// de la limite d'un bloc, suivies ou non d'une quatrième
global _EDGES: [u8; 20] = [0, 65, 127, 128, 143, 144, 159, 160, 191, 192, 193, 194, 223, 224, 237, 239, 240, 244, 245, 255]

fn _check_valid(at: u64, n: u64) -> u64 {
    var text: [u8; 80]
    fill(u8, &text[0], 97, 80)
    var bad: u64 = 0
    var k: u64 = 0
    while (k < 160000) {
        var a: u64 = k % 20
        var b: u64 = (k / 20) % 20
        var c: u64 = (k / 400) % 20
        var d: u64 = k / 8000
        text[at] = _EDGES[a]
        text[at + 1] = _EDGES[b]
        text[at + 2] = _EDGES[c]
        text[at + 3] = _EDGES[d]
        unsafe { var got: bool = utf8_valid(slice(&text[0], n)) }
        var want: bool = _slow_valid(&text[0], n)
        if (got != want) {
            bad += 1
        }
        k += 1
    }
    return bad
}

test "utf8_valid comme un décodeur octet par octet" {
    var bad: u64 = _check_valid(0, 4)
    assert(bad == 0)
    bad = _check_valid(13, 40)
    assert(bad == 0)
    bad = _check_valid(30, 70)
    assert(bad == 0)
    bad = _check_valid(61, 65)
    assert(bad == 0)
    bad = _check_valid(28, 32)
    assert(bad == 0)
    bad = _check_valid(29, 32)
    assert(bad == 0)
    var none: bool = utf8_valid("")
    assert(none == 1)
}

test "utf8_count" {
    var n: u64 = utf8_count("déjà vu : 12 € à l'hôtel, 日本語 et 🙂, sur plus d'un bloc de 32 octets")
    assert(n == 67)
    n = utf8_count("é")
    assert(n == 1)
}
