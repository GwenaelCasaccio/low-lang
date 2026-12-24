// std.map : Map<K, V>, une table de hachage.
//
//   import std.map
//   var h: Heap
//   heap_init(&h, 1 << 30)                            // std.alloc : un plafond de 1 Gio
//   var m: Map<u64, u64>
//   map_init(u64, u64, &m)                            // vide : rien d'alloué
//   if (map_put(u64, u64, &m, &h, 7, 42) == 0) { ... } // ajoute ou remplace ; 0 : le tas refuse
//   var v: Option<u64> = map_get(u64, u64, &m, 7)     // None : absente
//   var gone: bool = map_del(u64, u64, &m, 7)         // 1 : elle y était
//   for (s in map_each(u64, u64, &m)) { ... s[0].key, s[0].value ... }
//   map_free(u64, u64, &m, &h)
//   map_drop(u64, Node, &owned, &h)                   // une Map<u64, own<Node>> : chaque valeur par Drop
//
// Décisions (#282) : une clé dit son hachage et son égalité par l'interface Hash (std.hash : les
// entiers, et Str pour les chaînes) ; le tas est passé à chaque appel qui peut allouer (toujours
// le même pour une table, ce n'est pas vérifié) ; l'échec est rendu, jamais un arrêt caché.
//
// Disposition (celle de SwissTable) : les cases {clé, valeur}, puis un octet de contrôle par case,
// puis un octet de débordement par groupe de 16 cases, dans le même bloc. L'octet de contrôle dit :
// vide (128), ou prise, avec 7 bits du hachage. Ceux d'un groupe se comparent en une instruction
// (SSE2 / NEON) : une recherche ne compare que les clés dont les 7 bits sont égaux (une fausse
// sur 128).
//
// Débordement : une clé qui trouve un groupe plein va au suivant, et allume dans l'octet du groupe
// un bit parmi 8, choisi par son hachage. Une recherche ne va plus loin que si le bit de sa clé
// est allumé. « Plein » ne suffit pas : à 85 %, une clé absente lirait un deuxième groupe 4 fois
// sur 10, contre 1 sur 10 avec ce bit, et ce branchement serait mal prédit.
//
// Pleine aux 7/8, la table double. Retirer une clé vide sa case, mais les bits de débordement
// restent : une case retirée d'un groupe qui a débordé n'est pas rendue à left, et la table finit
// par se refaire à la même taille, bits éteints. Une adresse de case n'est valable que jusqu'au
// prochain appel qui prend le tas.
@safety(ptr)
import std.alloc
import std.hash
import std.mem
import std.option
import std.sys

struct MapSlot(comptime K: type, comptime V: type) {
    key: K
    value: V
}

struct Map(comptime K: type, comptime V: type) {
    ctrl: ptr<u8>                      // un octet par case
    slots: ptr<MapSlot<K, V>>
    over: ptr<u8>                      // un octet de débordement par groupe
    mask: u64                          // nombre de groupes - 1, une puissance de 2 moins 1
    len: u64
    left: u64                          // clés à ajouter encore avant de refaire la table
    cap: u64                           // 0 : rien d'alloué
}

const MAP_EMPTY = 128
const MAP_NONE = 18446744073709551615

// Le groupe d'une table vide : une recherche s'y arrête sans cas particulier
global _MAP_NOTHING: [u8; 17] = [128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 0]

// --- un groupe de 16 octets -----------------------------------------------------------------
// Un masque a un bit par case, tous les _map_lane bits : 1 sur x86 (pmovmskb), 4 sur aarch64
// (shrn : NEON n'a pas de movemask).

@inline
fn _map_same(v: u8x16, w: u8x16) -> u64 for x86_64 {
    var m: u64
    var r: u8x16
    vpcmpeqb r, v, w
    vpmovmskb m, r
    return m
}

@inline
fn _map_same(v: u8x16, w: u8x16) -> u64 for aarch64 {
    var m: u64
    var r: u8x16
    cmeq r, v, w
    shrn r, r, 4
    fmov m, r
    return m & 1229782938247303441      // 0x1111111111111111
}

