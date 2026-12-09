// std.arena : allocation par incrément (bump), un bloc de la libc découpé à la demande.
//
//   import std.arena
//   var ar: Arena
//   arena_init(&ar, 1 << 20)                     // un seul aligned_alloc : 1 Mio, aligné sur 64
//   var n: ptr<Node> = ptr<Node>(arena_alloc(&ar, size_of(Node), align_of(Node)))
//   ...
//   arena_reset(&ar)                              // tout libérer d'un coup, garder le bloc
//   arena_free(&ar)
//
// Pourquoi : malloc coûte des dizaines de cycles et des branchements que le simulateur ne voit
// pas (le code de la libc). arena_alloc est écrit ici : un arrondi, une comparaison, une
// addition. Ses objets sont contigus, dans l'ordre d'allocation : une liste chaînée construite
// d'un trait se parcourt comme un tableau, ce que le préchargeur matériel suit. Pas de free
// individuel : une arène convient aux objets qui meurent ensemble (une requête, un passage).

import std.mem

struct Arena {
    base: ptr<u8>
    used: u64
    cap: u64
}

fn arena_init(a: ptr<Arena>, bytes: u64) {
    var p: ptr<u8> = alloc_u8(bytes)          // aligné sur 64, arrêt si la mémoire manque
    a[0].base = p
    a[0].used = 0
    a[0].cap = bytes
}

// n octets alignés sur `align` (une puissance de 2 : align_of(T)) ; arrêt si l'arène est pleine
fn arena_alloc(a: ptr<Arena>, n: u64, align: u64) -> ptr<u8> {
    var at: u64 = a[0].used + align - 1
    at = at & (0 - align)
    var end: u64 = at + n
    if (end > a[0].cap) {
        write(2, "std.arena: arène pleine\n", 25)
        abort()
    }
    a[0].used = end
    var p: ptr<u8> = a[0].base
    p += at
    return p
}

fn arena_reset(a: ptr<Arena>) {
    a[0].used = 0
}

fn arena_free(a: ptr<Arena>) {
    free(a[0].base)
    a[0].base = 0
    a[0].used = 0
    a[0].cap = 0
}
