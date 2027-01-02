// bootstrap/irread.cl : le texte de l'IR relu dans l'arène (irarena.cl), comme src/cpu_lang/irload.py (#947).
//
// Une bibliothèque. xr_schema range les classes d'irschema.cl et lit leurs types et leurs défauts ;
// xr_program lit un texte d'irdump (version 1 à 8) en un objet Program. Chaque ligne est lue en
// deux temps, comme irload.py : ses valeurs brutes (r, rb : listes, objets `(Classe a b nom=c)`,
// textes, entiers, nil), puis typées par le champ qu'elles remplissent (xv_value, irload._value) :
// `[...]` une liste, un tuple ou un dict `[[clé valeur] ...]`, un flottant écrit entre guillemets,
// un booléen 1 ou 0.
//
// Un texte que Python refuse est refusé (code 2, `irload : ligne L, colonne C : ...`) ; ce que
// irload.cl ne sait pas encore relire comme Python (un entier de plus de 64 bits, un flottant
// écrit autrement que par repr, un frozenset) est refusé avec le code 3. Les messages seront
// ceux d'IrFormatError (#947, PR 2).

import std.alloc
import std.array
import std.float
import std.io
import std.sys
import irarena
import irschema

// --- les erreurs -------------------------------------------------------------------------------

fn xr_where(n: ptr<IrNodes>) {
    eprint("irload : ligne ")
    var buf: [u8; 24]
    var w: Writer
    writer_init(&w, 2, buf[..])
    write_u64(&w, n[0].lineno)
    write_str(&w, ", colonne ")
    write_u64(&w, n[0].k + 1)
    write_str(&w, " : ")
    writer_flush(&w)
}

// un texte que Python refuse aussi : la ligne, la colonne, pourquoi
fn xr_fail(n: ptr<IrNodes>, why: slice<u8>) {
    xr_where(n)
    eprint(why)
    eprint("\n")
    sys_exit_group(2)
}

// pareil, avec un nom lu (une classe, un champ)
fn xr_fail_name(n: ptr<IrNodes>, why: slice<u8>, name: slice<u8>) {
    xr_where(n)
    eprint(why)
    eprint(name)
    eprint("\n")
    sys_exit_group(2)
}

// ce qu'irload.cl ne relit pas encore comme Python
fn xr_refuse(why: slice<u8>) {
    eprint("irload : ")
    eprint(why)
    eprint(" (pas encore)\n")
    sys_exit_group(3)
}

// --- la ligne brute ----------------------------------------------------------------------------

fn xr_rword(n: ptr<IrNodes>, h: u64, k: u64) -> u64 {
    var r: slice<u64> = vec_slice(u64, &n[0].r)
    return r[h + k]
}

fn xr_rkind(n: ptr<IrNodes>, h: u64) -> u64 {
    return xr_rword(n, h, 0) & 255
}

fn xr_raux(n: ptr<IrNodes>, h: u64) -> u64 {
    return xr_rword(n, h, 0) >> 8
}

fn xr_rpush(n: ptr<IrNodes>, x: u64) {
    vec_push_or_exit(u64, &n[0].r, &n[0].heap, x)
}

// le texte d'un VK_STR brut
fn xr_rtext(n: ptr<IrNodes>, h: u64) -> slice<u8> {
    var b: slice<u8> = vec_slice(u8, &n[0].rb)
    var at: u64 = xr_rword(n, h, 1)
    return b[at..at + xr_raux(n, h)]
}

fn xr_at(n: ptr<IrNodes>) -> u8 {
    var s: slice<u8> = n[0].line
    if (n[0].k >= s.len) {
        return 0
    }
    return s[n[0].k]
}

fn xr_skip(n: ptr<IrNodes>) {
    while (n[0].k < n[0].line.len && xr_at(n) == ' ') {
        n[0].k += 1
    }
}

fn xr_alpha(c: u8) -> bool {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c >= 128
}

// str.isalnum() ou « _-. » (un octet au-delà d'ASCII : une lettre, Python la prendrait)
fn xr_wordc(c: u8) -> bool {
    return xr_alpha(c) || (c >= '0' && c <= '9') || c == '_' || c == '-' || c == '.'
}

// un mot : son début (n.k est à sa fin)
fn xr_word(n: ptr<IrNodes>) -> u64 {
    var start: u64 = n[0].k
    while (n[0].k < n[0].line.len && xr_wordc(xr_at(n))) {
        n[0].k += 1
    }
    if (start == n[0].k) {
        xr_fail(n, "valeur attendue")
    }
    return start
}

fn xr_str(n: ptr<IrNodes>, s: slice<u8>) -> u64 {
    var h: u64 = n[0].r.len
    xr_rpush(n, VK_STR | (s.len << 8))
    xr_rpush(n, n[0].rb.len)
    vec_extend(u8, &n[0].rb, &n[0].heap, s)
    return h
}

