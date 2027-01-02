// bootstrap/irarena.cl : l'IR en mémoire, des nœuds étiquetés dans des Vec sur le tas (#947).
//
// Une bibliothèque : irread.cl y range le texte de l'IR relu, irwrite.cl l'écrit, irschema.cl
// (généré) y décrit les classes. Aucune grande table statique (décision de #947 : la limite de
// 2 Gio) : tout est sur le tas dynamique, qui grandit à la demande.
//
// Une valeur est le rang de son premier mot dans w (0 : absente, le défaut de son champ). Ce mot
// dit son genre (VK_*) dans l'octet bas et un nombre au-dessus (aux) ; la suite dépend du genre :
//
//   VK_NIL                  rien
//   VK_INT    aux 1 : < 0   la valeur absolue (un int de Python entre -2^64 et 2^64, exclus)
//   VK_FLOAT                les bits du f64
//   VK_STR    aux longueur  le début de ses octets dans b
//   VK_LIST, VK_TUPLE       aux n, puis n valeurs
//   VK_DICT   aux n paires  puis 2n valeurs : clé, valeur, dans l'ordre
//   VK_RANGE                début, fin (deux VK_INT ; un pas de 1)
//   VK_OBJ    aux classe    puis une valeur par champ de la classe, dans l'ordre du schéma
//
// Le texte lu, avant d'être typé, est rangé à part (r, rb, vidés à chaque ligne) : RK_LIST (aux n,
// puis n valeurs) et RK_OBJ (aux npos : le nom, nnamed, les npos valeurs, puis nnamed paires nom,
// valeur) ; les entiers, textes et nil y ont les genres VK_*.
//
// Le schéma (irschema.cl) : les classes et leurs champs (nom, type, défaut, version), les alias de
// types et les enums. Un type est un nœud de ty : son genre (VT_*), son nombre d'arguments, ses
// arguments (des types, ou le rang d'une classe, d'un alias, d'une enum).

import std.alloc
import std.array
import std.io
import std.sys

const VK_NIL = 1
const VK_INT = 2
const VK_FLOAT = 3
const VK_STR = 4
const VK_LIST = 5
const VK_TUPLE = 6
const VK_DICT = 7
const VK_RANGE = 8
const VK_OBJ = 9
const RK_LIST = 10
const RK_OBJ = 11

const VT_INT = 1
const VT_BOOL = 2
const VT_FLOAT = 3
const VT_STR = 4
const VT_NIL = 5
const VT_ANY = 6
const VT_RANGE = 7
const VT_CLASS = 8      // a : la classe
const VT_ENUM = 9       // a : l'enum
const VT_ALIAS = 10     // a : l'alias
const VT_LIST = 11      // a : les éléments
const VT_TUPLEV = 12    // tuple[T, ...]
const VT_TUPLE = 13     // n types
const VT_DICT = 14      // clé, valeur
const VT_SET = 15       // frozenset[T]
const VT_UNION = 16     // n types

const XC_WORDS = 6      // une classe : nom, premier champ, nombre de champs, premier champ toujours nommé,
                        // module, champs sans défaut dans l'ordre de __init__ (0 : celui des champs)
const XF_WORDS = 6      // un champ : nom, texte du type, type, texte du défaut, défaut (0 : aucun), version
const XA_WORDS = 3      // un alias : nom, texte, type
const XE_WORDS = 3      // une enum : nom, ses valeurs (VK_LIST), module
const XH_SLOTS = 512    // la table des classes par nom (adressage ouvert)

