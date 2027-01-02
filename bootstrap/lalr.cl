// bootstrap/lalr.cl : l'arrêt de lark sur une erreur de syntaxe, par ses tables (lalrtab.cl, #1027).
//
// parser.cl est une descente récursive : sur une erreur, il s'arrête souvent ailleurs que lark, un
// LALR(1) à lexeur contextuel. Sur une erreur seulement, il rejoue le fichier ici : le lexème où
// lark s'arrête, sa ligne, sa colonne. C'est le port de lalrtab.replay (src/cpu_lang/lalrtab.py),
// qui en est l'oracle.
//
// Le lexeur : dans chaque état, les terminaux acceptés et les ignorés, dans l'ordre du lexeur de
// lark, le premier qui correspond gagne ; une chaîne qu'une regex acceptée lit en entier (un
// mot-clé et NAME) n'est pas essayée seule : la regex la lit, puis la renomme si son texte est la
// chaîne. Rien ne correspond : lark essaie tous les terminaux pour nommer le lexème
// (UnexpectedToken), sinon UnexpectedCharacters, sans lexème.
//
// Les regex des terminaux (re de Python) sont compilées ici en un petit programme à retour arrière
// (lx_*) : octets, classes, ., (?: ), |, * + ? {n} gourmands, lookaheads (?= ) et (?! ). Même
// ordre d'essai que re : la première correspondance trouvée est celle de Python. Une classe ou .
// niée lit un caractère UTF-8 octet par octet, sur la même étendue ; \s ne lit que les blancs
// ASCII (Python y ajoute les blancs Unicode, qu'aucune source ne met entre les crochets d'une
// capture).
//
// Les tables sont lues à la première erreur (lr_load) : rien n'est coûté sur un fichier valide.

import std.alloc
import std.array
import lalrtab

const LX_CHAR = 1          // a : l'octet
const LX_CLASS = 2         // a : la classe (4 mots de 64 bits dans LR.cls, à 4 * a)
const LX_ANY = 3           // . : tout sauf \n
const LX_SPLIT = 4         // a d'abord, b en repli
const LX_JMP = 5           // a
const LX_LOOK = 6          // le sous-programme suit (fini par LX_MATCH), a : 1 s'il est nié, b : la suite
const LX_MATCH = 7

// les nœuds de l'arbre d'une regex, avant le programme
const LN_CHAR = 1          // a : l'octet
const LN_CLASS = 2         // a : la classe
const LN_ANY = 3
const LN_CAT = 4           // a puis b
const LN_ALT = 5           // a ou b
const LN_STAR = 6          // a*
const LN_PLUS = 7          // a+
const LN_QUEST = 8         // a?
const LN_LOOK = 9          // a : le contenu, b : 1 si nié
const LN_EMPTY = 10

const LR_NONE = 0xFFFFFFFFFFFFFFFF

struct LR {
    loaded: u64
    text: Vec<u8>          // le texte d'une table, le temps de la lire
    names: Vec<u8>         // les chaînes et les motifs des terminaux, bout à bout
    // par terminal : genre (1 : regex), ignoré, début et longueur du texte dans names, premier
    // absorbeur et nombre (dans absorbs), début du programme (regex)
    tkind: Vec<u64>
    tignored: Vec<u64>
    tat: Vec<u64>
    tlen: Vec<u64>
    tabs: Vec<u64>
    tnabs: Vec<u64>
    tprog: Vec<u64>
    absorbs: Vec<u64>
    code: Vec<u64>         // 3 mots par instruction : op, a, b
    cls: Vec<u64>          // 4 mots par classe
    nodes: Vec<u64>        // 3 mots par nœud : genre, a, b (le temps de compiler un motif)
    backs: Vec<u64>        // la pile du retour arrière : pc, pos
    sets: Vec<u64>         // 3 mots par ensemble : les terminaux acceptés, un bit chacun
    rlhs: Vec<u64>
    rlen: Vec<u64>
    sset: Vec<u64>         // par état : ensemble, réduction par défaut, décalages (début, nombre),
    sdef: Vec<u64>         // autres réductions (début, nombre) dans pairs
    sshift: Vec<u64>
    snshift: Vec<u64>
    sother: Vec<u64>
    snother: Vec<u64>
    pairs: Vec<u64>        // symbole, cible (un état ou une règle)
    stack: Vec<u64>
}

