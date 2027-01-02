// bootstrap/uarchjson.cl : les coûts mesurés de uops.info, lus comme costs.load (#947).
//
// Le fichier (adl-p.json, adl-e.json : ~380 Ko chacun) est lu au démarrage dans le dossier de données
// à côté de la bibliothèque : LIB/../uarch/data/FICHIER (LIB : le --lib des outils, src/cpu_lang/lib).
// std.json en fait la bande (json_parse), parcourue ici pour remplir un UaUops (bootstrap/uarch.cl) :
// l'en-tête (data_info), puis chaque mnémonique et ses variantes, dans l'ordre du fichier. Les textes
// restent dans la bande (doc.text), internés dans la table du modèle.
//
// Ce que Python lirait autrement n'est jamais écrit autrement : ce que ce lecteur ne sait pas lire
// comme costs.load (une clé deux fois, une valeur d'un autre type, un nombre que std.json refuse, une
// clé de latence inconnue) est refusé, code 3. Un fichier absent : code 2, avec son chemin.

import std.alloc
// std.json avant tout module qui importe std.float (std.io) : sinon le hachage du profil de
// _json_tape (json.profile) change avec l'ordre des imports et la compilation est refusée (#992)
import std.file
import std.json
import std.array
import std.hash
import std.io
import std.map
import std.option
import std.sys
import uarch

const UJ_LOW = 4294967295

// Le mot k de la bande
fn uj_word(x: ptr<UaUops>, k: u64) -> u64 {
    var t: ptr<u64> = x[0].doc.tape
    unsafe { return t[k] }
}

fn uj_kind(x: ptr<UaUops>, k: u64) -> u64 {
    return uj_word(x, k) >> 56
}

// La place d'après la valeur en k
fn uj_after(x: ptr<UaUops>, k: u64) -> u64 {
    var w: u64 = uj_word(x, k)
    var kind: u64 = w >> 56
    if (kind == '{' || kind == '[') {
        return w & UJ_LOW
    }
    if (kind == 'l' || kind == 'u' || kind == 'd') {
        return k + 2
    }
    return k + 1
}

fn uj_refuse(what: slice<u8>) {
    eprint("uarchdump : uops.info : ")
    eprint(what)
    eprint(" (pas encore)\n")
    sys_exit_group(3)
}

// Les octets de la chaîne en k
fn uj_bytes(x: ptr<UaUops>, k: u64) -> slice<u8> {
    if (uj_kind(x, k) != '"') {
        uj_refuse("une valeur qui n'est pas une chaîne")
    }
    var at: u64 = uj_word(x, k) & UJ_LOW
    var text: ptr<u8> = x[0].doc.text
    unsafe { var size: ptr<u32> = ptr<u32>(u64(text) + at) }
    unsafe { return slice(&text[at + 4], u64(size[0])) }
}

fn uj_text(m: ptr<UaModel>, x: ptr<UaUops>, k: u64) -> u64 {
    return ua_text(m, uj_bytes(x, k))
}

// Un entier positif en k (Python : un int)
fn uj_int(x: ptr<UaUops>, k: u64) -> u64 {
    var kind: u64 = uj_kind(x, k)
    var v: u64 = uj_word(x, k + 1)
    if (kind == 'u' || (kind == 'l' && i64(v) >= 0)) {
        return v
    }
    uj_refuse("une valeur qui n'est pas un entier positif")
    return 0
}

fn uj_null(x: ptr<UaUops>, k: u64) -> bool {
    return uj_kind(x, k) == 'n'
}

fn uj_is(s: slice<u8>, name: slice<u8>) -> bool {
    if (s.len != name.len) {
        return 0
    }
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] != name[i]) {
            return 0
        }
    }
    return 1
}

// Les éléments du tableau en k, dans v : des chaînes (texts) ou des entiers
fn uj_list(m: ptr<UaModel>, x: ptr<UaUops>, k: u64, v: ptr<Vec<u64>>, texts: bool) {
    if (uj_kind(x, k) != '[') {
        uj_refuse("une valeur qui n'est pas un tableau")
    }
    var end: u64 = uj_after(x, k) - 1
    var e: u64 = k + 1
    while (e < end) {
        if (texts) {
            ua_int(m, v, uj_text(m, x, e))
        } else {
            ua_int(m, v, uj_int(x, e))
        }
        e = uj_after(x, e)
    }
}

// Le numéro d'une clé de latence, 0 si elle est inconnue
fn uj_lat_key(s: slice<u8>) -> u64 {
    if (uj_is(s, "from")) {
        return UA_LAT_FROM
    }
    if (uj_is(s, "to")) {
        return UA_LAT_TO
    }
    if (uj_is(s, "reg")) {
        return UA_LAT_REG
    }
    if (uj_is(s, "mem")) {
        return UA_LAT_MEM
    }
    if (uj_is(s, "addr")) {
        return UA_LAT_ADDR
    }
    if (uj_is(s, "same_reg")) {
        return UA_LAT_SAME_REG
    }
    if (uj_is(s, "upper_bound")) {
        return UA_LAT_UPPER_BOUND
    }
    return 0
}