struct IrNodes {
    heap: Heap
    w: Vec<u64>         // les valeurs typées
    b: Vec<u8>          // les octets de leurs textes
    r: Vec<u64>         // la ligne lue, pas encore typée
    rb: Vec<u8>         // les octets de ses textes
    st: Vec<u64>        // une pile : les éléments d'une liste ou d'un objet en cours de lecture
    ty: Vec<u64>        // les types du schéma
    cls: Vec<u64>       // les classes, XC_WORDS chacune
    fld: Vec<u64>       // leurs champs, XF_WORDS chacun
    als: Vec<u64>       // les alias, XA_WORDS chacun
    ens: Vec<u64>       // les enums, XE_WORDS chacune
    slots: Vec<u64>     // nom d'une classe -> son rang + 1 (0 : libre)
    version: u64        // sc_version : la version des champs qui suivent
    module: u64         // xs_module : le module des classes et des enums qui suivent (un texte de w)
    // la ligne en cours de lecture, pour les erreurs, et le message d'une erreur en cours d'écriture
    msg: Vec<u8>
    top: u64            // la valeur brute d'une ligne `(IrFunction ...)` en cours de lecture (0 : aucune)
    line: slice<u8>
    k: u64
    lineno: u64
}

// Un tas vide, ses Vec vides ; la valeur 0 est réservée (absente).
fn xn_init(n: ptr<IrNodes>) {
    if (heap_init(&n[0].heap, 1 << 40) == 0) {
        eprint("irload : mémoire refusée\n")
        sys_exit_group(2)
    }
    vec_init(u64, &n[0].w)
    vec_init(u8, &n[0].b)
    vec_init(u64, &n[0].r)
    vec_init(u8, &n[0].rb)
    vec_init(u64, &n[0].st)
    vec_init(u64, &n[0].ty)
    vec_init(u64, &n[0].cls)
    vec_init(u64, &n[0].fld)
    vec_init(u64, &n[0].als)
    vec_init(u64, &n[0].ens)
    vec_init(u64, &n[0].slots)
    vec_init(u8, &n[0].msg)
    vec_push_or_exit(u64, &n[0].w, &n[0].heap, 0)
    vec_push_or_exit(u64, &n[0].r, &n[0].heap, 0)
    vec_push_or_exit(u64, &n[0].ty, &n[0].heap, 0)
    for (var i: u64 = 0; i < XH_SLOTS; i += 1) {
        vec_push_or_exit(u64, &n[0].slots, &n[0].heap, 0)
    }
    n[0].version = 1
    n[0].module = 0
    n[0].top = 0
    n[0].lineno = 0
    n[0].k = 0
}

// --- les valeurs -------------------------------------------------------------------------------

fn xn_push(n: ptr<IrNodes>, x: u64) {
    vec_push_or_exit(u64, &n[0].w, &n[0].heap, x)
}

fn xn_word(n: ptr<IrNodes>, h: u64, k: u64) -> u64 {
    var w: slice<u64> = vec_slice(u64, &n[0].w)
    return w[h + k]
}

fn xn_set(n: ptr<IrNodes>, h: u64, k: u64, x: u64) {
    var w: slice<u64> = vec_slice(u64, &n[0].w)
    w[h + k] = x
}

fn xn_kind(n: ptr<IrNodes>, h: u64) -> u64 {
    return xn_word(n, h, 0) & 255
}

fn xn_aux(n: ptr<IrNodes>, h: u64) -> u64 {
    return xn_word(n, h, 0) >> 8
}

fn xn_nil(n: ptr<IrNodes>) -> u64 {
    var h: u64 = n[0].w.len
    xn_push(n, VK_NIL)
    return h
}

// un entier : neg 1 pour une valeur négative, mag sa valeur absolue
fn xn_int(n: ptr<IrNodes>, neg: u64, mag: u64) -> u64 {
    var h: u64 = n[0].w.len
    if (mag == 0) {
        neg = 0
    }
    xn_push(n, VK_INT | (neg << 8))
    xn_push(n, mag)
    return h
}

fn xn_float(n: ptr<IrNodes>, bits: u64) -> u64 {
    var h: u64 = n[0].w.len
    xn_push(n, VK_FLOAT)
    xn_push(n, bits)
    return h
}

fn xn_str(n: ptr<IrNodes>, s: slice<u8>) -> u64 {
    var h: u64 = n[0].w.len
    xn_push(n, VK_STR | (s.len << 8))
    xn_push(n, n[0].b.len)
    vec_extend(u8, &n[0].b, &n[0].heap, s)
    return h
}