// où lark s'arrête : found 0 si le fichier est accepté ; at, line, column (depuis 1, en caractères)
// du lexème, ou de la position sans lexème (tok_end == LR_NONE : UnexpectedCharacters) ; le
// lexème est src[at..tok_end] ($END : vide, à la place du dernier lexème)
struct LrStop {
    found: u64
    at: u64
    line: u64
    column: u64
    tok_end: u64
}

fn lr_init(t: ptr<LR>) {
    t[0].loaded = 0
    vec_init(u8, &t[0].text)
    vec_init(u8, &t[0].names)
    vec_init(u64, &t[0].tkind)
    vec_init(u64, &t[0].tignored)
    vec_init(u64, &t[0].tat)
    vec_init(u64, &t[0].tlen)
    vec_init(u64, &t[0].tabs)
    vec_init(u64, &t[0].tnabs)
    vec_init(u64, &t[0].tprog)
    vec_init(u64, &t[0].absorbs)
    vec_init(u64, &t[0].code)
    vec_init(u64, &t[0].cls)
    vec_init(u64, &t[0].nodes)
    vec_init(u64, &t[0].backs)
    vec_init(u64, &t[0].sets)
    vec_init(u64, &t[0].rlhs)
    vec_init(u64, &t[0].rlen)
    vec_init(u64, &t[0].sset)
    vec_init(u64, &t[0].sdef)
    vec_init(u64, &t[0].sshift)
    vec_init(u64, &t[0].snshift)
    vec_init(u64, &t[0].sother)
    vec_init(u64, &t[0].snother)
    vec_init(u64, &t[0].pairs)
    vec_init(u64, &t[0].stack)
}

// --- lecture des tables ------------------------------------------------------------------------

fn lr_digit(c: u8) -> bool {
    return c >= '0' && c <= '9'
}

// le nombre décimal à s[at[0]..] (LR_NONE pour -), at[0] avancé après lui
fn lr_number(s: slice<u8>, at: ptr<u64>) -> u64 {
    var k: u64 = at[0]
    if (k < s.len && s[k] == '-') {
        at[0] = k + 1
        return LR_NONE
    }
    var v: u64 = 0
    while (k < s.len && lr_digit(s[k])) {
        v = v * 10 + u64(s[k]) - 48
        k += 1
    }
    at[0] = k
    return v
}

fn lr_skip(s: slice<u8>, at: ptr<u64>, c: u8) {
    if (at[0] < s.len && s[at[0]] == c) {
        at[0] += 1
    }
}

fn lr_get(v: ptr<Vec<u64>>, i: u64) -> u64 {
    var d: slice<u64> = vec_slice(u64, v)
    return d[i]
}

fn lr_set(v: ptr<Vec<u64>>, i: u64, x: u64) {
    var d: slice<u64> = vec_slice(u64, v)
    d[i] = x
}

fn lr_push(v: ptr<Vec<u64>>, h: ptr<Heap>, x: u64) {
    vec_push_or_exit(u64, v, h, x)
}

