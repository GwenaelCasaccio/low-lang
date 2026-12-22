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
//   cpu-lang test examples/rc.cl     sur x86-64 et aarch64
//   cpu-lang sim examples/rc.cl      les deux boucles : 0 et 2 opérations par tour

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