// une liste, un tuple, un dict ou un objet de `count` places, toutes absentes
fn xn_slots(n: ptr<IrNodes>, kind: u64, aux: u64, count: u64) -> u64 {
    var h: u64 = n[0].w.len
    xn_push(n, kind | (aux << 8))
    for (var i: u64 = 0; i < count; i += 1) {
        xn_push(n, 0)
    }
    return h
}

// le texte d'un VK_STR : valable jusqu'au prochain texte rangé
fn xn_text(n: ptr<IrNodes>, h: u64) -> slice<u8> {
    var b: slice<u8> = vec_slice(u8, &n[0].b)
    var at: u64 = xn_word(n, h, 1)
    return b[at..at + xn_aux(n, h)]
}

fn xn_same(a: slice<u8>, b: slice<u8>) -> bool {
    if (a.len != b.len) {
        return 0
    }
    for (var i: u64 = 0; i < a.len; i += 1) {
        if (a[i] != b[i]) {
            return 0
        }
    }
    return 1
}

fn xn_is(n: ptr<IrNodes>, h: u64, s: slice<u8>) -> bool {
    if (xn_kind(n, h) != VK_STR) {
        return 0
    }
    var t: slice<u8> = xn_text(n, h)
    return xn_same(t, s)
}

// Le nombre de valeurs qui suivent l'en-tête d'une liste, d'un tuple, d'un dict (2 par paire)
fn xn_count(n: ptr<IrNodes>, h: u64) -> u64 {
    var kd: u64 = xn_kind(n, h)
    if (kd == VK_DICT) {
        return 2 * xn_aux(n, h)
    }
    if (kd == VK_RANGE) {
        return 2
    }
    if (kd == VK_OBJ) {
        return xc_count(n, xn_aux(n, h))
    }
    return xn_aux(n, h)
}

// --- l'égalité de Python (==) -----------------------------------------------------------------

// un f64 NaN (par ses bits)
fn xn_nan(bits: u64) -> bool {
    return ((bits >> 52) & 2047) == 2047 && (bits & 0xFFFFFFFFFFFFF) != 0
}

// deux f64 égaux pour == : les mêmes bits hors NaN, ou deux zéros
fn xn_float_eq(a: u64, b: u64) -> bool {
    if (xn_nan(a) || xn_nan(b)) {
        return 0
    }
    return a == b || ((a << 1) == 0 && (b << 1) == 0)
}

// un int et un float égaux : le float entier, de même valeur
fn xn_int_float(n: ptr<IrNodes>, i: u64, f: u64) -> bool {
    var bits: u64 = xn_word(n, f, 1)
    var neg: u64 = xn_aux(n, i)
    var mag: u64 = xn_word(n, i, 1)
    if (mag == 0) {
        return (bits << 1) == 0
    }
    if ((bits >> 63) != neg) {
        return 0
    }
    var e: u64 = (bits >> 52) & 2047
    if (e < 1023 || e >= 1023 + 64) {
        return 0
    }
    var frac: u64 = (bits & 0xFFFFFFFFFFFFF) | 0x10000000000000
    var sh: u64 = e - 1023
    if (sh < 52) {
        if ((frac & ((1 << (52 - sh)) - 1)) != 0) {
            return 0
        }
        return (frac >> (52 - sh)) == mag
    }
    if ((frac << (sh - 52)) >> (sh - 52) != frac) {
        return 0
    }
    return (frac << (sh - 52)) == mag
}