// "texte" : \" \\ \n seulement
fn xr_string(n: ptr<IrNodes>) -> u64 {
    var h: u64 = n[0].r.len
    xr_rpush(n, VK_STR)
    xr_rpush(n, n[0].rb.len)
    var len: u64 = 0
    n[0].k += 1
    while (1) {
        if (n[0].k >= n[0].line.len) {
            xr_fail(n, "texte non terminé")
        }
        var c: u8 = xr_at(n)
        n[0].k += 1
        if (c == '"') {
            var r: slice<u64> = vec_slice(u64, &n[0].r)
            r[h] = VK_STR | (len << 8)
            return h
        }
        if (c == '\\') {
            var e: u8 = xr_at(n)
            n[0].k += 1
            if (e != '"' && e != '\\' && e != 'n') {
                xr_fail(n, "échappement inconnu")
            }
            c = e
            if (e == 'n') {
                c = '\n'
            }
        }
        vec_push_or_exit(u8, &n[0].rb, &n[0].heap, c)
        len += 1
    }
    return h
}

// int(w) : un signe - puis des chiffres, un _ seul entre deux ; 0 : pas un entier
fn xr_int(n: ptr<IrNodes>, s: slice<u8>) -> u64 {
    var i: u64 = 0
    var neg: u64 = 0
    if (s.len > 0 && s[0] == '-') {
        neg = 1
        i = 1
    }
    if (i >= s.len || s[i] < '0' || s[i] > '9' || s[s.len - 1] == '_') {
        return 0
    }
    var mag: u64 = 0
    while (i < s.len) {
        var c: u8 = s[i]
        if (c == '_' && s[i - 1] != '_' && s[i - 1] != '-') {
            i += 1
            continue
        }
        if (c < '0' || c > '9') {
            return 0
        }
        var d: u64 = u64(c - '0')
        if (mag > 1844674407370955161 || (mag == 1844674407370955161 && d > 5)) {
            xr_refuse("un entier de plus de 64 bits")
        }
        mag = mag * 10 + d
        i += 1
    }
    var h: u64 = n[0].r.len
    if (mag == 0) {
        neg = 0
    }
    xr_rpush(n, VK_INT | (neg << 8))
    xr_rpush(n, mag)
    return h
}

// les valeurs d'une liste ou d'un objet, sur la pile depuis mark, rangées après l'en-tête h
fn xr_close(n: ptr<IrNodes>, mark: u64) {
    var st: slice<u64> = vec_slice(u64, &n[0].st)
    for (var i: u64 = mark; i < st.len; i += 1) {
        xr_rpush(n, st[i])
    }
    vec_truncate(u64, &n[0].st, mark)
}

fn xr_stack(n: ptr<IrNodes>, x: u64) {
    vec_push_or_exit(u64, &n[0].st, &n[0].heap, x)
}

fn xr_list(n: ptr<IrNodes>) -> u64 {
    n[0].k += 1
    var mark: u64 = n[0].st.len
    while (1) {
        xr_skip(n)
        if (n[0].k >= n[0].line.len) {
            xr_fail(n, "« ] » attendu en fin de ligne")
        }
        if (xr_at(n) == ']') {
            n[0].k += 1
            var h: u64 = n[0].r.len
            xr_rpush(n, RK_LIST | ((n[0].st.len - mark) << 8))
            xr_close(n, mark)
            return h
        }
        xr_stack(n, xr_value(n))
    }
    return 0
}

// (Classe a b nom=c) : ses valeurs sans nom, puis les paires (nom, valeur)
fn xr_object(n: ptr<IrNodes>) -> u64 {
    n[0].k += 1
    var start: u64 = xr_word(n)
    var s: slice<u8> = n[0].line
    var cname: u64 = xr_str(n, s[start..n[0].k])
    var mark: u64 = n[0].st.len
    var npos: u64 = 0
    var nnamed: u64 = 0
    while (1) {
        xr_skip(n)
        if (n[0].k >= n[0].line.len) {
            xr_fail(n, "« ) » attendu en fin de ligne")
        }
        if (xr_at(n) == ')') {
            n[0].k += 1
            var h: u64 = n[0].r.len
            xr_rpush(n, RK_OBJ | (npos << 8))
            xr_rpush(n, cname)
            xr_rpush(n, nnamed)
            xr_close(n, mark)
            return h
        }
        var at: u64 = n[0].k
        if (xr_alpha(xr_at(n)) && xr_at(n) < 128) {
            var ws: u64 = xr_word(n)
            if (xr_at(n) == '=') {
                var nm: u64 = xr_str(n, s[ws..n[0].k])
                xr_dup_name(n, mark + npos, nm)
                n[0].k += 1
                xr_stack(n, nm)
                xr_stack(n, xr_value(n))
                nnamed += 1
                continue
            }
            n[0].k = at
        }
        if (nnamed > 0) {
            xr_fail(n, "un champ sans nom après un champ nommé")
        }
        xr_stack(n, xr_value(n))
        npos += 1
    }
    return 0
}

