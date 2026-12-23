// std.handle : des poignées générationnelles, Handle<T> (modèle slotmap, #83).
//
//   import std.handle
//   var h: Heap
//   heap_init(&h, 1 << 30)
//   var s: Slots<Node>
//   slots_init(Node, &s, &h, 1024)                   // 1024 places au plus. 0 : le tas refuse
//   var k: Handle<Node>
//   if (slot_new(Node, &s, &k) == 0) { ... }        // 0 : plein
//   var n: ptr<Node> = slot_get(Node, &s, k)         // la génération comparée : piège si libérée
//   slot_free(Node, &s, k)                           // la génération avance : k ne sert plus
//   slots_free(Node, &s, &h)
//
// Pour les objets à durée de vie longue et imprévisible, là où l'analyse statique ne prouve rien
// (étage 2 de #76 : une vérification à l'exécution, écrite et comptée). Une poignée tient dans un
// u64 : l'indice de la place sur 32 bits, sa génération sur 32 autres. Chaque accès compare
// la génération de la poignée à celle de la place : `cmp` + `jne` vers un piège rangé à part
// (@branch(check) : jamais pris, compté par checks_per_iter et vu par le simulateur). Libérer
// avance la génération de la place : toute poignée plus ancienne tombe dans le piège. Une place
// arrivée à la génération 2^32 - 1 n'est plus jamais reprise (pas de retour à 0).
//
// L'adresse rendue par slot_get reste valable tant que la place n'est pas libérée : les places
// ne bougent pas (capacité fixée à slots_init).
@safety(ptr)
import std.alloc
import std.option

const SLOT_GEN_LAST = 4294967295     // 2^32 - 1 : une place à cette génération est retirée
const SLOT_NONE = 4294967295         // fin de la liste libre (aucune place n'a cet indice)

struct Handle(comptime T: type) {
    index: u32     // la place
    gen: u32       // sa génération quand la poignée a été donnée
}

struct Slots(comptime T: type) {
    items: ptr<T>
    gens: ptr<u32>    // la génération de chaque place
    next: ptr<u32>    // la place libre suivante (liste libre), SLOT_NONE : la fin
    free: u64         // la première place libre, SLOT_NONE : aucune
    len: u64          // places déjà servies une fois
    cap: u64
    live: u64         // poignées vivantes
}

// cap places (au plus 2^32 - 1). 0 : le tas refuse, rien n'est gardé.
fn slots_init(comptime T: type, s: ptr<Slots<T>>, h: ptr<Heap>, cap: u64) -> bool {
    s[0].free = SLOT_NONE
    s[0].len = 0
    s[0].live = 0
    s[0].cap = 0
    if (cap == 0 || cap >= SLOT_NONE) {
        return 0
    }
    var oi: Option<ptr<T>> = alloc(T, h, cap)
    if (oi.tag == Option.None) {
        return 0
    }
    var og: Option<ptr<u32>> = alloc(u32, h, cap)
    if (og.tag == Option.None) {
        dealloc(T, h, oi.Some, cap)
        return 0
    }
    var on: Option<ptr<u32>> = alloc(u32, h, cap)
    if (on.tag == Option.None) {
        dealloc(T, h, oi.Some, cap)
        dealloc(u32, h, og.Some, cap)
        return 0
    }
    s[0].items = oi.Some
    s[0].gens = og.Some
    s[0].next = on.Some
    s[0].cap = cap
    return 1
}

// Tout rendre au tas ; les poignées encore vivantes ne servent plus.
fn slots_free(comptime T: type, s: ptr<Slots<T>>, h: ptr<Heap>) {
    var cap: u64 = s[0].cap
    if (cap != 0) {
        dealloc(T, h, s[0].items, cap)
        dealloc(u32, h, s[0].gens, cap)
        dealloc(u32, h, s[0].next, cap)
    }
    s[0].cap = 0
    s[0].len = 0
    s[0].live = 0
    s[0].free = SLOT_NONE
}

// Une place neuve ou libérée (la dernière libérée d'abord), sa poignée écrite dans k.
// 0 : plein, k intact.
fn slot_new(comptime T: type, s: ptr<Slots<T>>, k: ptr<Handle<T>>) -> bool {
    var i: u64 = s[0].free
    var gens: ptr<u32> = s[0].gens
    if (i != SLOT_NONE) {
        var next: ptr<u32> = s[0].next
        s[0].free = next[i]
    } else {
        i = s[0].len
        if (i == s[0].cap) {
            return 0
        }
        s[0].len = i + 1
        gens[i] = 0
    }
    s[0].live += 1
    k[0].index = u32(i)
    k[0].gen = gens[i]
    return 1
}

// L'objet de la poignée. Une poignée libérée : piège (ud2 ; SIGTRAP sur aarch64).
@inline
fn slot_get(comptime T: type, s: ptr<Slots<T>>, k: Handle<T>) -> ptr<T> {
    var i: u64 = k.index
    var gens: ptr<u32> = s[0].gens
    @branch(check)
    @cold
    if (gens[i] != k.gen) {
        ud2
    }
    var items: ptr<T> = s[0].items
    return &items[i]
}

// La poignée désigne-t-elle encore un objet vivant ? Sans piège.
fn slot_alive(comptime T: type, s: ptr<Slots<T>>, k: Handle<T>) -> bool {
    var i: u64 = k.index
    if (i >= s[0].len) {
        return 0
    }
    var gens: ptr<u32> = s[0].gens
    if (gens[i] != k.gen) {
        return 0
    }
    return 1
}

// Libérer : la génération avance, la place rejoint la liste libre (sauf si elle est épuisée).
// Une poignée déjà libérée : piège, comme slot_get.
fn slot_free(comptime T: type, s: ptr<Slots<T>>, k: Handle<T>) {
    var i: u64 = k.index
    var gens: ptr<u32> = s[0].gens
    var g: u64 = k.gen
    @branch(check)
    @cold
    if (gens[i] != g) {
        ud2
    }
    gens[i] = u32(g + 1)
    s[0].live -= 1
    if (g + 1 != SLOT_GEN_LAST) {
        var next: ptr<u32> = s[0].next
        next[i] = u32(s[0].free)
        s[0].free = i
    }
}

// poignées vivantes
fn slots_live(comptime T: type, s: ptr<Slots<T>>) -> u64 {
    return s[0].live
}
