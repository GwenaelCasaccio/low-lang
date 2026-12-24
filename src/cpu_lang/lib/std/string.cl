// std.string : deux chaînes qui possèdent leurs octets et grandissent. Le type choisi dit le coût.
//
//   import std.string
//   var s: String                                      // toujours sur le tas, comme Vec<u8>
//   string_init(&s)
//   if (string_append(&s, &h, "total : ") == 0) { ... } // 0 : le tas refuse, s est intacte
//   string_write_u64(&s, &h, 42)
//   string_write_f64(&s, &h, 0.1)                      // au plus court, se relit exactement ; _f32 aussi
//   var t: slice<u8> = string_as_slice(&s)             // sans copie : std.str, std.hash...
//   string_free(&s, &h)
//
//   var w: SmallString                                 // jusqu'à 23 octets dans la struct même
//   small_init(&w)
//   small_append(&w, &h, "mot")                        // aucune allocation
//
// String, pour un texte qui grandit : une allocation dès le premier octet, puis un accès direct.
// SmallString, pour beaucoup de petits textes : aucune allocation jusqu'à 23 octets, mais un test
// à chaque accès, et l'adresse d'un texte court est dans la struct : elle change si on la copie
// ailleurs. Les deux font 24 octets. Mesures contre std::string : bench/string.cl.
//
// Décisions (#291) : deux types plutôt qu'un choix caché ; le tas est passé à chaque appel qui
// peut allouer (toujours le même pour une chaîne, ce n'est pas vérifié) ; l'échec est rendu. Les
// octets sont de l'UTF-8 par convention, rien ne le vérifie, et aucun 0 ne les termine.
// Une tranche de la chaîne n'est valable que jusqu'au prochain appel qui la change.
@safety(ptr)
import std.alloc
import std.array
import std.float
import std.mem
import std.num
import std.option
import std.str
import std.sys

// --- String ---------------------------------------------------------------------------------

struct String {
    bytes: Vec<u8>
}

fn string_init(s: ptr<String>) {
    vec_init(u8, &s[0].bytes)
}

fn string_free(s: ptr<String>, h: ptr<Heap>) {
    vec_free(u8, &s[0].bytes, h)
}

@inline
fn string_as_slice(s: ptr<String>) -> slice<u8> {
    return slice(s[0].bytes.data, s[0].bytes.len)
}

// De la place pour more octets de plus. 0 : refusé, s intacte.
fn string_reserve(s: ptr<String>, h: ptr<Heap>, more: u64) -> bool {
    unsafe { var v: ptr<Vec<u8>> = ptr<Vec<u8>>(s) }            // son seul champ : la même adresse
    return tail vec_reserve(u8, v, h, more)
}

// Plus aucun octet ; le bloc reste.
@inline
fn string_clear(s: ptr<String>) {
    s[0].bytes.len = 0
}

// Un octet à la fin. Pleine, la capacité double (_vec_push_slow, une fonction à part).
@inline
fn string_push(s: ptr<String>, h: ptr<Heap>, c: u8) -> bool {
    var ok: bool = vec_push(u8, &s[0].bytes, h, c)
    return ok
}

// text à la fin ; il peut être une tranche de s.
fn string_append(s: ptr<String>, h: ptr<Heap>, text: slice<u8>) -> bool {
    unsafe { var v: ptr<Vec<u8>> = ptr<Vec<u8>>(s) }
    return tail vec_extend(u8, v, h, text)
}