fn lr_load_terms(t: ptr<LR>, h: ptr<Heap>) {
    vec_truncate(u8, &t[0].text, 0)
    lr_terms(&t[0].text, h)
    var s: slice<u8> = vec_slice(u8, &t[0].text)
    var at: u64 = 0
    while (at < s.len) {
        while (s[at] != ' ') {                 // le nom : pour qui lit la table
            at += 1
        }
        at += 1
        lr_number(s, &at)                      // la priorité : l'ordre de la table la dit déjà
        at += 1
        var kind: u64 = 0
        if (s[at] == 'r') {
            kind = 1
        }
        at += 2
        var ignored: u64 = lr_number(s, &at)
        at += 1
        lr_push(&t[0].tabs, h, t[0].absorbs.len)
        var n: u64 = 0
        if (s[at] == '-') {
            at += 1
        } else {
            lr_push(&t[0].absorbs, h, lr_number(s, &at))
            n = 1
            while (s[at] == ',') {
                at += 1
                lr_push(&t[0].absorbs, h, lr_number(s, &at))
                n += 1
            }
        }
        lr_push(&t[0].tnabs, h, n)
        at += 1
        var size: u64 = lr_number(s, &at)
        at += 1                                // :
        lr_push(&t[0].tkind, h, kind)
        lr_push(&t[0].tignored, h, ignored)
        lr_push(&t[0].tat, h, t[0].names.len)
        lr_push(&t[0].tlen, h, size)
        vec_extend(u8, &t[0].names, h, s[at..at + size])
        at += size + 1                         // \n
    }
    for (var i: u64 = 0; i < t[0].tkind.len; i += 1) {
        var prog: u64 = LR_NONE
        if (lr_get(&t[0].tkind, i) == 1) {
            prog = lx_compile(t, h, i)
        }
        lr_push(&t[0].tprog, h, prog)
    }
}

fn lr_load_sets(t: ptr<LR>, h: ptr<Heap>) {
    vec_truncate(u8, &t[0].text, 0)
    lr_sets(&t[0].text, h)
    var s: slice<u8> = vec_slice(u8, &t[0].text)
    var at: u64 = 0
    while (at < s.len) {
        var base: u64 = t[0].sets.len
        lr_push(&t[0].sets, h, 0)
        lr_push(&t[0].sets, h, 0)
        lr_push(&t[0].sets, h, 0)
        while (s[at] != '\n') {
            var k: u64 = lr_number(s, &at)
            var d: slice<u64> = vec_slice(u64, &t[0].sets)
            d[base + (k >> 6)] = d[base + (k >> 6)] | (1 << (k & 63))
            lr_skip(s, &at, ' ')
        }
        at += 1
    }
}

fn lr_load_rules(t: ptr<LR>, h: ptr<Heap>) {
    vec_truncate(u8, &t[0].text, 0)
    lr_rules(&t[0].text, h)
    var s: slice<u8> = vec_slice(u8, &t[0].text)
    var at: u64 = 0
    while (at < s.len) {
        lr_push(&t[0].rlhs, h, lr_number(s, &at))
        at += 1
        lr_push(&t[0].rlen, h, lr_number(s, &at))
        at += 1
    }
}

// une suite « symbole:cible » jusqu'à la fin de la ligne ou « / » ; leur nombre
fn lr_load_pairs(t: ptr<LR>, h: ptr<Heap>, s: slice<u8>, at: ptr<u64>) -> u64 {
    var n: u64 = 0
    while (at[0] < s.len && s[at[0]] == ' ' && s[at[0] + 1] != '/') {
        at[0] += 1
        lr_push(&t[0].pairs, h, lr_number(s, at))
        at[0] += 1
        lr_push(&t[0].pairs, h, lr_number(s, at))
        n += 1
    }
    return n
}

fn lr_load_states(t: ptr<LR>, h: ptr<Heap>) {
    vec_truncate(u8, &t[0].text, 0)
    lr_states(&t[0].text, h)
    var s: slice<u8> = vec_slice(u8, &t[0].text)
    var at: u64 = 0
    while (at < s.len) {
        lr_push(&t[0].sset, h, lr_number(s, &at))
        at += 1
        lr_push(&t[0].sdef, h, lr_number(s, &at))
        lr_push(&t[0].sshift, h, t[0].pairs.len / 2)
        lr_push(&t[0].snshift, h, lr_load_pairs(t, h, s, &at))
        lr_push(&t[0].sother, h, t[0].pairs.len / 2)
        var n: u64 = 0
        if (s[at] == ' ') {
            at += 2                            // « / »
            n = lr_load_pairs(t, h, s, &at)
        }
        lr_push(&t[0].snother, h, n)
        at += 1
    }
}

