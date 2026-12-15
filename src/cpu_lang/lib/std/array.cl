// std.array : un tableau qui grandit (push / pop / accès vérifié), d'éléments d'une taille.
//
//   import std.array
//   var a: Array
//   array_init(&a, size_of(Token), 16)             // éléments de Token, 16 places pour commencer
//   var t: ptr<Token> = ptr<Token>(array_push(&a))  // l'adresse de la nouvelle case
//   t[0].kind = 3
//   var u: ptr<Token> = ptr<Token>(array_at(&a, 0))
//
//   var st: Array                                   // une pile de valeurs (u64) :
//   array_init(&st, 8, 64)
//   array_push_u64(&st, 42)
//   var v: u64 = array_pop_u64(&st)
//
// Le chemin rapide est écrit ici : push = une comparaison (len == cap ?), une adresse, une
// addition ; at / pop vérifient l'indice (une comparaison, un branchement jamais pris), un
// indice hors du tableau arrête le programme (message sur stderr). Plein, le tableau double
// sa capacité par realloc (libc : le bloc peut changer d'adresse, une adresse rendue par
// array_push / array_at n'est valable que jusqu'au push suivant). Doubler garde le coût moyen
// d'un push constant : n push copient moins de 2n éléments en tout. L'agrandissement est dans
// une fonction à part (_array_push_slow) : si push appelait array_grow puis écrivait, a, n et
// v devraient survivre à l'appel, dans des registres callee-saved sauvegardés à chaque push
// (3 push + 3 pop, même quand rien ne grandit).

import std.libc

struct Array {
    data: ptr<u8>
    len: u64
    cap: u64
    elem: u64
}

fn array_init(a: ptr<Array>, elem: u64, cap: u64) {
    var c: u64 = cap
    if (c == 0) {
        c = 1
    }
    var p: ptr<u8> = alloc_u8(c * elem)
    a[0].data = p
    a[0].len = 0
    a[0].cap = c
    a[0].elem = elem
}

fn array_free(a: ptr<Array>) {
    free(a[0].data)
    a[0].data = 0
    a[0].len = 0
    a[0].cap = 0
}

fn array_clear(a: ptr<Array>) {
    a[0].len = 0
}

fn array_len(a: ptr<Array>) -> u64 {
    return a[0].len
}

// la capacité doublée : rare, par la libc (realloc copie si le bloc ne peut pas grandir sur place)
fn array_grow(a: ptr<Array>) {
    var cap: u64 = a[0].cap * 2
    var p: ptr<u8> = realloc(a[0].data, cap * a[0].elem)
    if (p == 0) {
        write(2, "std.array: plus de mémoire\n", 28)
        abort()
    }
    a[0].data = p
    a[0].cap = cap
}

// plein : agrandir, puis la case (à part : le chemin rapide n'a rien à garder à travers un
// appel, donc aucun registre callee-saved à sauvegarder)
fn _array_push_slow(a: ptr<Array>) -> ptr<u8> {
    array_grow(a)
    return array_push(a)
}

// une case de plus à la fin : son adresse (son contenu n'est pas initialisé)
fn array_push(a: ptr<Array>) -> ptr<u8> {
    var n: u64 = a[0].len
    if (n == a[0].cap) {
        return _array_push_slow(a)
    }
    a[0].len = n + 1
    var at: u64 = n * a[0].elem
    var p: ptr<u8> = a[0].data
    p += at
    return p
}

fn _array_bounds(i: u64, n: u64) {
    if (i >= n) {
        write(2, "std.array: indice hors du tableau\n", 34)
        abort()
    }
}

// l'adresse de la case i (vérifiée : i < len)
fn array_at(a: ptr<Array>, i: u64) -> ptr<u8> {
    _array_bounds(i, a[0].len)
    var at: u64 = i * a[0].elem
    var p: ptr<u8> = a[0].data
    p += at
    return p
}

// la dernière case retirée : son adresse (valable jusqu'au push suivant)
fn array_pop(a: ptr<Array>) -> ptr<u8> {
    var n: u64 = a[0].len
    _array_bounds(0, n)
    n -= 1
    a[0].len = n
    var at: u64 = n * a[0].elem
    var p: ptr<u8> = a[0].data
    p += at
    return p
}

// --- éléments u64 (elem = 8) : une pile de valeurs, des indices, des pointeurs -------------

fn _array_push_u64_slow(a: ptr<Array>, v: u64) {
    array_grow(a)
    array_push_u64(a, v)
}

fn array_push_u64(a: ptr<Array>, v: u64) {
    var n: u64 = a[0].len
    if (n == a[0].cap) {
        _array_push_u64_slow(a, v)
        return
    }
    var d: ptr<u64> = ptr<u64>(a[0].data)
    d[n] = v
    a[0].len = n + 1
}

fn array_get_u64(a: ptr<Array>, i: u64) -> u64 {
    _array_bounds(i, a[0].len)
    var d: ptr<u64> = ptr<u64>(a[0].data)
    return d[i]
}

fn array_set_u64(a: ptr<Array>, i: u64, v: u64) {
    _array_bounds(i, a[0].len)
    var d: ptr<u64> = ptr<u64>(a[0].data)
    d[i] = v
}

fn array_pop_u64(a: ptr<Array>) -> u64 {
    var n: u64 = a[0].len
    _array_bounds(0, n)
    n -= 1
    a[0].len = n
    var d: ptr<u64> = ptr<u64>(a[0].data)
    return d[n]
}

// la somme des éléments u64 : une boucle que le simulateur suit (contrat par cœur)
@data(n = 4096)
fn array_sum_u64(d: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 1.5)
    @expect(gracemont: cycles_per_iter <= 1.7)  // mesuré 1,37, simulé 1,62 (port choisi à l'allocation)
    while (i < n) {
        s += d[i]
        i += 1
    }
    return s
}