// text avant l'octet at (après la fin : à la fin) ; il peut être une tranche de s.
fn string_insert(s: ptr<String>, h: ptr<Heap>, at: u64, text: slice<u8>) -> bool {
    var len: u64 = s[0].bytes.len
    var data: ptr<u8> = s[0].bytes.data
    var cap: u64 = s[0].bytes.cap
    var n: u64 = text.len
    if (at > len) {
        at = len
    }
    var inside: u64 = u64(text.ptr) - u64(data)      // text avant data : un très grand nombre
    if (n <= cap - len && inside >= len) {
        unsafe { var hole: ptr<u8> = &data[at] }
        unsafe { move(u8, &hole[n], hole, len - at) }
        copy(u8, hole, text.ptr, n)
        s[0].bytes.len = len + n
        return 1
    }
    // Trop petite, ou text serait déplacé avant d'être lu : un bloc neuf, l'ancien rendu après
    if (n > HEAP_MAX_BYTES) {
        return 0
    }
    if (n > cap - len) {
        cap = _vec_next(cap, len + n, 1)
    }
    var o: Option<ptr<u8>> = alloc(u8, h, cap)
    if (o.tag == Option.None) {
        return 0
    }
    var p: ptr<u8> = o.Some
    copy(u8, p, data, at)
    unsafe { var mid: ptr<u8> = &p[at] }
    copy(u8, mid, text.ptr, n)
    unsafe { copy(u8, &mid[n], &data[at], len - at) }
    string_free(s, h)
    s[0].bytes.data = p
    s[0].bytes.len = len + n
    s[0].bytes.cap = cap
    return 1
}

// x en décimal, à la fin
fn string_write_u64(s: ptr<String>, h: ptr<Heap>, x: u64) -> bool {
    if (vec_reserve(u8, &s[0].bytes, h, NUM_BYTES) == 0) {
        return 0
    }
    var len: u64 = s[0].bytes.len
    var data: ptr<u8> = s[0].bytes.data
    unsafe { s[0].bytes.len = len + num_write_u64(&data[len], x) }
    return 1
}

fn string_write_i64(s: ptr<String>, h: ptr<Heap>, x: i64) -> bool {
    if (vec_reserve(u8, &s[0].bytes, h, NUM_BYTES) == 0) {
        return 0
    }
    var len: u64 = s[0].bytes.len
    var data: ptr<u8> = s[0].bytes.data
    unsafe { s[0].bytes.len = len + num_write_i64(&data[len], x) }
    return 1
}

// x au plus court, à la fin : "0.1", "100.0", "1e22" (voir std.float)
fn string_write_f64(s: ptr<String>, h: ptr<Heap>, x: f64) -> bool {
    if (vec_reserve(u8, &s[0].bytes, h, FLOAT_BYTES) == 0) {
        return 0
    }
    var len: u64 = s[0].bytes.len
    var data: ptr<u8> = s[0].bytes.data
    unsafe { s[0].bytes.len = len + float_write(&data[len], x) }
    return 1
}

fn string_write_f32(s: ptr<String>, h: ptr<Heap>, x: f32) -> bool {
    if (vec_reserve(u8, &s[0].bytes, h, FLOAT_BYTES) == 0) {
        return 0
    }
    var len: u64 = s[0].bytes.len
    var data: ptr<u8> = s[0].bytes.data
    unsafe { s[0].bytes.len = len + float_write_f32(&data[len], x) }
    return 1
}

// Pour un script : s'arrêter si la mémoire manque, écrit exprès à l'appel.
fn string_append_or_exit(s: ptr<String>, h: ptr<Heap>, text: slice<u8>) {
    if (string_append(s, h, text) == 0) {
        _string_exit()
    }
}

fn _string_exit() {
    sys_write(2, "std.string: mémoire refusée (plafond du tas ou noyau)\n", 56)
    sys_exit_group(12)
}

// --- SmallString ----------------------------------------------------------------------------
// 24 octets. Courte : le texte dans les octets 0 à 22, sa longueur (0 à 23) dans le dernier.
// Longue : adresse, longueur, capacité ; le bit du haut de la capacité, donc du dernier octet, le
// dit. Cet octet est lu et écrit seul : relire les 8 octets de cap après l'écriture d'un de leurs
// octets attendrait que le store soit sorti.

const SMALL_MAX = 23
const _SMALL_LONG = 9223372036854775808            // le bit 63 de cap