fn lr_load(t: ptr<LR>, h: ptr<Heap>) {
    if (t[0].loaded == 1) {
        return
    }
    lr_load_terms(t, h)
    lr_load_sets(t, h)
    lr_load_rules(t, h)
    lr_load_states(t, h)
    vec_free(u8, &t[0].text, h)
    vec_free(u64, &t[0].nodes, h)
    t[0].loaded = 1
}

// --- les regex des terminaux -------------------------------------------------------------------

fn lx_node(t: ptr<LR>, h: ptr<Heap>, kind: u64, a: u64, b: u64) -> u64 {
    var k: u64 = t[0].nodes.len / 3
    lr_push(&t[0].nodes, h, kind)
    lr_push(&t[0].nodes, h, a)
    lr_push(&t[0].nodes, h, b)
    return k
}

fn lx_class_new(t: ptr<LR>, h: ptr<Heap>) -> u64 {
    var k: u64 = t[0].cls.len / 4
    for (var i: u64 = 0; i < 4; i += 1) {
        lr_push(&t[0].cls, h, 0)
    }
    return k
}

fn lx_class_add(t: ptr<LR>, k: u64, lo: u64, hi: u64) {
    var d: slice<u64> = vec_slice(u64, &t[0].cls)
    for (var c: u64 = lo; c <= hi; c += 1) {
        d[4 * k + (c >> 6)] = d[4 * k + (c >> 6)] | (1 << (c & 63))
    }
}

// \s de re sur des octets : les blancs ASCII (\t \n \v \f \r, l'espace, \x1c à \x1f)
fn lx_class_space(t: ptr<LR>, k: u64) {
    lx_class_add(t, k, 9, 13)
    lx_class_add(t, k, 28, 32)
}

// l'octet d'un échappement hors classe spéciale : \n \t \r \f \v, sinon l'octet lui-même
fn lx_escaped(c: u8) -> u64 {
    if (c == 'n') {
        return 10
    }
    if (c == 't') {
        return 9
    }
    if (c == 'r') {
        return 13
    }
    if (c == 'f') {
        return 12
    }
    if (c == 'v') {
        return 11
    }
    return u64(c)
}

// [ ... ] à s[at[0]] (après le [) : sa classe, at[0] après le ]
fn lx_parse_class(t: ptr<LR>, h: ptr<Heap>, s: slice<u8>, at: ptr<u64>) -> u64 {
    var k: u64 = lx_class_new(t, h)
    var neg: bool = 0
    if (s[at[0]] == '^') {
        neg = 1
        at[0] += 1
    }
    var first: bool = 1
    while (first || s[at[0]] != ']') {
        first = 0
        var lo: u64 = u64(s[at[0]])
        at[0] += 1
        if (lo == '\\') {
            var e: u8 = s[at[0]]
            at[0] += 1
            if (e == 's') {
                lx_class_space(t, k)
                continue
            }
            lo = lx_escaped(e)
        }
        var hi: u64 = lo
        if (s[at[0]] == '-' && s[at[0] + 1] != ']') {
            at[0] += 1
            hi = u64(s[at[0]])
            at[0] += 1
            if (hi == '\\') {
                hi = lx_escaped(s[at[0]])
                at[0] += 1
            }
        }
        lx_class_add(t, k, lo, hi)
    }
    at[0] += 1
    if (neg) {
        var d: slice<u64> = vec_slice(u64, &t[0].cls)
        for (var i: u64 = 0; i < 4; i += 1) {
            d[4 * k + i] = d[4 * k + i] ^ 0xFFFFFFFFFFFFFFFF
        }
    }
    return k
}

