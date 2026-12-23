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
//
// rc<T, biased> (#100, comptage biaisé, Choi et al. 2018) : 32 octets devant la valeur, le
// propriétaire (le thread qui l'a créé : l'adresse de sa tls var _rc_me), le compte biaisé (ses
// références à lui, des instructions simples), le compte partagé (celles des autres threads,
// atomique), le tas. Une référence qui part dans un thread (un argument de spawn) passe du compte
// biaisé au partagé ; un rc<T, biased> ne se range pas en mémoire. Quand le compte biaisé tombe à
// 0, le propriétaire pose RC_MERGED sur le partagé : le dernier à 0 libère.
@safety(ptr)
import std.alloc

const RC_FROZEN = 4611686018427387904     // 2^62 : un compte qu'aucun rc_drop ne ramène à 0
const RC_MERGED = 2305843009213693952     // 2^61 : biased, le propriétaire n'a plus de référence

tls var _rc_me: u64                       // son adresse : le thread (biased)

/// un T neuf, compte 1, pris sur le tas h (arrêt si la mémoire manque) ; ses octets ne sont pas mis à 0
fn rc_new(comptime T: type, h: ptr<Heap>) -> rc<T> {
    var words: u64 = 2 + (size_of(T) + 7) / 8
    var p: ptr<u64> = alloc_or_exit(u64, h, words)
    p[0] = 1
    p[1] = u64(h)
    unsafe { return rc(ptr<T>(u64(p) + 16)) }
}

/// le compte de l'objet de x (1 : x est seul à le tenir)
fn rc_count(x: u64) -> u64 {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 16) }
    return c[0]
}

@inline
fn _rc_clone(comptime T: type, x: u64) -> rc<T> {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 16) }
    rc_inc(c[0])
    unsafe { return rc(ptr<T>(x)) }
}

@inline
fn _rc_clone_shared(comptime T: type, x: u64) -> rc<T> {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 16) }
    rc_inc(c[0], shared)
    unsafe { return rc(ptr<T>(x)) }
}

// le dernier lâcher : le bloc rendu au tas qui l'a donné
fn _rc_free(comptime T: type, x: u64) {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 16) }
    unsafe { var h: ptr<Heap> = ptr<Heap>(c[1]) }
    dealloc(u64, h, c, 2 + (size_of(T) + 7) / 8)
}

@inline
fn _rc_drop(comptime T: type, x: rc<T>) {
    var at: u64 = u64(raw(x))
    unsafe { var c: ptr<u64> = ptr<u64>(at - 16) }
    var n: u64 = rc_dec(c[0])
    @cold
    if (n == 0) {
        _rc_free(T, at)
    }
}

@inline
fn _rc_drop_shared(comptime T: type, x: rc<T>) {
    var at: u64 = u64(raw(x))
    unsafe { var c: ptr<u64> = ptr<u64>(at - 16) }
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
    unsafe { var c: ptr<u64> = ptr<u64>(x - 16) }
    var one: bool = c[0] == 1
    return one
}

@inline
fn _rc_unique_shared(x: u64) -> bool {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 16) }
    var n: u64 = atomic_load(c[0], acquire)       // les écritures des propriétaires partis, avant
    var one: bool = n == 1
    return one
}

// une copie neuve de l'objet de x, compte 1, sur le tas qui l'a donné
fn _rc_copy(comptime T: type, at: u64) -> ptr<u64> {
    unsafe { var c: ptr<u64> = ptr<u64>(at - 16) }
    unsafe { var h: ptr<Heap> = ptr<Heap>(c[1]) }
    var words: u64 = (size_of(T) + 7) / 8
    var p: ptr<u64> = alloc_or_exit(u64, h, 2 + words)
    p[0] = 1
    p[1] = u64(h)
    unsafe { var dst: ptr<u64> = ptr<u64>(u64(p) + 16) }
    unsafe { var src: ptr<u64> = ptr<u64>(at) }
    for (var k: u64 = 0; k < words; k += 1) {
        unsafe { dst[k] = src[k] }
    }
    return p
}