// un champ nommé deux fois dans le même objet : refusé
fn xr_dup_name(n: ptr<IrNodes>, from: u64, nm: u64) {
    var k: u64 = from
    while (k < n[0].st.len) {
        var st: slice<u64> = vec_slice(u64, &n[0].st)
        var other: u64 = st[k]
        var a: slice<u8> = xr_rtext(n, other)
        var b: slice<u8> = xr_rtext(n, nm)
        if (xn_same(a, b)) {
            xr_fail_name(n, "champ donné deux fois : ", b)
        }
        k += 2
    }
}

fn xr_value(n: ptr<IrNodes>) -> u64 {
    xr_skip(n)
    var c: u8 = xr_at(n)
    if (n[0].k < n[0].line.len && c == '"') {
        return xr_string(n)
    }
    if (c == '[') {
        return xr_list(n)
    }
    if (c == '(') {
        return xr_object(n)
    }
    var start: u64 = xr_word(n)
    var s: slice<u8> = n[0].line
    var w: slice<u8> = s[start..n[0].k]
    if (xn_same(w, "nil")) {
        var h: u64 = n[0].r.len
        xr_rpush(n, VK_NIL)
        return h
    }
    var v: u64 = xr_int(n, w)
    if (v == 0) {
        n[0].k = start
        xr_fail_name(n, "valeur inconnue ", w)
    }
    return v
}

// une ligne entière : une valeur, rien après
fn xr_whole(n: ptr<IrNodes>, line: slice<u8>) -> u64 {
    n[0].line = line
    n[0].k = 0
    vec_truncate(u64, &n[0].r, 1)
    vec_truncate(u8, &n[0].rb, 0)
    var v: u64 = xr_value(n)
    xr_skip(n)
    if (n[0].k != line.len) {
        xr_fail(n, "texte après la valeur")
    }
    return v
}

// --- les valeurs typées (irload._value) --------------------------------------------------------

fn xv_fail(n: ptr<IrNodes>, why: slice<u8>) {
    n[0].k = n[0].line.len
    xr_fail(n, why)
}

// une valeur brute sans conteneur (texte, entier, nil) copiée dans w
fn xv_scalar(n: ptr<IrNodes>, v: u64) -> u64 {
    var kd: u64 = xr_rkind(n, v)
    if (kd == VK_STR) {
        var s: slice<u8> = xr_rtext(n, v)
        return xn_str(n, s)
    }
    if (kd == VK_INT) {
        return xn_int(n, xr_raux(n, v), xr_rword(n, v, 1))
    }
    return xn_nil(n)
}

fn xv_is_container(kt: u64) -> bool {
    return kt == VT_LIST || kt == VT_TUPLEV || kt == VT_TUPLE || kt == VT_DICT || kt == VT_SET
}

// v, lu, en valeur du type t
fn xv_value(n: ptr<IrNodes>, v: u64, t: u64) -> u64 {
    t = xt_resolve(n, t)
    var kt: u64 = xt_kind(n, t)
    var rk: u64 = xr_rkind(n, v)
    if (kt == VT_UNION) {
        return xv_union(n, v, t)
    }
    if (kt == VT_ANY) {
        if (rk == RK_OBJ) {
            return xv_build(n, v)
        }
        if (rk == RK_LIST) {
            return xv_items(n, v, VK_LIST, t, 0)
        }
        return xv_scalar(n, v)
    }
    if (rk == VK_NIL) {
        xv_fail(n, "nil pour un type qui ne le prend pas")
    }
    if (rk == RK_OBJ) {
        var built: u64 = xv_build(n, v)
        if (xv_is_container(kt)) {           // Python : list[...] n'est pas une classe, pas de test
            return built
        }
        if (kt == VT_CLASS && xn_aux(n, built) == xt_arg(n, t, 0)) {
            return built
        }
        xv_fail(n, "un objet d'une autre classe")
    }
    if (kt == VT_DICT) {
        return xv_dict(n, v, t)
    }
    if (kt == VT_LIST || kt == VT_TUPLEV || kt == VT_TUPLE || kt == VT_SET) {
        if (rk != RK_LIST) {
            xv_fail(n, "[...] attendu")
        }
        if (kt == VT_SET) {
            xr_refuse("un frozenset")
        }
        if (kt == VT_TUPLE) {
            if (xr_raux(n, v) != xt_nargs(n, t)) {
                xv_fail(n, "un tuple d'une autre longueur")
            }
            return xv_items(n, v, VK_TUPLE, t, 1)
        }
        if (kt == VT_LIST) {
            return xv_items(n, v, VK_LIST, xt_arg(n, t, 0), 0)
        }
        return xv_items(n, v, VK_TUPLE, xt_arg(n, t, 0), 0)
    }
    if (kt == VT_RANGE) {
        return xv_range(n, v)
    }
    if (kt == VT_BOOL) {
        if (rk != VK_INT || xr_raux(n, v) != 0 || xr_rword(n, v, 1) > 1) {
            xv_fail(n, "booléen attendu")
        }
        return xv_scalar(n, v)
    }
    if (kt == VT_FLOAT) {
        if (rk == VK_STR) {
            var s: slice<u8> = xr_rtext(n, v)
            var (bits: u64, used: u64) = float_parse_bits(s)
            if (used == 0 || used != s.len) {
                xr_refuse("un flottant qui n'est pas écrit par repr")
            }
            return xn_float(n, bits)
        }
        if (rk == VK_INT) {
            return xv_scalar(n, v)               // un entier écrit comme tel : gardé, le texte est le même
        }
        xr_refuse("une liste pour un flottant")
    }
    if (kt == VT_ENUM) {
        return xv_enum(n, v, xt_arg(n, t, 0))
    }
    if ((kt == VT_INT && rk == VK_INT) || (kt == VT_STR && rk == VK_STR)) {
        return xv_scalar(n, v)
    }
    xv_fail(n, "une valeur d'un autre type")
    return 0
}

