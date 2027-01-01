// bootstrap/smtcheck.cl : les termes de bootstrap/smt.cl, rejoués depuis un script (#931, P2).
//
//   cpu-lang build bootstrap/smtcheck.cl -o smtcheck
//   ./smtcheck script.txt          // une ligne par appel : son résultat, puis les tables
//
// Le script est l'oracle : les appels qu'optproof fait à src/cpu_lang/smtterm.py, un par ligne
// (tests/test_bootstrap_smt.py les enregistre et les rejoue en Python). Les lignes se numérotent
// comme en Python, donc un argument est un numéro de ligne ; un nom s'écrit en hexadécimal
// (`-` : aucun). Après une erreur, les appels sont sautés jusqu'au prochain `reset` : Python
// lève SortError et la preuve s'arrête.
//
//   const V W | var NOM W | memory NOM | true | false | not A | and N A... | or N A...
//   ite C A B | eq A B | ne A B | add N A... | neg A | sub A B | mul A B | band A B | bor A B
//   bxor A B | bnot A | shift K A S | division K A B | compare K A B | extract HI LO A
//   concat N A... | zext N A | sext N A | store M AT V | select M AT | app NOM W N A...
//   appm NOM N A... | substitute T OLD NEW | rebuild T N A... | show T PROFONDEUR | reset
//   eval T NV (X V)... NB (M AT V)... NC (NOM N A... V)...
//
// La sortie : `= résultat` ou `! message` par appel ; à chaque reset et à la fin, les lignes
// de la table : `t numéro op largeur nombre [arguments] nom`.

import std.file
import std.io
import smt

global OUT: [u8; 1048576]
global LN: [u8; 16777216]            // la ligne en cours
global LEN: u64 = 0
global LP: u64 = 0                   // sa position

fn skip_spaces() {
    while (LP < LEN && LN[LP] == ' ') {
        LP += 1
    }
}

fn next_word() -> slice<u8> {
    skip_spaces()
    var a: u64 = LP
    while (LP < LEN && LN[LP] != ' ') {
        LP += 1
    }
    return LN[a..LP]
}

fn next_number() -> u64 {
    var s: slice<u8> = next_word()
    var v: u64 = 0
    for (var k: u64 = 0; k < s.len; k += 1) {
        v = v * 10 + u64(s[k]) - 48
    }
    return v
}

fn hex_digit(c: u8) -> u64 {
    if (c >= 'a') {
        return u64(c) - 87
    }
    return u64(c) - 48
}

// un nom en hexadécimal, interné ; `-` : aucun
fn next_name() -> u64 {
    var s: slice<u8> = next_word()
    if (s.len == 1 && s[0] == '-') {
        return 0
    }
    var b: [u8; 512]
    var n: u64 = 0
    for (var k: u64 = 0; k + 1 < s.len; k += 2) {
        if (n < 512) {
            b[n] = u8(hex_digit(s[k]) * 16 + hex_digit(s[k + 1]))
            n += 1
        }
    }
    return sm_name(b[0..n])
}

fn same_text(s: slice<u8>, t: slice<u8>) -> u64 {
    if (s.len != t.len) {
        return 0
    }
    for (var k: u64 = 0; k < s.len; k += 1) {
        if (s[k] != t[k]) {
            return 0
        }
    }
    return 1
}

// N numéros, empilés ; leur début rendu
fn next_items(n: u64) -> u64 {
    var st: u64 = SM_SP
    for (var k: u64 = 0; k < n; k += 1) {
        sm_push(next_number())
    }
    return st
}

fn dump_table(w: ptr<Writer>) {
    for (var t: u64 = 0; t < SM_N; t += 1) {
        write_str(w, "t ")
        write_u64(w, t)
        write_byte(w, ' ')
        write_u64(w, SM_OP[t])
        write_byte(w, ' ')
        if (SM_W[t] == SM_ARRAY) {
            write_str(w, "-1")
        } else {
            write_u64(w, SM_W[t])
        }
        write_byte(w, ' ')
        write_u64(w, SM_NUM[t])
        write_str(w, " [")
        for (var k: u64 = 0; k < SM_AN[t]; k += 1) {
            if (k > 0) {
                write_byte(w, ',')
            }
            write_u64(w, sm_arg(t, k))
        }
        write_byte(w, ']')
        if (SM_NM[t] != 0) {
            write_byte(w, ' ')
            write_str(w, sm_name_text(SM_NM[t]))
        }
        write_byte(w, '\n')
    }
}

// eval T NV (X V)... NB (M AT V)... NC (NOM N A... V)...
fn evaluate_call() -> u64 {
    var t: u64 = next_number()
    sm_values_reset()
    var nv: u64 = next_number()
    for (var k: u64 = 0; k < nv; k += 1) {
        var x: u64 = next_number()
        sm_values_var(x, next_number())
    }
    var nb: u64 = next_number()
    for (var k: u64 = 0; k < nb; k += 1) {
        var m: u64 = next_number()
        var at: u64 = next_number()
        sm_values_byte(m, at, next_number())
    }
    var nc: u64 = next_number()
    for (var k: u64 = 0; k < nc; k += 1) {
        var nm: u64 = next_name()
        var n: u64 = next_number()
        var st: u64 = next_items(n)
        sm_values_call(nm, st, n, next_number())
        SM_SP = st
    }
    sm_memo_reset()
    return sm_evaluate(t)
}