fn _rc_copied(comptime T: type, at: u64) -> u64 {
    var p: ptr<u64> = _rc_copy(T, at)
    unsafe { var c: ptr<u64> = ptr<u64>(at - 16) }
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
    unsafe { var c: ptr<u64> = ptr<u64>(at - 16) }
    @cold
    if (c[0] != 1) {                            // partagé : une copie
        unsafe { return rc(ptr<T>(_rc_copied(T, at))) }
    }
    unsafe { return rc(ptr<T>(at)) }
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
    unsafe { var c: ptr<u64> = ptr<u64>(at - 16) }
    c[0] += RC_FROZEN
    return at
}

fn _rc_freeze_shared(comptime T: type, x: rc<T>) -> u64 {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 16)
    var old: u64 = atomic_add(c[0], RC_FROZEN)
    return at
}

// --- rc<T, biased> (#100) ------------------------------------------------------------------------

@inline
fn _rc_self() -> u64 {
    return u64(&_rc_me)
}

/// un T neuf, compte biaisé 1, ce thread propriétaire
fn _rc_new_biased(comptime T: type, h: ptr<Heap>) -> rc<T> {
    var words: u64 = 4 + (size_of(T) + 7) / 8
    var p: ptr<u64> = alloc_or_exit(u64, h, words)
    p[0] = _rc_self()
    p[1] = 1
    p[2] = 0
    p[3] = u64(h)
    unsafe { return rc(ptr<T>(u64(p) + 32)) }
}

fn _rc_free_biased(comptime T: type, x: u64) {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 32) }
    unsafe { var h: ptr<Heap> = ptr<Heap>(c[3]) }
    dealloc(u64, h, c, 4 + (size_of(T) + 7) / 8)
}

@inline
fn _rc_clone_biased(comptime T: type, x: u64) -> rc<T> {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 32) }
    if (c[0] == _rc_self()) {
        unsafe { rc_inc(c[1]) }                            // le propriétaire : une instruction simple
    } else {
        unsafe { rc_inc(c[2], shared) }                    // un autre thread : atomique
    }
    unsafe { return rc(ptr<T>(x)) }
}

// une référence de plus, pour un autre thread (un argument de spawn) : toujours au compte partagé
@inline
fn _rc_clone_biased_remote(comptime T: type, x: u64) -> rc<T> {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 32) }
    unsafe { rc_inc(c[2], shared) }
    unsafe { return rc(ptr<T>(x)) }
}

// le compte biaisé tombé à 0 : RC_MERGED posé ; vrai si plus personne ne le tient
fn _rc_merge_biased(c: ptr<u64>) -> bool {
    unsafe { var old: u64 = atomic_add(c[2], RC_MERGED) }
    var last: bool = old == 0
    return last
}

// rc_drop : vrai si c'était la dernière référence (le bloc à rendre)
@inline
fn _rc_last_biased(x: u64) -> bool {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 32) }
    var last: bool = 0
    if (c[0] == _rc_self()) {
        unsafe { var n: u64 = rc_dec(c[1]) }
        @cold
        if (n == 0) {
            last = _rc_merge_biased(c)
        }
    } else {
        unsafe { var m: u64 = rc_dec(c[2], shared) }
        @cold
        if (m == RC_MERGED) {
            fence(acquire)
            last = 1
        }
    }
    return last
}

@inline
fn _rc_drop_biased(comptime T: type, x: rc<T>) {
    var at: u64 = u64(raw(x))
    var last: bool = _rc_last_biased(at)
    @cold
    if (last) {
        _rc_free_biased(T, at)
    }
}

