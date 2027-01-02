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
// Puis les solveurs de src/cpu_lang/smtblast.py (P3), numérotés dans l'ordre où ils sont faits, et
// leurs modèles de même :
//
//   solver BUDGET | sadd S N T... | spush S | spop S | check S N A... | model S
//   smallest S N X... | meval M T
//
// check écrit `= réponse conflits raison` (la raison en hexadécimal), model et smallest
// `= numéro valeurs` (les valeurs comme eval les lit, dans l'ordre des dict de Python).
//
// La sortie : `= résultat` ou `! message` par appel ; à chaque reset et à la fin, les lignes
// de la table : `t numéro op largeur nombre [arguments] nom`.

import std.file
import std.io
import smt
import smtsat
import smtblast

global OUT: [u8; 1048576]
global LN: [u8; 16777216]            // la ligne en cours
global LEN: u64 = 0
global LP: u64 = 0                   // sa position
global SOLV: [u64; 65536]            // les solveurs du script : leur numéro dans smtblast.cl
global NSOLV: u64 = 0
global MODS: [u64; 1048576]          // les modèles du script : dans la réserve de smtblast.cl
global NMODS: u64 = 0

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
    return next_wide(0)
}

// un nombre décimal, d'une largeur w (0 : inconnue) : un large comme smt.cl l'écrit
fn next_wide(w: u64) -> u64 {
    var s: slice<u8> = next_word()
    var a: [u64; 4]
    for (var j: u64 = 0; j < 4; j += 1) {
        a[j] = 0
    }
    for (var k: u64 = 0; k < s.len; k += 1) {
        var carry: u64 = u64(s[k]) - 48
        for (var j: u64 = 0; j < 4; j += 1) {   // a = a * 10 + chiffre, par moitiés de 32 bits
            var lo: u64 = (a[j] & 0xFFFFFFFF) * 10 + carry
            var hi: u64 = (a[j] >> 32) * 10 + (lo >> 32)
            a[j] = (lo & 0xFFFFFFFF) | (hi << 32)
            carry = hi >> 32
        }
    }
    if (w > 64 && w != SM_ARRAY) {
        return sm_wput(&a[0], w)
    }
    if (a[1] == 0 && a[2] == 0 && a[3] == 0) {
        return a[0]
    }
    return sm_wput(&a[0], SM_WIDEST)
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
        sm_write_numw(w, SM_NUM[t], SM_W[t])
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
        sm_values_var(x, next_wide(SM_W[x]))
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
        var at: u64 = LP
        next_word()
        var w: u64 = next_number()
        var after: u64 = LP
        LP = at
        var v: u64 = next_wide(w)
        LP = after
        return sm_const(v, w)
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

fn write_hex_byte(w: ptr<Writer>, c: u64) {
    var digits: slice<u8> = "0123456789abcdef"
    write_byte(w, digits[(c >> 4) & 15])
    write_byte(w, digits[c & 15])
}

fn write_hex_text(w: ptr<Writer>, s: slice<u8>) {
    if (s.len == 0) {
        write_byte(w, '-')
        return
    }
    for (var k: u64 = 0; k < s.len; k += 1) {
        write_hex_byte(w, u64(s[k]))
    }
}

// un enregistrement de la réserve des modèles : sa taille
fn rec_size(k: u64) -> u64 {
    if (SB_VP[k] == 0) {
        return 3
    }
    if (SB_VP[k] == 1) {
        return 4
    }
    return 4 + SB_VP[k + 2]
}

// la même clé (la même sorte, les mêmes mots sauf la valeur)
fn rec_same_key(a: u64, b: u64) -> u64 {
    var n: u64 = rec_size(a)
    if (SB_VP[a] != SB_VP[b] || rec_size(b) != n) {
        return 0
    }
    for (var j: u64 = 1; j + 1 < n; j += 1) {
        if (SB_VP[a + j] != SB_VP[b + j]) {
            return 0
        }
    }
    return 1
}

// les clés d'une sorte du modèle v, comme un dict de Python : à la place de leur première
// écriture, avec leur dernière valeur ; d'abord leur nombre
fn write_kind(w: ptr<Writer>, v: u64, kind: u64) {
    var end: u64 = SB_VS[v] + SB_VN[v]
    for (var pass: u64 = 0; pass < 2; pass += 1) {
        var count: u64 = 0
        var k: u64 = SB_VS[v]
        while (k < end) {
            var first: u64 = 1
            var j: u64 = SB_VS[v]
            while (j < k && first == 1) {
                if (rec_same_key(j, k) == 1) {
                    first = 0
                }
                j += rec_size(j)
            }
            if (SB_VP[k] == kind && first == 1) {
                count += 1
                if (pass == 1) {
                    var last: u64 = k
                    var i: u64 = k
                    while (i < end) {
                        if (rec_same_key(i, k) == 1) {
                            last = i
                        }
                        i += rec_size(i)
                    }
                    var n: u64 = rec_size(k)
                    write_byte(w, ' ')
                    if (kind == 2) {
                        write_hex_text(w, sm_name_text(SB_VP[k + 1]))
                        for (var a: u64 = 2; a + 1 < n; a += 1) {
                            write_byte(w, ' ')
                            sm_write_num(w, SB_VP[k + a])
                        }
                    } else {
                        for (var a: u64 = 1; a + 1 < n; a += 1) {
                            if (a > 1) {
                                write_byte(w, ' ')
                            }
                            write_u64(w, SB_VP[k + a])
                        }
                    }
                    write_byte(w, ' ')
                    if (kind == 0) {
                        sm_write_numw(w, SB_VP[last + n - 1], SM_W[SB_VP[k + 1]])
                    } else if (kind == 1) {
                        write_u64(w, SB_VP[last + n - 1])
                    } else {
                        sm_write_num(w, SB_VP[last + n - 1])
                    }
                }
            }
            k += rec_size(k)
        }
        if (pass == 0) {
            write_byte(w, ' ')
            write_u64(w, count)
        }
    }
}

fn write_model(w: ptr<Writer>, m: u64) {
    write_u64(w, m)
    var v: u64 = MODS[m]
    write_kind(w, v, 0)
    write_kind(w, v, 1)
    write_kind(w, v, 2)
}

// la raison de la dernière réponse du solveur s, en hexadécimal
fn write_reason(w: ptr<Writer>, s: u64) {
    if (SB_RKIND[s] == 0) {
        write_byte(w, '-')
        return
    }
    if (SB_RKIND[s] == 1) {
        write_hex_text(w, "pas de conclusion en ")
        var d: [u8; 24]
        var n: u64 = 0
        var x: u64 = SB_BUDGET[s]
        while (n == 0 || x > 0) {
            var q: u64 = x / 10
            d[n] = u8(x - 10 * q + 48)
            n += 1
            x = q
        }
        while (n > 0) {
            n -= 1
            write_hex_byte(w, u64(d[n]))
        }
        write_hex_text(w, " conflits")
        return
    }
    write_hex_text(w, "deux appels de ")
    var name: slice<u8> = sm_name_text(SB_RNAME[s])
    for (var k: u64 = 0; k < name.len; k += 1) {
        if (name[k] == ' ') {
            break
        }
        write_hex_byte(w, u64(name[k]))
    }
    write_hex_text(w, " aux opérandes écrits autrement")
}

fn new_model(v: u64) -> u64 {
    var m: u64 = NMODS
    MODS[m] = v
    NMODS += 1
    return m
}

// un appel des solveurs : 1 s'il en est un (sa ligne écrite, sauf erreur)
fn solver_call(w: ptr<Writer>, op: slice<u8>) -> u64 {
    if (same_text(op, "solver") == 1) {
        var s: u64 = sb_new(next_number())
        if (SM_ERR == 0) {
            SOLV[NSOLV] = s
            write_str(w, "= ")
            write_u64(w, NSOLV)
            write_byte(w, '\n')
            NSOLV += 1
        }
        return 1
    }
    if (same_text(op, "meval") == 1) {
        var m: u64 = next_number()
        var x: u64 = next_number()
        var r: u64 = sb_eval(x, MODS[m])
        if (SM_ERR == 0) {
            write_str(w, "= ")
            sm_write_numw(w, r, SM_W[x])
            write_byte(w, '\n')
        }
        return 1
    }
    if (same_text(op, "sadd") == 0 && same_text(op, "spush") == 0 && same_text(op, "spop") == 0 && same_text(op, "check") == 0 && same_text(op, "model") == 0 && same_text(op, "smallest") == 0) {
        return 0
    }
    var s: u64 = SOLV[next_number()]
    if (same_text(op, "model") == 1) {
        write_str(w, "= ")
        write_model(w, new_model(SB_MODEL[s]))
        write_byte(w, '\n')
        return 1
    }
    if (same_text(op, "spush") == 1 || same_text(op, "spop") == 1) {
        if (same_text(op, "spush") == 1) {
            sb_push(s)
        } else {
            sb_pop(s)
        }
        write_str(w, "= 0\n")
        return 1
    }
    var n: u64 = next_number()
    var st: u64 = next_items(n)
    if (same_text(op, "sadd") == 1) {
        for (var k: u64 = 0; k < n; k += 1) {
            sb_add(s, SM_STK[st + k])
        }
        write_str(w, "= 0\n")
        return 1
    }
    if (same_text(op, "smallest") == 1) {
        var v: u64 = sb_smallest(s, st, n)
        if (SM_ERR == 0) {
            write_str(w, "= ")
            write_model(w, new_model(v))
            write_byte(w, '\n')
        }
        return 1
    }
    var answer: u64 = sb_check(s, st, n)
    if (SM_ERR == 0) {
        write_str(w, "= ")
        if (answer == ST_SAT) {
            write_str(w, "sat ")
        } else if (answer == ST_UNSAT) {
            write_str(w, "unsat ")
        } else {
            write_str(w, "unknown ")
        }
        write_u64(w, SB_CONFL[s])
        write_byte(w, ' ')
        write_reason(w, s)
        write_byte(w, '\n')
    }
    return 1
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
    sb_reset()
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
            sb_reset()
            skipping = 0
        } else if (op.len > 0 && skipping == 0) {
            var r: u64 = 0
            if (same_text(op, "show") == 1) {
                var t: u64 = next_number()
                write_str(&w, "= ")
                sm_show(&w, t, next_number())
                write_byte(&w, '\n')
            } else if (solver_call(&w, op) == 1) {
                if (SM_ERR != 0) {
                    write_str(&w, "! ")
                    write_str(&w, sm_message())
                    write_byte(&w, '\n')
                    sm_clear()
                    skipping = 1
                }
            } else {
                var rw: u64 = 0                 // la largeur du résultat : 0 pour un numéro de ligne
                if (same_text(op, "eval") == 1) {
                    var back: u64 = LP
                    rw = SM_W[next_number()]
                    LP = back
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
                    sm_write_numw(&w, r, rw)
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
