// std.rc : rc<T>, un objet partagé par plusieurs propriétaires, libéré quand le dernier le lâche
// (#99). Son coût est écrit et compté : chaque prise est un rc_inc, chaque lâcher un rc_dec, et
// @expect(rc_ops_per_iter == 0) dit qu'une boucle n'en fait aucun.
//
//   import std.rc
//   var a: rc<Node> = rc_new(Node, &h)        // compte 1
//   a[0].key = 7                              // un rc<T> s'utilise comme un ptr<T>
//   var b: rc<Node> = rc_clone(a)             // compte 2 : rc_inc
//   rc_drop(a)                                // compte 1 : rc_dec
//   rc_drop(b)                                // compte 0 : rc_dec, puis le bloc rendu au tas
//
// Un rc<T> se consomme une fois sur chaque chemin, comme un own<T> (owns.py) : rc_drop, donné à
// un paramètre rc<T>, rendu, déplacé. rc_clone(a) ne consomme pas a. Le compilateur (rcs.py)
// retire ce qui ne sert à rien, et le dit :
// - un paramètre rc<T> que la fonction ne fait que lire, puis lâche, est emprunté : le rc_drop
//   de la fonction disparaît, et à l'appel f(rc_clone(a)) devient f(a) ;
// - b = rc_clone(a) ... rc_drop(b), a encore vivant après : b emprunte a, rien n'est compté ;
// - rc_clone(a) ... rc_drop(a), a plus lu entre les deux : b prend a, rien n'est compté.
// Le compteur est simple (add, ldr + add + str) tant qu'aucun rc<T> du type n'est donné à un
// thread ; sinon atomique pour ce type (lock add, ldadd), partout.
//
// Étape 2 :
// - rc_unique(a) : a est-il seul à tenir l'objet (compte 1) ;
// - b = rc_make_mut(a) : copie à l'écriture. Seul, a est rendu tel quel (une lecture, un test) ;
//   sinon une copie neuve, compte 1, et un rc_dec de l'ancien. Le compilateur sait souvent que a
//   est seul (rc_new juste avant, jamais cloné) : ni test ni copie ;
// - rc_drop(a) puis rc_new(T, h) dans le même bloc : le bloc de a est réutilisé s'il est seul ;
// - f = rc_freeze(a) : un immortel, rc<T, frozen>. Plus compté : rc_clone(f) est une copie,
//   rc_drop(f) rien ; en lecture seule ; se donne à un thread. Son compte reçoit 2^62 : les
//   propriétaires qu'il avait encore lâchent sans jamais atteindre 0 ;
// - un champ rc<U> (ou ?rc<U>) d'un T est lâché quand le dernier propriétaire du T part.
//
// Le bloc : 16 octets devant la valeur, le compte puis le tas qui l'a donné.

import std.alloc

const RC_FROZEN = 4611686018427387904     // 2^62 : un compte qu'aucun rc_drop ne ramène à 0

/// un T neuf, compte 1, pris sur le tas h (arrêt si la mémoire manque) ; ses octets ne sont pas mis à 0
fn rc_new(comptime T: type, h: ptr<Heap>) -> rc<T> {
    var words: u64 = 2 + (size_of(T) + 7) / 8
    var p: ptr<u64> = alloc_or_exit(u64, h, words)
    p[0] = 1
    p[1] = u64(h)
    return rc(ptr<T>(u64(p) + 16))
}

/// le compte de l'objet de x (1 : x est seul à le tenir)
fn rc_count(x: u64) -> u64 {
    var c: ptr<u64> = ptr<u64>(x - 16)
    return c[0]
}

@inline
fn _rc_clone(comptime T: type, x: u64) -> rc<T> {
    var c: ptr<u64> = ptr<u64>(x - 16)
    rc_inc(c[0])
    return rc(ptr<T>(x))
}

@inline
fn _rc_clone_shared(comptime T: type, x: u64) -> rc<T> {
    var c: ptr<u64> = ptr<u64>(x - 16)
    rc_inc(c[0], shared)
    return rc(ptr<T>(x))
}

// le dernier lâcher : le bloc rendu au tas qui l'a donné
fn _rc_free(comptime T: type, x: u64) {
    var c: ptr<u64> = ptr<u64>(x - 16)
    var h: ptr<Heap> = ptr<Heap>(c[1])
    dealloc(u64, h, c, 2 + (size_of(T) + 7) / 8)
}