// a == b, comme Python : 1 == 1.0 == True, [] != (), un dict sans ordre, un range par ses éléments
fn xn_eq(n: ptr<IrNodes>, a: u64, b: u64) -> bool {
    var ka: u64 = xn_kind(n, a)
    var kb: u64 = xn_kind(n, b)
    if (ka == VK_INT && kb == VK_FLOAT) {
        return xn_int_float(n, a, b)
    }
    if (ka == VK_FLOAT && kb == VK_INT) {
        return xn_int_float(n, b, a)
    }
    if (ka != kb) {
        return 0
    }
    if (ka == VK_NIL) {
        return 1
    }
    if (ka == VK_INT) {
        return xn_word(n, a, 0) == xn_word(n, b, 0) && xn_word(n, a, 1) == xn_word(n, b, 1)
    }
    if (ka == VK_FLOAT) {
        return xn_float_eq(xn_word(n, a, 1), xn_word(n, b, 1))
    }
    if (ka == VK_STR) {
        var sa: slice<u8> = xn_text(n, a)
        var sb: slice<u8> = xn_text(n, b)
        return xn_same(sa, sb)
    }
    if (ka == VK_RANGE) {
        return xn_range_eq(n, a, b)
    }
    if (ka == VK_DICT) {
        return xn_dict_eq(n, a, b)
    }
    if (xn_word(n, a, 0) != xn_word(n, b, 0)) {   // la même classe, la même longueur
        return 0
    }
    var m: u64 = xn_count(n, a)
    for (var i: u64 = 1; i <= m; i += 1) {
        if (xn_eq(n, xn_field(n, a, i), xn_field(n, b, i)) == 0) {
            return 0
        }
    }
    return 1
}

// la valeur i (depuis 1) d'un conteneur ; le défaut d'un champ d'objet absent
fn xn_field(n: ptr<IrNodes>, h: u64, i: u64) -> u64 {
    var v: u64 = xn_word(n, h, i)
    if (v == 0 && xn_kind(n, h) == VK_OBJ) {
        return xf_default(n, xc_first(n, xn_aux(n, h)) + i - 1)
    }
    return v
}

fn xn_range_len(n: ptr<IrNodes>, h: u64) -> (u64, u64) {
    var a: u64 = xn_word(n, h, 1)
    var b: u64 = xn_word(n, h, 2)
    var sa: i64 = xn_signed(n, a)
    var sb: i64 = xn_signed(n, b)
    if (sb <= sa) {
        return (0, 0)
    }
    return (u64(sb - sa), u64(sa))
}

// un VK_INT dans un i64 (les bornes d'un range le sont : irread le vérifie)
fn xn_signed(n: ptr<IrNodes>, h: u64) -> i64 {
    var mag: u64 = xn_word(n, h, 1)
    if (xn_aux(n, h) == 1) {
        return 0 - i64(mag)
    }
    return i64(mag)
}

fn xn_range_eq(n: ptr<IrNodes>, a: u64, b: u64) -> bool {
    var (la: u64, sa: u64) = xn_range_len(n, a)
    var (lb: u64, sb: u64) = xn_range_len(n, b)
    return la == lb && (la == 0 || sa == sb)
}

fn xn_dict_eq(n: ptr<IrNodes>, a: u64, b: u64) -> bool {
    var m: u64 = xn_aux(n, a)
    if (m != xn_aux(n, b)) {
        return 0
    }
    for (var i: u64 = 0; i < m; i += 1) {
        var j: u64 = xn_dict_find(n, b, xn_word(n, a, 1 + 2 * i))
        if (j == 0 || xn_eq(n, xn_word(n, a, 2 + 2 * i), xn_word(n, b, j + 1)) == 0) {
            return 0
        }
    }
    return 1
}

// la place (depuis 1) de la clé égale à key dans le dict d, 0 : absente
fn xn_dict_find(n: ptr<IrNodes>, d: u64, key: u64) -> u64 {
    var m: u64 = xn_aux(n, d)
    for (var i: u64 = 0; i < m; i += 1) {
        if (xn_eq(n, xn_word(n, d, 1 + 2 * i), key)) {
            return 1 + 2 * i
        }
    }
    return 0
}

// --- le schéma ---------------------------------------------------------------------------------

fn xc_word(n: ptr<IrNodes>, c: u64, k: u64) -> u64 {
    var t: slice<u64> = vec_slice(u64, &n[0].cls)
    return t[c * XC_WORDS + k]
}

