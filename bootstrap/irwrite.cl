// bootstrap/irwrite.cl : l'IR de l'arène (irarena.cl) en texte, comme src/cpu_lang/irdump.py (#947).
//
// Une bibliothèque, l'écrivain de l'IR : une valeur comme astdump.node (nil, 1 ou 0 pour un
// booléen, un entier, un texte entre guillemets avec \\ \" \n, un flottant entre guillemets comme
// repr, une liste ou un tuple entre crochets, un dict [[clé valeur] ...], un range [début fin]),
// un objet `(Classe champ ...)` : un champ égal à son défaut est sauté et ceux qui le suivent sont
// nommés (`nom=valeur`) ; ceux d'IrFunction le sont tous à partir de vs_c (xs_named). Le programme
// en version 9 : l'en-tête, une fonction par ligne, une globale par ligne, puis externs=, applied=
// (le temps des passes mis à 0), seconds= (ce temps, sous --validate : quand une passe a une
// preuve), structs= quand ils ne sont pas vides, et target=.

import std.float
import std.io
import irarena

fn xw_text(w: ptr<Writer>, s: slice<u8>) {
    write_byte(w, '"')
    for (var i: u64 = 0; i < s.len; i += 1) {
        var c: u8 = s[i]
        if (c == '\\' || c == '"') {
            write_byte(w, '\\')
            write_byte(w, c)
        } else if (c == '\n') {
            write_str(w, "\\n")
        } else {
            write_byte(w, c)
        }
    }
    write_byte(w, '"')
}

fn xw_float(w: ptr<Writer>, bits: u64) {
    var out: [u8; 40]
    var m: u64 = float_write_repr_bits(&out[0], bits)
    write_byte(w, '"')
    write_str(w, out[0..m])
    write_byte(w, '"')
}

// les valeurs d'une liste, d'un tuple ou d'un dict, séparées par une espace
fn xw_items(n: ptr<IrNodes>, w: ptr<Writer>, h: u64) {
    write_byte(w, '[')
    var kd: u64 = xn_kind(n, h)
    var m: u64 = xn_aux(n, h)
    for (var i: u64 = 0; i < m; i += 1) {
        if (i > 0) {
            write_byte(w, ' ')
        }
        if (kd == VK_DICT) {
            write_byte(w, '[')
            xw_value(n, w, xn_word(n, h, 1 + 2 * i))
            write_byte(w, ' ')
            xw_value(n, w, xn_word(n, h, 2 + 2 * i))
            write_byte(w, ']')
        } else {
            xw_value(n, w, xn_word(n, h, 1 + i))
        }
    }
    write_byte(w, ']')
}

fn xw_value(n: ptr<IrNodes>, w: ptr<Writer>, h: u64) {
    var kd: u64 = xn_kind(n, h)
    if (kd == VK_NIL) {
        write_str(w, "nil")
    } else if (kd == VK_INT) {
        if (xn_aux(n, h) == 1) {
            write_byte(w, '-')
        }
        write_u64(w, xn_word(n, h, 1))
    } else if (kd == VK_FLOAT) {
        xw_float(w, xn_word(n, h, 1))
    } else if (kd == VK_STR) {
        var s: slice<u8> = xn_text(n, h)
        xw_text(w, s)
    } else if (kd == VK_RANGE) {
        write_byte(w, '[')
        xw_value(n, w, xn_word(n, h, 1))
        write_byte(w, ' ')
        xw_value(n, w, xn_word(n, h, 2))
        write_byte(w, ']')
    } else if (kd == VK_OBJ) {
        xw_object(n, w, h, NONE_X)
    } else {
        xw_items(n, w, h)
    }
}

// (Classe champ ... nom=valeur) ; le champ `zero` (un rang, NONE_X : aucun) écrit à son défaut
fn xw_object(n: ptr<IrNodes>, w: ptr<Writer>, h: u64, zero: u64) {
    var c: u64 = xn_aux(n, h)
    var first: u64 = xc_first(n, c)
    var named: u64 = 0
    write_byte(w, '(')
    xw_raw(n, w, xc_name(n, c))
    for (var i: u64 = 0; i < xc_count(n, c); i += 1) {
        if (i == xc_named(n, c)) {
            named = 1
        }
        var v: u64 = xn_word(n, h, 1 + i)
        var d: u64 = xf_default(n, first + i)
        if (d != 0 && (v == 0 || i == zero || xn_eq(n, v, d))) {
            named = 1
            continue
        }
        write_byte(w, ' ')
        if (named == 1) {
            xw_raw(n, w, xf_name(n, first + i))
            write_byte(w, '=')
        }
        xw_value(n, w, v)
    }
    write_byte(w, ')')
}