// Les cases vides : le bit du haut
@inline
fn _map_unused(v: u8x16) -> u64 for x86_64 {
    var m: u64
    vpmovmskb m, v
    return m
}

@inline
fn _map_unused(v: u8x16) -> u64 for aarch64 {
    var m: u64
    var c: u8 = 128
    var w: u8x16 = splat(c)
    var r: u8x16
    cmhs r, v, w
    shrn r, r, 4
    fmov m, r
    return m & 1229782938247303441
}

@inline
fn _map_lane(m: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, m
    return k
}

@inline
fn _map_lane(m: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, m
    clz k, k
    return k >> 2
}

// --- créer, rendre --------------------------------------------------------------------------

fn map_init(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>) {
    m[0].ctrl = &_MAP_NOTHING[0]
    m[0].over = &_MAP_NOTHING[16]
    unsafe { m[0].slots = ptr<MapSlot<K, V>>(64) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    m[0].mask = 0
    m[0].len = 0
    m[0].left = 0
    m[0].cap = 0
}

// Rendre le bloc au tas ; m redevient vide et peut resservir.
fn map_free(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, h: ptr<Heap>) {
    var cap: u64 = m[0].cap
    if (cap != 0) {
        dealloc(u8, h, ptr<u8>(m[0].slots), cap * (size_of(MapSlot<K, V>) + 1) + (cap >> 4))
    }
    map_init(K, V, m)
}

// Une Map<K, own<V>> (#660) : chaque valeur par V.drop (std.alloc, Drop), puis le bloc. Elle se
// remplit par map_put(K, own<V>, &m, h, k, x), qui consomme x ; remplacer une valeur la perd
// (map_get, puis drop, d'abord).
fn map_drop(comptime K: Hash, comptime V: Drop, m: ptr<Map<K, own<V>>>, h: ptr<Heap>) {
    var cap: u64 = m[0].cap
    var ctrl: ptr<u8> = m[0].ctrl
    var slots: ptr<MapSlot<K, ptr<V>>> = m[0].slots
    for (var i: u64 = 0; i < cap; i += 1) {
        if (ctrl[i] < MAP_EMPTY) {
            V.drop(own(slots[i].value), h)
        }
    }
    map_free(K, ptr<V>, m, h)
}

// Oublier toutes les clés ; le bloc reste.
fn map_clear(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>) {
    var cap: u64 = m[0].cap
    if (cap != 0) {
        fill(u8, m[0].ctrl, 128, cap)
        fill(u8, m[0].over, 0, cap >> 4)
    }
    m[0].len = 0
    m[0].left = cap - (cap >> 3)
}

// --- chercher -------------------------------------------------------------------------------

// La case de la clé, MAP_NONE si elle n'y est pas. Le premier groupe, copié chez l'appelant ;
// s'il a débordé, les suivants, dans une fonction à part.
@inline
fn _map_find(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K, h: u64) -> u64 {
    var ctrl: ptr<u8> = m[0].ctrl
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    var base: u64 = ((h >> 7) & m[0].mask) << 4
    unsafe { var v: u8x16 = ctrl[base] }
    var low: u8 = u8(h & 127)
    var want: u8x16 = splat(low)
    var hits: u64 = _map_same(v, want)
    while (hits != 0) {
        var lane: u64 = _map_lane(hits)
        var i: u64 = lane + base
        unsafe { var same: bool = K.eq(slots[i].key, k) }
        @branch(taken = 0.99)
        if (same) {
            return i
        }
        hits &= hits - 1
    }
    var over: ptr<u8> = m[0].over
    unsafe { var bits: u64 = over[base >> 4] }
    var more: u64 = (bits >> (h & 7)) & 1
    @cold
    if (more != 0) {
        return _map_find_next(K, V, m, k, h)
    }
    return MAP_NONE
}

// Les groupes suivants : +1, +2, +3... un nombre de groupes en puissance de 2, chacun est vu une
// fois. Après bien des retraits, tous peuvent avoir débordé : la boucle s'arrête au dernier.
fn _map_find_next(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K, h: u64) -> u64 {
    var ctrl: ptr<u8> = m[0].ctrl
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    var mask: u64 = m[0].mask
    var at: u64 = (h >> 7) & mask
    var low: u8 = u8(h & 127)
    var want: u8x16 = splat(low)
    var over: ptr<u8> = m[0].over
    var step: u64 = 0
    while (step < mask) {
        step += 1
        at = (at + step) & mask
        unsafe { var v: u8x16 = ctrl[at * 16] }
        var hits: u64 = _map_same(v, want)
        while (hits != 0) {
            var lane: u64 = _map_lane(hits)
            var i: u64 = lane + at * 16
            unsafe { var same: bool = K.eq(slots[i].key, k) }
            if (same) {
                return i
            }
            hits &= hits - 1
        }
        unsafe { var bits: u64 = over[at] }
        var more: u64 = (bits >> (h & 7)) & 1
        if (more == 0) {
            return MAP_NONE
        }
    }
    return MAP_NONE
}

// map_ptr et map_get écrivent _map_find sur place : sans appel à revenir, rien à sauvegarder.

// L'adresse de la valeur, None si la clé est absente. Pour lire une struct, ou changer sur place.
fn map_ptr(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K) -> Option<ptr<V>> {
    var h: u64 = K.hash(k)
    var ctrl: ptr<u8> = m[0].ctrl
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    var base: u64 = ((h >> 7) & m[0].mask) << 4
    unsafe { var v: u8x16 = ctrl[base] }
    var low: u8 = u8(h & 127)
    var want: u8x16 = splat(low)
    var hits: u64 = _map_same(v, want)
    while (hits != 0) {
        var lane: u64 = _map_lane(hits)
        var i: u64 = lane + base
        unsafe { var same: bool = K.eq(slots[i].key, k) }
        @branch(taken = 0.99)
        if (same) {
            unsafe { return Option.Some(&slots[i].value) }
        }
        hits &= hits - 1
    }
    var over: ptr<u8> = m[0].over
    unsafe { var bits: u64 = over[base >> 4] }
    var more: u64 = (bits >> (h & 7)) & 1
    @branch(taken = 0.05)
    if (more != 0) {                    // le groupe a débordé : la clé est peut-être plus loin
        return tail _map_ptr_next(K, V, m, k, h)
    }
    return Option.None
}

fn _map_ptr_next(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K, h: u64) -> Option<ptr<V>> {
    var i: u64 = _map_find_next(K, V, m, k, h)
    if (i == MAP_NONE) {
        return Option.None
    }
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    unsafe { return Option.Some(&slots[i].value) }
}

// La valeur, None si la clé est absente. V y est un scalaire ; une struct : map_ptr.
fn map_get(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K) -> Option<V> {
    var h: u64 = K.hash(k)
    var ctrl: ptr<u8> = m[0].ctrl
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    var base: u64 = ((h >> 7) & m[0].mask) << 4
    unsafe { var v: u8x16 = ctrl[base] }
    var low: u8 = u8(h & 127)
    var want: u8x16 = splat(low)
    var hits: u64 = _map_same(v, want)
    while (hits != 0) {
        var lane: u64 = _map_lane(hits)
        var i: u64 = lane + base
        unsafe { var same: bool = K.eq(slots[i].key, k) }
        @branch(taken = 0.99)
        if (same) {
            unsafe { return Option.Some(slots[i].value) }
        }
        hits &= hits - 1
    }
    var over: ptr<u8> = m[0].over
    unsafe { var bits: u64 = over[base >> 4] }
    var more: u64 = (bits >> (h & 7)) & 1
    @branch(taken = 0.05)
    if (more != 0) {                    // le groupe a débordé : la clé est peut-être plus loin
        return tail _map_get_next(K, V, m, k, h)
    }
    return Option.None
}

fn _map_get_next(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K, h: u64) -> Option<V> {
    var i: u64 = _map_find_next(K, V, m, k, h)
    if (i == MAP_NONE) {
        return Option.None
    }
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    unsafe { return Option.Some(slots[i].value) }
}

fn map_has(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K) -> bool {
    var h: u64 = K.hash(k)
    var i: u64 = _map_find(K, V, m, k, h)
    var there: bool = i != MAP_NONE
    return there
}

// --- ajouter --------------------------------------------------------------------------------

// La première case vide sur le chemin de h ; il y en a toujours une. Chaque groupe plein passé
// retient qu'une clé comme h est allée plus loin.
fn _map_hole(ctrl: ptr<u8>, over: ptr<u8>, mask: u64, h: u64) -> u64 {
    var at: u64 = (h >> 7) & mask
    var step: u64 = 0
    unsafe { var v: u8x16 = ctrl[at * 16] }
    var holes: u64 = _map_unused(v)
    var bit: u64 = 1 << (h & 7)
    while (holes == 0) {
        unsafe { var had: u64 = over[at] }
        unsafe { over[at] = u8(had | bit) }
        step += 1
        at = (at + step) & mask
        unsafe { v = ctrl[at * 16] }
        holes = _map_unused(v)
    }
    var lane: u64 = _map_lane(holes)
    return lane + at * 16
}

// Un bloc neuf de cap cases, chaque clé remise à sa place, l'ancien rendu. 0 : refusé, m intacte.
fn _map_move(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, h: ptr<Heap>, cap: u64) -> bool {
    var each: u64 = size_of(MapSlot<K, V>) + 1
    if (cap > HEAP_MAX_BYTES / (each + 1)) {
        return 0
    }
    var o: Option<ptr<u8>> = alloc(u8, h, cap * each + (cap >> 4))
    if (o.tag == Option.None) {
        return 0
    }
    var block: ptr<u8> = o.Some
    unsafe { var slots: ptr<MapSlot<K, V>> = ptr<MapSlot<K, V>>(block) }
    unsafe { var ctrl: ptr<u8> = &block[cap * size_of(MapSlot<K, V>)] }
    fill(u8, ctrl, 128, cap)
    unsafe { var over: ptr<u8> = &ctrl[cap] }
    fill(u8, over, 0, cap >> 4)
    var mask: u64 = (cap >> 4) - 1
    var old: ptr<MapSlot<K, V>> = m[0].slots
    var octl: ptr<u8> = m[0].ctrl
    var n: u64 = m[0].cap
    for (var j: u64 = 0; j < n; j += 1) {
        if (unsafe { octl[j] } < 128) {
            unsafe { var x: u64 = K.hash(old[j].key) }
            var i: u64 = _map_hole(ctrl, over, mask, x)
            unsafe { ctrl[i] = u8(x & 127) }
            @copy
            unsafe { slots[i] = old[j] }
        }
    }
    if (n != 0) {
        dealloc(u8, h, ptr<u8>(old), n * each + (n >> 4))
    }
    m[0].ctrl = ctrl
    m[0].over = over
    m[0].slots = slots
    m[0].mask = mask
    m[0].left = cap - (cap >> 3) - m[0].len
    m[0].cap = cap
    return 1
}

// De la place pour more clés de plus, d'un seul coup. 0 : refusé, m intacte.
fn map_reserve(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, h: ptr<Heap>, more: u64) -> bool {
    if (more <= m[0].left) {
        return 1
    }
    if (more > HEAP_MAX_BYTES) {
        return 0                       // len + more déborderait
    }
    var need: u64 = m[0].len + more
    var cap: u64 = 16
    while (cap - (cap >> 3) < need) {
        cap = cap << 1
    }
    return _map_move(K, V, m, h, cap)
}

// Plus de place : le double, ou la même taille si la moitié est perdue par des retraits
fn _map_grow(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, h: ptr<Heap>) -> bool {
    var cap: u64 = m[0].cap
    if (cap == 0) {
        return _map_move(K, V, m, h, 16)
    }
    if (m[0].len * 16 > cap * 7) {
        cap = cap * 2
    }
    return _map_move(K, V, m, h, cap)
}

// L'adresse de la valeur de k ; absente, k est ajoutée avec la valeur first. Une seule
// recherche : pour compter, `o = map_ptr_or_put(...)` puis `o.Some` += 1. None : le tas refuse.
fn map_ptr_or_put(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, h: ptr<Heap>, k: K, first: V) -> Option<ptr<V>> {
    var x: u64 = K.hash(k)
    var i: u64 = _map_find(K, V, m, k, x)
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    if (i != MAP_NONE) {
        unsafe { return Option.Some(&slots[i].value) }
    }
    i = _map_hole(m[0].ctrl, m[0].over, m[0].mask, x)
    var ctrl: ptr<u8> = m[0].ctrl
    @cold
    if (m[0].left == 0) {               // de plus en plus rare, la capacité double
        var grown: bool = _map_grow(K, V, m, h)
        if (grown == 0) {
            return Option.None
        }
        ctrl = m[0].ctrl
        slots = m[0].slots
        i = _map_hole(ctrl, m[0].over, m[0].mask, x)
    }
    unsafe { ctrl[i] = u8(x & 127) }
    m[0].left -= 1
    m[0].len += 1
    @copy
    unsafe { slots[i].key = k }
    @copy
    unsafe { slots[i].value = first }
    unsafe { return Option.Some(&slots[i].value) }
}

// Ajoute la clé, ou remplace sa valeur. 0 : le tas refuse, m intacte.
fn map_put(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, h: ptr<Heap>, k: K, value: V) -> bool {
    var o: Option<ptr<V>> = map_ptr_or_put(K, V, m, h, k, value)
    if (o.tag == Option.None) {
        return 0
    }
    var p: ptr<V> = o.Some
    @copy
    p[0] = value
    return 1
}

// Pour un script : s'arrêter si la mémoire manque, écrit exprès à l'appel.
fn map_put_or_exit(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, h: ptr<Heap>, k: K, value: V) {
    if (map_put(K, V, m, h, k, value) == 0) {
        sys_write(2, "std.map: mémoire refusée (plafond du tas ou noyau)\n", 53)
        sys_exit_group(12)
    }
}

// --- retirer --------------------------------------------------------------------------------

// Retire la clé : 1 si elle y était.
fn map_del(comptime K: Hash, comptime V: type, m: ptr<Map<K, V>>, k: K) -> bool {
    var x: u64 = K.hash(k)
    var i: u64 = _map_find(K, V, m, k, x)
    if (i == MAP_NONE) {
        return 0
    }
    var ctrl: ptr<u8> = m[0].ctrl
    var over: ptr<u8> = m[0].over
    unsafe { var bits: u64 = over[i >> 4] }
    unsafe { ctrl[i] = 128 }
    if (bits == 0) {                    // sinon la place est perdue jusqu'à la prochaine table
        m[0].left += 1
    }
    m[0].len -= 1
    return 1
}

// --- parcourir ------------------------------------------------------------------------------

// L'adresse de chaque case prise, dans l'ordre de la table (aucun ordre utile). La valeur peut
// changer pendant le parcours ; ni ajout, ni map_free.
gen fn map_each(comptime K: type, comptime V: type, m: ptr<Map<K, V>>) -> ptr<MapSlot<K, V>> {
    var ctrl: ptr<u8> = m[0].ctrl
    var slots: ptr<MapSlot<K, V>> = m[0].slots
    var cap: u64 = m[0].cap
    for (var i: u64 = 0; i < cap; i += 1) {
        if (ctrl[i] < 128) {
            yield &slots[i]
        }
    }
}

// --- le coût d'une recherche ------------------------------------------------------------------
// Une table de 64 cases, les clés 0, 7, 14... 343 (78 %), écrite ici telle que map_put la range :
// le simulateur en connaît chaque octet, donc suit les vrais chemins. Les 32 premières clés
// tournent : les branchements s'apprennent.

const _OVER: [u8; 4] = [0, 0, 0, 0]     // aucun groupe plein

const _CTRL: [u8; 64] = [
    0, 5, 11, 57, 23, 13, 115, 115, 17, 47, 53, 27, 105, 128, 128, 128,
    1, 3, 4, 26, 121, 28, 48, 18, 31, 53, 104, 103, 128, 128, 128, 128,
    2, 28, 6, 8, 26, 52, 14, 16, 108, 126, 22, 56, 128, 128, 128, 128,
    14, 13, 7, 8, 54, 11, 21, 113, 114, 20, 43, 25, 42, 128, 128, 128
]

const _SLOTS: [u64; 128] = [
    0, 0, 28, 4, 56, 8, 84, 12, 112, 16, 140, 20, 168, 24, 189, 27,
    196, 28, 224, 32, 252, 36, 280, 40, 308, 44, 0, 0, 0, 0, 0, 0,
    7, 1, 35, 5, 49, 7, 77, 11, 119, 17, 161, 23, 203, 29, 231, 33,
    245, 35, 273, 39, 315, 45, 336, 48, 0, 0, 0, 0, 0, 0, 0, 0,
    14, 2, 42, 6, 70, 10, 98, 14, 126, 18, 154, 22, 182, 26, 210, 30,
    266, 38, 287, 41, 294, 42, 322, 46, 0, 0, 0, 0, 0, 0, 0, 0,
    21, 3, 63, 9, 91, 13, 105, 15, 133, 19, 147, 21, 175, 25, 217, 31,
    238, 34, 259, 37, 301, 43, 329, 47, 343, 49, 0, 0, 0, 0, 0, 0
]

fn _posed(m: ptr<Map<u64, u64>>) {
    m[0].ctrl = ptr<u8>(&_CTRL[0])
    m[0].over = ptr<u8>(&_OVER[0])
    unsafe { m[0].slots = ptr<MapSlot<u64, u64>>(&_SLOTS[0]) }
    m[0].mask = 3
    m[0].len = 50
    m[0].left = 6
    m[0].cap = 64
}

@data(n = 1024)
fn map_hits(n: u64) -> u64 {
    var m: Map<u64, u64>
    _posed(&m)
    var s: u64 = 0
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 9.5)
    @expect(gracemont: cycles_per_iter <= 16)
    @expect(neoverse_n2: cycles_per_iter <= 16)
    while (i < n) {
        var o: Option<u64> = map_get(u64, u64, &m, (i & 31) * 7)
        if (o.tag == Option.Some) {
            s += o.Some
        }
        i += 1
    }
    return s
}