fn xc_name(n: ptr<IrNodes>, c: u64) -> u64 {
    return xc_word(n, c, 0)
}

fn xc_first(n: ptr<IrNodes>, c: u64) -> u64 {
    return xc_word(n, c, 1)
}

fn xc_count(n: ptr<IrNodes>, c: u64) -> u64 {
    return xc_word(n, c, 2)
}

// le premier champ écrit toujours nommé (IrFunction : vs_c), NONE : aucun
fn xc_named(n: ptr<IrNodes>, c: u64) -> u64 {
    return xc_word(n, c, 3)
}

fn xf_word(n: ptr<IrNodes>, f: u64, k: u64) -> u64 {
    var t: slice<u64> = vec_slice(u64, &n[0].fld)
    return t[f * XF_WORDS + k]
}

fn xf_set(n: ptr<IrNodes>, f: u64, k: u64, x: u64) {
    var t: slice<u64> = vec_slice(u64, &n[0].fld)
    t[f * XF_WORDS + k] = x
}

fn xf_name(n: ptr<IrNodes>, f: u64) -> u64 {
    return xf_word(n, f, 0)
}

fn xf_type(n: ptr<IrNodes>, f: u64) -> u64 {
    return xf_word(n, f, 2)
}

// le défaut (une valeur), 0 : le champ n'en a pas
fn xf_default(n: ptr<IrNodes>, f: u64) -> u64 {
    return xf_word(n, f, 4)
}

fn xf_version(n: ptr<IrNodes>, f: u64) -> u64 {
    return xf_word(n, f, 5)
}

fn xn_hash(s: slice<u8>) -> u64 {
    var x: u64 = 14695981039346656037
    for (var i: u64 = 0; i < s.len; i += 1) {
        x = (x ^ u64(s[i])) * 1099511628211
    }
    return x
}

// la classe de ce nom, NONE : inconnue
fn xc_find(n: ptr<IrNodes>, s: slice<u8>) -> u64 {
    var k: u64 = xn_hash(s) & (XH_SLOTS - 1)
    while (1) {
        var t: slice<u64> = vec_slice(u64, &n[0].slots)
        var c: u64 = t[k]
        if (c == 0) {
            return NONE_X
        }
        if (xn_is(n, xc_name(n, c - 1), s)) {
            return c - 1
        }
        k = (k + 1) & (XH_SLOTS - 1)
    }
    return NONE_X
}

const NONE_X = 0xFFFFFFFFFFFFFFFF

// irschema.cl : une classe, ses champs la suivent
fn xs_class(n: ptr<IrNodes>, name: slice<u8>) {
    var c: u64 = n[0].cls.len / XC_WORDS
    var h: u64 = xn_str(n, name)
    vec_push_or_exit(u64, &n[0].cls, &n[0].heap, h)
    vec_push_or_exit(u64, &n[0].cls, &n[0].heap, n[0].fld.len / XF_WORDS)
    vec_push_or_exit(u64, &n[0].cls, &n[0].heap, 0)
    vec_push_or_exit(u64, &n[0].cls, &n[0].heap, NONE_X)
    vec_push_or_exit(u64, &n[0].cls, &n[0].heap, n[0].module)
    vec_push_or_exit(u64, &n[0].cls, &n[0].heap, 0)
    n[0].version = 1
    var k: u64 = xn_hash(name) & (XH_SLOTS - 1)
    var t: slice<u64> = vec_slice(u64, &n[0].slots)
    while (t[k] != 0) {
        k = (k + 1) & (XH_SLOTS - 1)
    }
    t[k] = c + 1
}

