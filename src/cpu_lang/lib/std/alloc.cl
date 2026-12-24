// std.alloc : un allocateur écrit dans le langage, sur mmap, sans la libc (#273).
//
//   import std.alloc
//   var h: Heap
//   heap_init(&h, 1 << 30)                          // un plafond : 1 Gio pour ce tas
//   var o: Option<ptr<Node>> = alloc(Node, &h, 100) // None si le plafond ou le noyau refuse
//   match (o.tag) { Option.Some => { ... } else => { ... } }
//   var p: ptr<Node> = alloc_or_exit(Node, &h, 100) // un script : s'arrêter, écrit exprès
//   dealloc(Node, &h, p, 100)                       // avec le nombre d'éléments, comme alloué
//   heap_release(&h)                                // tout rendre au noyau
//
// Pour les tests, heap_init_guard(&h, limit) : sous `cpu-lang test`, un tas de garde (#85),
// comme Electric Fence. Chaque bloc est seul, à la fin de ses pages, une page protégée juste
// après lui ; un bloc rendu est protégé tout entier et gardé en quarantaine. Une lecture après
// la fin, une utilisation après libération, une double libération ou une taille fausse à dealloc
// arrêtent le test avec la ligne ; un bloc encore alloué à la fin du test est une fuite, dite
// par ligne d'allocation. Ailleurs (asm, sim, bench), heap_init_guard est heap_init : le tas de
// garde n'existe que dans le binaire de test (CL_TESTING), jamais sous bench.
//
// Décisions (#273) : le tas est explicite (rien de global, un tas par thread sans verrou) ;
// libérer redonne la taille (pas d'en-tête caché devant le bloc) ; l'échec est rendu, jamais un
// arrêt caché : un module qui dépasse le plafond de son tas reçoit None, le reste continue.
//
// Classes de taille : 16 o de 16 à 256 (classes 1 à 16 ; 0 o : la classe 0, 16 o), 64 o de 320
// à 4096 (17 à 76), puis 8, 16, 32 et 64 Kio (77 à 80). Une liste libre par classe : un bloc
// libéré garde l'adresse du suivant dans ses 8 premiers octets. alloc reprend le dernier libéré
// de sa classe (encore dans le cache), sinon découpe la tranche en cours (1 Mio, demandée à
// mmap ; près du plafond, ce qui reste). Au-delà de 64 Kio, un bloc a son propre mmap, rendu par munmap. Un bloc est aligné sur
// la plus grande puissance de 2 qui divise sa classe, au plus 64 : 16 pour les petits, 64 dès
// 64 o. Le chemin rapide : la classe, une lecture de la tête, une lecture du suivant, une
// écriture ; dealloc : la classe, une lecture, deux écritures.
@safety(ptr)
import std.sys
import std.option

const HEAP_CLASSES = 81
const HEAP_SMALL = 65536            // au-delà : un mmap par bloc
const HEAP_CHUNK = 1048576          // une tranche, découpée en blocs
const HEAP_MAX_BYTES = 72057594037927936   // 2^56 : n * taille ne déborde pas
const CL_TESTING = 0                // 1 dans le binaire de `cpu-lang test` (testing.py) : le tas de garde
// Les requêtes client de valgrind (#84), dans le binaire de test seulement : `cpu-lang test
// --memcheck` voit ainsi chaque bloc du tas comme un malloc. Hors de valgrind, elles ne font rien.
const VG_MALLOCLIKE = 4865          // 0x1301
const VG_FREELIKE = 4866            // 0x1302
const VG_NOACCESS = 1296236544      // 0x4d430000
const VG_UNDEFINED = 1296236545
const VG_DEFINED = 1296236546

struct Heap {
    heads: ptr<u64>   // la tête de la liste libre de chaque classe (0 : vide), dans sa propre page
    next: u64         // la prochaine adresse libre de la tranche en cours
    end: u64          // la fin de la tranche
    chunks: u64       // la dernière tranche (chacune garde l'adresse de la précédente)
    mapped: u64       // octets demandés au noyau par ce tas
    limit: u64        // son plafond
    guard: u64        // 1 : un tas de garde (heap_init_guard sous cpu-lang test)
}