fn lx_parse_atom(t: ptr<LR>, h: ptr<Heap>, s: slice<u8>, at: ptr<u64>) -> u64 {
    var c: u8 = s[at[0]]
    at[0] += 1
    if (c == '(') {
        var look: u64 = 0
        var neg: u64 = 0
        if (s[at[0]] == '?') {
            var q: u8 = s[at[0] + 1]
            at[0] += 2
            if (q == '=') {
                look = 1
            } else if (q == '!') {
                look = 1
                neg = 1
            }
        }
        var inside: u64 = lx_parse_alt(t, h, s, at)
        at[0] += 1                             // )
        if (look == 1) {
            return lx_node(t, h, LN_LOOK, inside, neg)
        }
        return inside
    }
    if (c == '[') {
        return lx_node(t, h, LN_CLASS, lx_parse_class(t, h, s, at), 0)
    }
    if (c == '.') {
        return lx_node(t, h, LN_ANY, 0, 0)
    }
    if (c == '\\') {
        var e: u8 = s[at[0]]
        at[0] += 1
        if (e == 's') {
            var k: u64 = lx_class_new(t, h)
            lx_class_space(t, k)
            return lx_node(t, h, LN_CLASS, k, 0)
        }
        return lx_node(t, h, LN_CHAR, lx_escaped(e), 0)
    }
    return lx_node(t, h, LN_CHAR, u64(c), 0)
}

fn lx_parse_repeat(t: ptr<LR>, h: ptr<Heap>, s: slice<u8>, at: ptr<u64>) -> u64 {
    var x: u64 = lx_parse_atom(t, h, s, at)
    while (at[0] < s.len) {
        var c: u8 = s[at[0]]
        if (c == '*') {
            x = lx_node(t, h, LN_STAR, x, 0)
        } else if (c == '+') {
            x = lx_node(t, h, LN_PLUS, x, 0)
        } else if (c == '?') {
            x = lx_node(t, h, LN_QUEST, x, 0)
        } else if (c == '{') {                 // {n} : n copies
            at[0] += 1
            var n: u64 = lr_number(s, at)
            var one: u64 = x
            x = lx_node(t, h, LN_EMPTY, 0, 0)
            for (var i: u64 = 0; i < n; i += 1) {
                x = lx_node(t, h, LN_CAT, x, one)
            }
        } else {
            return x
        }
        at[0] += 1
    }
    return x
}

fn lx_parse_cat(t: ptr<LR>, h: ptr<Heap>, s: slice<u8>, at: ptr<u64>) -> u64 {
    var x: u64 = lx_node(t, h, LN_EMPTY, 0, 0)
    while (at[0] < s.len && s[at[0]] != '|' && s[at[0]] != ')') {
        x = lx_node(t, h, LN_CAT, x, lx_parse_repeat(t, h, s, at))
    }
    return x
}

fn lx_parse_alt(t: ptr<LR>, h: ptr<Heap>, s: slice<u8>, at: ptr<u64>) -> u64 {
    var x: u64 = lx_parse_cat(t, h, s, at)
    while (at[0] < s.len && s[at[0]] == '|') {
        at[0] += 1
        x = lx_node(t, h, LN_ALT, x, lx_parse_cat(t, h, s, at))
    }
    return x
}

fn lx_emit(t: ptr<LR>, h: ptr<Heap>, op: u64, a: u64, b: u64) -> u64 {
    var k: u64 = t[0].code.len / 3
    lr_push(&t[0].code, h, op)
    lr_push(&t[0].code, h, a)
    lr_push(&t[0].code, h, b)
    return k
}

fn lx_patch(t: ptr<LR>, k: u64, field: u64, v: u64) {
    lr_set(&t[0].code, 3 * k + field, v)
}

