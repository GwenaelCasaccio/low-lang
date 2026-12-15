// examples/alloc_vs_malloc.cl : std.alloc contre malloc/free, sur un même cœur (#273).
//
//   cpu-lang build --obj examples/alloc_vs_malloc.cl -o /tmp/alloc.o
//   gcc -O2 -march=native -o /tmp/ab examples/alloc_vs_malloc.c /tmp/alloc.o
//   taskset -c 2 /tmp/ab                                        // un P-core
//   LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libjemalloc.so.2 taskset -c 2 /tmp/ab
//
// Un bloc de 16 o pris puis rendu, 100 000 fois : le chemin rapide des deux côtés (la liste
// libre de std.alloc, le tcache de glibc). Le C appelle les deux à tour de rôle et garde le
// meilleur de chacun. Mesuré (i7-1260P, ticks TSC par paire, rapport C / cpu-lang) :
//
//   cœur          std.alloc   glibc          jemalloc
//   Golden Cove   6,2 à 6,8   13,9 à 14,7    10,0 à 10,3   (2,2× ; 1,5×)
//   Gracemont     13,0        24,1 à 26,2    26,1          (1,85× ; 1,95×)
//
// Ce que std.alloc ne paie pas : la taille est redonnée à dealloc (pas d'en-tête à relire), le
// tas est explicite (aucune variable de thread à trouver, pas de verrou). C'est son cas le plus
// favorable : une seule taille, LIFO. Le simulateur prédit la boucle à 1 % près
// (cpu-lang bench src/cpu_lang/lib/std/alloc.cl -f heap_churn --uarch all).

import std.alloc

global REGION: [u64; 1024]

struct Pair16 {
    a: u64
    b: u64
}

// the same loop as heap_churn, callable from C
fn cl_churn(n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&REGION[0]), 8192)
    var i: u64 = 0
    var s: u64 = 0
    while (i < n) {
        var o: Option<ptr<Pair16>> = alloc(Pair16, &h, 1)
        var p: ptr<Pair16> = o.Some
        s += u64(p)
        dealloc(Pair16, &h, p, 1)
        i += 1
    }
    return s
}