// une référence qui part dans un autre thread (déplacée dans un spawn) : du compte biaisé au partagé
@inline
fn _rc_give_biased(comptime T: type, x: rc<T>) -> rc<T> {
    var at: u64 = u64(raw(x))
    unsafe { var c: ptr<u64> = ptr<u64>(at - 32) }
    if (c[0] == _rc_self()) {
        unsafe { rc_inc(c[2], shared) }
        unsafe { var n: u64 = rc_dec(c[1]) }
        @cold
        if (n == 0) {
            var last: bool = _rc_merge_biased(c)  // jamais vrai : la référence donnée compte
        }
    }
    unsafe { return rc(ptr<T>(at)) }
}

/// le compte (biaisé + partagé ; une photo, les autres threads comptent en même temps)
fn _rc_count_biased(x: u64) -> u64 {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 32) }
    unsafe { var raw_n: u64 = atomic_load(c[2], acquire) }
    var shared_n: u64 = raw_n & (RC_MERGED - 1)
    var mine: u64 = 0
    if (c[0] == _rc_self()) {
        unsafe { mine = c[1] }
    }
    return mine + shared_n
}

@inline
fn _rc_unique_biased(x: u64) -> bool {
    unsafe { var c: ptr<u64> = ptr<u64>(x - 32) }
    var one: bool = 0
    if (c[0] == _rc_self()) {
        unsafe { var n: u64 = atomic_load(c[2], acquire) }
        if (n == 0) {
            unsafe { one = c[1] == 1 }
        }
    } else {
        unsafe { var m: u64 = atomic_load(c[2], acquire) }
        one = m == RC_MERGED + 1
    }
    return one
}

@inline
fn _rc_free_unique_biased(comptime T: type, x: rc<T>) {
    _rc_free_biased(T, u64(raw(x)))
}

fn _rc_copied_biased(comptime T: type, at: u64) -> u64 {
    var c: ptr<u64> = ptr<u64>(at - 32)
    var h: ptr<Heap> = ptr<Heap>(c[3])
    var words: u64 = (size_of(T) + 7) / 8
    var p: ptr<u64> = alloc_or_exit(u64, h, 4 + words)
    p[0] = _rc_self()
    p[1] = 1
    p[2] = 0
    p[3] = u64(h)
    var dst: ptr<u64> = ptr<u64>(u64(p) + 32)
    var src: ptr<u64> = ptr<u64>(at)
    for (var k: u64 = 0; k < words; k += 1) {
        dst[k] = src[k]
    }
    var last: bool = _rc_last_biased(at)
    if (last) {                                 // les autres sont partis pendant la copie
        _rc_free_biased(T, at)
    }
    return u64(p) + 32
}

@inline
fn _rc_make_mut_biased(comptime T: type, x: rc<T>) -> rc<T> {
    var at: u64 = u64(raw(x))
    var one: bool = _rc_unique_biased(at)
    @cold
    if (!one) {
        return rc(ptr<T>(_rc_copied_biased(T, at)))
    }
    return rc(ptr<T>(at))
}

@inline
fn _rc_reuse_biased(comptime T: type, x: rc<T>, h: ptr<Heap>) -> rc<T> {
    var at: u64 = u64(raw(x))
    var one: bool = _rc_unique_biased(at)
    if (one) {
        var c: ptr<u64> = ptr<u64>(at - 32)
        c[0] = _rc_self()                       // seul : ce thread en devient le propriétaire
        c[1] = 1
        c[2] = 0
        return rc(ptr<T>(at))
    }
    var last: bool = _rc_last_biased(at)
    if (last) {
        _rc_free_biased(T, at)
    }
    return _rc_new_biased(T, h)
}

fn _rc_freeze_biased(comptime T: type, x: rc<T>) -> u64 {
    var at: u64 = u64(raw(x))
    var c: ptr<u64> = ptr<u64>(at - 32)
    var old: u64 = atomic_add(c[2], RC_FROZEN)  // le partagé jamais à RC_MERGED, le biaisé sans effet
    return at
}