// le champ `name` de l'objet h (Program) : sa valeur, son défaut s'il est absent
fn xw_get(n: ptr<IrNodes>, h: u64, name: slice<u8>) -> u64 {
    var c: u64 = xn_aux(n, h)
    var first: u64 = xc_first(n, c)
    for (var i: u64 = 0; i < xc_count(n, c); i += 1) {
        if (xn_is(n, xf_name(n, first + i), name)) {
            return xn_field(n, h, 1 + i)
        }
    }
    return 0
}

// le rang du champ `name` de la classe c
fn xw_rank(n: ptr<IrNodes>, c: u64, name: slice<u8>) -> u64 {
    var first: u64 = xc_first(n, c)
    for (var i: u64 = 0; i < xc_count(n, c); i += 1) {
        if (xn_is(n, xf_name(n, first + i), name)) {
            return i
        }
    }
    return NONE_X
}

fn xw_lines(n: ptr<IrNodes>, w: ptr<Writer>, list: u64) {
    for (var i: u64 = 0; i < xn_aux(n, list); i += 1) {
        xw_value(n, w, xn_word(n, list, 1 + i))
        write_byte(w, '\n')
    }
}

// if x: en Python, un objet est vrai, un conteneur s'il n'est pas vide
fn xw_truthy(n: ptr<IrNodes>, h: u64) -> bool {
    var kd: u64 = xn_kind(n, h)
    if (kd == VK_OBJ) {
        return 1
    }
    if (kd == VK_NIL) {
        return 0
    }
    return xn_count(n, h) > 0
}

// Le programme en texte, version 9 (irdump.dump)
fn xw_program(n: ptr<IrNodes>, w: ptr<Writer>, prog: u64) {
    write_str(w, "cpu-lang-ir 9\n")
    xw_lines(n, w, xw_get(n, prog, "functions"))
    xw_program_end(n, w, prog)
}

// la suite, après les fonctions (ir.cl écrit chacune dès qu'elle est construite) : les globales,
// externs=, applied=, seconds=, structs=, target=
fn xw_program_end(n: ptr<IrNodes>, w: ptr<Writer>, prog: u64) {
    xw_lines(n, w, xw_get(n, prog, "globals"))
    var ext: u64 = xw_get(n, prog, "externs")
    if (xw_truthy(n, ext)) {
        write_str(w, "externs=")
        xw_value(n, w, ext)
        write_byte(w, '\n')
    }
    var applied: u64 = xw_get(n, prog, "applied")
    if (xw_truthy(n, applied)) {               // le temps d'une passe : mesuré, jamais le même
        write_str(w, "applied=[")
        for (var i: u64 = 0; i < xn_aux(n, applied); i += 1) {
            if (i > 0) {
                write_byte(w, ' ')
            }
            var a: u64 = xn_word(n, applied, 1 + i)
            xw_object(n, w, a, xw_rank(n, xn_aux(n, a), "seconds"))
        }
        write_str(w, "]\n")
        xw_seconds(n, w, applied)
    }
    var structs: u64 = xw_get(n, prog, "structs")
    if (xw_truthy(n, structs)) {
        write_str(w, "structs=")
        xw_value(n, w, structs)
        write_byte(w, '\n')
    }
    write_str(w, "target=")
    xw_value(n, w, xw_get(n, prog, "target"))
    write_byte(w, '\n')
}

// seconds=[...] (version 9) : le temps de chaque passe, seulement quand l'une a une preuve
// (--validate) ; sans, l'IR reste le même texte à chaque fois
fn xw_seconds(n: ptr<IrNodes>, w: ptr<Writer>, applied: u64) {
    var proved: u64 = 0
    for (var i: u64 = 0; i < xn_aux(n, applied); i += 1) {
        var a: u64 = xn_word(n, applied, 1 + i)
        var proof: u64 = xn_word(n, a, 1 + xw_rank(n, xn_aux(n, a), "proof"))
        if (proof != 0 && xw_truthy(n, proof)) {
            proved = 1
        }
    }
    if (proved == 0) {
        return
    }
    write_str(w, "seconds=[")
    for (var i: u64 = 0; i < xn_aux(n, applied); i += 1) {
        if (i > 0) {
            write_byte(w, ' ')
        }
        var a: u64 = xn_word(n, applied, 1 + i)
        var t: u64 = xn_word(n, a, 1 + xw_rank(n, xn_aux(n, a), "seconds"))
        if (t == 0) {
            write_str(w, "\"0.0\"")           // à son défaut
        } else {
            xw_value(n, w, t)
        }
    }
    write_str(w, "]\n")
}

// un texte de l'arène tel quel (un nom de classe, de champ)
fn xw_raw(n: ptr<IrNodes>, w: ptr<Writer>, h: u64) {
    var s: slice<u8> = xn_text(n, h)
    write_str(w, s)
}
