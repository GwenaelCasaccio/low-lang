// std.map : une table de hachage, clés chaînes (adresse + longueur) -> valeurs u64.
//
//   import std.map
//   var m: Map
//   map_init(&m, 64)
//   map_put(&m, "x", 1, 42)                     // ajoute ou remplace
//   var (found: u64, v: u64) = map_get(&m, "x", 1)
//   map_del(&m, "x", 1)
//
// Adressage ouvert, sondage linéaire : les cases sont contiguës (32 o, deux par ligne de
// cache), une recherche lit la case de départ puis les suivantes, que le préchargeur suit.
// Capacité en puissance de 2 : la case de départ est h & (cap - 1), pas de division. Chaque
// case garde le hachage de sa clé : str_eq n'est appelée que si les hachages sont égaux.
// Remplie aux 3/4, la table double et tout est réinséré. Une suppression recule les cases
// suivantes de la même grappe (pas de case « supprimée » qui allongerait les recherches).
//
// La table ne copie pas les clés : la chaîne doit vivre aussi longtemps que la table (un
// identifiant pris dans le source, ou copié dans une arène par str_copy). Le hachage est
// str_hash (FNV-1a) : ~4 cycles par octet de clé, une chaîne de dépendances.

import std.libc
import std.str

struct MapSlot {
    hash: u64      // 0 : case vide
    key: ptr<u8>
    klen: u64
    value: u64
}

struct Map {
    slots: ptr<MapSlot>
    cap: u64
    len: u64
}

fn _map_hash(key: ptr<u8>, klen: u64) -> u64 {
    var h: u64 = str_hash(key, klen)
    if (h == 0) {
        h = 1                                  // 0 marque une case vide
    }
    return h
}

fn _map_alloc(m: ptr<Map>, cap: u64) {
    var raw: ptr<u8> = calloc(cap, size_of(MapSlot))
    if (raw == 0) {
        write(2, "std.map: plus de mémoire\n", 26)
        abort()
    }
    m[0].slots = ptr<MapSlot>(raw)
    m[0].cap = cap
    m[0].len = 0
}

// au moins `cap` cases, arrondi à une puissance de 2 (8 au moins)
fn map_init(m: ptr<Map>, cap: u64) {
    var c: u64 = 8
    while (c < cap) {
        c = c << 1
    }
    _map_alloc(m, c)
}

fn map_free(m: ptr<Map>) {
    free(ptr<u8>(m[0].slots))
    m[0].slots = 0
    m[0].cap = 0
    m[0].len = 0
}

fn map_len(m: ptr<Map>) -> u64 {
    return m[0].len
}

// la case de la clé, ou la case vide où elle irait
fn _map_find(m: ptr<Map>, key: ptr<u8>, klen: u64, h: u64) -> u64 {
    var slots: ptr<MapSlot> = m[0].slots
    var mask: u64 = m[0].cap - 1
    var i: u64 = h & mask
    while (slots[i].hash != 0) {
        if (slots[i].hash == h && slots[i].klen == klen) {
            var same: bool = str_eq(slots[i].key, klen, key, klen)
            if (same) {
                return i
            }
        }
        i = (i + 1) & mask
    }
    return i
}

// la table doublée : chaque entrée réinsérée à sa nouvelle place
fn _map_grow(m: ptr<Map>) {
    var old: ptr<MapSlot> = m[0].slots
    var n: u64 = m[0].cap
    _map_alloc(m, n * 2)
    var mask: u64 = n * 2 - 1
    var slots: ptr<MapSlot> = m[0].slots
    var k: u64 = 0
    while (k < n) {
        if (old[k].hash != 0) {
            var i: u64 = old[k].hash & mask
            while (slots[i].hash != 0) {
                i = (i + 1) & mask
            }
            @copy
            slots[i] = old[k]
            m[0].len += 1
        }
        k += 1
    }
    free(ptr<u8>(old))
}

// ajoute la clé, ou remplace sa valeur
fn map_put(m: ptr<Map>, key: ptr<u8>, klen: u64, value: u64) {
    if ((m[0].len + 1) * 4 > m[0].cap * 3) {
        _map_grow(m)
    }
    var h: u64 = _map_hash(key, klen)
    var i: u64 = _map_find(m, key, klen, h)
    var slots: ptr<MapSlot> = m[0].slots
    if (slots[i].hash == 0) {
        slots[i].hash = h
        slots[i].key = key
        slots[i].klen = klen
        m[0].len += 1
    }
    slots[i].value = value
}

// (1, valeur) si la clé y est, (0, 0) sinon
fn map_get(m: ptr<Map>, key: ptr<u8>, klen: u64) -> (u64, u64) {
    var h: u64 = _map_hash(key, klen)
    var i: u64 = _map_find(m, key, klen, h)
    var slots: ptr<MapSlot> = m[0].slots
    var found: u64 = 0
    var value: u64 = 0
    if (slots[i].hash != 0) {
        found = 1
        value = slots[i].value
    }
    return (found, value)
}

// retire la clé (1 si elle y était) ; les cases suivantes de la grappe reculent
fn map_del(m: ptr<Map>, key: ptr<u8>, klen: u64) -> u64 {
    var h: u64 = _map_hash(key, klen)
    var i: u64 = _map_find(m, key, klen, h)
    var slots: ptr<MapSlot> = m[0].slots
    if (slots[i].hash == 0) {
        return 0
    }
    var mask: u64 = m[0].cap - 1
    var j: u64 = i
    var going: u64 = 1
    while (going != 0) {
        j = (j + 1) & mask
        if (slots[j].hash == 0) {
            going = 0
        } else {
            var home: u64 = slots[j].hash & mask
            // j peut prendre la place i si sa case de départ n'est pas entre i (exclu) et j
            var dist_home: u64 = (j - home) & mask
            var dist_hole: u64 = (j - i) & mask
            if (dist_home >= dist_hole) {
                @copy
                slots[i] = slots[j]
                i = j
            }
        }
    }
    slots[i].hash = 0
    m[0].len -= 1
    return 1
}