// un champ de la dernière classe : son nom, son type et son défaut en texte ("" : aucun)
fn xs_field(n: ptr<IrNodes>, name: slice<u8>, tp: slice<u8>, default: slice<u8>) {
    var hn: u64 = xn_str(n, name)
    var ht: u64 = xn_str(n, tp)
    var hd: u64 = xn_str(n, default)
    vec_push_or_exit(u64, &n[0].fld, &n[0].heap, hn)
    vec_push_or_exit(u64, &n[0].fld, &n[0].heap, ht)
    vec_push_or_exit(u64, &n[0].fld, &n[0].heap, 0)
    vec_push_or_exit(u64, &n[0].fld, &n[0].heap, hd)
    vec_push_or_exit(u64, &n[0].fld, &n[0].heap, 0)
    vec_push_or_exit(u64, &n[0].fld, &n[0].heap, n[0].version)
    var t: slice<u64> = vec_slice(u64, &n[0].cls)
    t[t.len - XC_WORDS + 2] += 1
}

// les champs qui suivent sont toujours écrits nommés (irdump : à partir de META_FIELDS[0])
fn xs_named(n: ptr<IrNodes>) {
    var t: slice<u64> = vec_slice(u64, &n[0].cls)
    t[t.len - XC_WORDS + 3] = t[t.len - XC_WORDS + 2]
}

// le module Python des classes et des enums qui suivent (cpu_lang.ir), pour les messages d'erreur
fn xs_module(n: ptr<IrNodes>, name: slice<u8>) {
    n[0].module = xn_str(n, name)
}

// les champs sans défaut de la dernière classe, dans l'ordre de son __init__ (séparés par une espace)
fn xs_required(n: ptr<IrNodes>, names: slice<u8>) {
    var h: u64 = xn_str(n, names)
    var t: slice<u64> = vec_slice(u64, &n[0].cls)
    t[t.len - XC_WORDS + 5] = h
}

// la version du format qui a apporté les champs qui suivent
fn xs_version(n: ptr<IrNodes>, v: u64) {
    n[0].version = v
}

fn xs_alias(n: ptr<IrNodes>, name: slice<u8>, tp: slice<u8>) {
    var hn: u64 = xn_str(n, name)
    var ht: u64 = xn_str(n, tp)
    vec_push_or_exit(u64, &n[0].als, &n[0].heap, hn)
    vec_push_or_exit(u64, &n[0].als, &n[0].heap, ht)
    vec_push_or_exit(u64, &n[0].als, &n[0].heap, 0)
}

// une enum : ses valeurs en texte (["erreur" "avertissement"]), lues par irread
fn xs_enum(n: ptr<IrNodes>, name: slice<u8>, values: slice<u8>) {
    var hn: u64 = xn_str(n, name)
    var hv: u64 = xn_str(n, values)
    vec_push_or_exit(u64, &n[0].ens, &n[0].heap, hn)
    vec_push_or_exit(u64, &n[0].ens, &n[0].heap, hv)
    vec_push_or_exit(u64, &n[0].ens, &n[0].heap, n[0].module)
}

fn xa_word(n: ptr<IrNodes>, a: u64, k: u64) -> u64 {
    var t: slice<u64> = vec_slice(u64, &n[0].als)
    return t[a * XA_WORDS + k]
}

fn xa_set(n: ptr<IrNodes>, a: u64, k: u64, x: u64) {
    var t: slice<u64> = vec_slice(u64, &n[0].als)
    t[a * XA_WORDS + k] = x
}

fn xe_word(n: ptr<IrNodes>, e: u64, k: u64) -> u64 {
    var t: slice<u64> = vec_slice(u64, &n[0].ens)
    return t[e * XE_WORDS + k]
}

fn xe_set(n: ptr<IrNodes>, e: u64, k: u64, x: u64) {
    var t: slice<u64> = vec_slice(u64, &n[0].ens)
    t[e * XE_WORDS + k] = x
}

// --- les types ---------------------------------------------------------------------------------

fn xt_word(n: ptr<IrNodes>, t: u64, k: u64) -> u64 {
    var ty: slice<u64> = vec_slice(u64, &n[0].ty)
    return ty[t + k]
}

fn xt_kind(n: ptr<IrNodes>, t: u64) -> u64 {
    return xt_word(n, t, 0)
}

fn xt_nargs(n: ptr<IrNodes>, t: u64) -> u64 {
    return xt_word(n, t, 1)
}