// un type d'une union (irload._member), sans ses alias résolus ; 0 : un objet, construit sans test
fn xv_member(n: ptr<IrNodes>, v: u64, t: u64) -> u64 {
    var rk: u64 = xr_rkind(n, v)
    var m: u64 = xt_nargs(n, t)
    if (rk == RK_OBJ) {
        var s: slice<u8> = xr_rtext(n, xr_rword(n, v, 1))
        var c: u64 = xc_find(n, s)
        for (var i: u64 = 0; i < m; i += 1) {
            var a: u64 = xt_arg(n, t, i)
            if (xt_kind(n, a) == VT_CLASS && xt_arg(n, a, 0) == c) {
                return a
            }
        }
        return 0                                 // Any, une autre classe : construit tel quel
    }
    var want: u64 = 0
    var other: u64 = 0
    for (var i: u64 = 0; i < m; i += 1) {
        var a: u64 = xt_arg(n, t, i)
        var ka: u64 = xt_kind(n, a)
        if (rk == RK_LIST && xv_is_container(ka) && want == 0) {
            want = a
        }
        if (rk == VK_STR && ka == VT_STR && want == 0) {
            want = a
        }
        if (rk == VK_STR && (ka == VT_FLOAT || ka == VT_ENUM) && other == 0) {
            other = a
        }
        if (rk != RK_LIST && rk != VK_STR && ka == VT_INT && want == 0) {
            want = a
        }
        if (rk != RK_LIST && rk != VK_STR && (ka == VT_BOOL || ka == VT_FLOAT) && other == 0) {
            other = a
        }
    }
    if (want == 0) {
        want = other
    }
    if (want == 0) {
        xv_fail(n, "une valeur qu'aucun type de l'union ne prend")
    }
    return want
}

fn xv_union(n: ptr<IrNodes>, v: u64, t: u64) -> u64 {
    var m: u64 = xt_nargs(n, t)
    var nils: u64 = 0
    var last: u64 = 0
    for (var i: u64 = 0; i < m; i += 1) {
        var a: u64 = xt_arg(n, t, i)
        if (xt_kind(n, a) == VT_NIL) {
            nils += 1
        } else {
            last = a
        }
    }
    if (xr_rkind(n, v) == VK_NIL && nils > 0) {
        return xn_nil(n)
    }
    if (m - nils == 1) {
        return xv_value(n, v, last)
    }
    var a: u64 = xv_member(n, v, t)
    if (a == 0) {
        return xv_build(n, v)
    }
    return xv_value(n, v, a)
}

// les éléments d'une liste brute : chacun du type et (each 0), ou du type i du tuple t (each 1)
fn xv_items(n: ptr<IrNodes>, v: u64, kind: u64, et: u64, each: u64) -> u64 {
    var m: u64 = xr_raux(n, v)
    var h: u64 = xn_slots(n, kind, m, m)
    for (var i: u64 = 0; i < m; i += 1) {
        var t: u64 = et
        if (each == 1) {
            t = xt_arg(n, et, i)
        }
        var x: u64 = xv_value(n, xr_rword(n, v, 1 + i), t)
        xn_set(n, h, 1 + i, x)
    }
    return h
}

// [[clé valeur] ...] : une clé répétée garde sa place, la dernière valeur (un dict de Python)
fn xv_dict(n: ptr<IrNodes>, v: u64, t: u64) -> u64 {
    if (xr_rkind(n, v) != RK_LIST) {
        xv_fail(n, "un dict s'écrit [[clé valeur] ...]")
    }
    var m: u64 = xr_raux(n, v)
    for (var i: u64 = 0; i < m; i += 1) {
        var p: u64 = xr_rword(n, v, 1 + i)
        if (xr_rkind(n, p) != RK_LIST || xr_raux(n, p) != 2) {
            xv_fail(n, "un dict s'écrit [[clé valeur] ...]")
        }
    }
    var h: u64 = xn_slots(n, VK_DICT, 0, 2 * m)
    var count: u64 = 0
    for (var i: u64 = 0; i < m; i += 1) {
        var p: u64 = xr_rword(n, v, 1 + i)
        var key: u64 = xv_value(n, xr_rword(n, p, 1), xt_arg(n, t, 0))
        var x: u64 = xv_value(n, xr_rword(n, p, 2), xt_arg(n, t, 1))
        var j: u64 = xn_dict_find(n, h, key)
        if (j != 0) {
            xn_set(n, h, j + 1, x)
        } else {
            xn_set(n, h, 1 + 2 * count, key)
            xn_set(n, h, 2 + 2 * count, x)
            count += 1
            xn_set(n, h, 0, VK_DICT | (count << 8))
        }
    }
    return h
}