@data(n = 1024)
fn map_misses(n: u64) -> u64 {
    var m: Map<u64, u64>
    _posed(&m)
    var s: u64 = 0
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 15.5)
    @expect(gracemont: cycles_per_iter <= 22.5)
    @expect(neoverse_n2: cycles_per_iter <= 18.5)
    while (i < n) {
        var o: Option<u64> = map_get(u64, u64, &m, (i & 31) * 7 + 1)
        if (o.tag == Option.Some) {
            s += 1
        }
        i += 1
    }
    return s
}

// --- tests (cpu-lang test src/cpu_lang/lib/std/map.cl) ---

struct _Cell {
    x: i32
    y: i32
}

impl Hash for _Cell {
    fn hash(k: _Cell) -> u64 {
        return 5                       // toutes dans le même groupe : le pire cas
    }
    fn eq(a: _Cell, b: _Cell) -> bool {
        if (a.x == b.x && a.y == b.y) {
            return 1
        }
        return 0
    }
}

struct _Stats {
    count: u64
    sum: f64
}

test "clés et valeurs struct, toutes les clés au même hachage" {
    var h: Heap
    heap_init(&h, 1 << 22)
    var m: Map<_Cell, _Stats>
    map_init(_Cell, _Stats, &m)
    var c: _Cell
    var s: _Stats
    for (var i: u64 = 0; i < 200; i += 1) {
        c.x = i32(i)
        c.y = 0 - i32(i)
        s.count = i
        s.sum = f64(i) * 0.5
        map_put_or_exit(_Cell, _Stats, &m, &h, c, s)
    }
    assert(m.len == 200)
    var bad: u64 = 0
    for (var j: u64 = 0; j < 200; j += 2) {
        c.x = i32(j)
        c.y = 0 - i32(j)
        if (map_del(_Cell, _Stats, &m, c) == 0) {
            bad += 1
        }
    }
    for (var q: u64 = 0; q < 200; q += 1) {
        c.x = i32(q)
        c.y = 0 - i32(q)
        var o: Option<ptr<_Stats>> = map_ptr(_Cell, _Stats, &m, c)
        if (q & 1 == 0) {
            if (o.tag == Option.Some) {
                bad += 1
            }
        } else {
            if (o.tag == Option.None) {
                bad += 1
            } else {
                var p: ptr<_Stats> = o.Some
                if (p[0].count != q) {
                    bad += 1
                }
            }
        }
    }
    assert(bad == 0)
    map_free(_Cell, _Stats, &m, &h)
    heap_release(&h)
}