// La latence de l'objet en k
fn uj_latency(m: ptr<UaModel>, x: ptr<UaUops>, k: u64, l: ptr<UaLatency>) {
    if (uj_kind(x, k) != '{') {
        uj_refuse("une latence qui n'est pas un objet")
    }
    l[0].order = 0
    l[0].count = 0
    vec_init(u64, &l[0].upper_bound)
    var seen: u64 = 0
    var end: u64 = uj_after(x, k) - 1
    var e: u64 = k + 1
    while (e < end) {
        var key: u64 = uj_lat_key(uj_bytes(x, e))
        if (key == 0) {
            uj_refuse("une clé de latence inconnue")
        }
        if ((seen >> key) & 1 != 0) {
            uj_refuse("une clé de latence deux fois")
        }
        seen = seen | (1 << key)
        l[0].order = l[0].order | (key << (4 * l[0].count))
        l[0].count = l[0].count + 1
        var v: u64 = e + 1
        if (key == UA_LAT_UPPER_BOUND) {
            uj_list(m, x, v, &l[0].upper_bound, 1)
        } else {
            uj_lat_set(l, key, uj_int(x, v))
        }
        e = uj_after(x, v)
    }
}

fn uj_lat_set(l: ptr<UaLatency>, key: u64, v: u64) {
    if (key == UA_LAT_FROM) {
        l[0].from_op = v
    } else if (key == UA_LAT_TO) {
        l[0].to_op = v
    } else if (key == UA_LAT_REG) {
        l[0].reg = v
    } else if (key == UA_LAT_MEM) {
        l[0].mem = v
    } else if (key == UA_LAT_ADDR) {
        l[0].addr = v
    } else {
        l[0].same_reg = v
    }
}

// La valeur entière de la clé key (pas upper_bound)
fn uj_lat_get(l: ptr<UaLatency>, key: u64) -> u64 {
    if (key == UA_LAT_FROM) {
        return l[0].from_op
    }
    if (key == UA_LAT_TO) {
        return l[0].to_op
    }
    if (key == UA_LAT_REG) {
        return l[0].reg
    }
    if (key == UA_LAT_MEM) {
        return l[0].mem
    }
    if (key == UA_LAT_ADDR) {
        return l[0].addr
    }
    return l[0].same_reg
}

// La clé key écrite comme un chemin du vidage : `["from"]`
fn uj_lat_name(key: u64) -> slice<u8> {
    if (key == UA_LAT_FROM) {
        return "[\"from\"]"
    }
    if (key == UA_LAT_TO) {
        return "[\"to\"]"
    }
    if (key == UA_LAT_REG) {
        return "[\"reg\"]"
    }
    if (key == UA_LAT_MEM) {
        return "[\"mem\"]"
    }
    if (key == UA_LAT_ADDR) {
        return "[\"addr\"]"
    }
    if (key == UA_LAT_SAME_REG) {
        return "[\"same_reg\"]"
    }
    return "[\"upper_bound\"]"
}

// Les clés d'une variante (costs.load) : les six premières exigées, les autres lues par .get
const UJ_FORM = 1
const UJ_OPERANDS = 2
const UJ_OPERAND_IDX = 3
const UJ_FLAGS_IDX = 4
const UJ_PORTS = 5
const UJ_LATENCY = 6
const UJ_PORTS_INDEXED = 7
const UJ_UOPS = 8
const UJ_SLOTS = 9
const UJ_SLOTS_INDEXED = 10
const UJ_THROUGHPUT = 11

fn uj_variant_key(s: slice<u8>) -> u64 {
    if (uj_is(s, "form")) {
        return UJ_FORM
    }
    if (uj_is(s, "operands")) {
        return UJ_OPERANDS
    }
    if (uj_is(s, "operand_idx")) {
        return UJ_OPERAND_IDX
    }
    if (uj_is(s, "flags_idx")) {
        return UJ_FLAGS_IDX
    }
    if (uj_is(s, "ports")) {
        return UJ_PORTS
    }
    if (uj_is(s, "latency")) {
        return UJ_LATENCY
    }
    if (uj_is(s, "ports_indexed")) {
        return UJ_PORTS_INDEXED
    }
    if (uj_is(s, "uops")) {
        return UJ_UOPS
    }
    if (uj_is(s, "slots")) {
        return UJ_SLOTS
    }
    if (uj_is(s, "slots_indexed")) {
        return UJ_SLOTS_INDEXED
    }
    if (uj_is(s, "throughput")) {
        return UJ_THROUGHPUT
    }
    return 0                                     // une autre clé : costs.load ne la lit pas
}