// [début fin] : deux entiers
fn xv_range(n: ptr<IrNodes>, v: u64) -> u64 {
    if (xr_rkind(n, v) != RK_LIST || xr_raux(n, v) != 2) {
        xv_fail(n, "un range s'écrit [début fin]")
    }
    var a: u64 = xr_rword(n, v, 1)
    var b: u64 = xr_rword(n, v, 2)
    if (xr_rkind(n, a) != VK_INT || xr_rkind(n, b) != VK_INT) {
        xv_fail(n, "un range s'écrit [début fin]")
    }
    if ((xr_rword(n, a, 1) >> 63) != 0 || (xr_rword(n, b, 1) >> 63) != 0) {
        xr_refuse("un range au-delà de 63 bits")
    }
    var h: u64 = xn_slots(n, VK_RANGE, 0, 2)
    xn_set(n, h, 1, xv_scalar(n, a))
    xn_set(n, h, 2, xv_scalar(n, b))
    return h
}

// Level("erreur") : une des valeurs de l'enum, gardée telle quelle
fn xv_enum(n: ptr<IrNodes>, v: u64, e: u64) -> u64 {
    var x: u64 = xv_scalar(n, v)
    var vals: u64 = xe_word(n, e, 1)
    for (var i: u64 = 0; i < xn_aux(n, vals); i += 1) {
        if (xn_eq(n, xn_word(n, vals, 1 + i), x) && xn_kind(n, x) == xn_kind(n, xn_word(n, vals, 1 + i))) {
            return x
        }
    }
    xv_fail(n, "pas une valeur de l'enum")
    return 0
}

// le champ de la classe c nommé comme le texte brut nm, NONE_X : aucun
fn xv_field_named(n: ptr<IrNodes>, c: u64, nm: u64) -> u64 {
    var first: u64 = xc_first(n, c)
    for (var i: u64 = 0; i < xc_count(n, c); i += 1) {
        var a: slice<u8> = xn_text(n, xf_name(n, first + i))
        var b: slice<u8> = xr_rtext(n, nm)
        if (xn_same(a, b)) {
            return i
        }
    }
    return NONE_X
}

// (Classe a b nom=c) en objet : ses champs dans l'ordre du schéma, un champ absent à son défaut
fn xv_build(n: ptr<IrNodes>, v: u64) -> u64 {
    var s: slice<u8> = xr_rtext(n, xr_rword(n, v, 1))
    var c: u64 = xc_find(n, s)
    if (c == NONE_X) {
        xv_fail(n, "classe inconnue")
    }
    var npos: u64 = xr_raux(n, v)
    var nnamed: u64 = xr_rword(n, v, 2)
    var nf: u64 = xc_count(n, c)
    if (npos > nf) {
        xv_fail(n, "plus de champs que la classe n'en a")
    }
    var given: [u64; 64]
    if (nf > 64) {
        xr_refuse("une classe de plus de 64 champs")
    }
    for (var i: u64 = 0; i < nf; i += 1) {
        given[i] = 0
    }
    for (var i: u64 = 0; i < npos; i += 1) {
        given[i] = 4 + i                         // 1 + la place de sa valeur dans le nœud brut
    }
    for (var j: u64 = 0; j < nnamed; j += 1) {
        var f: u64 = xv_field_named(n, c, xr_rword(n, v, 3 + npos + 2 * j))
        if (f == NONE_X || given[f] != 0) {
            xv_fail(n, "champ inconnu ou donné deux fois")
        }
        given[f] = 1 + 3 + npos + 2 * j + 1
    }
    var h: u64 = xn_slots(n, VK_OBJ, c, nf)
    var first: u64 = xc_first(n, c)
    for (var i: u64 = 0; i < npos; i += 1) {   // dans l'ordre de Python : sans nom, puis nommés
        var x: u64 = xv_value(n, xr_rword(n, v, given[i] - 1), xf_type(n, first + i))
        xn_set(n, h, 1 + i, x)
    }
    for (var j: u64 = 0; j < nnamed; j += 1) {
        var f: u64 = xv_field_named(n, c, xr_rword(n, v, 3 + npos + 2 * j))
        var x: u64 = xv_value(n, xr_rword(n, v, 3 + npos + 2 * j + 1), xf_type(n, first + f))
        xn_set(n, h, 1 + f, x)
    }
    for (var i: u64 = 0; i < nf; i += 1) {
        if (given[i] == 0 && xf_default(n, first + i) == 0) {
            xv_fail(n, "un champ sans défaut manque")
        }
    }
    return h
}

// --- le schéma : ses types et ses défauts lus -------------------------------------------------