test "clés chaînes : compter, vider, refaire" {
    var h: Heap
    heap_init(&h, 1 << 20)
    var m: Map<Str, u32>
    map_init(Str, u32, &m)
    var text: ptr<u8> = "le chat et le chien et le rat"
    var at: u64 = 0
    for (var i: u64 = 0; i < 30; i += 1) {
        if (i == 29 || text[i] == 32) {
            var w: Str
            w.ptr = &text[at]
            w.len = i - at
            var o: Option<ptr<u32>> = map_ptr_or_put(Str, u32, &m, &h, w, 0)
            var n: ptr<u32> = o.Some
            n[0] += 1
            at = i + 1
        }
    }
    assert(m.len == 5)
    var k: Str
    k.ptr = "le"
    k.len = 2
    var le: Option<u32> = map_get(Str, u32, &m, k)
    assert(le.Some == 3)
    k.ptr = "et"
    var et: Option<u32> = map_get(Str, u32, &m, k)
    assert(et.Some == 2)
    map_clear(Str, u32, &m)
    var gone: bool = map_has(Str, u32, &m, k)
    assert(gone == 0)
    assert(m.len == 0)
    map_put_or_exit(Str, u32, &m, &h, k, 9)
    var again: Option<u32> = map_get(Str, u32, &m, k)
    assert(again.Some == 9)
    map_free(Str, u32, &m, &h)
    heap_release(&h)
}

