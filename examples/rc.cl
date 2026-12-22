// rc<T> sans coût caché (std.rc, #99) : un objet à plusieurs propriétaires, libéré par le dernier.
//
// Chaque prise (rc_clone) et chaque lâcher (rc_drop) sont écrits. Le compilateur retire ce qui
// ne sert à rien et le dit (cpu-lang sim : les lignes « emprunte », « retirés ») :
// - norm1 ne fait que lire son paramètre puis le lâcher : il est emprunté. Dans reads,
//   norm1(rc_clone(m)) devient norm1(m) : la boucle ne compte rien, @expect(rc_ops_per_iter == 0) ;
// - keep rend son paramètre : il le consomme vraiment. reads_kept compte deux opérations par
//   tour (rc_inc, rc_dec), et le dit : @expect(rc_ops_per_iter == 2).
//
// Le compteur est écrit dans le type : rc<T> compte avec des instructions simples (add ;
// ldr + add + str), rc<T, shared> avec des atomiques (lock add ; ldadd). Donner un rc<T> à un
// thread est refusé. Ici quatre threads prennent et lâchent la même table 10 000 fois chacun :
// à la fin, le compte est revenu à 1.
//
// Étape 2 : ce qui ne compte rien quand l'objet est seul, et ce qui ne compte plus jamais.
// - edit : rc_make_mut(a) juste après rc_new : a est seul, ni test ni copie ; le rc_drop qui
//   suit rend le bloc sans rc_dec. cow : a a un autre propriétaire, rc_make_mut copie ;
// - replace : rc_drop(cur) puis cur = rc_new(...) à chaque tour. cur est seul avant la boucle et
//   à la fin de chaque tour : son bloc est réutilisé tel quel, @expect(rc_ops_per_iter == 0) ;
// - scale : un immortel (rc_freeze) lu par quatre threads, rc_clone et rc_drop sans effet ;
// - chain : une liste de ?rc<Link> dont chaque maillon tient la même feuille ; le dernier
//   rc_drop de la tête suit la liste par une boucle et lâche chaque feuille.
//
//   cpu-lang test examples/rc.cl     sur x86-64 et aarch64
//   cpu-lang sim examples/rc.cl      les boucles : 0, 2 et 0 opérations par tour

import std.rc
import std.thread

struct Mesh {
    x: u64
    y: u64
    z: u64
}

// lit puis lâche : emprunté, son rc_drop retiré
fn norm1(m: rc<Mesh>) -> u64 {
    var s: u64 = m[0].x + m[0].y + m[0].z
    rc_drop(m)
    return s
}

// le rend : un vrai propriétaire, rien n'est retiré
fn keep(m: rc<Mesh>) -> rc<Mesh> {
    return m
}

// une boucle qui ne fait que lire : aucune opération de compteur
@data(n = 1000)
fn reads(m: rc<Mesh>, n: u64) -> u64 {
    var total: u64 = 0
    @expect(rc_ops_per_iter == 0)
    for (var i: u64 = 0; i < n; i += 1) {
        total += norm1(rc_clone(m))
    }
    rc_drop(m)
    return total
}

// la même, avec un propriétaire de plus à chaque tour : rc_inc puis rc_dec
@data(n = 1000)
fn reads_kept(m: rc<Mesh>, n: u64) -> u64 {
    var total: u64 = 0
    @expect(rc_ops_per_iter == 2)
    for (var i: u64 = 0; i < n; i += 1) {
        var k: rc<Mesh> = keep(rc_clone(m))
        total += k[0].x
        rc_drop(k)
    }
    rc_drop(m)
    return total
}

struct Table {
    sum: u64
    _t: [u64; 7]
}

fn keep_shared(t: rc<Table, shared>) -> rc<Table, shared> {
    return t
}

// un thread : rounds prises et lâchers de la table, un compteur atomique
fn worker(t: rc<Table, shared>, rounds: u64) {
    for (var i: u64 = 0; i < rounds; i += 1) {
        var mine: rc<Table, shared> = keep_shared(rc_clone(t))
        var s: u64 = mine[0].sum
        rc_drop(mine)
    }
    rc_drop(t)
}

// quatre threads, chacun son propriétaire ; rend le compte après le join (1 : celui de t)
fn shared_by_4(t: rc<Table, shared>, rounds: u64) -> u64 {
    scope {
        spawn(stack = 16384) worker(rc_clone(t), rounds)
        spawn(stack = 16384) worker(rc_clone(t), rounds)
        spawn(stack = 16384) worker(rc_clone(t), rounds)
        spawn(stack = 16384) worker(rc_clone(t), rounds)
    }
    var n: u64 = rc_count(t)
    rc_drop(t)
    return n
}