struct SmallString {
    data: ptr<u8>
    len: u64
    cap: u64
}

fn small_init(s: ptr<SmallString>) {
    unsafe { s[0].data = ptr<u8>(1) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    s[0].len = 0
    s[0].cap = 0
}

fn small_free(s: ptr<SmallString>, h: ptr<Heap>) {
    var cap: u64 = s[0].cap
    if (cap >= _SMALL_LONG) {
        dealloc(u8, h, s[0].data, cap - _SMALL_LONG)
    }
    small_init(s)
}

// Le texte est-il sur le tas ?
@inline
fn small_on_heap(s: ptr<SmallString>) -> bool {
    var raw: ptr<u8> = ptr<u8>(s)
    unsafe { var long: bool = raw[23] >= 128 }
    return long
}

// Sans copie. Courte, la tranche est dans la struct : s ne doit pas bouger tant qu'on s'en sert.
@inline
fn small_as_slice(s: ptr<SmallString>) -> slice<u8> {
    var raw: ptr<u8> = ptr<u8>(s)
    unsafe { var n: u64 = raw[23] }
    if (n >= 128) {
        raw = s[0].data
        n = s[0].len
    }
    unsafe { return slice(raw, n) }
}

// Plus aucun octet ; un bloc pris au tas reste.
fn small_clear(s: ptr<SmallString>) {
    var raw: ptr<u8> = ptr<u8>(s)
    if (unsafe { raw[23] } >= 128) {
        s[0].len = 0
    } else {
        unsafe { raw[23] = 0 }
    }
}

// Un octet à la fin. 0 : le tas refuse, s intacte.
fn small_push(s: ptr<SmallString>, h: ptr<Heap>, c: u8) -> bool {
    var raw: ptr<u8> = ptr<u8>(s)
    unsafe { var n: u64 = raw[23] }
    if (n < SMALL_MAX) {
        unsafe { raw[n] = c }
        unsafe { raw[23] = u8(n + 1) }
        return 1
    }
    if (n >= 128) {
        n = s[0].len
        if (n < s[0].cap - _SMALL_LONG) {
            raw = s[0].data
            unsafe { raw[n] = c }
            s[0].len = n + 1
            return 1
        }
    }
    return tail _small_push_slow(s, h, c)
}

fn _small_push_slow(s: ptr<SmallString>, h: ptr<Heap>, c: u8) -> bool {
    var one: [u8; 1]
    one[0] = c
    var ok: bool = _small_move(s, h, &one[0], 1)
    return ok
}

// Copier, et dire que c'est fait : en dernier appel, rien n'est à garder autour de la copie.
fn _copied(dst: ptr<u8>, src: ptr<u8>, n: u64) -> bool {
    copy_u8(dst, src, n)
    return 1
}

// text à la fin ; il peut être une tranche de s. 0 : le tas refuse, s intacte.
fn small_append(s: ptr<SmallString>, h: ptr<Heap>, text: slice<u8>) -> bool {
    var raw: ptr<u8> = ptr<u8>(s)
    unsafe { var n: u64 = raw[23] }
    if (n < 128) {
        if (text.len <= SMALL_MAX - n) {
            unsafe { raw[23] = u8(n + text.len) }
            unsafe { var end: ptr<u8> = &raw[n] }
            return tail _copied(end, text.ptr, text.len)
        }
    } else {
        n = s[0].len
        if (text.len <= s[0].cap - _SMALL_LONG - n) {
            raw = s[0].data
            s[0].len = n + text.len
            unsafe { var last: ptr<u8> = &raw[n] }
            return tail _copied(last, text.ptr, text.len)
        }
    }
    return tail _small_move(s, h, text.ptr, text.len)
}

// Le texte de s puis n octets de more, dans un bloc neuf ; l'ancien n'est rendu qu'après.
fn _small_move(s: ptr<SmallString>, h: ptr<Heap>, more: ptr<u8>, n: u64) -> bool {
    var old: slice<u8> = small_as_slice(s)
    if (n > HEAP_MAX_BYTES) {
        return 0
    }
    var cap: u64 = 0
    if (s[0].cap >= _SMALL_LONG) {
        cap = s[0].cap - _SMALL_LONG
    }
    cap = _vec_next(cap, old.len + n, 1)
    var o: Option<ptr<u8>> = alloc(u8, h, cap)
    if (o.tag == Option.None) {
        return 0
    }
    var p: ptr<u8> = o.Some
    var len: u64 = old.len
    copy(u8, p, old.ptr, len)
    unsafe { copy(u8, &p[len], more, n) }
    small_free(s, h)
    s[0].data = p
    s[0].len = len + n
    s[0].cap = cap + _SMALL_LONG
    return 1
}

// x en décimal, à la fin
fn small_write_u64(s: ptr<SmallString>, h: ptr<Heap>, x: u64) -> bool {
    var text: [u8; 24]
    var n: u64 = num_write_u64(&text[0], x)
    var ok: bool = small_append(s, h, &text[0], n)
    return ok
}

fn small_write_i64(s: ptr<SmallString>, h: ptr<Heap>, x: i64) -> bool {
    var text: [u8; 24]
    var n: u64 = num_write_i64(&text[0], x)
    var ok: bool = small_append(s, h, &text[0], n)
    return ok
}

fn small_write_f64(s: ptr<SmallString>, h: ptr<Heap>, x: f64) -> bool {
    var text: [u8; 32]
    var n: u64 = float_write(&text[0], x)
    var ok: bool = small_append(s, h, &text[0], n)
    return ok
}

fn small_write_f32(s: ptr<SmallString>, h: ptr<Heap>, x: f32) -> bool {
    var text: [u8; 32]
    var n: u64 = float_write_f32(&text[0], x)
    var ok: bool = small_append(s, h, &text[0], n)
    return ok
}

// --- contrats des chemins rapides ------------------------------------------------------------

global _ROOM: [u8; 65536]
global _NONE: [Heap; 1]

@data(n = 1000)
fn string_fill(n: u64) -> u64 {
    var s: String
    s.bytes.data = &_ROOM[0]                     // assez grand : elle ne grandit pas
    s.bytes.len = 0
    s.bytes.cap = 65536
    @expect(golden_cove: cycles_per_iter <= 2.8)
    @expect(gracemont: cycles_per_iter <= 3.8)
    @expect(neoverse_n2: cycles_per_iter <= 6.5)
    for (var i: u64 = 0; i < n; i += 1) {
        string_push(&s, &_NONE[0], u8(i))
    }
    return s.bytes.len
}

@data(n = 1000)
fn string_join(n: u64) -> u64 {
    var s: String
    s.bytes.data = &_ROOM[0]
    s.bytes.len = 0
    s.bytes.cap = 65536
    @expect(golden_cove: cycles_per_iter <= 13)
    @expect(gracemont: cycles_per_iter <= 14)
    @expect(neoverse_n2: cycles_per_iter <= 13)
    for (var i: u64 = 0; i < n; i += 1) {
        string_append(&s, &_NONE[0], "douze octets")
    }
    return s.bytes.len
}

@data(n = 1000)
fn small_fill(n: u64) -> u64 {
    var sum: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 16)
    @expect(gracemont: cycles_per_iter <= 21.5)
    @expect(neoverse_n2: cycles_per_iter <= 19)
    for (var i: u64 = 0; i < n; i += 1) {
        var s: SmallString
        small_init(&s)
        small_append(&s, &_NONE[0], "douze octets")
        small_push(&s, &_NONE[0], u8(i))
        var t: slice<u8> = small_as_slice(&s)
        sum += t.len
    }
    return sum
}