fn xs_at(s: slice<u8>, k: u64) -> u8 {
    if (k >= s.len) {
        return 0
    }
    return s[k]
}

fn xs_space(s: slice<u8>, k: u64) -> u64 {
    while (xs_at(s, k) == ' ') {
        k += 1
    }
    return k
}

fn xs_bad(s: slice<u8>) {
    eprint("irschema : type illisible : ")
    eprint(s)
    eprint("\n")
    sys_exit_group(2)
}

// un nom de type : les types de base, un alias, une enum, une classe
fn xs_named_type(n: ptr<IrNodes>, w: slice<u8>) -> u64 {
    if (xn_same(w, "int")) {
        return xt_new(n, VT_INT, 0)
    }
    if (xn_same(w, "bool")) {
        return xt_new(n, VT_BOOL, 0)
    }
    if (xn_same(w, "float")) {
        return xt_new(n, VT_FLOAT, 0)
    }
    if (xn_same(w, "str")) {
        return xt_new(n, VT_STR, 0)
    }
    if (xn_same(w, "nil")) {
        return xt_new(n, VT_NIL, 0)
    }
    if (xn_same(w, "any")) {
        return xt_new(n, VT_ANY, 0)
    }
    if (xn_same(w, "range")) {
        return xt_new(n, VT_RANGE, 0)
    }
    var t: u64 = 0
    for (var a: u64 = 0; a < n[0].als.len / XA_WORDS; a += 1) {
        if (xn_is(n, xa_word(n, a, 0), w)) {
            t = xt_new(n, VT_ALIAS, 1)
            xt_set_arg(n, t, 0, a)
            return t
        }
    }
    for (var e: u64 = 0; e < n[0].ens.len / XE_WORDS; e += 1) {
        if (xn_is(n, xe_word(n, e, 0), w)) {
            t = xt_new(n, VT_ENUM, 1)
            xt_set_arg(n, t, 0, e)
            return t
        }
    }
    var c: u64 = xc_find(n, w)
    if (c == NONE_X) {
        xs_bad(w)
    }
    t = xt_new(n, VT_CLASS, 1)
    xt_set_arg(n, t, 0, c)
    return t
}

// un type de s à partir de k, sans union : son rang et où il s'arrête
fn xs_primary(n: ptr<IrNodes>, s: slice<u8>, k: u64) -> (u64, u64) {
    k = xs_space(s, k)
    var start: u64 = k
    while (xr_wordc(xs_at(s, k)) && xs_at(s, k) != '.') {
        k += 1
    }
    if (start == k) {
        xs_bad(s)
    }
    var w: slice<u8> = s[start..k]
    if (xs_at(s, k) != '[') {
        return (xs_named_type(n, w), k)
    }
    var kind: u64 = VT_TUPLE
    if (xn_same(w, "list")) {
        kind = VT_LIST
    } else if (xn_same(w, "dict")) {
        kind = VT_DICT
    } else if (xn_same(w, "frozenset")) {
        kind = VT_SET
    } else if (xn_same(w, "tuple") == 0) {
        xs_bad(s)
    }
    var args: [u64; 16]
    var m: u64 = 0
    k += 1
    while (1) {
        k = xs_space(s, k)
        if (xs_at(s, k) == '.') {                // tuple[T, ...]
            kind = VT_TUPLEV
            k = xs_space(s, k + 3)
        } else {
            var (a: u64, end: u64) = xs_union(n, s, k)
            if (m == 16) {
                xs_bad(s)
            }
            args[m] = a
            m += 1
            k = xs_space(s, end)
        }
        if (xs_at(s, k) == ']') {
            k += 1
            break
        }
        if (xs_at(s, k) != ',') {
            xs_bad(s)
        }
        k += 1
    }
    var t: u64 = xt_new(n, kind, m)
    for (var i: u64 = 0; i < m; i += 1) {
        xt_set_arg(n, t, i, args[i])
    }
    return (t, k)
}

// A | B | nil
fn xs_union(n: ptr<IrNodes>, s: slice<u8>, k: u64) -> (u64, u64) {
    var args: [u64; 48]
    var m: u64 = 0
    while (1) {
        var (a: u64, end: u64) = xs_primary(n, s, k)
        if (m == 48) {
            xs_bad(s)
        }
        args[m] = a
        m += 1
        k = xs_space(s, end)
        if (xs_at(s, k) != '|') {
            break
        }
        k += 1
    }
    if (m == 1) {
        return (args[0], k)
    }
    var t: u64 = xt_new(n, VT_UNION, m)
    for (var i: u64 = 0; i < m; i += 1) {
        xt_set_arg(n, t, i, args[i])
    }
    return (t, k)
}

fn xs_type(n: ptr<IrNodes>, h: u64) -> u64 {
    var s: slice<u8> = xn_text(n, h)
    var (t: u64, end: u64) = xs_union(n, s, 0)
    if (xs_space(s, end) != s.len) {
        xs_bad(s)
    }
    return t
}