// Un tas vide, qui ne demandera pas plus de `limit` octets au noyau. 0 : la page de ses
// listes libres refusée.
fn heap_init(h: ptr<Heap>, limit: u64) -> bool {
    var page: i64 = sys_mmap(ptr<u8>(0), 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    h[0].next = 0
    h[0].end = 0
    h[0].chunks = 0
    h[0].limit = limit
    h[0].guard = 0
    if (page < 0) {
        unsafe { h[0].heads = ptr<u64>(8) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
        h[0].mapped = 0
        return 0
    }
    unsafe { h[0].heads = ptr<u64>(page) }       // mmap rend des pages à zéro : toutes les listes vides
    h[0].mapped = 4096
    return 1
}

// Un tas sur une mémoire fournie (un tableau global, un bloc d'un autre tas), sans appel
// système : les têtes des listes au début, le reste découpé en blocs. Il ne demande rien au
// noyau (plafond 0) : plein, alloc rend None. Les gros blocs (> 64 Kio) sont refusés.
// false (0) : moins de 1 Kio, ou mem pas aligné sur 8.
fn heap_init_in(h: ptr<Heap>, mem: ptr<u8>, bytes: u64) -> bool {
    var at: u64 = u64(mem)
    h[0].chunks = 0
    h[0].mapped = 0
    h[0].limit = 0
    h[0].guard = 0
    if (bytes < 1024 || (at & 7) != 0) {
        unsafe { h[0].heads = ptr<u64>(8) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
        h[0].next = 0
        h[0].end = 0
        return 0
    }
    unsafe { var heads: ptr<u64> = ptr<u64>(mem) }
    var c: u64 = 0
    while (c < HEAP_CLASSES) {
        unsafe { heads[c] = 0 }
        c += 1
    }
    h[0].heads = heads
    h[0].next = (at + 648 + 63) & (0 - 64)   // après les 81 têtes de 8 o, à la ligne suivante
    h[0].end = at + bytes
    return 1
}

// Une requête à valgrind (cl_vg, le harnais de test) ; chaque appel est sous comptime if
// (CL_TESTING == 1) : le binaire hors des tests n'en a aucune trace.
fn _vg(req: u64, a: u64, b: u64, c: u64, d: u64) {
    comptime if (CL_TESTING == 1) {
        var args: [u64; 6]
        args[0] = req
        args[1] = a
        args[2] = b
        args[3] = c
        args[4] = d
        args[5] = 0
        cl_vg(u64(&args[0]), 0)
    }
}

// Sous cpu-lang test, un tas de garde (voir en tête) ; ailleurs, heap_init(h, limit). Le plafond
// compte les pages de chaque bloc et sa page protégée.
fn heap_init_guard(h: ptr<Heap>, limit: u64) -> bool {
    comptime if (CL_TESTING == 1) {
        unsafe { h[0].heads = ptr<u64>(8) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
        h[0].next = 0
        h[0].end = 0
        h[0].chunks = 0
        h[0].mapped = 0
        h[0].limit = limit
        h[0].guard = 1
        return 1
    }
    return heap_init(h, limit)
}

// La classe d'une taille en octets (jusqu'à HEAP_SMALL).
@inline
fn heap_class(bytes: u64) -> u64 {
    if (bytes <= 256) {
        return (bytes + 15) >> 4
    }
    if (bytes <= 4096) {
        return ((bytes + 63) >> 6) + 12
    }
    var c: u64 = 77
    var size: u64 = 8192
    while (size < bytes) {
        size = size << 1
        c += 1
    }
    return c
}

fn heap_class_size(c: u64) -> u64 {
    if (c == 0) {
        return 16
    }
    if (c <= 16) {
        return c << 4
    }
    if (c <= 76) {
        return (c - 12) << 6
    }
    return 1 << (c - 64)
}

// Le chemin lent d'une petite classe : un bloc découpé dans la tranche, une tranche neuve si
// elle est épuisée. 0 : le plafond ou le noyau refuse.
fn _heap_carve(h: ptr<Heap>, c: u64) -> u64 {
    var size: u64 = heap_class_size(c)
    var align: u64 = size & (0 - size)
    if (align > 64) {
        align = 64
    }
    var at: u64 = h[0].next + align - 1
    at = at & (0 - align)
    if (at + size > h[0].end) {
        var bytes: u64 = HEAP_CHUNK   // près du plafond : ce qui reste, en pages
        if (h[0].mapped + bytes > h[0].limit) {
            bytes = h[0].limit - h[0].mapped
            if (h[0].mapped > h[0].limit) {
                bytes = 0
            }
            bytes = bytes & (0 - 4096)
            if (bytes < size + 64) {
                return 0
            }
        }
        var m: i64 = sys_mmap(ptr<u8>(0), bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
        if (m < 0) {
            return 0
        }
        h[0].mapped += bytes
        unsafe { var chunk: ptr<u64> = ptr<u64>(m) }
        chunk[0] = h[0].chunks        // la tranche précédente, pour heap_release
        unsafe { chunk[1] = bytes }              // et sa taille
        h[0].chunks = u64(m)
        h[0].end = u64(m) + bytes
        at = u64(m) + 64              // les 64 premiers octets : l'en-tête de la tranche
    }
    h[0].next = at + size
    return at
}

// Un gros bloc : ses propres pages. 0 : le plafond ou le noyau refuse.
fn _heap_map(h: ptr<Heap>, bytes: u64) -> u64 {
    var size: u64 = (bytes + 4095) & (0 - 4096)
    if (h[0].mapped + size > h[0].limit) {
        return 0
    }
    var m: i64 = sys_mmap(ptr<u8>(0), size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (m < 0) {
        return 0
    }
    h[0].mapped += size
    return u64(m)
}

fn _heap_unmap(h: ptr<Heap>, p: u64, bytes: u64) {
    var size: u64 = (bytes + 4095) & (0 - 4096)
    unsafe { sys_munmap(ptr<u8>(p), size) }
    h[0].mapped -= size
}

// Le chemin lent : n trop grand, un gros bloc, ou une classe dont la liste libre est vide.
fn _alloc_slow(comptime T: type, h: ptr<Heap>, n: u64) -> Option<ptr<T>> {
    if (n > HEAP_MAX_BYTES / size_of(T)) {
        return Option.None
    }
    var bytes: u64 = n * size_of(T)
    var p: u64 = 0
    if (bytes > HEAP_SMALL) {
        p = _heap_map(h, bytes)
    } else {
        p = _heap_carve(h, heap_class(bytes))
    }
    if (p == 0) {
        return Option.None
    }
    comptime if (CL_TESTING == 1) {
        _vg(VG_MALLOCLIKE, p, bytes, 0, 0)
    }
    unsafe { return Option.Some(ptr<T>(p)) }
}

// Un bloc du tas de garde : le harnais de test le place et le suit (cl_guard_alloc).
fn _alloc_guard(comptime T: type, h: ptr<Heap>, n: u64) -> Option<ptr<T>> {
    comptime if (CL_TESTING == 1) {
        if (n > HEAP_MAX_BYTES / size_of(T)) {
            return Option.None
        }
        var bytes: u64 = n * size_of(T)
        var span: u64 = ((bytes + 4095) & (0 - 4096)) + 4096
        if (h[0].mapped + span > h[0].limit) {
            return Option.None
        }
        var p: u64 = cl_guard_alloc(u64(h), bytes, align_of(T))
        if (p == 0) {
            return Option.None
        }
        h[0].mapped += span
        unsafe { return Option.Some(ptr<T>(p)) }
    }
    return Option.None
}

// n éléments de T, alignés (voir plus haut) ; leur contenu n'est pas remis à zéro, sauf la
// première fois qu'une page sert (mmap). None : n trop grand, le plafond du tas ou le noyau.
// Le chemin rapide reprend le dernier bloc libéré de la classe ; le reste part en appel terminal.
fn alloc(comptime T: type, h: ptr<Heap>, n: u64) -> Option<ptr<T>> {
    comptime if (CL_TESTING == 1) {
        if (h[0].guard != 0) {
            return tail _alloc_guard(T, h, n)
        }
    }
    if (n > HEAP_SMALL / size_of(T)) {
        return tail _alloc_slow(T, h, n)
    }
    var c: u64 = heap_class(n * size_of(T))
    var heads: ptr<u64> = h[0].heads
    unsafe { var p: u64 = heads[c] }
    if (p == 0) {
        return tail _alloc_slow(T, h, n)
    }
    unsafe { var block: ptr<u64> = ptr<u64>(p) }
    comptime if (CL_TESTING == 1) {
        _vg(VG_DEFINED, p, 8, 0, 0)       // valgrind : le lien d'un bloc libre se lit
    }
    unsafe { heads[c] = block[0] }           // le suivant devient la tête
    comptime if (CL_TESTING == 1) {
        _vg(VG_MALLOCLIKE, p, n * size_of(T), 0, 0)
    }
    unsafe { return Option.Some(ptr<T>(p)) }
}

// Rendre un bloc à son tas, avec le nombre d'éléments donné à alloc.
fn dealloc(comptime T: type, h: ptr<Heap>, p: ptr<T>, n: u64) {
    comptime if (CL_TESTING == 1) {
        if (h[0].guard != 0) {
            var bytes: u64 = n * size_of(T)
            cl_guard_free(u64(h), u64(p), bytes)
            h[0].mapped -= ((bytes + 4095) & (0 - 4096)) + 4096
            return
        }
    }
    if (n > HEAP_SMALL / size_of(T)) {
        comptime if (CL_TESTING == 1) {
            _vg(VG_FREELIKE, u64(p), 0, 0, 0)
        }
        return tail _heap_unmap(h, u64(p), n * size_of(T))
    }
    var c: u64 = heap_class(n * size_of(T))
    var heads: ptr<u64> = h[0].heads
    unsafe { var block: ptr<u64> = ptr<u64>(p) }
    unsafe { block[0] = heads[c] }
    unsafe { heads[c] = u64(p) }
    comptime if (CL_TESTING == 1) {
        _vg(VG_FREELIKE, u64(p), 0, 0, 0)  // après le lien écrit : le bloc n'est plus à personne
    }
}

// Pour un script : s'arrêter si la mémoire manque, écrit exprès à l'appel.
// Le bloc rendu tient n éléments (#696) : `var p: ptr<T> = alloc_or_exit(T, h, n)` donne à p
// cette origine, et sous bounds(check) p[i], slice(&p[k], m) sont prouvés ou testés contre n.
@trusted("alloc rend un bloc d'au moins n éléments, ou ne revient pas")
fn alloc_or_exit(comptime T: type, h: ptr<Heap>, n: u64) -> r: ptr<T> { r.len == n } {
    var o: Option<ptr<T>> = alloc(T, h, n)
    if (o.tag == Option.None) {
        sys_write(2, "std.alloc: mémoire refusée (plafond du tas ou noyau)\n", 55)
        sys_exit_group(12)
    }
    return o.Some
}

// own<T> (#77) : le même bloc, possédé. Le compilateur vérifie qu'il est consommé une fois sur
// chaque chemin (dealloc_own, rendu, rangé dans un champ own<T>, raw ou leak) ; à l'exécution,
// le même code que alloc_or_exit et dealloc.
fn alloc_own_or_exit(comptime T: type, h: ptr<Heap>, n: u64) -> own<T> {
    return own(alloc_or_exit(T, h, n))
}

fn dealloc_own(comptime T: type, h: ptr<Heap>, p: own<T>, n: u64) {
    dealloc(T, h, raw(p), n)
}

// Drop (#660) : libérer un own<T> et tout ce qu'il possède, d'un appel écrit (jamais inséré à la
// fin d'un bloc ; `defer drop(Node, n, &h)` pour chaque sortie). `impl Drop for Node` l'écrit à
// la main ; sans impl, le compilateur le déduit d'une struct (drops.py) : chaque champ own<U> par
// U.drop, chaque ?own<U> non nul aussi, puis le bloc rendu. Un seul champ ?own<Node> dans Node
// (une liste) devient une boucle ; deux (un arbre) demandent un impl écrit.
interface Drop {
    fn drop(x: own<Self>, h: ptr<Heap>)
}

@inline
fn drop(comptime T: Drop, x: own<T>, h: ptr<Heap>) {
    T.drop(x, h)
}

// Tout rendre au noyau : les tranches et la page des listes. Les gros blocs (> 64 Kio) encore
// alloués restent à libérer par dealloc.
fn heap_release(h: ptr<Heap>) {
    comptime if (CL_TESTING == 1) {
        if (h[0].guard != 0) {          // un tas de garde : ce qui reste alloué sera une fuite
            h[0].mapped = 0
            return
        }
    }
    var c: u64 = h[0].chunks
    while (c != 0) {
        unsafe { var chunk: ptr<u64> = ptr<u64>(c) }
        var prev: u64 = chunk[0]
        unsafe { var bytes: u64 = chunk[1] }
        unsafe { sys_munmap(ptr<u8>(c), bytes) }
        h[0].mapped -= bytes
        c = prev
    }
    if (h[0].mapped != 0) {             // la page des listes (heap_init_in : rien de demandé)
        sys_munmap(ptr<u8>(h[0].heads), 4096)
    }
    unsafe { h[0].heads = ptr<u64>(8) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    h[0].mapped = 0
    h[0].chunks = 0
    h[0].next = 0
    h[0].end = 0
}

struct _Pair {
    a: u64
    b: u64
}

// Le contrat du chemin rapide : un bloc de 16 o pris puis rendu, n fois (après le premier
// tour, la liste libre de sa classe le rend à chaque fois). Le tas est posé sur un tableau
// global, sans appel système, pour que le simulateur suive tout depuis l'entrée. Le goulot : la tête de la liste, écrite par
// dealloc puis relue par alloc au tour suivant (deux passages par la mémoire).
global _CHURN: [u64; 1024]

@data(n = 1000, compare = 0)
@expect(vs_c <= 0.75)
fn heap_churn(n: u64) -> u64 {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&_CHURN[0]), 8192)
    var i: u64 = 0
    var s: u64 = 0
    // Golden Cove : 12 simulés depuis que block partage le registre de p dans dealloc (plus de
    // mov r11, rsi) : le simulateur suit alors [block] écrit par dealloc et relu par alloc au tour
    // suivant, que la copie lui cachait (10 avant). Mesuré, rien n'a changé
    @expect(golden_cove: cycles_per_iter <= 12.5)
    @expect(gracemont: cycles_per_iter <= 13.5)
    @expect(neoverse_n2: cycles_per_iter <= 11)
    while (i < n) {
        var o: Option<ptr<_Pair>> = alloc(_Pair, &h, 1)
        var p: ptr<_Pair> = o.Some
        s += u64(p)
        dealloc(_Pair, &h, p, 1)
        i += 1
    }
    return s
}

// --- tests (cpu-lang test src/cpu_lang/lib/std/alloc.cl) ---

test "les classes couvrent chaque taille" {
    var bytes: u64 = 0
    while (bytes <= HEAP_SMALL) {
        var c: u64 = heap_class(bytes)
        assert(c < HEAP_CLASSES)
        assert(heap_class_size(c) >= bytes)
        if (c > 1) {
            assert(heap_class_size(c - 1) < bytes)   // la plus petite classe qui tient
        }
        bytes += 1
    }
}

test "un bloc libéré resservi en premier, aligné" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var o: Option<ptr<_Pair>> = alloc(_Pair, &h, 1)
    assert(o.tag == Option.Some)
    var p: ptr<_Pair> = o.Some
    assert((u64(p) & 15) == 0)
    p[0].a = 7
    var q: ptr<_Pair> = alloc_or_exit(_Pair, &h, 1)
    assert(u64(q) != u64(p))
    dealloc(_Pair, &h, p, 1)
    var r: ptr<_Pair> = alloc_or_exit(_Pair, &h, 1)
    assert(u64(r) == u64(p))
    var w: ptr<u64> = alloc_or_exit(u64, &h, 100)      // 800 o : une classe de 64
    assert((u64(w) & 63) == 0)
    heap_release(&h)
}

test "mille blocs distincts, écrits puis relus" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var table: ptr<u64> = alloc_or_exit(u64, &h, 1000)
    var i: u64 = 0
    while (i < 1000) {
        var b: ptr<u64> = alloc_or_exit(u64, &h, i + 1)
        var j: u64 = 0
        while (j <= i) {
            b[j] = i
            j += 1
        }
        table[i] = u64(b)
        i += 1
    }
    i = 0
    while (i < 1000) {
        var back: ptr<u64> = ptr<u64>(table[i])
        assert(back[0] == i)
        assert(back[i] == i)
        dealloc(u64, &h, back, i + 1)
        i += 1
    }
    heap_release(&h)
}

test "un gros bloc a ses pages, rendues par dealloc" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var big: ptr<u8> = alloc_or_exit(u8, &h, 1000000)
    big[999999] = 1
    assert(h.mapped == 4096 + 1003520)
    dealloc(u8, &h, big, 1000000)
    assert(h.mapped == 4096)
    heap_release(&h)
}

test "un petit plafond : une tranche à sa mesure" {
    var h: Heap
    assert(heap_init(&h, 1 << 16))                       // 64 Kio : la page des listes + 60 Kio
    var o: Option<ptr<u64>> = alloc(u64, &h, 100)
    assert(o.tag == Option.Some)
    assert(h.mapped == 65536)
    heap_release(&h)
    assert(h.mapped == 0)
}

global _REGION: [u64; 1024]             // 8 Kio

test "un tas sur une mémoire fournie, sans noyau" {
    var h: Heap
    assert(heap_init_in(&h, ptr<u8>(&_REGION[0]), 8192))
    var a: ptr<_Pair> = alloc_or_exit(_Pair, &h, 1)
    var first: u64 = (u64(&_REGION[0]) + 648 + 63) & (0 - 64)
    assert(u64(a) == first)
    var n: u64 = 1
    var o: Option<ptr<_Pair>> = alloc(_Pair, &h, 1)
    while (o.tag == Option.Some) {
        n += 1
        o = alloc(_Pair, &h, 1)
    }
    assert(n == (u64(&_REGION[0]) + 8192 - first) / 16)   // tout découpé, puis None : rien au noyau
    dealloc(_Pair, &h, a, 1)
    var b: ptr<_Pair> = alloc_or_exit(_Pair, &h, 1)
    assert(u64(b) == u64(a))
    var big: Option<ptr<u8>> = alloc(u8, &h, 100000)
    assert(big.tag == Option.None)
    assert(h.mapped == 0)
    heap_release(&h)
}

test "le plafond rend None, le tas reste utilisable" {
    var h: Heap
    assert(heap_init(&h, 1 << 21))                       // 2 Mio
    var o: Option<ptr<u8>> = alloc(u8, &h, 3000000)
    assert(o.tag == Option.None)
    var huge: Option<ptr<u64>> = alloc(u64, &h, 72057594037927936)
    assert(huge.tag == Option.None)
    var small: Option<ptr<u8>> = alloc(u8, &h, 100)
    assert(small.tag == Option.Some)
    var n: u64 = 0
    var last: Option<ptr<u8>> = alloc(u8, &h, 60000)
    while (last.tag == Option.Some) {                    // une tranche de 1 Mio, puis None
        n += 1
        last = alloc(u8, &h, 60000)
    }
    // (1 Mio - en-tête - 112 o) / 64 Kio = 15, puis une 2e tranche de ce qui reste sous le
    // plafond : 2 Mio - 4 Kio - 1 Mio = 1020 Kio, 15 blocs encore
    assert(n == 30)
    assert(h.mapped <= h.limit)
    heap_release(&h)
}

// Une projection anonyme de n octets (#696) : le contrat de mmap(2), écrit une fois ici. Le
// pointeur rendu tient n octets : chez l'appelant, p[i] et slice(&p[k], m) sont prouvés ou testés
// contre n sous bounds(check). L'erreur (-errno) est testée à l'exécution : l'arrêt, avec le
// code 12 (ENOMEM) et sans message (une chaîne de plus décalerait celles de chaque programme qui
// importe std.alloc). MAP_FIXED, une projection de fichier ou MAP_SHARED restent hors de ce contrat.
@trusted("mmap(2) anonyme rend n octets lisibles et inscriptibles, ou -errno, testé ici")
fn map_or_exit(n: u64) -> r: ptr<u8> { r.len == n } {
    var m: i64 = sys_mmap(ptr<u8>(0), n, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (m < 0) {
        sys_exit_group(12)
    }
    return ptr<u8>(u64(m))
}

// Rendre une projection de map_or_exit : n, la longueur qui lui a été donnée.
fn unmap(p: ptr<u8>, n: u64) {
    var done: i64 = sys_munmap(p, n)
}