@inline
fn _rc_drop(comptime T: type, x: rc<T>) {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    var n: u64 = rc_dec(c[0])
    @cold
    if (n == 0) {
        _rc_free(T, at)
    }
}

@inline
fn _rc_drop_shared(comptime T: type, x: rc<T>) {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    var n: u64 = rc_dec(c[0], shared)
    @cold
    if (n == 0) {
        fence(acquire)                          // les écritures des autres propriétaires, avant la libération
        _rc_free(T, at)
    }
}

/// le dernier lâcher d'un objet que le compilateur sait seul (rc_new, jamais cloné) : sans rc_dec
@inline
fn _rc_free_unique(comptime T: type, x: rc<T>) {
    _rc_free(T, u64(raw(x)))
}

@inline
fn _rc_unique(x: u64) -> bool {
    var c: ptr<u64> = ptr<u64>(x - 16)
    var one: bool = c[0] == 1
    return one
}

@inline
fn _rc_unique_shared(x: u64) -> bool {
    var c: ptr<u64> = ptr<u64>(x - 16)
    var n: u64 = atomic_load(c[0], acquire)       // les écritures des propriétaires partis, avant
    var one: bool = n == 1
    return one
}

// une copie neuve de l'objet de x, compte 1, sur le tas qui l'a donné
fn _rc_copy(comptime T: type, at: u64) -> ptr<u64> {
    var c: ptr<u64> = ptr<u64>(at - 16)
    var h: ptr<Heap> = ptr<Heap>(c[1])
    var words: u64 = (size_of(T) + 7) / 8
    var p: ptr<u64> = alloc_or_exit(u64, h, 2 + words)
    p[0] = 1
    p[1] = u64(h)
    var dst: ptr<u64> = ptr<u64>(u64(p) + 16)
    var src: ptr<u64> = ptr<u64>(at)
    for (var k: u64 = 0; k < words; k += 1) {
        dst[k] = src[k]
    }
    return p
}

fn _rc_copied(comptime T: type, at: u64) -> u64 {
    var p: ptr<u64> = _rc_copy(T, at)
    var c: ptr<u64> = ptr<u64>(at - 16)
    var n: u64 = rc_dec(c[0])                   // plus d'un propriétaire : n >= 1
    return u64(p) + 16
}

fn _rc_copied_shared(comptime T: type, at: u64) -> u64 {
    var p: ptr<u64> = _rc_copy(T, at)
    var c: ptr<u64> = ptr<u64>(at - 16)
    var n: u64 = rc_dec(c[0], shared)
    if (n == 0) {                               // les autres sont partis pendant la copie
        fence(acquire)
        _rc_free(T, at)
    }
    return u64(p) + 16
}

@inline
fn _rc_make_mut(comptime T: type, x: rc<T>) -> rc<T> {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    @cold
    if (c[0] != 1) {                            // partagé : une copie
        return rc(ptr<T>(_rc_copied(T, at)))
    }
    return rc(ptr<T>(at))
}

@inline
fn _rc_make_mut_shared(comptime T: type, x: rc<T>) -> rc<T> {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    var n: u64 = atomic_load(c[0], acquire)
    @cold
    if (n != 1) {
        return rc(ptr<T>(_rc_copied_shared(T, at)))
    }
    return rc(ptr<T>(at))
}

// rc_drop(x) puis rc_new(T, h) : seul, le bloc de x sert tel quel ; sinon un de moins, et un neuf
@inline
fn _rc_reuse(comptime T: type, x: rc<T>, h: ptr<Heap>) -> rc<T> {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    if (c[0] == 1) {
        return rc(ptr<T>(at))
    }
    var n: u64 = rc_dec(c[0])
    return rc_new(T, h)
}

@inline
fn _rc_reuse_shared(comptime T: type, x: rc<T>, h: ptr<Heap>) -> rc<T> {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    var n: u64 = atomic_load(c[0], acquire)
    if (n == 1) {
        return rc(ptr<T>(at))
    }
    var left: u64 = rc_dec(c[0], shared)
    if (left == 0) {
        fence(acquire)
        _rc_free(T, at)
    }
    return rc_new(T, h)
}

/// un immortel : jamais libéré, plus compté
fn _rc_freeze(comptime T: type, x: rc<T>) -> u64 {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    c[0] += RC_FROZEN
    return at
}

fn _rc_freeze_shared(comptime T: type, x: rc<T>) -> u64 {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    var old: u64 = atomic_add(c[0], RC_FROZEN)
    return at
}