fn uj_variant_init(v: ptr<UaVariant>) {
    v[0].form = 0
    vec_init(u64, &v[0].operands)
    vec_init(u64, &v[0].operand_idx)
    vec_init(u64, &v[0].flags_idx)
    v[0].ports = 0
    v[0].has_ports_indexed = 0
    v[0].ports_indexed = 0
    v[0].has_uops = 0
    v[0].uops = 0
    v[0].has_slots = 0
    v[0].slots = 0
    v[0].has_slots_indexed = 0
    v[0].slots_indexed = 0
    vec_init(UaLatency, &v[0].latency)
    v[0].has_throughput = 0
    v[0].throughput = 0
}

// Les latences du tableau en k
fn uj_latencies(m: ptr<UaModel>, x: ptr<UaUops>, k: u64, v: ptr<UaVariant>) {
    if (uj_kind(x, k) != '[') {
        uj_refuse("latency n'est pas un tableau")
    }
    var end: u64 = uj_after(x, k) - 1
    var e: u64 = k + 1
    while (e < end) {
        var l: ptr<UaLatency> = ua_latency_slot(m, &v[0].latency)
        uj_latency(m, x, e, l)
        e = uj_after(x, e)
    }
}

// Un entier ou null (uops, slots, slots_indexed) ; rend 1 s'il y a un entier, dans out
fn uj_int_or_null(x: ptr<UaUops>, k: u64, out: ptr<u64>) -> bool {
    if (uj_null(x, k)) {
        return 0
    }
    out[0] = uj_int(x, k)
    return 1
}

// La valeur de la clé key de la variante, en k
fn uj_variant_field(m: ptr<UaModel>, x: ptr<UaUops>, k: u64, v: ptr<UaVariant>, key: u64) {
    if (key == UJ_FORM) {
        v[0].form = uj_text(m, x, k)
    } else if (key == UJ_OPERANDS) {
        uj_list(m, x, k, &v[0].operands, 1)
    } else if (key == UJ_OPERAND_IDX) {
        uj_list(m, x, k, &v[0].operand_idx, 0)
    } else if (key == UJ_FLAGS_IDX) {
        uj_list(m, x, k, &v[0].flags_idx, 0)
    } else if (key == UJ_PORTS) {
        v[0].ports = uj_text(m, x, k)
    } else if (key == UJ_LATENCY) {
        uj_latencies(m, x, k, v)
    } else if (key == UJ_PORTS_INDEXED) {
        v[0].has_ports_indexed = uj_kind(x, k) != 'n'
        if (v[0].has_ports_indexed) {
            v[0].ports_indexed = uj_text(m, x, k)
        }
    } else if (key == UJ_UOPS) {
        v[0].has_uops = uj_int_or_null(x, k, &v[0].uops)
    } else if (key == UJ_SLOTS) {
        v[0].has_slots = uj_int_or_null(x, k, &v[0].slots)
    } else if (key == UJ_SLOTS_INDEXED) {
        v[0].has_slots_indexed = uj_int_or_null(x, k, &v[0].slots_indexed)
    } else {
        var kind: u64 = uj_kind(x, k)
        v[0].has_throughput = kind != 'n'
        if (kind == 'd') {
            v[0].throughput = uj_word(x, k + 1)
        } else if (kind != 'n') {
            uj_refuse("un débit qui n'est pas écrit en flottant")
        }
    }
}

// La variante de l'objet en k
fn uj_variant(m: ptr<UaModel>, x: ptr<UaUops>, k: u64) {
    if (uj_kind(x, k) != '{') {
        uj_refuse("une variante qui n'est pas un objet")
    }
    var v: ptr<UaVariant> = ua_variant_slot(m, &x[0].variants)
    uj_variant_init(v)
    var seen: u64 = 0
    var end: u64 = uj_after(x, k) - 1
    var e: u64 = k + 1
    while (e < end) {
        var key: u64 = uj_variant_key(uj_bytes(x, e))
        if (key != 0) {
            if ((seen >> key) & 1 != 0) {
                uj_refuse("une clé de variante deux fois")
            }
            seen = seen | (1 << key)
            uj_variant_field(m, x, e + 1, v, key)
        }
        e = uj_after(x, e + 1)
    }
    if ((seen & 126) != 126) {                   // form, operands, operand_idx, flags_idx, ports, latency
        uj_refuse("une variante sans une clé exigée")
    }
}