// --- tests (cpu-lang test src/cpu_lang/lib/std/string.cl) ---

fn _string_is(s: ptr<String>, text: slice<u8>) -> bool {
    var t: slice<u8> = string_as_slice(s)
    return str_eq(t, text)
}

fn _small_is(s: ptr<SmallString>, text: slice<u8>) -> bool {
    var t: slice<u8> = small_as_slice(s)
    return str_eq(t, text)
}

global _AREA: [u64; 512]
global _REF: [u8; 4096]

test "String : ajouter, insérer, écrire un nombre" {
    var h: Heap
    heap_init(&h, 1 << 20)
    var s: String
    string_init(&s)
    string_append_or_exit(&s, &h, "total")
    var ok: bool = string_push(&s, &h, 58)
    assert(ok == 1)
    ok = string_write_u64(&s, &h, 18446744073709551615)
    assert(ok == 1)
    ok = string_write_u64(&s, &h, 0)
    assert(ok == 1)
    ok = string_insert(&s, &h, 5, " (u64) ")
    assert(ok == 1)
    ok = string_insert(&s, &h, 999, "!")
    assert(ok == 1)
    var same: bool = _string_is(&s, "total (u64) :184467440737095516150!")
    assert(same == 1)
    string_clear(&s)
    assert(s.bytes.len == 0)
    assert(s.bytes.cap == 64)
    string_free(&s, &h)
    assert(s.bytes.cap == 0)
    heap_release(&h)
}

