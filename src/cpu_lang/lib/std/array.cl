// std.array : Vec<T>, un tableau qui grandit.
//
//   import std.array
//   var h: Heap
//   heap_init(&h, 1 << 30)                        // std.alloc : un plafond de 1 Gio
//   var v: Vec<u64>
//   vec_init(u64, &v)                             // vide : rien d'alloué
//   if (vec_push(u64, &v, &h, 42) == 0) { ... }   // 0 : le tas refuse, v est intact
//   vec_push_or_exit(u64, &v, &h, 43)             // un script : s'arrêter, écrit exprès
//   var last: Option<u64> = vec_pop(u64, &v)      // None : vide
//   var xs: slice<u64> = vec_slice(u64, &v)       // pour parcourir, trier, sommer
//   vec_free(u64, &v, &h)
//   vec_drop(Node, &owned, &h)                    // un Vec<own<Node>> : chaque élément par Drop
//
// Décisions (#281) : le tas est passé à chaque appel qui peut allouer (toujours le même pour un
// Vec, ce n'est pas vérifié) ; l'échec est rendu, jamais un arrêt caché.
//
// Plein, il double sa capacité : un bloc neuf, une copie, l'ancien rendu au tas. n push copient
// moins de 2n éléments en tout. Le premier bloc fait 64 octets (une place si T est plus grand).
// Une adresse ou une tranche de v n'est donc valable que jusqu'au prochain appel qui prend le tas.
//
// Le chemin rapide de vec_push : len == cap ?, l'élément écrit, len écrit. Il est copié chez
// l'appelant (@inline ; `noinline vec_push(...)` garde l'appel), agrandir reste une fonction à
// part. Après vec_reserve, vec_push_reserved n'a plus de test.
//
// Une struct se donne par valeur et se copie (vec_push) ; pour la lire ou la changer sur place,
// vec_ptr. vec_at et vec_pop rendent une valeur : une struct y est copiée.
@safety(ptr)
import std.alloc
import std.mem
import std.option
import std.sys

struct Vec(comptime T: type) {
    data: ptr<T>
    len: u64
    cap: u64
}