global _AREA: [u64; 512]

test "le tas refuse : rien n'est perdu ; la place réservée ne demande plus rien" {
    var h: Heap
    heap_init_in(&h, ptr<u8>(&_AREA[0]), 4096)
    var m: Map<u64, u64>
    map_init(u64, u64, &m)
    var i: u64 = 0
    var ok: bool = 1
    while (ok == 1) {
        ok = map_put(u64, u64, &m, &h, i, i * 3)
        i += 1
    }
    assert(m.len == i - 1)
    var bad: u64 = 0
    for (var j: u64 = 0; j < i - 1; j += 1) {
        var o: Option<u64> = map_get(u64, u64, &m, j)
        if (o.tag == Option.None) {
            bad += 1
        } else {
            if (o.Some != j * 3) {
                bad += 1
            }
        }
    }
    assert(bad == 0)
    var same: bool = map_put(u64, u64, &m, &h, 2, 7)   // remplacer ne prend pas de place
    assert(same == 1)
    var huge: bool = map_reserve(u64, u64, &m, &h, 1 << 60)
    assert(huge == 0)
    var r: Heap
    heap_init(&r, 1 << 22)
    var q: Map<u64, u64>
    map_init(u64, u64, &q)
    var got: bool = map_reserve(u64, u64, &q, &r, 1000)
    assert(got == 1)
    assert(q.cap == 2048)
    var ctrl: ptr<u8> = q.ctrl
    for (var z: u64 = 0; z < 1000; z += 1) {
        map_put_or_exit(u64, u64, &q, &r, z << 40, z)
    }
    assert(u64(ctrl) == u64(q.ctrl))
    heap_release(&r)
}

