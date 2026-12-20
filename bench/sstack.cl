// La seconde pile (#370) contre std.arena, le tas de std.alloc et malloc (glibc) :
//
//   cpu-lang bench bench/sstack.cl --against --uarch all
//
// La même tâche pour les trois : n requêtes ; chacune prend un tampon de 8 à 64 octets, y écrit
// son premier et son dernier octet (en majuscules, tirés du texte), les relit, puis le rend. Le
// travail par tampon est minime : c'est le prix de prendre et de rendre qui se voit. La référence
// C (ref/sstack.c) fait malloc et free pour chaque requête, sous les trois noms ; le travail y est
// dans une fonction que gcc ne met pas en ligne, sans quoi il retirerait malloc et free.
//
// upper_sstack : un bloc sstack {} par requête (un bump, puis le sommet remis : deux mov).
// upper_arena : arena_alloc, puis arena_reset à la fin de la requête.
// upper_heap : alloc puis dealloc (sized free) sur un tas std.alloc.

import std.sstack
import std.arena

global _READY: [u64; 1]
global _HEAP: [Heap; 1]
global _ARENA: [Arena; 1]

fn _prepare() {
    if (_READY[0] == 0) {
        _READY[0] = 1
        heap_init(&_HEAP[0], 1 << 26)
        arena_init(&_ARENA[0], &_HEAP[0], 1 << 16)
    }
}

// La longueur du tampon de la requête r : 8 à 64 octets, sans ordre
@inline
fn _len(r: u64) -> u64 {
    return 8 + (r * 37 + (r >> 3)) % 57
}

// Le premier et le dernier octet du tampon, en majuscules (ASCII), écrits puis relus
@inline
fn _work(p: ptr<u8>, s: slice<u8>, at: u64, len: u64) -> u64 {
    p[0] = s[at] - 32
    p[len - 1] = s[at + len - 1] - 32
    return u64(p[0]) + u64(p[len - 1])
}

@data(s.len = 65536, s = uniform(97, 122), n = 4096)
@expect(golden_cove: vs_c <= 0.65)
@expect(gracemont: vs_c <= 0.65)
fn upper_sstack(s: slice<u8>, n: u64) -> u64 {
    var acc: u64 = 0
    for (var r: u64 = 0; r < n; r += 1) {
        var len: u64 = _len(r)
        var at: u64 = (r * 13) & 65407                         // + 64 au plus : dans le texte
        sstack {
            var p: ptr<u8> = sstack_alloc_or_exit(u8, len)
            acc += _work(p, s, at, len)
        }
    }
    return acc
}

@data(s.len = 65536, s = uniform(97, 122), n = 4096)
@expect(golden_cove: vs_c <= 0.95)
@expect(gracemont: vs_c <= 0.95)
fn upper_arena(s: slice<u8>, n: u64) -> u64 {
    _prepare()
    var acc: u64 = 0
    for (var r: u64 = 0; r < n; r += 1) {
        var len: u64 = _len(r)
        var at: u64 = (r * 13) & 65407
        var o: Option<ptr<u8>> = arena_alloc(u8, &_ARENA[0], len)
        if (o.tag == Option.None) {
            return 0
        }
        acc += _work(o.Some, s, at, len)
        arena_reset(&_ARENA[0])
    }
    return acc
}

@data(s.len = 65536, s = uniform(97, 122), n = 4096)
@expect(golden_cove: vs_c <= 1.1)
@expect(gracemont: vs_c <= 1.1)
fn upper_heap(s: slice<u8>, n: u64) -> u64 {
    _prepare()
    var acc: u64 = 0
    for (var r: u64 = 0; r < n; r += 1) {
        var len: u64 = _len(r)
        var at: u64 = (r * 13) & 65407
        var o: Option<ptr<u8>> = alloc(u8, &_HEAP[0], len)
        if (o.tag == Option.None) {
            return 0
        }
        acc += _work(o.Some, s, at, len)
        dealloc(u8, &_HEAP[0], o.Some, len)
    }
    return acc
}