fn vec_init(comptime T: type, v: ptr<Vec<T>>) {
    unsafe { v[0].data = ptr<T>(align_of(T)) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    v[0].len = 0
    v[0].cap = 0
}

// Rendre le bloc au tas ; v redevient vide et peut resservir.
fn vec_free(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>) {
    if (v[0].cap != 0) {
        dealloc(T, h, v[0].data, v[0].cap)
    }
    vec_init(T, v)
}

// Un Vec<own<T>> (#660) : chaque élément par T.drop (std.alloc, Drop), puis le tableau. Il se
// remplit par vec_push(own<T>, &v, h, x), qui consomme x.
fn vec_drop(comptime T: Drop, v: ptr<Vec<own<T>>>, h: ptr<Heap>) {
    var d: ptr<ptr<T>> = v[0].data
    var n: u64 = v[0].len
    for (var i: u64 = 0; i < n; i += 1) {
        T.drop(own(d[i]), h)
    }
    vec_free(ptr<T>, v, h)
}

// --- grandir --------------------------------------------------------------------------------

// La capacité suivante : le double, au moins need
fn _vec_next(cap: u64, need: u64, size: u64) -> u64 {
    var next: u64 = cap * 2
    if (next == 0) {
        next = 64 / size
    }
    if (next < need) {
        next = need
    }
    return next
}

// Un bloc de cap places, les éléments de v puis n éléments de more copiés, et seulement ensuite
// l'ancien bloc rendu : more peut être une tranche de v. 0 : refusé, v intact.
fn _vec_move(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, cap: u64, more: ptr<T>, n: u64) -> bool {
    var o: Option<ptr<T>> = alloc(T, h, cap)
    if (o.tag == Option.None) {
        return 0
    }
    var p: ptr<T> = o.Some
    var len: u64 = v[0].len
    copy(T, p, v[0].data, len)
    unsafe { copy(T, &p[len], more, n) }
    if (v[0].cap != 0) {
        dealloc(T, h, v[0].data, v[0].cap)
    }
    v[0].data = p
    v[0].len = len + n
    v[0].cap = cap
    return 1
}

// De la place pour more éléments de plus, d'un seul coup. 0 : refusé, v intact.
fn vec_reserve(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, more: u64) -> bool {
    var len: u64 = v[0].len
    if (more <= v[0].cap - len) {
        return 1
    }
    if (more > HEAP_MAX_BYTES) {
        return 0                     // len + more déborderait
    }
    var cap: u64 = _vec_next(v[0].cap, len + more, size_of(T))
    return _vec_move(T, v, h, cap, v[0].data, 0)
}

// --- ajouter --------------------------------------------------------------------------------

fn _vec_push_slow(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, x: T) -> bool {
    if (vec_reserve(T, v, h, 1) == 0) {
        return 0
    }
    vec_push_reserved(T, v, x)
    return 1
}

// x à la fin. 0 : le tas refuse, v intact.
@inline
fn vec_push(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, x: T) -> bool {
    var n: u64 = v[0].len
    @cold                         // plein : de plus en plus rare, la capacité double
    if (n == v[0].cap) {
        return tail _vec_push_slow(T, v, h, x)
    }
    var d: ptr<T> = v[0].data
    @copy
    unsafe { d[n] = x }
    v[0].len = n + 1
    return 1
}

// Pour un script : s'arrêter si la mémoire manque, écrit exprès à l'appel.
fn vec_push_or_exit(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, x: T) {
    if (vec_push(T, v, h, x) == 0) {
        sys_write(2, "std.array: mémoire refusée (plafond du tas ou noyau)\n", 55)
        sys_exit_group(12)
    }
}

// x à la fin, la place déjà réservée par vec_reserve. Sans elle, l'écriture sort du bloc : ce
// n'est pas vérifié.
@inline
fn vec_push_reserved(comptime T: type, v: ptr<Vec<T>>, x: T) {
    var n: u64 = v[0].len
    var d: ptr<T> = v[0].data
    @copy
    unsafe { d[n] = x }
    v[0].len = n + 1
}

// n places de plus à la fin, comptées dans len : l'adresse de la première, None si le tas refuse
// (v intact). Leur contenu est à écrire. Pour remplir en boucle un Vec reçu par adresse : len n'est
// écrit qu'une fois, là où chaque vec_push relit celui du précédent.
fn vec_grow(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, n: u64) -> Option<ptr<T>> {
    if (vec_reserve(T, v, h, n) == 0) {
        return Option.None
    }
    var len: u64 = v[0].len
    v[0].len = len + n
    var d: ptr<T> = v[0].data
    unsafe { return Option.Some(&d[len]) }
}

// Tous les éléments de xs à la fin ; xs peut être une tranche de v. 0 : refusé, v intact.
fn vec_extend(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, xs: slice<T>) -> bool {
    var len: u64 = v[0].len
    var n: u64 = xs.len
    if (n > v[0].cap - len) {
        var cap: u64 = _vec_next(v[0].cap, len + n, size_of(T))
        return tail _vec_move(T, v, h, cap, xs.ptr, n)
    }
    var d: ptr<T> = v[0].data
    v[0].len = len + n
    unsafe { copy(T, &d[len], xs.ptr, n) }
    return 1
}

// --- lire, retirer --------------------------------------------------------------------------

// Les éléments, sans copie
@inline
fn vec_slice(comptime T: type, v: ptr<Vec<T>>) -> slice<T> {
    unsafe { return slice(v[0].data, v[0].len) }
}

// L'élément i, None hors du tableau
@inline
fn vec_at(comptime T: type, v: ptr<Vec<T>>, i: u64) -> Option<T> {
    if (i >= v[0].len) {
        return Option.None
    }
    var d: ptr<T> = v[0].data
    unsafe { return Option.Some(d[i]) }
}

// L'adresse de l'élément i, None hors du tableau
@inline
fn vec_ptr(comptime T: type, v: ptr<Vec<T>>, i: u64) -> Option<ptr<T>> {
    if (i >= v[0].len) {
        return Option.None
    }
    var d: ptr<T> = v[0].data
    unsafe { return Option.Some(&d[i]) }
}

// Le dernier élément, retiré. None : v est vide.
@inline
fn vec_pop(comptime T: type, v: ptr<Vec<T>>) -> Option<T> {
    var n: u64 = v[0].len
    if (n == 0) {
        return Option.None
    }
    n -= 1
    v[0].len = n
    var d: ptr<T> = v[0].data
    unsafe { return Option.Some(d[n]) }
}

// Garder les n premiers éléments (tous s'il y en a moins) ; la capacité ne change pas.
fn vec_truncate(comptime T: type, v: ptr<Vec<T>>, n: u64) {
    if (n < v[0].len) {
        v[0].len = n
    }
}

// Le contrat du chemin rapide : v est posé sur un tableau global assez grand, il ne grandit pas.
// v est locale : ses champs sont en registres pendant la boucle (#393).
global _FILL: [u64; 2048]

@data(n = 1000)
fn vec_fill(n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&_FILL[0]), 0)     // refuse tout
    var v: Vec<u64>
    v.data = &_FILL[0]
    v.len = 0
    v.cap = 2048
    var i: u64 = 0
    @expect(branches_per_iter == 2)       // len == cap ?, et le saut de la boucle
    @expect(golden_cove: cycles_per_iter <= 1.1)
    @expect(gracemont: cycles_per_iter <= 2.2)
    @expect(neoverse_n2: cycles_per_iter <= 1.6)
    while (i < n) {
        vec_push(u64, &v, &h, i)
        i += 1
    }
    return v.len
}