test "la table des contrats est celle que map_put range" {
    var s: u64 = map_hits(64)
    assert(s == 992)
    var none: u64 = map_misses(64)
    assert(none == 0)
    var h: Heap
    heap_init(&h, 1 << 20)
    var m: Map<u64, u64>
    map_init(u64, u64, &m)
    map_reserve(u64, u64, &m, &h, 50)
    for (var i: u64 = 0; i < 50; i += 1) {
        map_put_or_exit(u64, u64, &m, &h, i * 7, i)
    }
    assert(m.cap == 64)
    var ctrl: ptr<u8> = m.ctrl
    var bad: u64 = 0
    for (var j: u64 = 0; j < 64; j += 1) {
        if (ctrl[j] != _CTRL[j]) {
            bad += 1
        }
    }
    var over: ptr<u8> = m.over
    for (var g: u64 = 0; g < 4; g += 1) {
        if (over[g] != _OVER[g]) {
            bad += 1
        }
    }
    assert(bad == 0)
    heap_release(&h)
}

test "tous les groupes débordés : une recherche finit, la table se refait" {
    var h: Heap
    heap_init(&h, 1 << 22)
    var m: Map<u64, u64>
    map_init(u64, u64, &m)
    for (var i: u64 = 0; i < 112; i += 1) {          // 128 cases, pleines aux 7/8
        map_put_or_exit(u64, u64, &m, &h, i, i)
    }
    assert(m.cap == 128)
    fill(u8, m.over, 255, 8)
    var bad: u64 = 0
    for (var j: u64 = 0; j < 500; j += 1) {
        var there: bool = map_has(u64, u64, &m, j)
        var want: bool = j < 112
        if (there != want) {
            bad += 1
        }
    }
    for (var d: u64 = 0; d < 100; d += 1) {
        if (map_del(u64, u64, &m, d) == 0) {
            bad += 1
        }
    }
    assert(m.len == 12)
    assert(m.left == 0)                              // aucune place rendue
    map_put_or_exit(u64, u64, &m, &h, 1000, 1)
    assert(m.cap == 128)                             // refaite à la même taille
    assert(m.left == 99)
    for (var k: u64 = 0; k < 112; k += 1) {
        var kept: bool = map_has(u64, u64, &m, k)
        var due: bool = k >= 100
        if (kept != due) {
            bad += 1
        }
    }
    assert(bad == 0)
    map_free(u64, u64, &m, &h)
    heap_release(&h)
}