fn lx_gen(t: ptr<LR>, h: ptr<Heap>, n: u64) {
    var nd: slice<u64> = vec_slice(u64, &t[0].nodes)
    var kind: u64 = nd[3 * n]
    var a: u64 = nd[3 * n + 1]
    var b: u64 = nd[3 * n + 2]
    if (kind == LN_CHAR) {
        lx_emit(t, h, LX_CHAR, a, 0)
    } else if (kind == LN_CLASS) {
        lx_emit(t, h, LX_CLASS, a, 0)
    } else if (kind == LN_ANY) {
        lx_emit(t, h, LX_ANY, 0, 0)
    } else if (kind == LN_CAT) {
        lx_gen(t, h, a)
        lx_gen(t, h, b)
    } else if (kind == LN_ALT) {               // split L1, L2 ; L1: a ; jmp L3 ; L2: b ; L3:
        var split: u64 = lx_emit(t, h, LX_SPLIT, 0, 0)
        lx_patch(t, split, 1, split + 1)
        lx_gen(t, h, a)
        var jump: u64 = lx_emit(t, h, LX_JMP, 0, 0)
        lx_patch(t, split, 2, jump + 1)
        lx_gen(t, h, b)
        lx_patch(t, jump, 1, t[0].code.len / 3)
    } else if (kind == LN_STAR) {              // L1: split L2, L3 ; L2: a ; jmp L1 ; L3:
        var top: u64 = lx_emit(t, h, LX_SPLIT, 0, 0)
        lx_patch(t, top, 1, top + 1)
        lx_gen(t, h, a)
        lx_emit(t, h, LX_JMP, top, 0)
        lx_patch(t, top, 2, t[0].code.len / 3)
    } else if (kind == LN_PLUS) {              // L1: a ; split L1, L2 ; L2:
        var start: u64 = t[0].code.len / 3
        lx_gen(t, h, a)
        var again: u64 = lx_emit(t, h, LX_SPLIT, start, 0)
        lx_patch(t, again, 2, again + 1)
    } else if (kind == LN_QUEST) {             // split L1, L2 ; L1: a ; L2:
        var maybe: u64 = lx_emit(t, h, LX_SPLIT, 0, 0)
        lx_patch(t, maybe, 1, maybe + 1)
        lx_gen(t, h, a)
        lx_patch(t, maybe, 2, t[0].code.len / 3)
    } else if (kind == LN_LOOK) {              // look neg, L2 ; a ; match ; L2:
        var look: u64 = lx_emit(t, h, LX_LOOK, b, 0)
        lx_gen(t, h, a)
        lx_emit(t, h, LX_MATCH, 0, 0)
        lx_patch(t, look, 2, t[0].code.len / 3)
    }
}

// le programme du terminal i (une regex) : son début dans code
fn lx_compile(t: ptr<LR>, h: ptr<Heap>, i: u64) -> u64 {
    var at: u64 = lr_get(&t[0].tat, i)
    var names: slice<u8> = vec_slice(u8, &t[0].names)
    var s: slice<u8> = names[at..at + lr_get(&t[0].tlen, i)]
    vec_truncate(u64, &t[0].nodes, 0)
    var k: u64 = 0
    var root: u64 = lx_parse_alt(t, h, s, &k)
    var start: u64 = t[0].code.len / 3
    lx_gen(t, h, root)
    lx_emit(t, h, LX_MATCH, 0, 0)
    return start
}

// le programme à pc sur src depuis pos : la fin de la première correspondance (dans l'ordre d'essai
// de re), LR_NONE sinon. La pile du retour arrière est partagée avec les lookaheads imbriqués.
fn lx_run(t: ptr<LR>, h: ptr<Heap>, pc0: u64, src: slice<u8>, pos0: u64) -> u64 {
    var base: u64 = t[0].backs.len
    lr_push(&t[0].backs, h, pc0)
    lr_push(&t[0].backs, h, pos0)
    while (t[0].backs.len > base) {
        var bk: slice<u64> = vec_slice(u64, &t[0].backs)
        var pos: u64 = bk[bk.len - 1]
        var pc: u64 = bk[bk.len - 2]
        vec_truncate(u64, &t[0].backs, bk.len - 2)
        var alive: bool = 1
        while (alive) {
            var code: slice<u64> = vec_slice(u64, &t[0].code)
            var op: u64 = code[3 * pc]
            var a: u64 = code[3 * pc + 1]
            if (op == LX_CHAR) {
                if (pos < src.len && u64(src[pos]) == a) {
                    pc += 1
                    pos += 1
                } else {
                    alive = 0
                }
            } else if (op == LX_CLASS) {
                var cs: slice<u64> = vec_slice(u64, &t[0].cls)
                if (pos < src.len && (cs[4 * a + (u64(src[pos]) >> 6)] & (1 << (u64(src[pos]) & 63))) != 0) {
                    pc += 1
                    pos += 1
                } else {
                    alive = 0
                }
            } else if (op == LX_ANY) {
                if (pos < src.len && src[pos] != '\n') {
                    pc += 1
                    pos += 1
                } else {
                    alive = 0
                }
            } else if (op == LX_SPLIT) {
                lr_push(&t[0].backs, h, code[3 * pc + 2])
                lr_push(&t[0].backs, h, pos)
                pc = a
            } else if (op == LX_JMP) {
                pc = a
            } else if (op == LX_LOOK) {
                var after: u64 = code[3 * pc + 2]
                var seen: u64 = 0
                if (lx_run(t, h, pc + 1, src, pos) != LR_NONE) {
                    seen = 1
                }
                if (seen != a) {
                    pc = after
                } else {
                    alive = 0
                }
            } else {                           // LX_MATCH
                vec_truncate(u64, &t[0].backs, base)
                return pos
            }
        }
    }
    return LR_NONE
}

