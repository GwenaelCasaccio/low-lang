// bootstrap/astdump.cl : l'arbre de cpu-lang en texte, comme src/cpu_lang/astdump.py (#250, #261).
//
// Une bibliothèque : parse.cl écrit avec elle l'arbre du parseur (`cpu-lang ast`), ir.cl celui que
// l'abaissement reçoit (`ir.cl --front`, `cpu-lang ir --front`) et le corps d'une portée après
// chaque passe de @opt (applied=). Chaque nœud : (Classe champ champ ... nom=valeur).

import std.alloc
import std.array
import std.io
import parser

// --- le texte de l'arbre (src/cpu_lang/astdump.py) ---------------------------------------------

// les @expect d'une boucle, puis les contrats des @branch de son corps (hors boucles internes)
fn ad_loop_expects(p: ptr<P>, w: ptr<Writer>, id: u64, body: u64) {
    write_byte(w, '[')
    var first: u64 = 1
    for (var k: u64 = expects_of(p, id); k != NIL; k = get(p, k, 7)) {
        if (first == 0) {
            space(w)
        }
        first = 0
        dump(p, w, k)
    }
    branch_expects(p, w, body, &first)
    write_byte(w, ']')
}

fn branch_expects(p: ptr<P>, w: ptr<Writer>, body: u64, first: ptr<u64>) {
    for (var st: u64 = body; st != NIL; st = get(p, st, 7)) {
        var kd: u64 = get(p, st, 0)
        if (kd == N_IF) {
            for (var k: u64 = expects_of(p, st); k != NIL; k = get(p, k, 7)) {
                if (first[0] == 0) {
                    space(w)
                }
                first[0] = 0
                dump(p, w, k)
            }
            branch_expects(p, w, get(p, st, 5), first)
            branch_expects(p, w, get(p, st, 6), first)
        }
        if (kd == N_MATCH) {
            for (var arm: u64 = get(p, st, 5); arm != NIL; arm = get(p, arm, 7)) {
                branch_expects(p, w, get(p, arm, 5), first)
            }
        }
    }
}

// budget=[(Limit nom op valeur relative ligne) ...] : les limites de @opt_budget, s'il y en a
fn budget_items(p: ptr<P>, w: ptr<Writer>, lims: u64) {
    if (lims == NIL) {
        return
    }
    write_str(w, "budget=[")
    for (var k: u64 = lims; k != NIL; k = get(p, k, 7)) {
        if (k != lims) {
            space(w)
        }
        open(w, "Limit ")
        text(p, w, get(p, k, 2))
        space(w)
        text(p, w, get(p, k, 3))
        space(w)
        write_str(w, text_of(p, get(p, k, 6)))
        space(w)
        write_u64(w, get(p, k, 5))
        space(w)
        write_u64(w, get(p, k, 1))
        write_byte(w, ')')
    }
    write_str(w, "]\n")
}

// un champ du Module après les éléments principaux : nom=[...], s'il n'est pas vide
fn tail_items(p: ptr<P>, w: ptr<Writer>, v: ptr<Vec<u64>>, head: slice<u8>) {
    var xs: slice<u64> = vec_slice(u64, v)
    if (xs.len == 0) {
        return
    }
    write_str(w, head)
    for (var j: u64 = 0; j < xs.len; j += 1) {
        if (j > 0) {
            space(w)
        }
        dump(p, w, xs[j])
    }
    write_str(w, "]\n")
}

// [["unroll" 4] ["tail" "none"]] : des N_PAIR (nom, N_IMM ou N_NAME)
fn write_options(p: ptr<P>, w: ptr<Writer>, o: u64) {
    write_byte(w, '[')
    for (var k: u64 = o; k != NIL; k = get(p, k, 7)) {
        if (k != o) {
            space(w)
        }
        write_byte(w, '[')
        text(p, w, get(p, k, 2))
        space(w)
        var v: u64 = get(p, k, 3)
        if (get(p, v, 0) == N_IMM) {
            write_u64(w, get(p, v, 2))
        } else {
            text(p, w, get(p, v, 2))
        }
        write_byte(w, ']')
    }
    write_byte(w, ']')
}

// un entier comme Python l'écrit : sans borne, négatif seulement s'il est écrit -n
fn write_int(w: ptr<Writer>, v: u64, negative: u64) {
    if (negative != 0) {
        write_byte(w, '-')
        write_u64(w, 0 - v)
    } else {
        write_u64(w, v)
    }
}

fn quoted(w: ptr<Writer>, s: slice<u8>) {
    write_byte(w, '"')
    for (var j: u64 = 0; j < s.len; j += 1) {
        var c: u8 = s[j]
        if (c == '\\' || c == '"') {
            write_byte(w, '\\')
            write_byte(w, c)
        } else {
            if (c == '\n') {
                write_str(w, "\\n")
            } else {
                write_byte(w, c)
            }
        }
    }
    write_byte(w, '"')
}

fn text(p: ptr<P>, w: ptr<Writer>, r: u64) {
    quoted(w, text_of(p, r))
}

fn list(p: ptr<P>, w: ptr<Writer>, head: u64) {
    write_byte(w, '[')
    var k: u64 = head
    while (k != NIL) {
        dump(p, w, k)
        k = get(p, k, 7)
        if (k != NIL) {
            write_byte(w, ' ')
        }
    }
    write_byte(w, ']')
}

fn maybe(p: ptr<P>, w: ptr<Writer>, id: u64) {
    if (id == NIL) {
        write_str(w, "nil")
    } else {
        dump(p, w, id)
    }
}

fn open(w: ptr<Writer>, name: slice<u8>) {
    write_byte(w, '(')
    write_str(w, name)
}

fn space(w: ptr<Writer>) {
    write_byte(w, ' ')
}