test "String : une tranche d'elle-même, ajoutée ou insérée, sur place et en grandissant" {
    var h: Heap
    heap_init(&h, 1 << 20)
    var s: String
    string_init(&s)
    string_append_or_exit(&s, &h, "abcdef")
    var ok: bool = string_append(&s, &h, s.bytes.data, s.bytes.len)
    assert(ok == 1)
    var d: ptr<u8> = s.bytes.data
    ok = string_insert(&s, &h, 3, &d[2], 4)
    assert(ok == 1)
    var same: bool = _string_is(&s, "abccdefdefabcdef")
    assert(same == 1)
    for (var i: u64 = 0; i < 3; i += 1) {
        ok = string_append(&s, &h, s.bytes.data, s.bytes.len)
        assert(ok == 1)
    }
    assert(s.bytes.len == 128)
    d = s.bytes.data
    ok = string_insert(&s, &h, 0, &d[120], 8)
    assert(ok == 1)
    var t: slice<u8> = string_as_slice(&s)
    same = str_eq(t.ptr, 16, "fabcdefabccdefde", 16)
    assert(t.len == 136)
    assert(t.ptr[7] == 'f')
    heap_release(&h)
}

test "SmallString : 23 octets dans la struct, 24 sur le tas, et copiée" {
    var h: Heap
    heap_init(&h, 1 << 20)
    var s: SmallString
    small_init(&s)
    var ok: bool = small_append(&s, &h, "0123456789")
    assert(ok == 1)
    ok = small_append(&s, &h, "abcdefghijklm")
    assert(ok == 1)
    var on: bool = small_on_heap(&s)
    assert(on == 0)
    var t: SmallString
    @copy
    t = s
    ok = small_push(&t, &h, 'n')
    assert(ok == 1)
    on = small_on_heap(&t)
    assert(on == 1)
    var same: bool = _small_is(&t, "0123456789abcdefghijklmn")
    assert(same == 1)
    same = _small_is(&s, "0123456789abcdefghijklm")
    assert(same == 1)
    var own: slice<u8> = small_as_slice(&s)
    ok = small_append(&s, &h, own)
    assert(ok == 1)
    same = _small_is(&s, "0123456789abcdefghijklm0123456789abcdefghijklm")
    assert(same == 1)
    small_clear(&s)
    ok = small_write_u64(&s, &h, 4)
    assert(ok == 1)
    var minus: i64 = -7
    ok = small_write_i64(&s, &h, minus)
    assert(ok == 1)
    same = _small_is(&s, "4-7")
    assert(same == 1)
    small_free(&s, &h)
    small_free(&t, &h)
    on = small_on_heap(&s)
    assert(on == 0)
    heap_release(&h)
}