// --- tests (cpu-lang test src/cpu_lang/lib/std/array.cl) ---

struct _Token {
    start: u32
    len: u32
    value: u64
    kind: u8
}

test "pousser, relire, retirer" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var v: Vec<u64>
    vec_init(u64, &v)
    var none: Option<u64> = vec_pop(u64, &v)
    assert(none.tag == Option.None)
    var i: u64 = 0
    while (i < 100000) {
        assert(vec_push(u64, &v, &h, i * 3))
        i += 1
    }
    assert(v.len == 100000)
    assert(v.cap == 131072)
    i = 0
    while (i < 100000) {
        var o: Option<u64> = vec_at(u64, &v, i)
        assert(o.tag == Option.Some)
        assert(o.Some == i * 3)
        i += 1
    }
    var out: Option<u64> = vec_at(u64, &v, 100000)
    assert(out.tag == Option.None)
    var last: Option<u64> = vec_pop(u64, &v)
    assert(last.Some == 299997)
    assert(v.len == 99999)
    vec_truncate(u64, &v, 4)
    vec_truncate(u64, &v, 10)
    assert(v.len == 4)
    var xs: slice<u64> = vec_slice(u64, &v)
    var s: u64 = 0
    s = sum(x in xs) x
    assert(s == 18)
    vec_free(u64, &v, &h)
    assert(v.cap == 0)
    vec_push_or_exit(u64, &v, &h, 5)          // resservi après vec_free
    assert(v.len == 1)
    heap_release(&h)
}

test "des éléments étroits et des flottants" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var b: Vec<u8>
    vec_init(u8, &b)
    var f: Vec<f64>
    vec_init(f64, &f)
    var i: u64 = 0
    while (i < 1000) {
        assert(vec_push(u8, &b, &h, u8(i & 255)))
        assert(vec_push(f64, &f, &h, f64(i) * 0.5))
        i += 1
    }
    assert(b.cap == 1024)
    var o: Option<u8> = vec_at(u8, &b, 300)
    assert(o.Some == 44)
    var g: Option<f64> = vec_pop(f64, &f)
    assert(g.Some == 499.5)
    heap_release(&h)
}