// l'argument i (depuis 0)
fn xt_arg(n: ptr<IrNodes>, t: u64, i: u64) -> u64 {
    return xt_word(n, t, 2 + i)
}

// un alias remplacé par son type (Expr -> l'union de ses classes)
fn xt_resolve(n: ptr<IrNodes>, t: u64) -> u64 {
    while (xt_kind(n, t) == VT_ALIAS) {
        t = xa_word(n, xt_arg(n, t, 0), 2)
    }
    return t
}

fn xt_new(n: ptr<IrNodes>, kind: u64, nargs: u64) -> u64 {
    var t: u64 = n[0].ty.len
    vec_push_or_exit(u64, &n[0].ty, &n[0].heap, kind)
    vec_push_or_exit(u64, &n[0].ty, &n[0].heap, nargs)
    for (var i: u64 = 0; i < nargs; i += 1) {
        vec_push_or_exit(u64, &n[0].ty, &n[0].heap, 0)
    }
    return t
}

fn xt_set_arg(n: ptr<IrNodes>, t: u64, i: u64, x: u64) {
    var ty: slice<u64> = vec_slice(u64, &n[0].ty)
    ty[t + 2 + i] = x
}

// --- construire des valeurs (ir.cl : son IR, écrite par irwrite.cl) ------------------------------

// un objet de la classe c, chaque champ absent (son défaut) ; xb_put les remplit
fn xb_obj(n: ptr<IrNodes>, c: u64) -> u64 {
    return xn_slots(n, VK_OBJ, c, xc_count(n, c))
}

// le champ de rang k (XO_Classe_champ) de l'objet h
fn xb_put(n: ptr<IrNodes>, h: u64, k: u64, v: u64) {
    xn_set(n, h, 1 + k, v)
}

fn xb_uint(n: ptr<IrNodes>, v: u64) -> u64 {
    return xn_int(n, 0, v)
}

// un entier signé (i64 dans un u64)
fn xb_sint(n: ptr<IrNodes>, v: u64) -> u64 {
    if ((v >> 63) == 1) {
        return xn_int(n, 1, 0 - v)
    }
    return xn_int(n, 0, v)
}

// une liste en construction : son début sur la pile st, puis xb_add pour chaque élément
fn xb_mark(n: ptr<IrNodes>) -> u64 {
    return n[0].st.len
}

fn xb_add(n: ptr<IrNodes>, v: u64) {
    vec_push_or_exit(u64, &n[0].st, &n[0].heap, v)
}

// les éléments ajoutés depuis mark, en une liste (VK_LIST) ou un tuple (VK_TUPLE) ; VK_DICT : par paires
fn xb_close(n: ptr<IrNodes>, mark: u64, kind: u64) -> u64 {
    var count: u64 = n[0].st.len - mark
    var aux: u64 = count
    if (kind == VK_DICT) {
        aux = count / 2
    }
    var h: u64 = xn_slots(n, kind, aux, count)
    var st: slice<u64> = vec_slice(u64, &n[0].st)
    var w: slice<u64> = vec_slice(u64, &n[0].w)
    for (var i: u64 = 0; i < count; i += 1) {
        w[h + 1 + i] = st[mark + i]
    }
    vec_truncate(u64, &n[0].st, mark)
    return h
}

// une paire [a b] (un tuple de deux valeurs)
fn xb_pair(n: ptr<IrNodes>, a: u64, b: u64) -> u64 {
    var h: u64 = xn_slots(n, VK_TUPLE, 2, 2)
    xn_set(n, h, 1, a)
    xn_set(n, h, 2, b)
    return h
}

// la taille de l'arène, pour la vider ensuite (xb_reset) : après le schéma, après chaque fonction
fn xb_size(n: ptr<IrNodes>) -> (u64, u64) {
    return (n[0].w.len, n[0].b.len)
}

fn xb_reset(n: ptr<IrNodes>, wlen: u64, blen: u64) {
    vec_truncate(u64, &n[0].w, wlen)
    vec_truncate(u8, &n[0].b, blen)
}
