// std.arena : allocation par incrément (bump), un bloc pris à un tas (std.alloc), sans libc.
//
//   import std.arena
//   var h: Heap
//   heap_init(&h, 1 << 30)
//   var ar: Arena
//   arena_init(&ar, &h, 1 << 20)                  // false : le tas refuse (plafond, noyau)
//   var o: Option<ptr<Node>> = arena_alloc(Node, &ar, 1)   // None : l'arène est pleine
//   ...
//   arena_reset(&ar)                              // tout libérer d'un coup, garder le bloc
//   arena_free(&ar)                               // le bloc rendu au tas
//
// Pourquoi : arena_alloc est un arrondi, une comparaison, une addition, sans appel. Ses objets
// sont contigus, dans l'ordre d'allocation : une liste chaînée construite d'un trait se parcourt
// comme un tableau, ce que le préchargeur matériel suit. Pas de libération une par une : une
// arène convient aux objets qui meurent ensemble (une requête, un passage). Pleine, elle rend
// None, comme le tas (#273) : rien ne s'arrête tout seul.
@safety(ptr)
import std.alloc

struct Arena {
    base: ptr<u8>
    used: u64
    cap: u64
    heap: ptr<Heap>
}

// Un bloc de `bytes` octets pris au tas h. false (0) : le tas le refuse ; l'arène est alors vide
// (cap = 0) : chaque arena_alloc rend None.
fn arena_init(a: ptr<Arena>, h: ptr<Heap>, bytes: u64) -> bool {
    a[0].heap = h
    a[0].used = 0
    var o: Option<ptr<u8>> = alloc(u8, h, bytes)
    if (o.tag == Option.None) {
        unsafe { a[0].base = ptr<u8>(1) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
        a[0].cap = 0
        return 0
    }
    a[0].base = o.Some
    a[0].cap = bytes
    comptime if (CL_TESTING == 1) {
        _vg(VG_NOACCESS, u64(o.Some), bytes, 0, 0)    // valgrind : rien n'est encore donné
    }
    return 1
}

// n octets alignés sur `align` (une puissance de 2), l'adresse elle-même : le bloc du tas peut
// être moins aligné. 0 : l'arène est pleine.
fn arena_bytes(a: ptr<Arena>, n: u64, align: u64) -> u64 {
    var base: u64 = u64(a[0].base)
    var at: u64 = base + a[0].used + align - 1
    at = (at & (0 - align)) - base
    if (n > a[0].cap - at || at > a[0].cap) {
        return 0
    }
    a[0].used = at + n
    comptime if (CL_TESTING == 1) {
        _vg(VG_UNDEFINED, base + at, n, 0, 0)
    }
    return base + at
}

// n éléments de T, alignés sur align_of(T), contigus aux précédents. None : l'arène est pleine.
fn arena_alloc(comptime T: type, a: ptr<Arena>, n: u64) -> Option<ptr<T>> {
    if (n > a[0].cap / size_of(T)) {
        return Option.None
    }
    var p: u64 = arena_bytes(a, n * size_of(T), align_of(T))
    if (p == 0) {
        return Option.None
    }
    unsafe { return Option.Some(ptr<T>(p)) }
}

fn arena_reset(a: ptr<Arena>) {
    comptime if (CL_TESTING == 1) {
        _vg(VG_NOACCESS, u64(a[0].base), a[0].used, 0, 0)   // valgrind : ce qui suit est une erreur
    }
    a[0].used = 0
}

// Le bloc rendu à son tas ; l'arène est vide (cap = 0) ensuite.
fn arena_free(a: ptr<Arena>) {
    if (a[0].cap != 0) {
        comptime if (CL_TESTING == 1) {
            _vg(VG_UNDEFINED, u64(a[0].base), a[0].cap, 0, 0)
        }
        dealloc(u8, a[0].heap, a[0].base, a[0].cap)
    }
    unsafe { a[0].base = ptr<u8>(1) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    a[0].used = 0
    a[0].cap = 0
}