// Les mnémoniques de l'objet en k (instructions)
fn uj_instructions(m: ptr<UaModel>, x: ptr<UaUops>, k: u64) {
    if (uj_kind(x, k) != '{') {
        uj_refuse("instructions n'est pas un objet")
    }
    var end: u64 = uj_after(x, k) - 1
    var e: u64 = k + 1
    while (e < end) {
        var name: slice<u8> = uj_bytes(x, e)
        var s: Str
        s.ptr = name.ptr
        s.len = name.len
        if (map_has(Str, u64, &x[0].index, s)) {
            uj_refuse("un mnémonique deux fois")
        }
        map_put_or_exit(Str, u64, &x[0].index, m[0].h, s, x[0].names.len)
        var a: u64 = e + 1
        if (uj_kind(x, a) != '[') {
            uj_refuse("des variantes qui ne sont pas un tableau")
        }
        var first: u64 = x[0].variants.len
        var stop: u64 = uj_after(x, a) - 1
        var j: u64 = a + 1
        while (j < stop) {
            uj_variant(m, x, j)
            j = uj_after(x, j)
        }
        var n: ptr<UaMnem> = ua_mnem_slot(m, &x[0].names)
        n[0].name = ua_text(m, name)
        n[0].first = first
        n[0].count = x[0].variants.len - first
        e = uj_after(x, a)
    }
}

// La racine : l'en-tête (toute clé sauf instructions, une chaîne) et instructions
fn uj_root(m: ptr<UaModel>, x: ptr<UaUops>) {
    if (uj_kind(x, 1) != '{') {
        uj_refuse("la racine n'est pas un objet")
    }
    var found: u64 = 0
    var end: u64 = uj_after(x, 1) - 1
    var e: u64 = 2
    while (e < end) {
        var key: slice<u8> = uj_bytes(x, e)
        var t: u64 = ua_text(m, key)
        if (uj_is(key, "instructions")) {
            if (found != 0) {
                uj_refuse("instructions deux fois")
            }
            found = 1
            uj_instructions(m, x, e + 1)
        } else {
            for (var i: u64 = 0; i < x[0].info.len; i += 1) {
                var d: ptr<UaPair> = x[0].info.data
                unsafe { var same: bool = d[i].key == t }
                if (same) {
                    uj_refuse("une clé de l'en-tête deux fois")
                }
            }
            var p: ptr<UaPair> = ua_pair_slot(m, &x[0].info)
            p[0].key = t
            p[0].value = uj_text(m, x, e + 1)
        }
        e = uj_after(x, e + 1)
    }
    if (found == 0) {
        uj_refuse("pas d'instructions")
    }
}

// LIB/../uarch/data/FICHIER, terminé par un 0
fn uj_path(m: ptr<UaModel>, lib: slice<u8>, file: slice<u8>) -> slice<u8> {
    var mid: slice<u8> = "/../uarch/data/"
    var n: u64 = lib.len + mid.len + file.len
    var p: ptr<u8> = alloc_or_exit(u8, m[0].h, n + 1)
    unsafe { copy_u8(p, lib.ptr, lib.len) }
    unsafe { copy_u8(&p[lib.len], mid.ptr, mid.len) }
    unsafe { copy_u8(&p[lib.len + mid.len], file.ptr, file.len) }
    unsafe { p[n] = 0 }
    unsafe { return slice(p, n) }
}

// Le fichier de uops.info file (un texte du modèle), lu une seule fois
fn uj_load(m: ptr<UaModel>, lib: slice<u8>, file: u64) -> ptr<UaUops> {
    var d: ptr<ptr<UaUops>> = m[0].uops.data
    for (var i: u64 = 0; i < m[0].uops.len; i += 1) {
        unsafe { var x: ptr<UaUops> = d[i] }
        if (x[0].file == file) {
            return x
        }
    }
    var path: slice<u8> = uj_path(m, lib, ua_bytes(m, file))
    var (src: ptr<u8>, len: i64) = file_map(path.ptr)
    if (len < 0) {
        eprint("uarchdump : ")
        eprint(path)
        eprint(" : fichier absent (les coûts mesurés de uops.info, à côté de --lib)\n")
        sys_exit_group(2)
    }
    var y: ptr<UaUops> = alloc_or_exit(UaUops, m[0].h, 1)
    y[0].file = file
    vec_init(UaPair, &y[0].info)
    vec_init(UaMnem, &y[0].names)
    vec_init(UaVariant, &y[0].variants)
    map_init(Str, u64, &y[0].index)
    json_init(&y[0].doc)
    var r: Result<u64, JsonError> = json_parse(&y[0].doc, m[0].h, slice(src, u64(len)))
    if (r.tag != Result.Ok) {
        uj_refuse("un texte que std.json refuse")
    }
    uj_root(m, y)
    vec_push_or_exit(ptr<UaUops>, &m[0].uops, m[0].h, y)
    return y
}
