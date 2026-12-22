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
// Le bloc : 16 octets devant la valeur, le compte puis le tas qui l'a donné.

import std.alloc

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