test "ajouter, remplacer, retirer, contre un tableau de référence" {
    var h: Heap
    heap_init(&h, 1 << 26)
    var m: Map<u64, u64>
    map_init(u64, u64, &m)
    var none: Option<u64> = map_get(u64, u64, &m, 3)
    assert(none.tag == Option.None)
    var ref: [u64; 1024]
    for (var i: u64 = 0; i < 1024; i += 1) {
        ref[i] = 0
    }
    var x: u64 = 1
    var bad: u64 = 0
    var len: u64 = 0
    for (var t: u64 = 0; t < 60000; t += 1) {
        x = x * 6364136223846793005 + 1442695040888963407
        var k: u64 = (x >> 33) & 1023
        var what: u64 = (x >> 50) & 3
        if (what < 2) {
            if (ref[k] == 0) {
                len += 1
            }
            ref[k] = t + 1
            var ok: bool = map_put(u64, u64, &m, &h, k << 20, t + 1)
            if (ok == 0) {
                bad += 1
            }
        }
        if (what == 2) {
            var there: bool = ref[k] != 0
            var gone: bool = map_del(u64, u64, &m, k << 20)
            if (gone != there) {
                bad += 1
            }
            if (ref[k] != 0) {
                len -= 1
            }
            ref[k] = 0
        }
        if (what == 3) {
            var v: Option<u64> = map_get(u64, u64, &m, k << 20)
            var got: u64 = 0
            if (v.tag == Option.Some) {
                got = v.Some
            }
            if (got != ref[k]) {
                bad += 1
            }
        }
        if (m.len != len) {
            bad += 1
        }
    }
    assert(bad == 0)
    assert(m.cap <= 2048)                  // les cases effacées sont reprises, la table ne gonfle pas
    var seen: u64 = 0
    for (s in map_each(u64, u64, &m)) {
        seen += 1
        if (ref[s[0].key >> 20] != s[0].value) {
            bad += 1
        }
    }
    assert(seen == len)
    assert(bad == 0)
    map_free(u64, u64, &m, &h)
    heap_release(&h)
}
