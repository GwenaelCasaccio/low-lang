// std.bitset : Bitset, un ensemble de petits entiers, un bit chacun (#283).
//
//   import std.bitset
//   var b: Bitset
//   if (bitset_init(&b, &h, 1000) == 0) { ... }   // 0 à 999, tous absents ; 0 : le tas refuse
//   bitset_set(&b, 42)                            // bitset_clear, bitset_flip
//   if (bitset_has(&b, 42)) { ... }
//   var n: u64 = bitset_count(&b)
//   bitset_and(&b, &c)                            // b = b & c ; bitset_or, _xor, _minus aussi
//   for (i in bitset_each(&b)) { ... }            // les présents, dans l'ordre
//   bitset_free(&b, &h)
//
// Un indice au-delà de bits n'est pas vérifié (comme p[i]). and, or, xor et minus prennent deux
// ensembles de même taille : ce n'est pas vérifié non plus. Les bits du dernier mot au-delà de
// bits restent à 0 : compter et parcourir n'ont pas de cas particulier.
@safety(ptr)
import std.alloc
import std.mem
import std.option

struct Bitset {
    words: ptr<u64>
    bits: u64
}

@inline
fn _bitset_words(bits: u64) -> u64 {
    return (bits + 63) >> 6
}

fn bitset_init(b: ptr<Bitset>, h: ptr<Heap>, bits: u64) -> bool {
    unsafe { b[0].words = ptr<u64>(8) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    b[0].bits = 0
    var n: u64 = _bitset_words(bits)
    if (n == 0) {
        return 1
    }
    var o: Option<ptr<u64>> = alloc(u64, h, n)
    if (o.tag == Option.None) {
        return 0
    }
    fill(u64, o.Some, 0, n)
    b[0].words = o.Some
    b[0].bits = bits
    return 1
}

fn bitset_free(b: ptr<Bitset>, h: ptr<Heap>) {
    var n: u64 = _bitset_words(b[0].bits)
    if (n != 0) {
        dealloc(u64, h, b[0].words, n)
    }
    unsafe { b[0].words = ptr<u64>(8) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    b[0].bits = 0
}

// --- un bit ---------------------------------------------------------------------------------

@inline
fn bitset_set(b: ptr<Bitset>, i: u64) {
    var w: ptr<u64> = b[0].words
    var one: u64 = 1
    var k: u64 = i >> 6
    unsafe { w[k] |= one << (i & 63) }
}

@inline
fn bitset_clear(b: ptr<Bitset>, i: u64) {
    var w: ptr<u64> = b[0].words
    var one: u64 = 1
    var all: u64 = 0 - one
    var k: u64 = i >> 6
    unsafe { w[k] &= (one << (i & 63)) ^ all }
}

@inline
fn bitset_flip(b: ptr<Bitset>, i: u64) {
    var w: ptr<u64> = b[0].words
    var one: u64 = 1
    var k: u64 = i >> 6
    unsafe { w[k] ^= one << (i & 63) }
}

@inline
fn bitset_has(b: ptr<Bitset>, i: u64) -> bool {
    var w: ptr<u64> = b[0].words
    var k: u64 = i >> 6
    unsafe { var x: u64 = w[k] >> (i & 63) }
    return bool(x & 1)
}

// Le premier présent à partir de i ; bits s'il n'y en a plus
fn bitset_next(b: ptr<Bitset>, i: u64) -> u64 {
    var bits: u64 = b[0].bits
    if (i >= bits) {
        return bits
    }
    var w: ptr<u64> = b[0].words
    var n: u64 = _bitset_words(bits)
    var k: u64 = i >> 6
    unsafe { var x: u64 = w[k] >> (i & 63) }
    if (x != 0) {
        return i + _bitset_first(x)
    }
    k += 1
    while (k < n) {
        unsafe { x = w[k] }
        if (x != 0) {
            return k * 64 + _bitset_first(x)
        }
        k += 1
    }
    return bits
}

// --- tout l'ensemble ------------------------------------------------------------------------

@data(n = 1024, w = uniform(0, 1000000))
fn _bitset_count(w: ptr<u64>, n: u64) -> u64 for x86_64 {
    var total: u64 = 0
    var i: u64 = 0
    while (i + 4 <= n) {
        unsafe { var a: u64 = w[i] }
        unsafe { var b: u64 = w[i + 1] }
        unsafe { var c: u64 = w[i + 2] }
        unsafe { var d: u64 = w[i + 3] }
        total += popcount(a)
        total += popcount(b)
        total += popcount(c)
        total += popcount(d)
        i += 4
    }
    while (i < n) {
        unsafe { var x: u64 = w[i] }
        total += popcount(x)
        i += 1
    }
    return total
}

// cnt compte les bits de chaque octet, udot avec des 1 les ajoute par 4 dans 4 lanes de 32 bits. Par morceaux de
// 2^20 mots : les lanes ne débordent pas
@data(n = 1024, w = uniform(0, 1000000))
fn _bitset_count(w: ptr<u64>, n: u64) -> u64 for aarch64 {
    var p: ptr<u8> = ptr<u8>(w)
    var ones: u8x16 = splat(1)
    var total: u64 = 0
    var i: u64 = 0
    while (i + 4 <= n) {
        var end: u64 = i + 1048576
        if (end > n) {
            end = n
        }
        var s: i32x4 = splat(0)
        var t: i32x4 = splat(0)
        var k: u64 = 8 * i
        var last: u64 = 8 * end - 32
        while (k <= last) {
            unsafe { var a: u8x16 = p[k] }
            unsafe { var b: u8x16 = p[k + 16] }
            cnt a, a
            cnt b, b
            udot s, a, ones
            udot t, b, ones
            k += 32
        }
        i = k >> 3
        s = s + t
        var lo: u64
        var hi: u64
        umov lo, s, 0
        umov hi, s, 1
        total += (lo & 4294967295) + (lo >> 32) + (hi & 4294967295) + (hi >> 32)
    }
    while (i < n) {
        unsafe { var x: u64 = w[i] }
        total += popcount(x)
        i += 1
    }
    return total
}

fn bitset_count(b: ptr<Bitset>) -> u64 {
    return _bitset_count(b[0].words, _bitset_words(b[0].bits))
}

fn bitset_and(a: ptr<Bitset>, b: ptr<Bitset>) {
    _zip(a[0].words, b[0].words, _bitset_words(a[0].bits), |x, y| x & y)
}

fn bitset_or(a: ptr<Bitset>, b: ptr<Bitset>) {
    _zip(a[0].words, b[0].words, _bitset_words(a[0].bits), |x, y| x | y)
}

fn bitset_xor(a: ptr<Bitset>, b: ptr<Bitset>) {
    _zip(a[0].words, b[0].words, _bitset_words(a[0].bits), |x, y| x ^ y)
}

// Les présents dans a et absents de b : x sans ses bits communs avec y
fn bitset_minus(a: ptr<Bitset>, b: ptr<Bitset>) {
    _zip(a[0].words, b[0].words, _bitset_words(a[0].bits), |x, y| x ^ (x & y))
}

fn _zip(a: ptr<u64>, b: ptr<u64>, n: u64, comptime f: fn(u64, u64) -> u64) {
    for i in 0..n {
        unsafe { a[i] = f(a[i], b[i]) }
    }
}

@inline
fn _bitset_first(x: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, x
    return k
}

@inline
fn _bitset_first(x: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, x
    clz k, k
    return k
}

gen fn bitset_each(b: ptr<Bitset>) -> u64 {
    var w: ptr<u64> = b[0].words
    var n: u64 = _bitset_words(b[0].bits)
    var k: u64 = 0
    while (k < n) {
        var x: u64 = w[k]
        while (x != 0) {
            var first: u64 = _bitset_first(x)
            yield k * 64 + first
            x = x & (x - 1)
        }
        k += 1
    }
}

// --- tests ----------------------------------------------------------------------------------

test "contre un tableau de booléens" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var b: Bitset
    assert(bitset_init(&b, &h, 1000))
    var m: [u8; 1000]
    var i: u64 = 0
    while (i < 1000) {
        m[i] = 0
        i += 1
    }
    var x: u64 = 5
    i = 0
    while (i < 5000) {
        x = x * 6364136223846793005 + 1442695040888963407
        var r: u64 = x >> 35
        var at: u64 = r % 1000
        var what: u64 = r % 7
        if (what < 3) {
            bitset_set(&b, at)
            m[at] = 1
        }
        if (what == 3 || what == 4) {
            bitset_clear(&b, at)
            m[at] = 0
        }
        if (what > 4) {
            bitset_flip(&b, at)
            m[at] = m[at] ^ 1
        }
        i += 1
    }
    var count: u64 = 0
    i = 0
    while (i < 1000) {
        var has: bool = bitset_has(&b, i)
        assert(u64(has) == u64(m[i]))
        count += u64(m[i])
        i += 1
    }
    var got: u64 = bitset_count(&b)
    assert(got == count)
    var last: u64 = 0
    var seen: u64 = 0
    for (j in bitset_each(&b)) {
        assert(m[j] == 1)
        var next: u64 = bitset_next(&b, last)
        assert(next == j)
        last = j + 1
        seen += 1
    }
    assert(seen == count)
    var end: u64 = bitset_next(&b, last)
    assert(end == 1000)
    bitset_free(&b, &h)
    heap_release(&h)
}

test "et, ou, xor, moins" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var a: Bitset
    var b: Bitset
    assert(bitset_init(&a, &h, 700))
    assert(bitset_init(&b, &h, 700))
    var i: u64 = 0
    while (i < 700) {
        bitset_set(&a, i)
        i += 2
    }
    i = 0
    while (i < 700) {
        bitset_set(&b, i)
        i += 3
    }
    bitset_and(&a, &b)                 // les multiples de 6 : 117
    var n: u64 = bitset_count(&a)
    assert(n == 117)
    bitset_xor(&a, &b)                 // les multiples impairs de 3 : 234 - 117
    n = bitset_count(&a)
    assert(n == 117)
    bitset_or(&a, &b)
    n = bitset_count(&a)
    assert(n == 234)
    bitset_minus(&a, &b)
    n = bitset_count(&a)
    assert(n == 0)
    heap_release(&h)
}
