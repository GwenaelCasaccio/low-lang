// std.text : chercher et découper dans un texte, une tranche slice<u8> (#285). Rien n'est alloué
// ni copié : les morceaux rendus sont des tranches du texte donné.
//
//   import std.text
//   if (text_starts_with(s, "http")) { ... }      // text_ends_with aussi
//   var t: slice<u8> = text_trim(s)               // sans les blancs des deux bouts
//   var k: u64 = text_find(s, "http")             // l'indice de la première fois, s.len si absent
//   for (w in text_split(s, 44)) { ... }          // les morceaux entre les virgules, vides compris
//   for (l in text_lines(s)) { ... }              // les lignes, sans leur \n ni \r\n
//
// Un bloc de 32 octets (16 sur aarch64) est comparé d'un coup ; son masque a un bit par octet égal.
// text_split garde le masque du bloc d'un morceau à l'autre : des morceaux courts ne relisent pas le
// texte. Rien n'est lu hors de la tranche.
@safety(ptr)
// --- un bloc --------------------------------------------------------------------------------
// Un masque a un bit par octet, tous les 2^_TEXT_LANE bits : 1 sur x86-64 (pmovmskb), 4 sur aarch64
// (shrn : NEON n'a pas de movemask).

@inline
fn _text_block() -> u64 for x86_64 {
    return 32
}

@inline
fn _text_block() -> u64 for aarch64 {
    return 16
}

// Le bit de l'octet k du bloc
@inline
fn _text_bit(k: u64) -> u64 for x86_64 {
    return k
}

@inline
fn _text_bit(k: u64) -> u64 for aarch64 {
    return k << 2
}

// L'octet du premier bit : m n'est pas nul
@inline
fn _text_first(m: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, m
    return k
}

@inline
fn _text_first(m: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, m
    clz k, k
    return k >> 2
}

// Les octets du bloc p égaux à c
@inline
fn _text_same(p: ptr<u8>, c: u8) -> u64 for x86_64 {
    var v: u8x32 = p[0]
    var w: u8x32 = splat(c)
    var m: u64
    vpcmpeqb v, v, w
    vpmovmskb m, v
    return m
}

@inline
fn _text_same(p: ptr<u8>, c: u8) -> u64 for aarch64 {
    var v: u8x16 = p[0]
    var w: u8x16 = splat(c)
    var m: u64
    cmeq v, v, w
    shrn v, v, 4
    fmov m, v
    return m & 1229782938247303441      // 0x1111111111111111
}

// Le masque des octets égaux à c dans s[at..at + bloc], at < s.len. Près de la fin, le bloc qui
// finit à s.len, décalé ; un texte plus court qu'un bloc est lu octet par octet
fn _text_mask(s: slice<u8>, at: u64, c: u8) -> u64 {
    var left: u64 = s.len - at
    if (left >= _text_block()) {
        return _text_same(&s.ptr[at], c)
    }
    if (s.len >= _text_block()) {
        var m: u64 = _text_same(&s.ptr[s.len - _text_block()], c)
        return m >> _text_bit(_text_block() - left)
    }
    var out: u64 = 0
    var k: u64 = left
    while (k > 0) {
        k -= 1
        var same: bool = s[at + k] == c
        out = (out << _text_bit(1)) | u64(same)
    }
    return out
}

// Le premier bloc, depuis at, où c est présent : sa place et son masque ; 0 : il n'y en a plus
fn _text_next(s: slice<u8>, from: u64, c: u8) -> (u64, u64) {
    var at: u64 = from
    var m: u64 = 0
    var step: u64 = _text_block()
    while (at + step <= s.len) {
        m = _text_same(&s.ptr[at], c)
        if (m != 0) {
            return (at, m)
        }
        at += step
    }
    if (at < s.len) {
        m = _text_mask(s, at, c)
    }
    return (at, m)
}

// --- comparer, rogner -----------------------------------------------------------------------

// n octets égaux ; n >= 1
fn _text_equal(a: ptr<u8> { a.len >= n }, b: ptr<u8> { b.len >= n }, n: u64) -> bool {
    var i: u64 = 0
    if (n < 8) {
        while (i < n && a[i] == unsafe { b[i] }) {
            i += 1
        }
        var all: bool = i == n
        return all
    }
    var last: u64 = n - 8
    while (i < last) {
        unsafe { var pa: ptr<u64> = ptr<u64>(&a[i]) }
        unsafe { var pb: ptr<u64> = ptr<u64>(&b[i]) }
        if (pa[0] != pb[0]) {
            return 0
        }
        i += 8
    }
    unsafe { var za: ptr<u64> = ptr<u64>(&a[last]) }     // les 8 derniers, qui recouvrent les précédents
    unsafe { var zb: ptr<u64> = ptr<u64>(&b[last]) }
    var tail_same: bool = za[0] == zb[0]
    return tail_same
}