// seul : rc_make_mut ne teste ni ne copie, rc_drop rend le bloc sans rc_dec
fn edit(h: ptr<Heap>) -> u64 {
    var a: rc<Mesh> = rc_new(Mesh, h)
    a[0].x = 1
    a[0].y = 2
    var b: rc<Mesh> = rc_make_mut(a)
    b[0].z = 3
    var s: u64 = b[0].x + b[0].y + b[0].z
    rc_drop(b)
    return s
}

// partagé : rc_make_mut copie, l'autre propriétaire garde l'ancienne valeur
fn cow(a: rc<Mesh>) -> u64 {
    var old: rc<Mesh> = rc_clone(a)
    var b: rc<Mesh> = rc_make_mut(a)
    b[0].x = 100
    var s: u64 = old[0].x + b[0].x
    rc_drop(b)
    rc_drop(old)
    return s
}

// une valeur remplacée à chaque tour : le bloc de cur réutilisé, sans test ni rc_dec
@data(n = 1000)
fn replace(h: ptr<Heap>, n: u64) -> u64 {
    var cur: rc<Mesh> = rc_new(Mesh, h)
    cur[0].x = 0
    @expect(rc_ops_per_iter == 0)
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = cur[0].x
        rc_drop(cur)
        cur = rc_new(Mesh, h)
        cur[0].x = x + 1
    }
    var r: u64 = cur[0].x
    rc_drop(cur)
    return r
}

// un immortel : se donne à un thread, ne compte rien, ne s'écrit pas
fn scale_part(m: rc<Mesh, frozen>, rounds: u64, out: ptr<u64>) {
    var s: u64 = 0
    for (var i: u64 = 0; i < rounds; i += 1) {
        var mine: rc<Mesh, frozen> = rc_clone(m)
        s += mine[0].x
        rc_drop(mine)
    }
    out[0] = s
}

fn scale(m: rc<Mesh, frozen>, rounds: u64) -> u64 {
    var parts: [u64; 4]
    scope {
        spawn(stack = 16384) scale_part(m, rounds, &parts[0])
        spawn(stack = 16384) scale_part(m, rounds, &parts[1])
        spawn(stack = 16384) scale_part(m, rounds, &parts[2])
        spawn(stack = 16384) scale_part(m, rounds, &parts[3])
    }
    return parts[0] + parts[1] + parts[2] + parts[3]
}

struct Link {
    key: u64
    leaf: rc<Mesh>
    next: ?rc<Link>
}

// n maillons, chacun un propriétaire de la feuille ; rend son compte avant et après la tête
fn chain(h: ptr<Heap>, leaf: rc<Mesh>, n: u64) -> u64 {
    var head: rc<Link> = rc_new(Link, h)
    head[0].key = 0
    head[0].leaf = rc_clone(leaf)
    head[0].next = 0
    for (var i: u64 = 1; i < n; i += 1) {
        var link: rc<Link> = rc_new(Link, h)
        link[0].key = i
        link[0].leaf = rc_clone(leaf)
        link[0].next = head
        head = link
    }
    var before: u64 = rc_count(leaf)
    rc_drop(head)                           // la liste suivie par une boucle, chaque feuille lâchée
    var after: u64 = rc_count(leaf)
    rc_drop(leaf)
    return before * 1000000 + after
}

test "deux propriétaires, puis un" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var a: rc<Mesh> = rc_new(Mesh, &h)
    a[0].x = 1
    a[0].y = 2
    a[0].z = 3
    var b: rc<Mesh> = rc_clone(a)
    assert(rc_count(b) == 2)
    rc_drop(a)
    assert(rc_count(b) == 1)
    var c: rc<Mesh> = rc_clone(b)
    assert(reads(c, 10) == 60)
    assert(reads_kept(b, 10) == 10)
}

test "quatre threads : le compte atomique revient à 1" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var t: rc<Table, shared> = rc_new(Table, &h)
    t[0].sum = 5
    assert(shared_by_4(t, 10000) == 1)
}

test "seul, partagé, remplacé" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    assert(edit(&h) == 6)
    var a: rc<Mesh> = rc_new(Mesh, &h)
    a[0].x = 5
    assert(cow(a) == 105)
    assert(replace(&h, 1000) == 1000)
}

test "un immortel, quatre threads" {
    var h: Heap
    assert(heap_init(&h, 1 << 20))
    var m: rc<Mesh> = rc_new(Mesh, &h)
    m[0].x = 2
    var f: rc<Mesh, frozen> = rc_freeze(m)
    assert(scale(f, 1000) == 8000)
}

test "une liste de 100 000 maillons, libérée par une boucle" {
    var h: Heap
    assert(heap_init(&h, 1 << 23))
    var leaf: rc<Mesh> = rc_new(Mesh, &h)
    assert(chain(&h, leaf, 100000) == 100001000001)
}