// un nœud d'un genre que dump ne sait pas écrire (ceux qu'ir.cl ajoute à l'arbre) : son genre,
// gardé ici ; ir.cl --front refuse alors plutôt qu'écrire un autre arbre (#261)
global AD_UNKNOWN: u64 = 0

// ir.cl --front : le module et le fichier de la fonction que dump écrit (NONE : celles du fichier,
// et toujours pour parse.cl, dont l'arbre n'a pas d'imports)
global AD_MODULE: u64 = 0xFFFFFFFFFFFFFFFF     // NONE
global AD_SOURCE: u64 = 0xFFFFFFFFFFFFFFFF     // NONE
global AD_INSTANCES: u64 = 0                    // instance= des structs : (N_PAIR a nom, b texte) ; NIL : aucune
global AD_NICHES: u64 = 0                      // niche= des unions : (N_PAIR ligne valeur, a nom, b variante vide)
global AD_FINST: u64 = 0xFFFFFFFFFFFFFFFF      // instance= de la fonction (generics) ; NONE : aucune
global AD_FOLDED: u64 = 0                      // 1 : la taille [T; N] de la globale déjà comptée (comptime._sized)
global AD_SAFETY: u64 = 0xFFFFFFFFFFFFFFFF     // ir.cl : @safety(ptr) du fichier de la fonction ; NONE : p.safety
global AD_VIAS: u64 = 0                        // ir.cl : les appels indirects (N_PAIR a nom neuf, b type, c suivante)
global AD_MISSING: u64 = 0                     // ir.cl : Match.missing (N_PAIR a match, b noms, c suivante)
global AD_RAW: u64 = 0                          // f.raw (N_PAIR ligne, a texte, b admise) ; NIL : aucune

fn ad_known(kd: u64) -> u64 {
    if (kd == N_ADDROF || kd == N_ARM || kd == N_ASSERT || kd == N_ASSIGN || kd == N_ATOMIC || kd == N_AWAIT || kd == N_BIND) {
        return 1
    }
    if (kd == N_BINOP || kd == N_BOOLOP || kd == N_BREAK || kd == N_BUILTIN || kd == N_CALLSTMT || kd == N_CFOR) {
        return 1
    }
    if (kd == N_CHAINED || kd == N_CLET || kd == N_CLOSURE || kd == N_COND || kd == N_CONTINUE || kd == N_CONVERT) {
        return 1
    }
    if (kd == N_DEFER || kd == N_DIST || kd == N_ENUM || kd == N_EXPECT || kd == N_FLOAT || kd == N_FNCALL) {
        return 1
    }
    if (kd == N_FOR || kd == N_FOREACH || kd == N_FUNCTION || kd == N_GENFOR || kd == N_GLOBAL || kd == N_GOTO) {
        return 1
    }
    if (kd == N_IF || kd == N_IFACE || kd == N_IMM || kd == N_IMPL || kd == N_IMPORT || kd == N_INDEX) {
        return 1
    }
    if (kd == N_INSTR || kd == N_ITER || kd == N_LABEL || kd == N_LOOP || kd == N_MASKED || kd == N_MATCH) {
        return 1
    }
    if (kd == N_MEM || kd == N_METHOD || kd == N_MODE || kd == N_MTERM || kd == N_NAME || kd == N_NOT) {
        return 1
    }
    if (kd == N_OPTMODE || kd == N_OPTPASS || kd == N_PARALLEL || kd == N_PARAM || kd == N_PROFILE || kd == N_RANGE) {
        return 1
    }
    if (kd == N_RED || kd == N_REF || kd == N_RETURN || kd == N_SCHED || kd == N_SCOPE || kd == N_SPAWN) {
        return 1
    }
    if (kd == N_SSTACK || kd == N_STR || kd == N_STRUCT || kd == N_TEST || kd == N_TRY || kd == N_VALUES) {
        return 1
    }
    if (kd == N_VARDECL || kd == N_WHILE || kd == N_YIELD) {
        return 1
    }
    return 0
}