// --- le lexeur contextuel ----------------------------------------------------------------------

// le terminal k est-il essayé dans l'ensemble e (LR_NONE : tous, le lexeur racine) ?
fn lr_present(t: ptr<LR>, e: u64, k: u64) -> bool {
    if (lr_get(&t[0].tignored, k) == 1 || e == LR_NONE) {
        return 1
    }
    var d: slice<u64> = vec_slice(u64, &t[0].sets)
    return (d[3 * e + (k >> 6)] & (1 << (k & 63))) != 0
}

fn lr_absorbed(t: ptr<LR>, e: u64, k: u64) -> bool {
    var from: u64 = lr_get(&t[0].tabs, k)
    var n: u64 = lr_get(&t[0].tnabs, k)
    for (var j: u64 = 0; j < n; j += 1) {
        if (lr_present(t, e, lr_get(&t[0].absorbs, from + j))) {
            return 1
        }
    }
    return 0
}

fn lr_text_is(t: ptr<LR>, k: u64, src: slice<u8>, a: u64, b: u64) -> bool {
    var n: u64 = lr_get(&t[0].tlen, k)
    if (b - a != n) {
        return 0
    }
    var at: u64 = lr_get(&t[0].tat, k)
    var names: slice<u8> = vec_slice(u8, &t[0].names)
    for (var j: u64 = 0; j < n; j += 1) {
        if (names[at + j] != src[a + j]) {
            return 0
        }
    }
    return 1
}

// le lexème à pos dans l'ensemble e : son terminal (LR_NONE si aucun), sa fin dans fin[0]
fn lr_lex(t: ptr<LR>, h: ptr<Heap>, e: u64, src: slice<u8>, pos: u64, fin: ptr<u64>) -> u64 {
    var nt: u64 = t[0].tkind.len
    for (var k: u64 = 0; k < nt; k += 1) {
        if (!lr_present(t, e, k)) {
            continue
        }
        var stop: u64 = LR_NONE
        if (lr_get(&t[0].tkind, k) == 0) {
            if (lr_absorbed(t, e, k)) {
                continue
            }
            var n: u64 = lr_get(&t[0].tlen, k)
            if (pos + n <= src.len && lr_text_is(t, k, src, pos, pos + n)) {
                stop = pos + n
            }
        } else {
            stop = lx_run(t, h, lr_get(&t[0].tprog, k), src, pos)
        }
        if (stop == LR_NONE || stop == pos) {
            continue
        }
        fin[0] = stop
        if (lr_get(&t[0].tkind, k) == 1) {       // UnlessCallback : un mot-clé lu par NAME
            for (var j: u64 = 0; j < nt; j += 1) {
                if (lr_get(&t[0].tkind, j) == 0 && lr_present(t, e, j) && lr_reads(t, j, k) && lr_text_is(t, j, src, pos, stop)) {
                    return j
                }
            }
        }
        return k
    }
    return LR_NONE
}

// la regex k lit-elle la chaîne j en entier ?
fn lr_reads(t: ptr<LR>, j: u64, k: u64) -> bool {
    var from: u64 = lr_get(&t[0].tabs, j)
    var n: u64 = lr_get(&t[0].tnabs, j)
    for (var i: u64 = 0; i < n; i += 1) {
        if (lr_get(&t[0].absorbs, from + i) == k) {
            return 1
        }
    }
    return 0
}