// une valeur du schéma (un défaut, les valeurs d'une enum), lue comme une ligne de l'IR
fn xs_value(n: ptr<IrNodes>, h: u64, t: u64) -> u64 {
    var text: slice<u8> = xn_text(n, h)
    var copy: Vec<u8>
    vec_init(u8, &copy)
    vec_extend(u8, &copy, &n[0].heap, text)      // le texte de b bouge quand w grandit ses textes
    var cs: slice<u8> = vec_slice(u8, &copy)
    var v: u64 = xr_whole(n, cs)
    var x: u64 = xv_value(n, v, t)
    vec_free(u8, &copy, &n[0].heap)
    return x
}

// Les classes d'irschema.cl, puis leurs types et leurs défauts lus
fn xr_schema(n: ptr<IrNodes>) {
    irschema(n)
    for (var a: u64 = 0; a < n[0].als.len / XA_WORDS; a += 1) {
        xa_set(n, a, 2, xs_type(n, xa_word(n, a, 1)))
    }
    var nf: u64 = n[0].fld.len / XF_WORDS
    for (var f: u64 = 0; f < nf; f += 1) {
        xf_set(n, f, 2, xs_type(n, xf_word(n, f, 1)))
    }
    var any: u64 = xt_new(n, VT_ANY, 0)
    for (var e: u64 = 0; e < n[0].ens.len / XE_WORDS; e += 1) {
        xe_set(n, e, 1, xs_value(n, xe_word(n, e, 1), any))
    }
    for (var f: u64 = 0; f < nf; f += 1) {
        if (xn_aux(n, xf_word(n, f, 3)) != 0) {
            xf_set(n, f, 4, xs_value(n, xf_word(n, f, 3), xf_type(n, f)))
        }
    }
}

// --- le programme ------------------------------------------------------------------------------

// le champ de Program (ou d'une autre classe) de ce nom
fn xr_field_of(n: ptr<IrNodes>, c: u64, name: slice<u8>) -> u64 {
    var first: u64 = xc_first(n, c)
    for (var i: u64 = 0; i < xc_count(n, c); i += 1) {
        if (xn_is(n, xf_name(n, first + i), name)) {
            return i
        }
    }
    return NONE_X
}

fn xr_class(n: ptr<IrNodes>, name: slice<u8>) -> u64 {
    var c: u64 = xc_find(n, name)
    if (c == NONE_X) {
        eprint("irschema : classe absente : ")
        eprint(name)
        eprint("\n")
        sys_exit_group(2)
    }
    return c
}

// une valeur non vide (un conteneur ; une valeur absente est à son défaut vide)
fn xr_nonempty(n: ptr<IrNodes>, h: u64) -> bool {
    return h != 0 && xn_kind(n, h) != VK_NIL && xn_count(n, h) > 0
}

// f a-t-il un champ de version lo à hi qui n'est pas à son défaut (irload._has)
fn xr_has(n: ptr<IrNodes>, f: u64, lo: u64, hi: u64) -> bool {
    var c: u64 = xn_aux(n, f)
    var first: u64 = xc_first(n, c)
    for (var i: u64 = 0; i < xc_count(n, c); i += 1) {
        var v: u64 = xf_version(n, first + i)
        var x: u64 = xn_word(n, f, 1 + i)
        if (v >= lo && v <= hi && x != 0 && xn_eq(n, x, xf_default(n, first + i)) == 0) {
            return 1
        }
    }
    return 0
}

fn xr_any_has(n: ptr<IrNodes>, fns: u64, lo: u64, hi: u64) -> bool {
    for (var i: u64 = 0; i < xn_aux(n, fns); i += 1) {
        if (xr_has(n, xn_word(n, fns, 1 + i), lo, hi)) {
            return 1
        }
    }
    return 0
}

fn xr_version_fail(why: slice<u8>) {
    eprint("irload : ")
    eprint(why)
    eprint("\n")
    sys_exit_group(2)
}

// une liste de valeurs de w rangées dans vs
fn xr_listed(n: ptr<IrNodes>, vs: ptr<Vec<u64>>) -> u64 {
    var xs: slice<u64> = vec_slice(u64, vs)
    var h: u64 = xn_slots(n, VK_LIST, xs.len, xs.len)
    for (var i: u64 = 0; i < xs.len; i += 1) {
        xn_set(n, h, 1 + i, xs[i])
    }
    return h
}