test "les deux contre un tableau de référence" {
    var h: Heap
    heap_init(&h, 1 << 22)
    var s: String
    var w: SmallString
    string_init(&s)
    small_init(&w)
    var n: u64 = 0
    var x: u64 = 7
    var bad: u64 = 0
    for (var i: u64 = 0; i < 1500; i += 1) {
        x = x * 6364136223846793005 + 1442695040888963407
        var r: u64 = x >> 40
        var k: u64 = r & 31
        if (r & 480 == 0 || n + 32 > 4096) {
            string_clear(&s)
            small_clear(&w)
            n = 0
            if (r & 512 == 0) {
                string_free(&s, &h)
                small_free(&w, &h)
            }
        }
        if (r & 1024 == 0) {
            var c: u8 = u8(r >> 11)
            string_push(&s, &h, c)
            small_push(&w, &h, c)
            _REF[n] = c
            n += 1
        } else {
            var src: ptr<u8> = &_REF[2000 + k]
            copy(u8, &_REF[n], src, k)
            string_append(&s, &h, &_REF[n], k)
            small_append(&w, &h, &_REF[n], k)
            n += k
        }
        if (_string_is(&s, &_REF[0], n) == 0) {
            bad += 1
        }
        if (_small_is(&w, &_REF[0], n) == 0) {
            bad += 1
        }
    }
    assert(bad == 0)
    heap_release(&h)
}

test "le tas refuse : la chaîne est intacte" {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&_AREA[0]), 4096)
    var s: String
    string_init(&s)
    var ok: bool = 1
    var n: u64 = 0
    while (ok == 1) {
        ok = string_push(&s, &h, 'x')
        n += 1
    }
    assert(s.bytes.len == n - 1)
    ok = string_insert(&s, &h, 0, &_REF[0], 4000)
    assert(ok == 0)
    assert(s.bytes.len == n - 1)
    var w: SmallString
    small_init(&w)
    ok = small_append(&w, &h, "court")
    assert(ok == 1)
    ok = small_append(&w, &h, &_REF[0], 4000)
    assert(ok == 0)
    var same: bool = _small_is(&w, "court")
    assert(same == 1)
}

test "Un flottant écrit à la fin, et relu" {
    var h: Heap
    heap_init(&h, 1 << 20)
    var s: String
    string_init(&s)
    var w: SmallString
    small_init(&w)
    var ok: bool = string_append(&s, &h, "x = ")
    ok = string_write_f64(&s, &h, 0.1)
    assert(ok == 1)
    var same: bool = _string_is(&s, "x = 0.1")
    assert(same == 1)
    ok = small_write_f64(&w, &h, 1234.5)
    ok = small_append(&w, &h, " ")
    ok = small_write_f64(&w, &h, 100.0)
    same = _small_is(&w, "1234.5 100.0")
    assert(same == 1)
    ok = string_append(&s, &h, " ")
    ok = string_write_f32(&s, &h, 0.1)                   // en f64 : 0.10000000149011612
    same = _string_is(&s, "x = 0.1 0.1")
    assert(same == 1)
    ok = small_append(&w, &h, " ")
    ok = small_write_f32(&w, &h, 2.5)
    same = _small_is(&w, "1234.5 100.0 2.5")
    assert(same == 1)
    var x: f64 = 1.0
    for (var i: u64 = 0; i < 200; i += 1) {              // la chaîne grandit plusieurs fois
        x = x / 3.0
        var from: u64 = s.bytes.len
        ok = string_write_f64(&s, &h, x)
        assert(ok == 1)
        var data: ptr<u8> = s.bytes.data
        var (y: f64, used: u64) = float_parse(&data[from], s.bytes.len - from)
        assert(y == x)
        assert(used == s.bytes.len - from)
    }
    string_free(&s, &h)
    small_free(&w, &h)
    heap_release(&h)
}
