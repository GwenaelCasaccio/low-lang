// std.pool : objets d'une taille fixe, libérables un par un, au-dessus d'une arène.
//
//   import std.pool
//   var ar: Arena
//   arena_init(&ar, 1 << 20)
//   var pl: Pool
//   pool_init(&pl, &ar, size_of(Node), align_of(Node))
//   var n: ptr<Node> = ptr<Node>(pool_alloc(&pl))
//   pool_free(&pl, ptr<u8>(n))                    // le bloc revient en tête de la liste libre
//
// Un bloc libéré garde l'adresse du libéré précédent dans ses 8 premiers octets : la liste
// libre ne coûte aucune mémoire. pool_alloc reprend le dernier libéré (LIFO : encore dans le
// cache), sinon découpe l'arène. Les deux chemins sont écrits ici, sans appel à la libc :
// une lecture et une écriture pour réutiliser, une de plus pour libérer. La mémoire revient au
// pool, pas au système : arena_reset / arena_free rendent tout d'un coup.

import std.arena

struct FreeBlock {
    next: ptr<FreeBlock>
}

struct Pool {
    ar: ptr<Arena>
    head: ptr<FreeBlock>
    size: u64
    align: u64
    live: u64
}

// size arrondie à 8 octets au moins (le lien de la liste libre y tient), align au moins 8
fn pool_init(p: ptr<Pool>, ar: ptr<Arena>, size: u64, align: u64) {
    var sz: u64 = size + 7
    sz = sz & (0 - 8)
    var algn: u64 = align
    if (algn < 8) {
        algn = 8
    }
    p[0].ar = ar
    p[0].head = 0
    p[0].size = sz
    p[0].align = algn
    p[0].live = 0
}

fn pool_alloc(p: ptr<Pool>) -> ptr<u8> {
    p[0].live += 1
    var h: ptr<FreeBlock> = p[0].head
    if (h != 0) {                                  // un bloc libéré : le réutiliser
        p[0].head = h[0].next
        return ptr<u8>(h)
    }
    return arena_alloc(p[0].ar, p[0].size, p[0].align)
}

fn pool_free(p: ptr<Pool>, x: ptr<u8>) {
    var b: ptr<FreeBlock> = ptr<FreeBlock>(x)
    b[0].next = p[0].head
    p[0].head = b
    p[0].live -= 1
}

// objets vivants (alloués moins libérés)
fn pool_live(p: ptr<Pool>) -> u64 {
    return p[0].live
}