// Le texte d'irdump (ou d'ir.cl) en objet Program : rend l'objet et la version lue
fn xr_program(n: ptr<IrNodes>, text: slice<u8>) -> (u64, u64) {
    var pc: u64 = xr_class(n, "Program")
    var fc: u64 = xr_class(n, "IrFunction")
    var gc: u64 = xr_class(n, "Global")
    var prog: u64 = xn_slots(n, VK_OBJ, pc, xc_count(n, pc))
    var fns: Vec<u64>
    var gls: Vec<u64>
    vec_init(u64, &fns)
    vec_init(u64, &gls)
    var any: u64 = xt_new(n, VT_ANY, 0)
    var version: u64 = 0
    var k: u64 = 0
    var lineno: u64 = 1
    var len: u64 = text.len
    while (k < len) {
        var end: u64 = k
        while (end < len && text[end] != '\n') {
            end += 1
        }
        var line: slice<u8> = text[k..end]
        n[0].lineno = lineno
        if (lineno == 1) {
            version = xr_header(line)
        } else if (line.len > 0 && line[0] == '(') {
            var v: u64 = xr_whole(n, line)
            var item: u64 = xv_value(n, v, any)
            if (xn_kind(n, item) == VK_OBJ && xn_aux(n, item) == fc) {
                vec_push_or_exit(u64, &fns, &n[0].heap, item)
            } else if (xn_kind(n, item) == VK_OBJ && xn_aux(n, item) == gc) {
                vec_push_or_exit(u64, &gls, &n[0].heap, item)
            } else {
                xv_fail(n, "une fonction ou une globale attendue")
            }
        } else {
            xr_program_line(n, prog, line)
        }
        lineno += 1
        k = end + 1
        if (end == len) {
            k = len + 1
        }
    }
    if (lineno == 1) {
        xr_version_fail("ligne 1 : « cpu-lang-ir N » attendu en tête")
    }
    xn_set(n, prog, 1 + xr_field_of(n, pc, "functions"), xr_listed(n, &fns))
    xn_set(n, prog, 1 + xr_field_of(n, pc, "globals"), xr_listed(n, &gls))
    xr_versions(n, prog, version)
    return (prog, version)
}

// cpu-lang-ir N : N de 1 à 8
fn xr_header(line: slice<u8>) -> u64 {
    var head: slice<u8> = "cpu-lang-ir "
    if (line.len < head.len || xn_same(line[0..head.len], head) == 0) {
        xr_version_fail("ligne 1 : « cpu-lang-ir N » attendu en tête")
    }
    var v: slice<u8> = line[head.len..line.len]
    if (v.len != 1 || v[0] < '1' || v[0] > '8') {
        xr_version_fail("ligne 1 : version inconnue (ce cpu-lang lit de 1 à 8)")
    }
    return u64(v[0] - '0')
}

// externs=[...], applied=[...], structs=[...], target="..." : le champ de Program, remplacé
fn xr_program_line(n: ptr<IrNodes>, prog: u64, line: slice<u8>) {
    var eq: u64 = 0
    while (eq < line.len && line[eq] != '=') {
        eq += 1
    }
    var name: slice<u8> = line[0..eq]
    var ok: u64 = 0
    if (eq < line.len && (xn_same(name, "externs") || xn_same(name, "applied"))) {
        ok = 1
    }
    if (eq < line.len && (xn_same(name, "structs") || xn_same(name, "target"))) {
        ok = 1
    }
    if (ok == 0) {
        n[0].k = 0
        xr_version_fail("ligne inconnue")
    }
    var pc: u64 = xn_aux(n, prog)
    var f: u64 = xr_field_of(n, pc, name)
    var v: u64 = xr_whole(n, line[eq + 1..line.len])
    var x: u64 = xv_value(n, v, xf_type(n, xc_first(n, pc) + f))
    xn_set(n, prog, 1 + f, x)
}

// les champs d'une version plus récente que celle écrite en tête : refusés (irload.load)
fn xr_versions(n: ptr<IrNodes>, prog: u64, version: u64) {
    var pc: u64 = xn_aux(n, prog)
    var fns: u64 = xn_word(n, prog, 1 + xr_field_of(n, pc, "functions"))
    var applied: u64 = xn_word(n, prog, 1 + xr_field_of(n, pc, "applied"))
    var structs: u64 = xn_word(n, prog, 1 + xr_field_of(n, pc, "structs"))
    if (version == 1 && (xr_nonempty(n, applied) || xr_any_has(n, fns, 2, 2))) {
        xr_version_fail("version 1 : des champs de la version 2 (meta, applied=)")
    }
    if (version <= 2 && xr_any_has(n, fns, 3, 3)) {
        xr_version_fail("version antérieure à 3 : des champs de la version 3 (source, variables, names)")
    }
    if (version <= 3 && xr_any_has(n, fns, 4, 4)) {
        xr_version_fail("version antérieure à 4 : des champs de la version 4 (unsafe_blocks, unsafe, trusted, borrows)")
    }
    if (version <= 4 && xr_any_has(n, fns, 5, 5)) {
        xr_version_fail("version antérieure à 5 : des champs de la version 5 (fused)")
    }
    if (version <= 7 && xr_any_has(n, fns, 8, 8)) {
        xr_version_fail("version antérieure à 8 : des champs de la version 8 (spans, segments)")
    }
    if (version <= 5 && xr_any_has(n, fns, 6, 8)) {
        xr_version_fail("version antérieure à 6 : des champs de la version 6 (allocated, frame_arrays)")
    }
    if (version <= 6 && xr_nonempty(n, structs)) {
        xr_version_fail("version antérieure à 7 : une ligne de la version 7 (structs=)")
    }
}
