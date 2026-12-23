// std.pool : des objets d'un type, libérables un par un, pris à un tas (std.alloc), sans libc.
//
//   import std.pool
//   var h: Heap
//   heap_init(&h, 1 << 30)
//   var pl: Pool
//   pool_init(&pl, &h)
//   var o: Option<ptr<Node>> = pool_alloc(Node, &pl)  // None : le tas refuse
//   pool_free(Node, &pl, n)                           // le bloc revient en tête de la liste libre
//   pool_release(Node, &pl)                           // les blocs libres rendus au tas
//
// Un bloc libéré garde l'adresse du libéré précédent dans ses 8 premiers octets : la liste
// libre ne coûte aucune mémoire (un bloc du tas fait au moins 16 o). pool_alloc reprend le
// dernier libéré (LIFO : encore dans le cache), sans calculer de classe : une lecture et une
// écriture ; sinon il demande un bloc au tas. Libérer : une lecture, deux écritures. Le même
// pool sert toujours le même type : chaque appel le nomme (pool_alloc(Node, &pl)).
@safety(ptr)
import std.alloc

struct Pool {
    heap: ptr<Heap>
    head: u64      // le dernier bloc libéré (0 : aucun)
    live: u64      // objets alloués moins libérés
}

fn pool_init(p: ptr<Pool>, h: ptr<Heap>) {
    p[0].heap = h
    p[0].head = 0
    p[0].live = 0
}

fn pool_alloc(comptime T: type, p: ptr<Pool>) -> Option<ptr<T>> {
    var b: u64 = p[0].head
    if (b != 0) {                                  // un bloc libéré : le réutiliser
        var link: ptr<u64> = ptr<u64>(b)
        comptime if (CL_TESTING == 1) {
            _vg(VG_DEFINED, b, 8, 0, 0)    // valgrind : le lien d'un bloc libre se lit
        }
        p[0].head = link[0]
        p[0].live += 1
        comptime if (CL_TESTING == 1) {
            _vg(VG_MALLOCLIKE, b, size_of(T), 0, 0)
        }
        return Option.Some(ptr<T>(b))
    }
    var o: Option<ptr<T>> = alloc(T, p[0].heap, 1)
    if (o.tag == Option.Some) {
        p[0].live += 1
    }
    return o
}

fn pool_free(comptime T: type, p: ptr<Pool>, x: ptr<T>) {
    var old: u64 = p[0].head
    p[0].head = u64(x)
    var link: ptr<u64> = ptr<u64>(x)               // x n'est plus lu : le même registre
    link[0] = old
    p[0].live -= 1
    comptime if (CL_TESTING == 1) {
        _vg(VG_FREELIKE, u64(x), 0, 0, 0)
    }
}

// objets vivants (alloués moins libérés)
fn pool_live(p: ptr<Pool>) -> u64 {
    return p[0].live
}

// Les blocs libres rendus au tas (les vivants restent au pool).
fn pool_release(comptime T: type, p: ptr<Pool>) {
    var b: u64 = p[0].head
    while (b != 0) {
        var link: ptr<u64> = ptr<u64>(b)
        comptime if (CL_TESTING == 1) {
            _vg(VG_DEFINED, b, 8, 0, 0)
        }
        var next: u64 = link[0]
        comptime if (CL_TESTING == 1) {
            _vg(VG_MALLOCLIKE, b, size_of(T), 0, 0)    // rendu au tas comme un bloc vivant
        }
        dealloc(T, p[0].heap, ptr<T>(b), 1)
        b = next
    }
    p[0].head = 0
}