test "des structs, changées sur place" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var v: Vec<_Token>
    vec_init(_Token, &v)
    var t: _Token
    var i: u64 = 0
    while (i < 100) {
        t.start = u32(i * 10)
        t.len = 2
        t.value = i * i
        t.kind = u8(i & 7)
        assert(vec_push(_Token, &v, &h, t))
        i += 1
    }
    var o: Option<ptr<_Token>> = vec_ptr(_Token, &v, 57)
    assert(o.tag == Option.Some)
    var p: ptr<_Token> = o.Some
    assert(p[0].start == 570)
    assert(p[0].value == 3249)
    assert(p[0].kind == 1)
    p[0].len = 9
    o = vec_ptr(_Token, &v, 57)
    p = o.Some
    assert(p[0].len == 9)
    o = vec_ptr(_Token, &v, 100)
    assert(o.tag == Option.None)
    heap_release(&h)
}

test "réserver, puis pousser sans test" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var v: Vec<u32>
    vec_init(u32, &v)
    assert(vec_reserve(u32, &v, &h, 1000))
    assert(v.cap == 1000)
    var d: ptr<u32> = v.data
    var i: u64 = 0
    while (i < 1000) {
        vec_push_reserved(u32, &v, u32(i))
        i += 1
    }
    assert(v.data == d)                       // rien n'a bougé
    assert(vec_reserve(u32, &v, &h, 0))
    assert(v.cap == 1000)
    assert(vec_reserve(u32, &v, &h, 1))
    assert(v.cap == 2000)
    assert(v.len == 1000)
    var o: Option<u32> = vec_at(u32, &v, 999)
    assert(o.Some == 999)
    var g: Option<ptr<u32>> = vec_grow(u32, &v, &h, 2)
    assert(g.tag == Option.Some)
    var two: ptr<u32> = g.Some
    two[0] = 7
    two[1] = 8
    assert(v.len == 1002)
    o = vec_pop(u32, &v)
    assert(o.Some == 8)
    o = vec_pop(u32, &v)
    assert(o.Some == 7)
    var all: u64 = 0 - 1
    assert(vec_reserve(u32, &v, &h, all) == 0)
    g = vec_grow(u32, &v, &h, all)
    assert(g.tag == Option.None)
    assert(v.len == 1000)
    heap_release(&h)
}

test "ajouter une tranche, même de soi-même" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var v: Vec<u64>
    vec_init(u64, &v)
    assert(vec_push(u64, &v, &h, 1))
    assert(vec_push(u64, &v, &h, 2))
    var xs: slice<u64> = vec_slice(u64, &v)
    var k: u64 = 0
    while (k < 12) {                          // 2, 4, 8... 8192 éléments : tantôt la place, tantôt non
        xs = vec_slice(u64, &v)
        assert(vec_extend(u64, &v, &h, xs))
        k += 1
    }
    assert(v.len == 8192)
    xs = vec_slice(u64, &v)
    var s: u64 = 0
    s = sum(x in xs) x
    assert(s == 12288)
    var i: u64 = 0
    while (i < 8192) {
        assert(xs[i] == (i & 1) + 1)
        i += 1
    }
    heap_release(&h)
}

test "le tas refuse : rien ne change" {
    var mem: [u64; 512]
    var h: Heap
    assert(heap_init_in(&h, ptr<u8>(&mem[0]), 4096))
    var v: Vec<u64>
    vec_init(u64, &v)
    var n: u64 = 0
    while (vec_push(u64, &v, &h, n) != 0 && n < 10000) {
        n += 1
    }
    assert(n < 512)
    assert(v.len == n)
    assert(v.cap == n)
    var xs: slice<u64> = vec_slice(u64, &v)
    assert(vec_extend(u64, &v, &h, xs) == 0)
    assert(vec_reserve(u64, &v, &h, 1) == 0)
    assert(v.len == n)
    var last: Option<u64> = vec_pop(u64, &v)
    assert(last.Some == n - 1)
    assert(vec_push(u64, &v, &h, 7))          // la place rendue ressert
}