// un appel de construction : son terme
fn build_call(op: slice<u8>) -> u64 {
    if (same_text(op, "const") == 1) {
        var v: u64 = next_number()
        return sm_const(v, next_number())
    }
    if (same_text(op, "var") == 1) {
        var nm: u64 = next_name()
        return sm_var(nm, next_number())
    }
    if (same_text(op, "memory") == 1) {
        return sm_memory(next_name())
    }
    if (same_text(op, "true") == 1) {
        return sm_true()
    }
    if (same_text(op, "false") == 1) {
        return sm_false()
    }
    if (same_text(op, "not") == 1) {
        return sm_not(next_number())
    }
    if (same_text(op, "neg") == 1) {
        return sm_neg(next_number())
    }
    if (same_text(op, "bnot") == 1) {
        return sm_bnot(next_number())
    }
    if (same_text(op, "and") == 1 || same_text(op, "or") == 1 || same_text(op, "add") == 1 || same_text(op, "concat") == 1) {
        var n: u64 = next_number()
        var st: u64 = next_items(n)
        if (same_text(op, "and") == 1) {
            return sm_junction(SM_AND, st, n)
        }
        if (same_text(op, "or") == 1) {
            return sm_junction(SM_OR, st, n)
        }
        if (same_text(op, "add") == 1) {
            return sm_add(st, n)
        }
        return sm_concat(st, n)
    }
    if (same_text(op, "app") == 1) {
        var nm: u64 = next_name()
        var w: u64 = next_number()
        var n: u64 = next_number()
        return sm_app(nm, next_items(n), n, w)
    }
    if (same_text(op, "appm") == 1) {
        var nm: u64 = next_name()
        var n: u64 = next_number()
        return sm_app_memory(nm, next_items(n), n)
    }
    if (same_text(op, "rebuild") == 1) {
        var t: u64 = next_number()
        var n: u64 = next_number()
        return sm_rebuild(t, next_items(n), n)
    }
    if (same_text(op, "shift") == 1 || same_text(op, "division") == 1 || same_text(op, "compare") == 1) {
        var kind: u64 = next_number()
        var a: u64 = next_number()
        var b: u64 = next_number()
        if (same_text(op, "shift") == 1) {
            return sm_shift(kind, a, b)
        }
        if (same_text(op, "division") == 1) {
            return sm_division(kind, a, b)
        }
        return sm_compare(kind, a, b)
    }
    var x: u64 = next_number()
    var y: u64 = next_number()
    if (same_text(op, "extract") == 1) {
        return sm_extract(x, y, next_number())
    }
    if (same_text(op, "ite") == 1) {
        return sm_ite(x, y, next_number())
    }
    if (same_text(op, "store") == 1) {
        return sm_store(x, y, next_number())
    }
    if (same_text(op, "substitute") == 1) {
        return sm_substitute(x, y, next_number())
    }
    if (same_text(op, "eq") == 1) {
        return sm_eq(x, y)
    }
    if (same_text(op, "ne") == 1) {
        return sm_ne(x, y)
    }
    if (same_text(op, "sub") == 1) {
        return sm_sub(x, y)
    }
    if (same_text(op, "mul") == 1) {
        return sm_mul(x, y)
    }
    if (same_text(op, "band") == 1) {
        return sm_bitwise(SM_BAND, x, y)
    }
    if (same_text(op, "bor") == 1) {
        return sm_bitwise(SM_BOR, x, y)
    }
    if (same_text(op, "bxor") == 1) {
        return sm_bitwise(SM_BXOR, x, y)
    }
    if (same_text(op, "zext") == 1) {
        return sm_zext(x, y)
    }
    if (same_text(op, "sext") == 1) {
        return sm_sext(x, y)
    }
    if (same_text(op, "select") == 1) {
        return sm_select(x, y)
    }
    if (sm_fail() == 1) {
        sm_say("appel inconnu : ")
        sm_say(op)
    }
    return 0
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 2) {
        eprint("smtcheck : un script\n")
        return 2
    }
    var (src: ptr<u8>, n: i64) = file_map(argv[1])
    if (n < 0) {
        eprint("smtcheck : lecture impossible\n")
        return 2
    }
    var text: slice<u8> = slice(src, u64(n))
    var w: Writer
    writer_init(&w, 1, OUT[..])
    var skipping: u64 = 0
    var at: u64 = 0
    while (at < text.len) {
        var end: u64 = at
        while (end < text.len && text[end] != '\n') {
            end += 1
        }
        LEN = 0
        for (var k: u64 = at; k < end && LEN < 16777216; k += 1) {
            LN[LEN] = text[k]
            LEN += 1
        }
        LP = 0
        at = end + 1
        var op: slice<u8> = next_word()
        SM_SP = 0
        if (same_text(op, "reset") == 1) {
            dump_table(&w)
            sm_reset()
            skipping = 0
        } else if (op.len > 0 && skipping == 0) {
            var r: u64 = 0
            if (same_text(op, "show") == 1) {
                var t: u64 = next_number()
                write_str(&w, "= ")
                sm_show(&w, t, next_number())
                write_byte(&w, '\n')
            } else {
                if (same_text(op, "eval") == 1) {
                    r = evaluate_call()
                } else {
                    r = build_call(op)
                }
                if (SM_ERR != 0) {
                    write_str(&w, "! ")
                    write_str(&w, sm_message())
                    write_byte(&w, '\n')
                    sm_clear()
                    skipping = 1
                } else {
                    write_str(&w, "= ")
                    write_u64(&w, r)
                    write_byte(&w, '\n')
                }
            }
        }
    }
    dump_table(&w)
    if (writer_flush(&w) == 0) {
        eprint("smtcheck : écriture impossible\n")
        return 4
    }
    return 0
}