fn text_starts_with(s: slice<u8>, prefix: slice<u8>) -> bool {
    if (prefix.len > s.len) {
        return 0
    }
    if (prefix.len == 0) {
        return 1
    }
    return tail _text_equal(s.ptr, prefix.ptr, prefix.len)
}

fn text_ends_with(s: slice<u8>, suffix: slice<u8>) -> bool {
    if (suffix.len > s.len) {
        return 0
    }
    if (suffix.len == 0) {
        return 1
    }
    var from: ptr<u8> = &s.ptr[s.len - suffix.len]
    return tail _text_equal(from, suffix.ptr, suffix.len)
}

// espace, \t, \n, \v, \f, \r
@inline
fn _text_blank(c: u8) -> bool {
    if (c == 32) {
        return 1
    }
    var t: u64 = u64(c) - 9
    var other: bool = t < 5
    return other
}

@data(s.len = 64, s = const(32))
fn text_trim(s: slice<u8>) -> slice<u8> {
    var lo: u64 = 0
    var hi: u64 = s.len
    while (lo < hi) {
        var c: u8 = s[lo]
        var blank: bool = _text_blank(c)
        if (!blank) {
            break
        }
        lo += 1
    }
    while (hi > lo) {
        var d: u8 = s[hi - 1]
        var end: bool = _text_blank(d)
        if (!end) {
            break
        }
        hi -= 1
    }
    return s[lo..hi]
}

// --- chercher une sous-chaîne ---------------------------------------------------------------

// Le premier bloc entier, depuis from, où un octet k a p[k] == first et ends[k] == last : sa place et
// son masque ; 0 : il n'y en a plus. À part de text_find, sans appel : tout tient dans des registres
fn _text_candidates(p: ptr<u8>, ends: ptr<u8>, from: u64, places: u64, first: u8, last: u8) -> (u64, u64) for x86_64 {
    var at: u64 = from
    var f: u8x32 = splat(first)
    var l: u8x32 = splat(last)
    while (at + 32 <= places) {
        unsafe { var v: u8x32 = p[at] }
        unsafe { var w: u8x32 = ends[at] }
        var m: u64
        vpcmpeqb v, v, f
        vpcmpeqb w, w, l
        vpand v, v, w
        vpmovmskb m, v
        if (m != 0) {
            return (at, m)
        }
        at += 32
    }
    return (at, 0)
}

fn _text_candidates(p: ptr<u8>, ends: ptr<u8>, from: u64, places: u64, first: u8, last: u8) -> (u64, u64) for aarch64 {
    var at: u64 = from
    var f: u8x16 = splat(first)
    var l: u8x16 = splat(last)
    while (at + 16 <= places) {
        unsafe { var v: u8x16 = p[at] }
        unsafe { var w: u8x16 = ends[at] }
        var m: u64
        cmeq v, v, f
        cmeq w, w, l
        and v, v, w
        shrn v, v, 4
        fmov m, v
        m = m & 1229782938247303441
        if (m != 0) {
            return (at, m)
        }
        at += 16
    }
    return (at, 0)
}

// Le premier et le dernier octet de what comparés par bloc ; là où les deux sont égaux, le reste.
// Au pire (« aaaa » dans « aaaaaaab ») : s.len * what.len octets comparés.
@data(s.len = 4096, what.len = 8, s = uniform(97, 122), what = const(65))
fn text_find(s: slice<u8>, what: slice<u8>) -> u64 {
    if (what.len == 0) {
        return 0
    }
    if (what.len > s.len) {
        return s.len
    }
    var first: u8 = what[0]
    var last: u8 = what[what.len - 1]
    var ends: ptr<u8> = &s.ptr[what.len - 1]
    var places: u64 = s.len - what.len + 1         // les débuts possibles
    var at: u64 = 0
    while (at + _text_block() <= places) {
        var m: u64
        at, m = _text_candidates(s.ptr, ends, at, places, first, last)
        if (m == 0) {
            break
        }
        while (m != 0) {
            var k: u64 = at + _text_first(m)
            var same: bool = _text_equal(&s.ptr[k], what.ptr, what.len)
            if (same) {
                return k
            }
            m = m & (m - 1)
        }
        at += _text_block()
    }
    while (at < places) {
        if (s[at] == first && ends[at] == last) {
            var found: bool = _text_equal(&s.ptr[at], what.ptr, what.len)
            if (found) {
                return at
            }
        }
        at += 1
    }
    return s.len
}

// --- découper -------------------------------------------------------------------------------

// Les morceaux de s entre les octets c : un de plus qu'il n'y a de c, des morceaux vides compris
gen fn text_split(s: slice<u8>, c: u8) -> slice<u8> {
    var start: u64 = 0
    var block: u64 = 0
    var m: u64 = 0
    var more: bool = 1
    block, m = _text_next(s, 0, c)
    while (more) {
        if (m == 0) {
            block, m = _text_next(s, block + _text_block(), c)
        }
        var end: u64 = s.len
        more = m != 0
        if (more) {
            end = block + _text_first(m)
            m = m & (m - 1)
        }
        yield s[start..end]
        start = end + 1
    }
}