// --- l'automate --------------------------------------------------------------------------------

fn lr_top(t: ptr<LR>) -> u64 {
    var st: slice<u64> = vec_slice(u64, &t[0].stack)
    return st[st.len - 1]
}

fn lr_find(t: ptr<LR>, from: u64, n: u64, sym: u64) -> u64 {
    var pr: slice<u64> = vec_slice(u64, &t[0].pairs)
    for (var j: u64 = 0; j < n; j += 1) {
        if (pr[2 * (from + j)] == sym) {
            return pr[2 * (from + j) + 1]
        }
    }
    return LR_NONE
}

// le symbole donné à l'automate : 1 s'il est pris (décalé, ou $END qui accepte), 0 sur une erreur
fn lr_feed(t: ptr<LR>, h: ptr<Heap>, sym: u64) -> bool {
    while (1) {
        var s: u64 = lr_top(t)
        var go: u64 = lr_find(t, lr_get(&t[0].sshift, s), lr_get(&t[0].snshift, s), sym)
        if (go != LR_NONE) {
            lr_push(&t[0].stack, h, go)
            return 1
        }
        var rule: u64 = lr_find(t, lr_get(&t[0].sother, s), lr_get(&t[0].snother, s), sym)
        if (rule == LR_NONE) {
            rule = lr_get(&t[0].sdef, s)
        }
        if (rule == LR_NONE) {
            return 0
        }
        vec_truncate(u64, &t[0].stack, t[0].stack.len - lr_get(&t[0].rlen, rule))
        var under: u64 = lr_top(t)
        var lhs: u64 = lr_get(&t[0].rlhs, rule)
        lr_push(&t[0].stack, h, lr_find(t, lr_get(&t[0].sshift, under), lr_get(&t[0].snshift, under), lhs))
        if (sym == LR_END_SYMBOL && lr_top(t) == LR_ACCEPT) {
            return 1
        }
    }
    return 0
}

fn lr_stop_at(out: ptr<LrStop>, at: u64, line: u64, column: u64, tok_end: u64) {
    out[0].found = 1
    out[0].at = at
    out[0].line = line
    out[0].column = column
    out[0].tok_end = tok_end
}

// lark sur src (le texte tel que lark le lit : après parser._unsafe_lines, "\n" ajouté à la fin)
fn lr_stop(t: ptr<LR>, h: ptr<Heap>, src: slice<u8>, out: ptr<LrStop>) {
    lr_load(t, h)
    vec_truncate(u64, &t[0].stack, 0)
    lr_push(&t[0].stack, h, LR_START)
    out[0].found = 0
    var pos: u64 = 0
    var line: u64 = 1
    var column: u64 = 1
    var last_at: u64 = 0                       // le dernier lexème : $END prend sa place
    var last_line: u64 = 1
    var last_column: u64 = 1
    var last_end: u64 = 0
    while (pos < src.len) {
        var fin: u64 = 0
        var cur: u64 = lr_get(&t[0].sset, lr_top(t))
        var k: u64 = lr_lex(t, h, cur, src, pos, &fin)
        if (k == LR_NONE) {
            k = lr_lex(t, h, LR_NONE, src, pos, &fin)
            if (k == LR_NONE) {
                fin = LR_NONE
            }
            lr_stop_at(out, pos, line, column, fin)
            return
        }
        var at: u64 = pos
        var at_line: u64 = line
        var at_column: u64 = column
        while (pos < fin) {                    // la colonne en caractères (UTF-8)
            if (src[pos] == '\n') {
                line += 1
                column = 1
            } else if ((src[pos] & 0xC0) != 0x80) {
                column += 1
            }
            pos += 1
        }
        if (lr_get(&t[0].tignored, k) == 1) {
            continue
        }
        if (!lr_feed(t, h, k)) {
            lr_stop_at(out, at, at_line, at_column, fin)
            return
        }
        last_at = at
        last_line = at_line
        last_column = at_column
        last_end = at
    }
    if (!lr_feed(t, h, LR_END_SYMBOL)) {
        lr_stop_at(out, last_at, last_line, last_column, last_end)
    }
}