fn dump(p: ptr<P>, w: ptr<Writer>, id: u64) {
    var kd: u64 = get(p, id, 0)
    if (ad_known(kd) == 0 && AD_UNKNOWN == 0) {
        AD_UNKNOWN = kd
    }
    var ln: u64 = get(p, id, 1)
    var a: u64 = get(p, id, 2)
    var b: u64 = get(p, id, 3)
    var c: u64 = get(p, id, 4)
    var d: u64 = get(p, id, 5)
    var e: u64 = get(p, id, 6)
    if (kd == N_NAME) {
        open(w, "Name ")
        text(p, w, a)
    }
    if (kd == N_IMM) {
        open(w, "Imm ")
        write_int(w, a, b)
    }
    if (kd == N_STR) {
        open(w, "StrLit ")
        text(p, w, a)
    }
    if (kd == N_ADDROF) {                      // ir.cl : l'adresse d'un symbole (comptime, les chaînes)
        open(w, "AddrOf ")
        text(p, w, a)
        if (b == 0x544C53) {                   // TLS_ADDR (ir.cl) : tls var, la copie du thread
            write_str(w, " 1")
        }
    }
    if (kd == N_BINOP) {
        open(w, "BinOp ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
        space(w)
        dump(p, w, d)
    }
    if (kd == N_FNCALL) {
        open(w, "FnCall ")
        text(p, w, a)
        space(w)
        list(p, w, c)
        var fnamed: u64 = 0
        var via: u64 = NONE                    // ir.cl : h(x), h une variable fn(...) (fnptrs, l.vias)
        for (var q: u64 = AD_VIAS; q != NIL && via == NONE; q = get(p, q, 4)) {
            if (get(p, q, 2) == a) {
                via = get(p, q, 3)
            }
        }
        if (field(w, &fnamed, via, NONE, "via")) {
            text(p, w, via)
        }
        if (field(w, &fnamed, b, 0, "mode")) {
            text(p, w, b)
        }
    }
    if (kd == N_CONVERT) {
        open(w, "Convert ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
    }
    if (kd == N_REF) {
        open(w, "Ref ")
        dump(p, w, c)
    }
    if (kd == N_INDEX) {
        open(w, "Index ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
        if (b != NONE) {
            space(w)
            text(p, w, b)
        }
    }
    if (kd == N_CHAINED) {
        open(w, "Chained ")
        dump(p, w, c)
        space(w)
        dump(p, w, d)
        if (a != NONE) {
            space(w)
            text(p, w, a)
        }
    }
    if (kd == N_RANGE) {
        open(w, "Range ")
        text(p, w, a)
        space(w)
        maybe(p, w, c)
        space(w)
        maybe(p, w, d)
    }
    if (kd == N_VALUES) {
        open(w, "Values ")
        list(p, w, c)
    }
    if (kd == N_COND) {
        open(w, "Cond ")
        dump(p, w, c)
        space(w)
        text(p, w, a)
        space(w)
        dump(p, w, d)
        space(w)
        write_u64(w, ln)
        if (e != 0) {
            write_str(w, " 1")
        }
    }
    if (kd == N_BOOLOP) {
        open(w, "BoolOp ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
        space(w)
        dump(p, w, d)
    }
    if (kd == N_NOT) {
        open(w, "Not ")
        dump(p, w, c)
    }
    if (kd == N_VARDECL) {
        open(w, "VarDecl ")
        text(p, w, a)
        space(w)
        text(p, w, b)
        space(w)
        write_u64(w, ln)
        var vpin: u64 = more_of(p, id)         // var q: u64 in rdx (#971)
        if (vpin == NIL) {
            vpin = NONE
        }
        var vnamed: u64 = 0
        if (field(w, &vnamed, vpin, NONE, "pin")) {
            text(p, w, vpin)
        }
        if (field(w, &vnamed, c, NIL, "init")) {
            dump(p, w, c)
        }
        if (e == 1) {                          // var it: Item devenu [Item; 1] (structvars, ir.cl seulement)
            write_str(w, " by_value=1")
        }
        var vwhere: u64 = extra_of(p, id)      // var k: { k <= n } : ses comparaisons
        if (vwhere != NIL) {
            write_str(w, " where=")
            list(p, w, vwhere)
        }
    }
    if (kd == N_ASSIGN) {
        open(w, "Assign ")
        dump(p, w, c)
        space(w)
        text(p, w, a)
        space(w)
        dump(p, w, d)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_IF) {
        open(w, "If ")
        dump(p, w, c)
        space(w)
        list(p, w, d)
        space(w)
        list(p, w, e)
        space(w)
        if (a == NIL) {
            write_str(w, "nil")
        } else {
            dump(p, w, a)
        }
        space(w)
        write_u64(w, ln)
        var inamed: u64 = 0
        var ix: u64 = expects_of(p, id)
        var refusal: u64 = NIL
        if (ix != NIL && get(p, ix, 0) == N_STR) {  // comptime assert : son message, pas des contrats
            refusal = ix
            ix = NIL
        }
        if (field(w, &inamed, ix, NIL, "expects")) {
            list(p, w, ix)
        }
        if (field(w, &inamed, b & 1, 0, "cold")) {
            write_byte(w, '1')
        }
        if (field(w, &inamed, b & 2, 0, "comptime")) {
            write_byte(w, '1')
        }
        if (field(w, &inamed, refusal, NIL, "refusal")) {
            quoted(w, text_of(p, get(p, refusal, 2)))
        }
        if (field(w, &inamed, b & 4, 0, "block")) {
            write_byte(w, '1')
        }
    }
    if (kd == N_FLOAT) {
        open(w, "FloatLit ")
        text(p, w, a)
    }
    if (kd == N_CLET) {
        open(w, "ComptimeLet ")
        text(p, w, a)
        space(w)
        var ckd: u64 = get(p, c, 0)
        if (ckd == N_IMM) {
            write_int(w, get(p, c, 2), get(p, c, 3))
        } else if (ckd == N_NAME && d == NONE) {
            text(p, w, get(p, c, 2))
        } else {
            dump(p, w, c)
        }
        space(w)
        write_u64(w, ln)
        if (d != NONE) {
            space(w)
            text(p, w, d)
        }
    }
    if (kd == N_RED) {
        open(w, "Reduction ")
        text(p, w, a)
        space(w)
        text(p, w, b)
        space(w)
        dump(p, w, c)
        space(w)
        dump(p, w, d)
        write_str(w, " [")
        for (var o: u64 = get(p, e, 2); o != NIL; o = get(p, o, 7)) {
            if (o != get(p, e, 2)) {
                space(w)
            }
            write_byte(w, '[')
            text(p, w, get(p, o, 2))
            space(w)
            var ov: u64 = get(p, o, 3)
            if (get(p, ov, 0) == N_IMM) {
                write_u64(w, get(p, ov, 2))
            } else {
                text(p, w, get(p, ov, 2))
            }
            write_byte(w, ']')
        }
        write_str(w, "] ")
        dump(p, w, get(p, e, 3))
        space(w)
        write_u64(w, ln)
        var rnamed: u64 = 0
        var rx: u64 = expects_of(p, id)
        if (field(w, &rnamed, rx, NIL, "expects")) {
            list(p, w, rx)
        }
        var rk: slice<u8> = text_of(p, get(p, e, 4))
        var plain: u64 = 0
        if (word_is(rk, "sum")) {
            plain = 1
        }
        if (field(w, &rnamed, plain, 1, "kind")) {
            text(p, w, get(p, e, 4))
        }
        if (field(w, &rnamed, get(p, e, 5), NIL, "source")) {
            dump(p, w, get(p, e, 5))
        }
    }
    if (kd == N_CFOR) {
        open(w, "ComptimeFor ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
        space(w)
        dump(p, w, d)
        space(w)
        list(p, w, e)
        space(w)
        write_u64(w, ln)
        if (b != NIL) {
            space(w)
            dump(p, w, b)
        }
        var cof: u64 = extra_of(p, id)
        if (cof != NIL) {
            write_str(w, " of=")
            text(p, w, cof)
        }
    }
    if (kd == N_TRY) {
        open(w, "Try ")
        dump(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_OPTPASS) {                     // args et limits laissés vides : omis, puis nommés
        open(w, "OptPass ")
        text(p, w, a)
        if (c != NIL) {
            space(w)
            list(p, w, c)
        }
        if (d != NIL) {
            space(w)
            if (c == NIL) {
                write_str(w, "limits=")
            }
            write_byte(w, '[')
            for (var lk: u64 = d; lk != NIL; lk = get(p, lk, 7)) {
                write_byte(w, '[')
                text(p, w, get(p, lk, 2))
                space(w)
                text(p, w, get(p, lk, 3))
                space(w)
                write_u64(w, get(p, lk, 4))
                write_byte(w, ']')
                if (get(p, lk, 7) != NIL) {
                    space(w)
                }
            }
            write_byte(w, ']')
        }
        if (b != NIL && b != 0) {              // require(...) : ses contrats, des Expect
            space(w)
            if (c == NIL || d == NIL) {
                write_str(w, "contracts=")
            }
            list(p, w, b)
        }
    }
    if (kd == N_OPTMODE) {
        open(w, "OptMode ")
        list(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_SSTACK) {
        open(w, "SStack ")
        list(p, w, c)
        space(w)
        write_u64(w, ln)
        space(w)
        write_u64(w, d)
    }
    if (kd == N_MASKED) {
        open(w, "Masked ")
        dump(p, w, c)
        space(w)
        text(p, w, a)
    }
    if (kd == N_BIND) {
        open(w, "Bind ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_SCHED) {
        open(w, "Schedule ")
        text(p, w, a)
        space(w)
        text(p, w, b)
        write_str(w, " [")
        for (var sa: u64 = c; sa != NIL; sa = get(p, sa, 7)) {
            if (sa != c) {
                space(w)
            }
            write_byte(w, '[')
            text(p, w, get(p, sa, 2))
            space(w)
            var sv: u64 = get(p, sa, 3)
            if (get(p, sv, 0) == N_IMM) {
                write_u64(w, get(p, sv, 2))
            } else {
                text(p, w, get(p, sv, 2))
            }
            write_byte(w, ']')
        }
        write_str(w, "] ")
        list(p, w, expects_of(p, id))
        space(w)
        write_u64(w, ln)
        if (d != NIL) {
            space(w)
            names(p, w, d)
        }
    }
    if (kd == N_AWAIT) {
        open(w, "Await ")
        if (c == NIL) {
            write_str(w, "nil")
        } else {
            dump(p, w, c)
        }
        space(w)
        if (d == NIL) {
            write_str(w, "nil")
        } else {
            dump(p, w, d)
        }
        space(w)
        if (a == NONE) {
            write_str(w, "nil")
        } else {
            text(p, w, a)
        }
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_GOTO) {
        open(w, "Goto ")
        dump(p, w, c)
        space(w)
        names(p, w, d)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_GENFOR) {
        open(w, "GenFor ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
        space(w)
        list(p, w, d)
        space(w)
        ad_loop_expects(p, w, id, d)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_YIELD) {
        open(w, "Yield ")
        dump(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_CLOSURE) {
        open(w, "Closure ")
        names(p, w, c)
        space(w)
        dump(p, w, d)
        space(w)
        write_u64(w, ln)
        if (e != NIL) {
            space(w)
            names(p, w, e)
        }
    }
    if (kd == N_INSTR) {
        open(w, "Instr ")
        text(p, w, a)
        space(w)
        list(p, w, c)
        space(w)
        write_u64(w, ln)
        if (b != 0) {                          // inline call f : son mode
            write_str(w, " mode=")
            text(p, w, b)
        }
    }
    if (kd == N_LABEL) {
        open(w, "Label ")
        text(p, w, a)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_MEM) {
        open(w, "Mem ")
        list(p, w, c)
        if (a != NONE) {
            space(w)
            text(p, w, a)
        }
    }
    if (kd == N_MTERM) {
        open(w, "MemTerm ")
        if (a == NONE) {
            write_str(w, "nil")
        } else {
            text(p, w, a)
        }
        var mnamed: u64 = 0
        if (field(w, &mnamed, b, 1, "scale")) {
            write_u64(w, b)
        }
        if (field(w, &mnamed, c, 0, "disp")) {
            write_int(w, c, d)
        }
    }
    if (kd == N_IFACE) {
        open(w, "Interface ")
        text(p, w, a)
        space(w)
        list(p, w, c)
        space(w)
        write_u64(w, ln)
        if (d != NIL) {
            space(w)
            names(p, w, d)
        }
    }
    if (kd == N_METHOD) {
        open(w, "Method ")
        text(p, w, a)
        space(w)
        list(p, w, c)
        space(w)
        if (d == NONE) {
            write_str(w, "nil")
        } else {
            text(p, w, d)
        }
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_IMPL) {
        open(w, "Impl ")
        text(p, w, a)
        space(w)
        text(p, w, b)
        space(w)
        list(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_PROFILE) {
        open(w, "BranchProfile")
        var pnamed: u64 = 0
        if (a != NONE) {
            space(w)
            text(p, w, a)
        } else {
            pnamed = 1
        }
        if (field(w, &pnamed, b, NONE, "pattern")) {
            quoted(w, text_of(p, b))
        }
        pnamed = 1                             // expects : vides
        if (field(w, &pnamed, c, 0, "bounds")) {
            write_byte(w, '1')
        }
    }
    if (kd == N_WHILE) {
        open(w, "While ")
        dump(p, w, c)
        space(w)
        list(p, w, d)
        space(w)
        ad_loop_expects(p, w, id, d)
        space(w)
        write_u64(w, ln)
        if (a == 1) {                          // @vectorize, puis unroll (threaded : faux)
            write_str(w, " 1")
            if (b != 1) {
                write_str(w, " unroll=")
                write_u64(w, b)
            }
        }
        if (a == 2) {
            write_str(w, " threaded=1")
        }
    }
    if (kd == N_FOR) {
        open(w, "For ")
        dump(p, w, a)
        space(w)
        dump(p, w, c)
        space(w)
        dump(p, w, d)
        space(w)
        list(p, w, e)
        space(w)
        ad_loop_expects(p, w, id, e)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_RETURN) {
        open(w, "Return ")
        maybe(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_CALLSTMT) {
        open(w, "CallStmt ")
        dump(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_BREAK) {
        open(w, "Break ")
        write_u64(w, ln)
    }
    if (kd == N_CONTINUE) {
        open(w, "Continue ")
        write_u64(w, ln)
    }
    if (kd == N_PARAM) {
        open(w, "Param ")
        text(p, w, a)
        space(w)
        text(p, w, b)
        space(w)
        write_u64(w, ln)
        var pmore: u64 = more_of(p, id)        // pin, align, copy (#971)
        var ppin: u64 = NONE
        var palign: u64 = NONE
        var pcopy: u64 = 0
        if (pmore != NIL) {
            ppin = get(p, pmore, 2)
            palign = get(p, pmore, 3)
            pcopy = get(p, pmore, 4)
        }
        var pnamed: u64 = 0                    // un champ à sa valeur par défaut est sauté, les suivants nommés
        if (field(w, &pnamed, ppin, NONE, "pin")) {
            text(p, w, ppin)
        }
        if (field(w, &pnamed, palign, NONE, "align")) {
            write_u64(w, palign)
        }
        var pnoalias: u64 = 0
        if (c == 2) {
            pnoalias = 1
        }
        if (field(w, &pnamed, pnoalias, 0, "noalias")) {
            write_byte(w, '1')
        }
        if (field(w, &pnamed, pcopy, 0, "copy")) {
            write_byte(w, '1')
        }
        pnamed = 1                             // check, layout : pas lus (refusés)
        var pgeneric: u64 = 0
        if (c == 1) {
            pgeneric = 1
        }
        if (field(w, &pnamed, pgeneric, 0, "generic")) {
            write_byte(w, '1')
        }
        if (field(w, &pnamed, d, 0, "mut")) {
            write_byte(w, '1')
        }
        var plen: u64 = extra_of(p, id)
        if (field(w, &pnamed, plen, NIL, "length")) {
            text(p, w, plen)
        }
        if (field(w, &pnamed, e, NIL, "where")) {
            list(p, w, e)
        }
    }
    if (kd == N_FUNCTION) {
        open(w, "Function ")
        text(p, w, a)
        space(w)
        list(p, w, c)
        space(w)
        list(p, w, d)
        space(w)
        write_u64(w, ln)
        var more: u64 = get(p, e, 6)
        var flags: u64 = get(p, e, 5)
        var named: u64 = 0                     // un champ à sa valeur par défaut est sauté, les suivants nommés
        if (field(w, &named, get(p, e, 2), NIL, "data")) {
            pairs(p, w, get(p, e, 2), 1)
        }
        if (field(w, &named, get(p, e, 3), NIL, "contents")) {
            laws(p, w, get(p, e, 3))
        }
        if (field(w, &named, b, NONE, "ret")) {
            text(p, w, b)
        }
        if (field(w, &named, flags & F_EXTERN, 0, "extern")) {
            write_byte(w, '1')
        }
        if (field(w, &named, flags & F_VARIADIC, 0, "variadic")) {
            write_byte(w, '1')
        }
        if (field(w, &named, AD_MODULE, NONE, "module")) {   // ir.cl : une fonction importée
            text(p, w, AD_MODULE)
        }
        if (field(w, &named, AD_SOURCE, NONE, "source")) {
            text(p, w, AD_SOURCE)
        }
        if (field(w, &named, expects_of(p, e), NIL, "expects")) {
            list(p, w, expects_of(p, e))
        }
        if (field(w, &named, get(p, e, 4), NIL, "hot")) {
            names(p, w, get(p, e, 4))
        }
        var only: u64 = only_of(p, e)
        if (field(w, &named, only, NIL, "only")) {
            names(p, w, only)
        }
        var scaled: u64 = get(p, more, 5)
        if (field(w, &named, scaled, NIL, "scaled")) {
            write_byte(w, '[')
            text(p, w, get(p, scaled, 2))
            space(w)
            ints(p, w, get(p, scaled, 3))
            write_byte(w, ']')
        }
        if (field(w, &named, flags & F_INLINE, 0, "inline")) {
            write_byte(w, '1')
        }
        if (field(w, &named, get(p, more, 2), NONE, "align_loops")) {
            write_u64(w, get(p, more, 2))
        }
        if (field(w, &named, get(p, more, 3), NONE, "same_as")) {
            text(p, w, get(p, more, 3))
        }
        var rr: u64 = extra_of(p, more)        // -> r: { ... } : ret_where, ret_name
        if (field(w, &named, rr, NIL, "ret_where")) {
            list(p, w, get(p, rr, 3))
            write_str(w, " ret_name=")
            text(p, w, get(p, rr, 2))
        }
        if (field(w, &named, AD_FINST, NONE, "instance")) {
            text(p, w, AD_FINST)
        }
        if (field(w, &named, flags & F_GEN, 0, "generator")) {
            write_byte(w, '1')
        }
        if (field(w, &named, flags & F_ASYNC, 0, "asynchronous")) {
            write_byte(w, '1')
        }
        if (field(w, &named, flags & F_COMPTIME, 0, "comptime")) {
            write_byte(w, '1')
        }
        if (field(w, &named, flags & F_ENTRY, 0, "entry")) {
            write_byte(w, '1')
        }
        if (field(w, &named, flags & F_UNSAFE, 0, "unsafe")) {
            write_byte(w, '1')
        }
        if (field(w, &named, get(p, more, 4), NONE, "trusted")) {
            text(p, w, get(p, more, 4))
        }
        if (field(w, &named, get(p, more, 6), NIL, "unsafe_blocks")) {
            pairs(p, w, get(p, more, 6), 0)
        }
        if (field(w, &named, AD_RAW, NIL, "raw")) {
            write_byte(w, '[')
            var r: u64 = AD_RAW
            while (r != NIL) {
                write_byte(w, '[')
                write_u64(w, get(p, r, 1))
                space(w)
                text(p, w, get(p, r, 2))
                space(w)
                write_u64(w, get(p, r, 3))
                write_byte(w, ']')
                r = get(p, r, 7)
                if (r != NIL) {
                    space(w)
                }
            }
            write_byte(w, ']')
        }
        var safe: u64 = p[0].safety
        if (AD_SAFETY != NONE) {
            safe = AD_SAFETY
        }
        if ((flags & F_EXTERN) != 0) {         // extern : jamais sous @safety
            safe = 0
        }
        if (field(w, &named, safe, 0, "safety")) {
            write_byte(w, '1')
        }
    }
    if (kd == N_ATOMIC) {
        open(w, "Atomic ")
        text(p, w, a)
        space(w)
        list(p, w, c)
        var o: slice<u8> = text_of(p, b)
        var anamed: u64 = 0
        var strong: u64 = 0
        if (word_is(o, "seq_cst")) {
            strong = 1
        }
        if (field(w, &anamed, strong, 1, "order")) {
            text(p, w, b)
        }
        if (field(w, &anamed, d, 0, "role")) {
            text(p, w, d)
        }
    }
    if (kd == N_BUILTIN) {
        open(w, "Call ")
        text(p, w, a)
        space(w)
        dump(p, w, c)
    }
    if (kd == N_SCOPE) {
        open(w, "Scope ")
        list(p, w, c)
        space(w)
        write_u64(w, ln)
        space(w)
        write_u64(w, d)
        var sx: u64 = expects_of(p, id)
        if (sx != NIL) {
            space(w)
            list(p, w, sx)
        }
    }
    if (kd == N_SPAWN) {
        open(w, "Spawn ")
        dump(p, w, c)
        space(w)
        laws(p, w, d)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_PARALLEL) {
        open(w, "Parallel ")
        laws(p, w, c)
        space(w)
        dump(p, w, d)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_EXPECT) {
        open(w, "Expect ")
        text(p, w, a)
        space(w)
        if (b == NONE) {
            write_str(w, "\"\"")
        } else {
            text(p, w, b)
        }
        space(w)
        text(p, w, c)
        space(w)
        write_u64(w, ln)
        var named: u64 = 0
        if (field(w, &named, d, NONE, "word")) {
            text(p, w, d)
        }
        if (field(w, &named, get(p, e, 2), NONE, "uarch")) {
            text(p, w, get(p, e, 2))
        }
        if (field(w, &named, get(p, e, 3), NONE, "arg")) {
            text(p, w, get(p, e, 3))
        }
        if (field(w, &named, get(p, e, 5), 0, "at")) {
            write_u64(w, get(p, e, 5))
        }
        if (field(w, &named, get(p, e, 4), NONE, "per")) {
            text(p, w, get(p, e, 4))
        }
    }
    if (kd == N_MODE) {
        write_byte(w, '(')
        write_str(w, text_of(p, a))
        space(w)
        text(p, w, b)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_DIST) {
        open(w, "Distribution ")
        text(p, w, a)
        space(w)
        ints(p, w, c)
        if (b != NONE) {
            space(w)
            text(p, w, b)
        }
    }
    if (kd == N_LOOP) {
        open(w, "Loop ")
        list(p, w, d)
        space(w)
        dump(p, w, c)
        space(w)
        ad_loop_expects(p, w, id, d)
        space(w)
        write_u64(w, ln)
        var lnamed: u64 = 0
        var role: u64 = a
        if (role != 0) {
            var rt: slice<u8> = text_of(p, role)
            if (rt.len == 0) {
                role = 0
            }
        }
        if (field(w, &lnamed, role, 0, "role")) {
            text(p, w, a)
        }
        if (field(w, &lnamed, b >> 8, 0, "elements")) {   // ir.cl : les éléments par tour (sum)
            write_u64(w, b >> 8)
        }
        if (field(w, &lnamed, get(p, id, 6), NIL, "latch")) {   // for (; c; pas) : le pas au latch (#722)
            list(p, w, get(p, id, 6))
        }
        if (field(w, &lnamed, b & 1, 0, "threaded")) {    // ir.cl : @threaded while
            write_byte(w, '1')
        }
    }
    if (kd == N_DEFER) {
        open(w, "Defer ")
        list(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_FOREACH) {
        open(w, "ForEach ")
        if (a == NONE) {
            write_str(w, "\"\"")
        } else {
            text(p, w, a)
        }
        space(w)
        dump(p, w, c)
        space(w)
        dump(p, w, d)
        space(w)
        write_options(p, w, extra_of(p, id))
        space(w)
        list(p, w, e)
        space(w)
        write_u64(w, ln)
        var ex: u64 = expects_of(p, id)
        if (ex != NIL) {
            space(w)
            list(p, w, ex)
        }
        if (b != NIL) {
            if (ex == NIL) {                   // expects à leur défaut : les champs suivants nommés
                write_str(w, " source=")
            } else {
                space(w)
            }
            dump(p, w, b)
        }
    }
    if (kd == N_ITER) {
        open(w, "Iter ")
        text(p, w, a)
        write_str(w, " [")
        var k: u64 = c
        while (k != NIL) {
            text(p, w, get(p, k, 2))
            k = get(p, k, 7)
            if (k != NIL) {
                space(w)
            }
        }
        write_str(w, "] ")
        pairs(p, w, d, 1)
        if (b != NIL) {
            space(w)
            dump(p, w, b)
        }
        if (e != 0) {
            if (b == NIL) {
                write_str(w, " k=")
            } else {
                space(w)
            }
            write_u64(w, e)
        }
    }
    if (kd == N_MATCH) {
        open(w, "Match ")
        dump(p, w, c)
        space(w)
        list(p, w, d)
        space(w)
        write_u64(w, ln)
        if (a != 0 && get(p, a - 1, 0) == N_ENUM) {   // ir.cl : sur une enum (enums.py), a : l'enum + 1
            var en: u64 = a - 1
            var mnamed: u64 = 0
            space(w)
            if (get(p, en, 6) != NONE && get(p, en, 6) != 0) {
                text(p, w, get(p, en, 6))      // union V
            } else {
                text(p, w, get(p, en, 2))
            }
            var total: u64 = 0
            for (var q: u64 = get(p, en, 4); q != NIL; q = get(p, q, 7)) {
                total += 1
            }
            space(w)
            write_u64(w, total)
            var gone: u64 = NIL
            for (var q: u64 = AD_MISSING; q != NIL; q = get(p, q, 7)) {
                if (get(p, q, 2) == id) {
                    gone = get(p, q, 3)
                }
            }
            if (field(w, &mnamed, gone, NIL, "missing")) {
                names(p, w, gone)
            }
        }
        if (more_of(p, id) == 1) {             // match assume (op) (#971) : après lower, toujours nommé
            write_str(w, " assume=1")
        }
    }
    if (kd == N_ARM) {
        open(w, "Arm ")
        list(p, w, c)
        space(w)
        list(p, w, d)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_ENUM) {
        open(w, "Enum ")
        text(p, w, a)
        space(w)
        text(p, w, b)
        space(w)
        pairs(p, w, c, 1)
        space(w)
        write_u64(w, ln)
        if (d != NONE) {
            space(w)
            text(p, w, d)
            space(w)
            text(p, w, e)
        }
    }
    if (kd == N_TEST) {
        open(w, "Test ")
        text(p, w, a)
        space(w)
        list(p, w, d)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_ASSERT) {
        open(w, "Assert ")
        dump(p, w, c)
        space(w)
        write_u64(w, ln)
    }
    if (kd == N_GLOBAL) {
        open(w, "Global ")
        text(p, w, a)
        space(w)
        text(p, w, b)
        space(w)
        if (c == NONE) {
            write_str(w, "nil")
        } else {
            write_u64(w, c)
        }
        write_str(w, " [")
        var text: u64 = 0
        for (var v: u64 = d; v != NIL; v = get(p, v, 7)) {
            if (v != d) {
                space(w)
            }
            if (get(p, v, 0) == N_FLOAT) {     // un flottant : son repr entre guillemets
                text(p, w, get(p, v, 2))
            } else {
                write_int(w, get(p, v, 2), get(p, v, 3))
                if (get(p, v, 4) != 0) {
                    text = get(p, v, 4)
                }
            }
        }
        write_str(w, "] ")
        write_u64(w, e & 1)
        space(w)
        write_u64(w, ln)
        var gnamed: u64 = 0
        if (text != 0) {                       // une chaîne : son texte
            space(w)
            quoted(w, text_of(p, text - 1))
        } else {
            gnamed = 1
        }
        var size: u64 = expects_of(p, id)      // [T; N] : le nom du nombre
        if (AD_FOLDED == 1) {
            size = NIL
        }
        if (field(w, &gnamed, size, NIL, "size")) {
            text(p, w, get(p, size, 2))
        }
        if (field(w, &gnamed, e >> 8, 0, "align")) {
            write_u64(w, e >> 8)
        }
        if (field(w, &gnamed, AD_MODULE, NONE, "module")) {  // ir.cl : une globale importée
            text(p, w, AD_MODULE)
        }
        if (field(w, &gnamed, e & G_TLS, 0, "tls")) {
            write_byte(w, '1')
        }
        if (field(w, &gnamed, (e >> 2) & 3, 0, "sharing")) {
            if (((e >> 2) & 3) == 1) {
                write_str(w, "\"shared\"")
            } else {
                write_str(w, "\"frozen\"")
            }
        }
    }
    if (kd == N_STRUCT) {
        open(w, "Struct ")
        text(p, w, a)
        write_str(w, " [")
        var k: u64 = c
        while (k != NIL) {
            write_byte(w, '[')
            text(p, w, get(p, k, 2))
            space(w)
            text(p, w, get(p, k, 3))
            write_byte(w, ']')
            k = get(p, k, 7)
            if (k != NIL) {
                space(w)
            }
        }
        write_str(w, "] ")
        write_u64(w, ln)
        var stx: u64 = expects_of(p, id)       // @expect(padding == 0) devant la struct (#971)
        if (stx != NIL) {
            space(w)
            list(p, w, stx)
        }
        if (b == 1) {
            write_str(w, " union=1")
        }
        if (d != NIL) {
            write_str(w, " params=")
            names(p, w, d)
            var numbered: u64 = 0
            for (var q: u64 = d; q != NIL; q = get(p, q, 7)) {
                if (get(p, q, 3) != NONE) {
                    if (numbered == 0) {
                        write_str(w, " numbers=[")
                    } else {
                        space(w)
                    }
                    numbered = 1
                    write_byte(w, '[')
                    text(p, w, get(p, q, 2))
                    space(w)
                    text(p, w, get(p, q, 3))
                    write_byte(w, ']')
                }
            }
            if (numbered == 1) {
                write_byte(w, ']')
            }
        }
        var shown: u64 = ad_instance(p, a)
        if (shown != NONE && d == NIL) {       // une instance garde les numbers de sa générique
            var gn: u64 = 0
            for (var q: u64 = get(p, ad_generic(p, a), 5); q != NIL; q = get(p, q, 7)) {
                if (get(p, q, 3) != NONE) {
                    if (gn == 0) {
                        write_str(w, " numbers=[")
                    } else {
                        space(w)
                    }
                    gn = 1
                    write_byte(w, '[')
                    text(p, w, get(p, q, 2))
                    space(w)
                    text(p, w, get(p, q, 3))
                    write_byte(w, ']')
                }
            }
            if (gn == 1) {
                write_byte(w, ']')
            }
        }
        if (shown != NONE) {
            write_str(w, " instance=")
            text(p, w, shown)
        }
        for (var q: u64 = AD_NICHES; q != NIL; q = get(p, q, 7)) {
            if (same_text(p, get(p, q, 2), a)) {
                write_str(w, " niche=[")
                text(p, w, get(p, q, 3))
                space(w)
                write_u64(w, get(p, q, 1))
                write_byte(w, ']')
            }
        }
    }
    if (kd == N_IMPORT) {             // un tuple (nom, ligne, alias)
        write_byte(w, '[')
        text(p, w, a)
        space(w)
        write_u64(w, ln)
        if (b == NONE) {
            write_str(w, " nil]")
        } else {
            space(w)
            text(p, w, b)
            write_byte(w, ']')
        }
        return
    }
    write_byte(w, ')')
}

// instance= de la struct nommée name (ir.cl --front) ; NONE : aucune
fn ad_instance(p: ptr<P>, name: u64) -> u64 {
    for (var q: u64 = AD_INSTANCES; q != NIL; q = get(p, q, 7)) {
        if (same_text(p, get(p, q, 2), name)) {
            return get(p, q, 3)
        }
    }
    return NONE
}

// la générique dont la struct nommée name est une instance (ad_instance l'a)
fn ad_generic(p: ptr<P>, name: u64) -> u64 {
    for (var q: u64 = AD_INSTANCES; q != NIL; q = get(p, q, 7)) {
        if (same_text(p, get(p, q, 2), name)) {
            return get(p, q, 4)
        }
    }
    return NIL
}

// un champ de Function : à sa valeur par défaut, sauté (et les suivants nommés) ; vrai, son espace et son nom s'il le faut
fn field(w: ptr<Writer>, named: ptr<u64>, value: u64, default: u64, name: slice<u8>) -> bool {
    if (value == default) {
        named[0] = 1
        return 0
    }
    space(w)
    if (named[0] == 1) {
        write_str(w, name)
        write_byte(w, '=')
    }
    return 1
}

// [1 -2] : des N_IMM, en nombres
fn ints(p: ptr<P>, w: ptr<Writer>, head: u64) {
    write_byte(w, '[')
    var k: u64 = head
    while (k != NIL) {
        write_int(w, get(p, k, 2), get(p, k, 3))
        k = get(p, k, 7)
        if (k != NIL) {
            space(w)
        }
    }
    write_byte(w, ']')
}

// ["a" "b"] : des N_NAME
fn names(p: ptr<P>, w: ptr<Writer>, head: u64) {
    write_byte(w, '[')
    var k: u64 = head
    while (k != NIL) {
        text(p, w, get(p, k, 2))
        k = get(p, k, 7)
        if (k != NIL) {
            space(w)
        }
    }
    write_byte(w, ']')
}

// [["a" (Distribution ...)] ...]
fn laws(p: ptr<P>, w: ptr<Writer>, head: u64) {
    write_byte(w, '[')
    var k: u64 = head
    while (k != NIL) {
        write_byte(w, '[')
        text(p, w, get(p, k, 2))
        space(w)
        dump(p, w, get(p, k, 3))
        write_byte(w, ']')
        k = get(p, k, 7)
        if (k != NIL) {
            space(w)
        }
    }
    write_byte(w, ']')
}

// [[a b] ...] : des N_PAIR, a un texte si named, sinon un entier ; b un entier
fn pairs(p: ptr<P>, w: ptr<Writer>, head: u64, named: u64) {
    write_byte(w, '[')
    var k: u64 = head
    while (k != NIL) {
        write_byte(w, '[')
        if (named == 1) {
            text(p, w, get(p, k, 2))
        } else {
            write_u64(w, get(p, k, 2))
        }
        space(w)
        write_u64(w, get(p, k, 3))
        write_byte(w, ']')
        k = get(p, k, 7)
        if (k != NIL) {
            space(w)
        }
    }
    write_byte(w, ']')
}

fn items(p: ptr<P>, w: ptr<Writer>, v: ptr<Vec<u64>>) {
    var xs: slice<u64> = vec_slice(u64, v)
    for (var j: u64 = 0; j < xs.len; j += 1) {
        dump(p, w, xs[j])
        write_byte(w, '\n')
    }
}