// Les lignes : finies par \n ou \r\n, qui n'en font pas partie. La dernière peut ne pas l'être ; un
// texte qui finit par \n n'a pas de ligne vide après
gen fn text_lines(s: slice<u8>) -> slice<u8> {
    var start: u64 = 0
    for (piece in text_split(s, 10)) {
        var n: u64 = piece.len
        start += n + 1
        if (start > s.len && n == 0) {
            break
        }
        if (start <= s.len && n > 0) {
            if (piece[n - 1] == 13) {
                n -= 1
            }
        }
        yield piece[..n]
    }
}

// --- tests ----------------------------------------------------------------------------------

// Une version naïve de chacune, comparée pour toutes les longueurs autour d'un bloc
fn _slow_find(s: slice<u8>, what: slice<u8>) -> u64 {
    var i: u64 = 0
    while (i + what.len <= s.len) {
        var j: u64 = 0
        while (j < what.len && s[i + j] == what[j]) {
            j += 1
        }
        if (j == what.len) {
            return i
        }
        i += 1
    }
    return s.len
}

// Un texte de a et de b, au hasard : beaucoup de débuts trompeurs
fn _letters(p: ptr<u8>, n: u64, seed: u64, rare: u64) -> u64 {
    var x: u64 = seed
    var i: u64 = 0
    while (i < n) {
        x = x * 6364136223846793005 + 1442695040888963407
        var v: u64 = (x >> 40) & rare
        unsafe { p[i] = 97 }
        if (v == 0) {
            unsafe { p[i] = 98 }
        }
        i += 1
    }
    return x
}

fn _check_find() -> u64 {
    var text: [u8; 160]
    var what: [u8; 24]
    var seed: u64 = 7
    var bad: u64 = 0
    var n: u64 = 0
    while (n <= 130) {
        var m: u64 = 1
        while (m <= 20) {
            seed = _letters(&text[0], n, seed, 3)
            seed = _letters(&what[0], m, seed, 3)
            unsafe { var got: u64 = text_find(slice(&text[0], n), slice(&what[0], m)) }
            unsafe { var want: u64 = _slow_find(slice(&text[0], n), slice(&what[0], m)) }
            if (got != want) {
                bad += 1
            }
            m += 1
        }
        n += 1
    }
    return bad
}

// Les morceaux, mis bout à bout avec leurs séparateurs, redonnent le texte
fn _check_split(mask: u64) -> u64 {
    var text: [u8; 160]
    var seed: u64 = 3
    var bad: u64 = 0
    var n: u64 = 0
    while (n <= 130) {
        seed = _letters(&text[0], n, seed, mask)
        var at: u64 = 0
        for (w in text_split(unsafe { slice(&text[0], n) }, 98)) {
            var from: u64 = u64(w.ptr) - u64(&text[0])
            if (from != at) {
                bad += 1
            }
            var j: u64 = 0
            while (j < w.len) {
                if (w[j] == 98) {
                    bad += 1
                }
                j += 1
            }
            at += w.len
            if (at < n) {
                if (text[at] != 98) {
                    bad += 1
                }
            }
            at += 1
        }
        if (at != n + 1) {
            bad += 1
        }
        n += 1
    }
    return bad
}

fn _count_lines(s: slice<u8>) -> u64 {
    var n: u64 = 0
    for (l in text_lines(s)) {
        n = n * 10 + l.len + 1
    }
    return n
}

test "text_find comme une recherche naïve" {
    var bad: u64 = _check_find()
    assert(bad == 0)
    var k: u64 = text_find("abc", "")
    assert(k == 0)
}

test "text_split rend tout le texte" {
    var bad: u64 = _check_split(1)
    assert(bad == 0)
    bad = _check_split(15)
    assert(bad == 0)
    bad = _check_split(1023)
    assert(bad == 0)
}

test "text_lines" {
    var n: u64 = _count_lines("ab\nc\r\n\nd")
    assert(n == 3212)
    n = _count_lines("ab\n")
    assert(n == 3)
    n = _count_lines("\n")
    assert(n == 1)
    n = _count_lines("")
    assert(n == 0)
}

test "bouts d'un texte" {
    var a: bool = text_starts_with("https://x", "https")
    assert(a == 1)
    a = text_starts_with("http", "https")
    assert(a == 0)
    a = text_ends_with("un_fichier_source.cl", "_source.cl")
    assert(a == 1)
    a = text_ends_with("un_fichier_source.cl", "_sourcf.cl")
    assert(a == 0)
    var t: slice<u8> = text_trim(" \t abc d\n ")
    assert(t.len == 5)
    t = text_trim("   ")
    assert(t.len == 0)
}
