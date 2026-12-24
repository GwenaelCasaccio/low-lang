// bootstrap/ir.cl : l'analyse sémantique et l'IR de cpu-lang, écrits en cpu-lang 0 (#251, épique #246).
//
//   cpu-lang build bootstrap/ir.cl -o ir
//   ./ir f.cl                      // l'IR, une ligne par fonction : le texte de `cpu-lang ir`
//
// Le fichier est lu par parser.cl ; les passes communes (sema.prepared) le récrivent, puis chaque
// fonction a ses durées de vie (exprs.live_ranges), ses registres (exprs.allocate) et ses
// instructions (sema._lower_block, exprs.Lowerer), comme le compilateur Python, octet pour
// octet (tests/test_bootstrap_ir.py). Ce qu'il ne sait pas encore abaisser est une erreur :
// `ir : <ce qui manque>` et le code 3, jamais un IR différent.
//
// Premier jalon (x86-64) : des fonctions sur des u64, sans appel ni division : paramètres,
// variables, + - * & | ^ << >>, if / else, while, return.

import std.alloc
import std.array
import std.file
import std.io
import std.sys
import parser

// --- les nœuds de l'IR (dans le même Vec que l'arbre) ------------------------------------------

const I_INSTR = 200     // a mnémonique, b texte source, c opérandes, d origine ou NONE, e pos (P_NONE : sans)
const I_BR0 = 201       // un saut conditionnel : BranchInfo(None, False) ; les champs d'I_INSTR
const I_BR1 = 202       // ... BranchInfo(None, True)
const I_LABEL = 203     // a nom
const I_LOOP = 204      // a étiquette, c corps
const O_REG = 210       // a registre (son numéro), b sa vue : 64, 32, 16, 8 ou 9 (ah)
const O_IMM = 211       // a valeur (complément à deux), b négative
const O_LABEL = 212     // a étiquette
const O_MEM = 213       // [base + disp] : a base, b déplacement (complément à deux)
const P_NONE = 0xFFFFFFFFFFFFFFFF
const P_LOOP = 0xFFFFFFFFFFFFFFFE  // -1 : le test d'une boucle
const SELF = 0xFFFFFFFFFFFFFFFE    // owner : le registre se montre lui-même (rax après un return)

// les registres entiers, par numéro (celui du codage x86) : 64 et 32 bits
fn reg64(r: u64) -> slice<u8> {
    var names: slice<u8> = "raxrcxrdxrbxrsprbprsirdir8 r9 r10r11r12r13r14r15"
    var k: u64 = r * 3
    if (names[k + 2] == ' ') {
        return names[k..k + 2]
    }
    return names[k..k + 3]
}

fn reg32(r: u64) -> slice<u8> {
    var names: slice<u8> = "eax ecx edx ebx esp ebp esi edi r8d r9d r10dr11dr12dr13dr14dr15d"
    var k: u64 = r * 4
    var n: u64 = 4
    while (names[k + n - 1] == ' ') {
        n -= 1
    }
    return names[k..k + n]
}

fn reg16(r: u64) -> slice<u8> {
    var names: slice<u8> = "ax  cx  dx  bx  sp  bp  si  di  r8w r9w r10wr11wr12wr13wr14wr15w"
    var k: u64 = r * 4
    var n: u64 = 4
    while (names[k + n - 1] == ' ') {
        n -= 1
    }
    return names[k..k + n]
}

fn reg8(r: u64) -> slice<u8> {
    var names: slice<u8> = "al  cl  dl  bl  spl bpl sil dil r8b r9b r10br11br12br13br14br15b"
    var k: u64 = r * 4
    var n: u64 = 4
    while (names[k + n - 1] == ' ') {
        n -= 1
    }
    return names[k..k + n]
}

fn reg_name(r: u64, bits: u64) -> slice<u8> {
    if (bits == 32) {
        var xreg32: slice<u8> = reg32(r)
        return xreg32
    }
    if (bits == 16) {
        var xreg16: slice<u8> = reg16(r)
        return xreg16
    }
    if (bits == 8) {
        var xreg8: slice<u8> = reg8(r)
        return xreg8
    }
    if (bits == 9) {
        var high: slice<u8> = "ahchdhbh"
        return high[r * 2..r * 2 + 2]
    }
    var xreg64: slice<u8> = reg64(r)
    return xreg64
}

const R_AX = 0
const R_CX = 1
const R_DX = 2
const R_SI = 6
const R_DI = 7
const NREG = 16

// les registres des arguments (System V), puis ceux de l'allocateur (X86_64.pool_gpr), dans l'ordre
fn abi_reg(k: u64) -> u64 {
    var order: slice<u8> = "762189"
    return hex_digit(order[k])
}

fn pool_reg(k: u64) -> u64 {
    var order: slice<u8> = "0126789ab"
    return hex_digit(order[k])
}

const NPOOL = 9

// --- l'état d'une fonction ---------------------------------------------------------------------

const MAXV = 64         // variables par fonction (un mot de bits par position)

struct C {
    p: ptr<P>
    f: u64                  // la fonction (N_FUNCTION)
    nv: u64                 // ses variables : paramètres puis déclarations, dans l'ordre
    vname: [u64; 64]        // leur nom (texte)
    vreg: [u64; 64]         // leur registre, ou NONE
    vparam: [u64; 64]       // 1 : un paramètre
    vflag: [u64; 64]        // 1 : un u8, le drapeau d'une condition (conditions.flagged)
    pos: Vec<u64>           // par nœud : sa position (NONE : aucune)
    npos: u64               // positions données : 0 (les paramètres) .. npos - 1
    loop_end: Vec<u64>      // par nœud : la position du test d'une boucle
    use: Vec<u64>           // par position : les variables lues (bits)
    defs: Vec<u64>          // ... écrites
    succ: Vec<u64>          // par position : ses successeurs, en liste (N_PAIR a = position)
    taken: Vec<u64>         // par position : les variables qui y occupent leur registre
    came: Vec<u64>          // ... qui y arrivent vivantes
    goes: Vec<u64>          // ... qui en repartent vivantes
    seg: [u64; 64]          // par variable : ses morceaux, en liste (N_PAIR a début, b fin)
    declared: [u64; 64]     // par variable : la position de sa déclaration sans valeur, ou NONE
    owner: [u64; 16]        // par registre : la variable qui l'occupe (pour le texte), ou NONE
    temps: u64              // registres de temporaires pris (bits)
    lent: u64               // ... dans le registre d'une variable morte ici
    at: u64                 // la position de l'instruction abaissée (NONE : aucune)
    returned: u64           // à un return : les variables qu'il lit (bits), NONE sinon
    if_count: u64
    loop_count: u64
    line: u64               // la ligne de l'instruction abaissée
    origin: u64             // son texte (str(stmt)), ou NONE
    out: u64                // les instructions produites (liste)
    fname: u64              // le nom de la fonction (texte)
    reserved: u64           // les registres des variables (bits) : jamais pris pour un temporaire
    has_ret: u64            // -> u64
    depth: u64              // les boucles ouvertes : leur numéro, break et continue utilisés
    lk: [u64; 32]
    lend: [u64; 32]
    lnext: [u64; 32]
}

fn unsupported(what: slice<u8>) {
    eprint("ir : ")
    eprint(what)
    eprint("\n")
    sys_exit_group(3)
}

fn vindex(c: ptr<C>, name: u64) -> u64 {
    var p: ptr<P> = c[0].p
    for (var k: u64 = 0; k < c[0].nv; k += 1) {
        if (same_text(p, c[0].vname[k], name)) {
            return k
        }
    }
    return NONE
}

fn add_var(c: ptr<C>, name: u64, kind: u64, param: u64) {
    var p: ptr<P> = c[0].p
    var kt: slice<u8> = text_of(p, kind)
    var flag: u64 = 0
    if (word_is(kt, "u8") && is_flag_name(p, name)) {
        flag = 1
    } else if (!word_is(kt, "u64")) {
        unsupported("une variable qui n'est pas un u64")
    }
    if (vindex(c, name) != NONE) {
        unsupported("une variable déclarée deux fois")
    }
    if (c[0].nv == MAXV) {
        unsupported("plus de 64 variables")
    }
    c[0].vname[c[0].nv] = name
    c[0].vreg[c[0].nv] = NONE
    c[0].vparam[c[0].nv] = param
    c[0].vflag[c[0].nv] = flag
    c[0].seg[c[0].nv] = NIL
    c[0].declared[c[0].nv] = NONE
    c[0].nv += 1
}

fn is_flag_name(p: ptr<P>, name: u64) -> bool {
    var n: slice<u8> = text_of(p, name)
    return n.len > 3 && n[0] == '_' && n[1] == '_' && n[2] == 'c'
}

fn vget(v: ptr<Vec<u64>>, k: u64) -> u64 {
    var s: slice<u64> = vec_slice(u64, v)
    return s[k]
}

fn vput(v: ptr<Vec<u64>>, k: u64, x: u64) {
    var s: slice<u64> = vec_slice(u64, v)
    s[k] = x
}

// --- les constantes repliées (comptime._expr) ---------------------------------------------------
//
// Un entier comme Python le tient : v en complément à deux, neg s'il est négatif ; repli exact,
// puis ramené sur 64 bits seulement hors de [-2^63, 2^64) (comptime._wrap64).

fn imm_node(p: ptr<P>, v: u64, neg: u64) -> u64 {
    return node(p, N_IMM, 0, v, neg, 0, 0, 0)
}

// low + h * 2^64 : gardé s'il tient (h = 0, ou h = -1 et low >= 2^63), sinon low
fn ranged(p: ptr<P>, low: u64, h: u64) -> u64 {
    if (h == 0xFFFFFFFFFFFFFFFF && (low >> 63) == 1) {
        return imm_node(p, low, 1)
    }
    return imm_node(p, low, 0)
}

fn fold_op(p: ptr<P>, op: slice<u8>, a: u64, b: u64) -> u64 {
    var va: u64 = get(p, a, 2)
    var na: u64 = get(p, a, 3)
    var vb: u64 = get(p, b, 2)
    var nb: u64 = get(p, b, 3)
    if (word_is(op, "+")) {
        var low: u64 = va + vb
        var carry: u64 = 0
        if (low < va) {
            carry = 1
        }
        return ranged(p, low, carry - na - nb)
    }
    if (word_is(op, "-")) {
        var dif: u64 = va - vb
        var borrow: u64 = 0
        if (va < vb) {
            borrow = 1
        }
        return ranged(p, dif, nb - borrow - na)
    }
    if (word_is(op, "*")) {
        var ua: u64 = va
        if (na != 0) {
            ua = 0 - va
        }
        var ub: u64 = vb
        if (nb != 0) {
            ub = 0 - vb
        }
        var hi: u64 = mulhi(ua, ub)
        var lo: u64 = ua * ub
        if ((na ^ nb) == 0) {
            return imm_node(p, lo, 0)          // hors limites : ramené, les mêmes 64 bits bas
        }
        if (hi == 0 && lo != 0 && lo <= 0x8000000000000000) {
            return imm_node(p, 0 - lo, 1)
        }
        return imm_node(p, 0 - lo, 0)
    }
    if (word_is(op, "&") || word_is(op, "|") || word_is(op, "^")) {
        var bits: u64 = va & vb
        var sign: u64 = na & nb
        if (word_is(op, "|")) {
            bits = va | vb
            sign = na | nb
        } else if (word_is(op, "^")) {
            bits = va ^ vb
            sign = na ^ nb
        }
        if (sign == 1 && (bits >> 63) == 1) {
            return imm_node(p, bits, 1)
        }
        return imm_node(p, bits, 0)
    }
    var k: u64 = vb & 63
    if (word_is(op, "<<")) {
        var shifted: u64 = va << k
        if (na == 0) {
            return imm_node(p, shifted, 0)
        }
        var top: u64 = va >> (63 - k)          // les k + 1 bits du haut, tous à 1 : il tient
        if (top == (1 << (k + 1)) - 1 || k == 63 && top == 1) {
            return imm_node(p, shifted, 1)
        }
        return imm_node(p, shifted, 0)
    }
    if (word_is(op, ">>")) {
        return imm_node(p, va >> k, 0)
    }
    var q: u64 = va / vb
    if (word_is(op, "/")) {
        return imm_node(p, q, 0)
    }
    return imm_node(p, va - q * vb, 0)
}

fn fold_consts(p: ptr<P>, e: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_COND || kd == N_BOOLOP) {
        var fl: u64 = fold_consts(p, get(p, e, 4))
        var fr: u64 = fold_consts(p, get(p, e, 5))
        return node(p, kd, get(p, e, 1), get(p, e, 2), 0, fl, fr, get(p, e, 6))
    }
    if (kd == N_NOT) {
        return node(p, N_NOT, get(p, e, 1), 0, 0, fold_consts(p, get(p, e, 4)), 0, 0)
    }
    if (kd != N_BINOP) {
        return e
    }
    var lhs: u64 = fold_consts(p, get(p, e, 4))
    var rhs: u64 = fold_consts(p, get(p, e, 5))
    var op: slice<u8> = text_of(p, get(p, e, 2))
    if (get(p, lhs, 0) == N_IMM && get(p, rhs, 0) == N_IMM && plain_op(op)) {
        var neg: u64 = get(p, lhs, 3) | get(p, rhs, 3)
        var by_zero: u64 = 0
        if ((word_is(op, "/") || word_is(op, "%")) && get(p, rhs, 2) == 0) {
            by_zero = 1
        }
        var signed_dependent: u64 = 0
        if ((word_is(op, ">>") || word_is(op, "/") || word_is(op, "%")) && neg != 0) {
            signed_dependent = 1
        }
        if (by_zero == 0 && signed_dependent == 0) {
            return fold_op(p, op, lhs, rhs)
        }
    }
    return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), 0, lhs, rhs, 0)
}

// --- les passes communes (sema.prepared) : while (c) { b } -> if (c) { do { b } while (c) } ----

fn front_block(p: ptr<P>, head: u64) -> u64 {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_WHILE) {
            if (get(p, k, 2) != 0 || get(p, k, 3) != 0) {
                unsupported("while avec @vectorize, @threaded ou unroll")
            }
            var wc: u64 = fold_consts(p, get(p, k, 4))
            var loop: u64 = node(p, N_LOOP, get(p, k, 1), 0, 0, wc, front_block(p, get(p, k, 5)), 0)
            set(p, k, 0, N_IF)                 // le nœud devient le if : il garde sa place dans la liste
            set(p, k, 2, 0)
            set(p, k, 3, 0)
            set(p, k, 4, wc)
            set(p, k, 5, loop)
            set(p, k, 6, NIL)
        } else if (kd == N_IF) {
            set(p, k, 4, fold_consts(p, get(p, k, 4)))
            set(p, k, 5, front_block(p, get(p, k, 5)))
            set(p, k, 6, front_block(p, get(p, k, 6)))
        } else if (kd == N_LOOP) {
            set(p, k, 4, fold_consts(p, get(p, k, 4)))
            set(p, k, 5, front_block(p, get(p, k, 5)))
        } else if (kd == N_VARDECL) {
            if (get(p, k, 4) != NIL) {
                set(p, k, 4, fold_consts(p, get(p, k, 4)))
            }
        } else if (kd == N_ASSIGN) {
            set(p, k, 5, fold_consts(p, get(p, k, 5)))
        } else if (kd == N_RETURN) {
            if (get(p, k, 4) != NIL) {
                set(p, k, 4, fold_consts(p, get(p, k, 4)))
            }
        } else if (kd != N_BREAK && kd != N_CONTINUE) {
            unsupported("une instruction hors du premier jalon")
        }
        k = get(p, k, 7)
    }
    return head
}

// --- une boucle finie par || : sa condition dans un drapeau, recalculée au latch (conditions.hoist) ---

struct H {
    lines: [u64; 64]        // les lignes déjà nommées, et combien de noms chacune
    counts: [u64; 64]
    n: u64
}

// __c<ligne>_<k>
fn flag_name(p: ptr<P>, h: ptr<H>, line: u64) -> u64 {
    var k: u64 = 0
    var at: u64 = NONE
    for (var j: u64 = 0; j < h[0].n; j += 1) {
        if (h[0].lines[j] == line) {
            at = j
        }
    }
    if (at == NONE) {
        if (h[0].n == 64) {
            unsupported("plus de 64 lignes à drapeau")
        }
        at = h[0].n
        h[0].lines[at] = line
        h[0].counts[at] = 0
        h[0].n += 1
    }
    k = h[0].counts[at]
    h[0].counts[at] += 1
    var m: u64 = mark(p)
    put_str(p, "__c")
    put_number(p, line)
    put_byte(p, '_')
    put_number(p, k)
    return since(p, m)
}

fn final_or(p: ptr<P>, c: u64) -> bool {
    var x: u64 = c
    while (get(p, x, 0) == N_BOOLOP && op_is(p, x, "&&")) {
        x = get(p, x, 5)
    }
    return get(p, x, 0) == N_BOOLOP
}

fn flag_set(p: ptr<P>, flag: u64, op: slice<u8>, v: u64, line: u64) -> u64 {
    var target: u64 = node(p, N_NAME, 0, flag, 0, 0, 0, 0)
    return node(p, N_ASSIGN, line, word_ref(p, op), 0, target, imm_node(p, v, 0), 0)
}

// les instructions qui laissent la valeur de c (0 ou 1) dans flag, chaque terme calculé
// seulement si ceux d'avant ne décident pas (conditions._Hoister.lazy)
fn lazy(p: ptr<P>, c: u64, flag: u64, line: u64) -> u64 {
    var kd: u64 = get(p, c, 0)
    if (kd == N_COND) {
        var one: u64 = flag_set(p, flag, "", 1, line)
        var set_one: u64 = node(p, N_IF, line, 0, 0, c, one, NIL)
        return append(p, flag_set(p, flag, "", 0, line), set_one)
    }
    if (kd == N_BOOLOP) {
        var rest: u64 = lazy(p, get(p, c, 5), flag, line)
        var op: slice<u8> = "=="
        if (op_is(p, c, "&&")) {
            op = "!="
        }
        var fname: u64 = node(p, N_NAME, 0, flag, 0, 0, 0, 0)
        var decided: u64 = node(p, N_COND, line, word_ref(p, op), 0, fname, imm_node(p, 0, 0), 0)
        var first: u64 = lazy(p, get(p, c, 4), flag, line)
        return append(p, first, node(p, N_IF, line, 0, 0, decided, rest, NIL))
    }
    var inner: u64 = lazy(p, get(p, c, 4), flag, line)
    return append(p, inner, flag_set(p, flag, "^", 1, line))
}

fn hoist_block(p: ptr<P>, h: ptr<H>, head: u64) -> u64 {
    var out: u64 = head
    var prev: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var nxt: u64 = get(p, k, 7)
        var kd: u64 = get(p, k, 0)
        if (kd == N_LOOP && final_or(p, get(p, k, 4))) {
            var line: u64 = get(p, k, 1)
            var flag: u64 = flag_name(p, h, line)
            var decl: u64 = node(p, N_VARDECL, line, flag, word_ref(p, "u8"), NIL, 0, 0)
            var again: u64 = lazy(p, get(p, k, 4), flag, line)
            var fname: u64 = node(p, N_NAME, 0, flag, 0, 0, 0, 0)
            set(p, k, 4, node(p, N_COND, line, word_ref(p, "!="), 0, fname, imm_node(p, 0, 0), 0))
            set(p, k, 5, hoist_block(p, h, get(p, k, 5)))
            set(p, k, 6, append(p, hoist_block(p, h, get(p, k, 6)), hoist_block(p, h, again)))
            set(p, decl, 7, k)                 // la déclaration, juste avant la boucle
            if (prev == NIL) {
                out = decl
            } else {
                set(p, prev, 7, decl)
            }
        } else if (kd == N_LOOP) {
            set(p, k, 5, hoist_block(p, h, get(p, k, 5)))
            set(p, k, 6, hoist_block(p, h, get(p, k, 6)))
        } else if (kd == N_IF) {
            set(p, k, 5, hoist_block(p, h, get(p, k, 5)))
            set(p, k, 6, hoist_block(p, h, get(p, k, 6)))
        }
        prev = k
        k = nxt
    }
    return out
}

// --- les durées de vie (exprs.live_ranges, _exact) ----------------------------------------------

// les variables qu'une expression ou une condition lit (bits)
fn reads(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM) {
        return 0
    }
    if (kd == N_NAME) {
        var v: u64 = vindex(c, get(p, e, 2))
        if (v == NONE) {
            unsupported("un nom qui n'est pas une variable de la fonction")
        }
        return 1 << v
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP) {
        return reads(c, get(p, e, 4)) | reads(c, get(p, e, 5))
    }
    if (kd == N_NOT) {
        return reads(c, get(p, e, 4))
    }
    unsupported("une expression hors du premier jalon")
    return 0
}

fn grow(c: ptr<C>, at: u64) {
    while (c[0].use.len <= at) {
        vec_push_or_exit(u64, &c[0].use, &c[0].p[0].heap, 0)
        vec_push_or_exit(u64, &c[0].defs, &c[0].p[0].heap, 0)
        vec_push_or_exit(u64, &c[0].succ, &c[0].p[0].heap, NIL)
    }
}

fn touch(c: ptr<C>, at: u64, bits: u64, write: u64) {
    grow(c, at)
    if (write == 1) {
        vput(&c[0].defs, at, vget(&c[0].defs, at) | bits)
    } else {
        vput(&c[0].use, at, vget(&c[0].use, at) | bits)
    }
}

// les positions : une par instruction ; if et do-while en prennent une, puis leurs corps (le test
// d'une boucle : une de plus, à sa fin), puis une après eux
fn visit(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var at: u64 = c[0].npos
        vput(&c[0].pos, k, at)
        grow(c, at)
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            var dv: u64 = vindex(c, get(p, k, 2))
            if (get(p, k, 4) != NIL) {
                touch(c, at, reads(c, get(p, k, 4)), 0)
                touch(c, at, 1 << dv, 1)
            } else if (c[0].declared[dv] == NONE) {
                c[0].declared[dv] = at          // sans valeur : pas vivante ; jamais utilisée, sa place est ici
            }
        } else if (kd == N_ASSIGN) {
            var target: u64 = get(p, k, 4)
            if (get(p, target, 0) != N_NAME) {
                unsupported("une affectation à autre chose qu'une variable")
            }
            var tv: u64 = 1 << vindex(c, get(p, target, 2))
            var rd: u64 = reads(c, get(p, k, 5))
            var op: slice<u8> = text_of(p, get(p, k, 2))
            if (op.len == 0 && (rd & tv) == 0) {
                touch(c, at, rd, 0)
                touch(c, at, tv, 1)
            } else {
                touch(c, at, tv | rd, 0)
            }
        } else if (kd == N_RETURN) {
            touch(c, at, reads(c, get(p, k, 4)), 0)
        } else if (kd == N_LOOP) {
            c[0].npos += 1
            visit(c, get(p, k, 5))
            visit(c, get(p, k, 6))
            var test: u64 = c[0].npos
            touch(c, test, reads(c, get(p, k, 4)), 0)
            vput(&c[0].loop_end, k, test)
        } else if (kd == N_IF) {
            touch(c, at, reads(c, get(p, k, 4)), 0)
            c[0].npos += 1
            visit(c, get(p, k, 5))
            visit(c, get(p, k, 6))
        } else if (kd != N_BREAK && kd != N_CONTINUE) {
            unsupported("une instruction hors du premier jalon")
        }
        c[0].npos += 1
        k = get(p, k, 7)
    }
}

fn edge(c: ptr<C>, a: u64, b: u64) {
    if (b != NONE) {
        grow(c, a)
        var e: u64 = node(c[0].p, N_PAIR, 0, b, 0, 0, 0, 0)
        set(c[0].p, e, 7, vget(&c[0].succ, a))
        vput(&c[0].succ, a, e)
    }
}

// les arêtes de stmts, dont la fin va à nxt : la position où ils commencent
fn flow(c: ptr<C>, head: u64, nxt: u64, brk: u64, cont: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var n: u64 = count(p, head)
    var start: u64 = nxt
    while (n > 0) {                            // à l'envers : du dernier au premier
        var k: u64 = head
        for (var j: u64 = 1; j < n; j += 1) {
            k = get(p, k, 7)
        }
        start = flow_one(c, k, start, brk, cont)
        n -= 1
    }
    return start
}

fn flow_one(c: ptr<C>, st: u64, nxt: u64, brk: u64, cont: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var at: u64 = vget(&c[0].pos, st)
    var kd: u64 = get(p, st, 0)
    if (kd == N_RETURN) {
        return at
    }
    if (kd == N_BREAK) {
        edge(c, at, brk)
        return at
    }
    if (kd == N_CONTINUE) {
        edge(c, at, cont)
        return at
    }
    if (kd == N_IF) {
        edge(c, at, flow(c, get(p, st, 5), nxt, brk, cont))
        edge(c, at, flow(c, get(p, st, 6), nxt, brk, cont))
        return at
    }
    if (kd == N_LOOP) {
        var test: u64 = vget(&c[0].loop_end, st)
        var latch_at: u64 = flow(c, get(p, st, 6), test, nxt, test)
        var body_at: u64 = flow(c, get(p, st, 5), latch_at, nxt, latch_at)
        edge(c, at, body_at)
        edge(c, test, at)                      // le retour : à l'étiquette de la boucle, puis son corps
        edge(c, test, nxt)
        return at
    }
    edge(c, at, nxt)
    return at
}

// le flot de données classique : vivantes en entrée = lues, ou vivantes en sortie et pas écrites ;
// puis ce qui peut tenir une valeur (en avant) ; une variable occupe son registre où elle arrive
// vivante, est lue ou écrite. Les morceaux : les suites de positions (dans l'ordre) où elle l'occupe
fn liveness(c: ptr<C>) {
    var p: ptr<P> = c[0].p
    var n: u64 = c[0].npos
    grow(c, n)
    var seen: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        seen = seen | vget(&c[0].use, j) | vget(&c[0].defs, j)
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {  // déclarée, jamais utilisée : écrite à sa déclaration
        if (c[0].declared[v] != NONE && (seen & (1 << v)) == 0) {
            touch(c, c[0].declared[v], 1 << v, 1)
        }
    }
    var live_in: Vec<u64>
    vec_init(u64, &live_in)
    var held: Vec<u64>
    vec_init(u64, &held)
    var node_at: Vec<u64>                     // 1 : une position de l'arbre (un nœud du flot)
    vec_init(u64, &node_at)
    for (var j: u64 = 0; j <= n; j += 1) {
        vec_push_or_exit(u64, &live_in, &p[0].heap, 0)
        vec_push_or_exit(u64, &held, &p[0].heap, 0)
        vec_push_or_exit(u64, &node_at, &p[0].heap, 0)
    }
    vput(&node_at, 0, 1)
    var nodes: slice<u64> = vec_slice(u64, &c[0].pos)
    for (var j: u64 = 0; j < nodes.len; j += 1) {
        if (nodes[j] != NONE) {
            vput(&node_at, nodes[j], 1)
        }
    }
    var ends: slice<u64> = vec_slice(u64, &c[0].loop_end)
    for (var j: u64 = 0; j < ends.len; j += 1) {
        if (ends[j] != NONE) {
            vput(&node_at, ends[j], 1)
        }
    }
    var changed: u64 = 1
    while (changed == 1) {                     // en arrière, jusqu'au point fixe
        changed = 0
        var at: u64 = n + 1
        while (at > 0) {
            at -= 1
            if (vget(&node_at, at) == 0) {
                continue
            }
            var after: u64 = 0
            var e: u64 = vget(&c[0].succ, at)
            while (e != NIL) {
                after = after | vget(&live_in, get(p, e, 2))
                e = get(p, e, 7)
            }
            var now: u64 = vget(&c[0].use, at) | (after & (vget(&c[0].defs, at) ^ 0xFFFFFFFFFFFFFFFF))
            if (now != vget(&live_in, at)) {
                vput(&live_in, at, now)
                changed = 1
            }
        }
    }
    changed = 1
    while (changed == 1) {                     // en avant : ce qui peut tenir une valeur
        changed = 0
        for (var a: u64 = 0; a <= n; a += 1) {
            if (vget(&node_at, a) == 0) {
                continue
            }
            var out: u64 = vget(&held, a) | vget(&c[0].defs, a) | vget(&c[0].use, a)
            var e: u64 = vget(&c[0].succ, a)
            while (e != NIL) {
                var b: u64 = get(p, e, 2)
                if ((vget(&held, b) | out) != vget(&held, b)) {
                    vput(&held, b, vget(&held, b) | out)
                    changed = 1
                }
                e = get(p, e, 7)
            }
        }
    }
    vec_init(u64, &c[0].taken)
    vec_init(u64, &c[0].came)
    vec_init(u64, &c[0].goes)
    for (var j: u64 = 0; j <= n; j += 1) {
        var arriving: u64 = vget(&live_in, j) & vget(&held, j)
        vec_push_or_exit(u64, &c[0].came, &p[0].heap, arriving)
        vec_push_or_exit(u64, &c[0].taken, &p[0].heap, arriving | vget(&c[0].use, j) | vget(&c[0].defs, j))
    }
    for (var j: u64 = 0; j <= n; j += 1) {
        var leaving: u64 = 0
        var e: u64 = vget(&c[0].succ, j)
        while (e != NIL) {
            leaving = leaving | vget(&c[0].came, get(p, e, 2))
            e = get(p, e, 7)
        }
        vec_push_or_exit(u64, &c[0].goes, &p[0].heap, leaving)
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {  // les morceaux, sur les positions de l'arbre seulement
        var bit: u64 = 1 << v
        var open: u64 = NONE
        var previous: u64 = 0
        var pieces: u64 = NIL
        for (var j: u64 = 0; j <= n; j += 1) {
            if (vget(&node_at, j) == 0) {
                continue
            }
            var here: u64 = vget(&c[0].taken, j) & bit
            if (here == 0 && open != NONE) {
                pieces = append(p, pieces, node(p, N_PAIR, 0, open, previous, 0, 0, 0))
                open = NONE
            } else if (here != 0 && open == NONE) {
                open = j
            }
            previous = j
        }
        if (open != NONE) {
            pieces = append(p, pieces, node(p, N_PAIR, 0, open, previous, 0, 0, 0))
        }
        c[0].seg[v] = pieces
    }
}

// --- les registres (exprs.allocate), sans appel ni division -------------------------------------

fn pieces_meet(c: ptr<C>, a: u64, b: u64, lo_out: ptr<u64>, hi_out: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    var found: u64 = 0                         // le nombre de rencontres ; la première dans lo_out, hi_out
    var x: u64 = c[0].seg[a]
    while (x != NIL) {
        var y: u64 = c[0].seg[b]
        while (y != NIL) {
            var lo: u64 = get(p, x, 2)
            if (get(p, y, 2) > lo) {
                lo = get(p, y, 2)
            }
            var hi: u64 = get(p, x, 3)
            if (get(p, y, 3) < hi) {
                hi = get(p, y, 3)
            }
            if (lo <= hi) {
                if (found == 0) {
                    lo_out[0] = lo
                    hi_out[0] = hi
                }
                found += 1
            }
            y = get(p, y, 7)
        }
        x = get(p, x, 7)
    }
    return found
}

fn ends_at(c: ptr<C>, v: u64, at: u64) -> bool {
    var b: u64 = 1 << v
    return (vget(&c[0].taken, at) & b) != 0 && (vget(&c[0].goes, at) & b) == 0
}

fn starts_at(c: ptr<C>, v: u64, at: u64) -> bool {
    var b: u64 = 1 << v
    return (vget(&c[0].taken, at) & b) != 0 && (vget(&c[0].came, at) & b) == 0
}

// les copies : a = b, var a = b (a -> chaque b, et la dernière)
fn copy_of(c: ptr<C>, head: u64, a: u64, last: ptr<u64>, all: ptr<u64>) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var src: u64 = NIL
        var dst: u64 = NONE
        if (kd == N_VARDECL && get(p, k, 4) != NIL && get(p, get(p, k, 4), 0) == N_NAME) {
            dst = vindex(c, get(p, k, 2))
            src = get(p, k, 4)
        }
        var plain: u64 = 0
        if (kd == N_ASSIGN) {
            var aop: slice<u8> = text_of(p, get(p, k, 2))
            if (aop.len == 0) {
                plain = 1
            }
        }
        if (plain == 1 && get(p, get(p, k, 4), 0) == N_NAME && get(p, get(p, k, 5), 0) == N_NAME) {
            dst = vindex(c, get(p, get(p, k, 4), 2))
            src = get(p, k, 5)
        }
        if (dst == a && src != NIL) {
            var sv: u64 = vindex(c, get(p, src, 2))
            last[0] = sv
            all[0] = all[0] | (1 << sv)
        }
        if (kd == N_LOOP) {
            copy_of(c, get(p, k, 5), a, last, all)
            copy_of(c, get(p, k, 6), a, last, all)
        }
        if (kd == N_IF) {
            copy_of(c, get(p, k, 5), a, last, all)
            copy_of(c, get(p, k, 6), a, last, all)
        }
        k = get(p, k, 7)
    }
}

// les positions où v est écrite : déclarations et affectations (exprs._write_positions)
fn writes_of(c: ptr<C>, head: u64, v: u64, n: ptr<u64>, first: ptr<u64>) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var w: u64 = NONE
        if (kd == N_VARDECL) {
            w = vindex(c, get(p, k, 2))
        }
        if (kd == N_ASSIGN) {
            w = vindex(c, get(p, get(p, k, 4), 2))
        }
        if (w == v) {
            if (n[0] == 0) {
                first[0] = vget(&c[0].pos, k)
            }
            n[0] += 1
        }
        if (kd == N_LOOP) {
            writes_of(c, get(p, k, 5), v, n, first)
            writes_of(c, get(p, k, 6), v, n, first)
        }
        if (kd == N_IF) {
            writes_of(c, get(p, k, 5), v, n, first)
            writes_of(c, get(p, k, 6), v, n, first)
        }
        k = get(p, k, 7)
    }
}

fn hull(c: ptr<C>, v: u64, lo: ptr<u64>, hi: ptr<u64>) -> bool {
    var p: ptr<P> = c[0].p
    var s: u64 = c[0].seg[v]
    if (s == NIL) {
        return 0
    }
    lo[0] = get(p, s, 2)
    hi[0] = get(p, last_of(p, s), 3)
    return 1
}

// l'une est une copie de l'autre, écrite là seulement, et l'autre n'est pas écrite pendant qu'elle vit
fn same_value(c: ptr<C>, a: u64, b: u64) -> bool {
    var body: u64 = get(c[0].p, c[0].f, 5)
    for (var turn: u64 = 0; turn < 2; turn += 1) {
        var x: u64 = a
        var y: u64 = b
        if (turn == 1) {
            x = b
            y = a
        }
        var last: u64 = NONE
        var all: u64 = 0
        copy_of(c, body, x, &last, &all)
        if (last != y) {
            continue
        }
        var nw: u64 = 0
        var fw: u64 = 0
        writes_of(c, body, x, &nw, &fw)
        var lo: u64 = 0
        var hi: u64 = 0
        if (nw != 1 || !hull(c, x, &lo, &hi)) {
            continue
        }
        if (fw != lo) {
            continue
        }
        if (!written_between(c, body, y, lo, hi)) {
            return 1
        }
    }
    return 0
}

fn written_between(c: ptr<C>, head: u64, v: u64, lo: u64, hi: u64) -> bool {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var w: u64 = NONE
        if (kd == N_VARDECL) {
            w = vindex(c, get(p, k, 2))
        }
        if (kd == N_ASSIGN) {
            w = vindex(c, get(p, get(p, k, 4), 2))
        }
        var at: u64 = vget(&c[0].pos, k)
        if (w == v && lo <= at && at <= hi) {
            return 1
        }
        if (kd == N_LOOP && (written_between(c, get(p, k, 5), v, lo, hi) || written_between(c, get(p, k, 6), v, lo, hi))) {
            return 1
        }
        if (kd == N_IF && (written_between(c, get(p, k, 5), v, lo, hi) || written_between(c, get(p, k, 6), v, lo, hi))) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

fn sources_of(c: ptr<C>, v: u64) -> u64 {
    var last: u64 = NONE
    var all: u64 = 0
    copy_of(c, get(c[0].p, c[0].f, 5), v, &last, &all)
    return all
}

// toutes deux vivantes quelque part en même temps (exactement)
fn overlap(c: ptr<C>, a: u64, b: u64) -> bool {
    if (same_value(c, a, b)) {
        return 0
    }
    var lo: u64 = 0
    var hi: u64 = 0
    var n: u64 = pieces_meet(c, a, b, &lo, &hi)
    if (n != 1 || lo != hi) {
        return n != 0
    }
    var at: u64 = lo                           // une seule position : l'une finit où l'autre commence ?
    var first: u64 = b
    var then: u64 = a
    if (ends_at(c, a, at) && starts_at(c, b, at)) {
        first = a
        then = b
    }
    if (!(ends_at(c, first, at) && starts_at(c, then, at))) {
        return 1
    }
    return (sources_of(c, then) & (1 << first)) == 0  // la copie lit la source, puis écrit le même registre
}

// la valeur rendue (return x) : dans rax, sans copie (exprs._return_hints)
fn returned_names(c: ptr<C>, head: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = 0
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_RETURN && get(p, k, 4) != NIL && get(p, get(p, k, 4), 0) == N_NAME) {
            out = out | (1 << vindex(c, get(p, get(p, k, 4), 2)))
        }
        if (kd == N_LOOP) {
            out = out | returned_names(c, get(p, k, 5)) | returned_names(c, get(p, k, 6))
        }
        if (kd == N_IF) {
            out = out | returned_names(c, get(p, k, 5)) | returned_names(c, get(p, k, 6))
        }
        k = get(p, k, 7)
    }
    return out
}

fn allocate(c: ptr<C>) {
    var holders: u64 = 0                       // les variables qui ont un registre (bits)
    var nparams: u64 = 0
    var params_regs: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1) {
            if (nparams == 6) {
                unsupported("plus de six paramètres")
            }
            c[0].vreg[v] = abi_reg(nparams)
            params_regs = params_regs | (1 << abi_reg(nparams))
            holders = holders | (1 << v)
            nparams += 1
        }
    }
    var wanted: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 0) {
            wanted += 1
        }
    }
    var free: u64 = 0
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        if ((params_regs & (1 << pool_reg(k))) == 0) {
            free += 1
        }
    }
    var kept: u64 = NONE                       // trop de variables : un registre reste libre pour les calculs
    if (wanted > free) {
        var k: u64 = NPOOL
        while (k > 0 && kept == NONE) {
            k -= 1
            if ((params_regs & (1 << pool_reg(k))) == 0) {
                kept = pool_reg(k)
            }
        }
    }
    var hints: u64 = returned_names(c, get(c[0].p, c[0].f, 5))
    for (var n: u64 = 0; n < c[0].nv; n += 1) {   // dans l'ordre des déclarations
        if (c[0].vparam[n] == 1) {
            continue
        }
        var forbid: u64 = 0
        if (kept != NONE) {
            forbid = 1 << kept
        }
        var used: u64 = 0
        for (var o: u64 = 0; o < c[0].nv; o += 1) {
            if ((holders & (1 << o)) == 0) {
                continue
            }
            used = used | (1 << c[0].vreg[o])
            if (overlap(c, o, n)) {
                forbid = forbid | (1 << c[0].vreg[o])
            }
        }
        var hint: u64 = NONE
        if ((hints & (1 << n)) != 0) {
            hint = R_AX
        }
        var srcs: u64 = sources_of(c, n)
        if (srcs != 0) {                       // une copie : le registre d'une source qui ne la chevauche pas
            for (var o: u64 = 0; o < c[0].nv; o += 1) {
                if ((holders & (1 << o)) != 0 && (srcs & (1 << o)) != 0 && !overlap(c, o, n)) {
                    hint = c[0].vreg[o]
                    break
                }
            }
        } else {                               // la source d'une copie déjà placée : le même registre
            for (var o: u64 = 0; o < c[0].nv; o += 1) {
                if ((holders & (1 << o)) != 0 && (sources_of(c, o) & (1 << n)) != 0 && in_pool(c[0].vreg[o])) {
                    hint = c[0].vreg[o]
                    break
                }
            }
        }
        var reg: u64 = NONE
        if (hint != NONE && in_pool(hint) && (forbid & (1 << hint)) == 0) {
            reg = hint
        }
        for (var k: u64 = 0; k < NPOOL && reg == NONE; k += 1) {
            var r: u64 = pool_reg(k)
            if ((forbid & (1 << r)) == 0 && (used & (1 << r)) == 0) {
                reg = r
            }
        }
        for (var k: u64 = 0; k < NPOOL && reg == NONE; k += 1) {
            var r: u64 = pool_reg(k)
            if ((forbid & (1 << r)) == 0) {
                reg = r
            }
        }
        if (reg == NONE) {
            unsupported("une variable sans registre (spill)")
        }
        c[0].vreg[n] = reg
        holders = holders | (1 << n)
    }
}

fn in_pool(r: u64) -> bool {
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        if (pool_reg(k) == r) {
            return 1
        }
    }
    return 0
}

// --- les textes, comme str() des nœuds Python ---------------------------------------------------

fn put_signed(p: ptr<P>, v: u64, negative: u64) {
    if (negative != 0) {
        put_byte(p, '-')
        put_number(p, 0 - v)
    } else {
        put_number(p, v)
    }
}

// la précédence d'un opérateur (syntax.PRECEDENCE)
fn precedence(op: slice<u8>) -> u64 {
    if (word_is(op, "|")) {
        return 1
    }
    if (word_is(op, "^")) {
        return 2
    }
    if (word_is(op, "&")) {
        return 3
    }
    if (word_is(op, "<<") || word_is(op, ">>")) {
        return 4
    }
    if (word_is(op, "+") || word_is(op, "-")) {
        return 5
    }
    if (word_is(op, "*") || word_is(op, "/") || word_is(op, "%")) {
        return 6
    }
    return 0
}

fn commutative(op: slice<u8>) -> bool {
    if (word_is(op, "+") || word_is(op, "*") || word_is(op, "&")) {
        return 1
    }
    return word_is(op, "|") || word_is(op, "^")
}

fn plain_op(op: slice<u8>) -> bool {
    return precedence(op) != 0
}

fn put_side(p: ptr<P>, e: u64, outer: slice<u8>, right: u64) {
    if (get(p, e, 0) == N_BINOP) {
        var inner: slice<u8> = text_of(p, get(p, e, 2))
        if (plain_op(inner)) {
            var pi: u64 = precedence(inner)
            var po: u64 = precedence(outer)
            var wrap: u64 = 0
            if (pi < po) {
                wrap = 1
            }
            if (right == 1 && pi == po && !commutative(outer)) {
                wrap = 1
            }
            if (wrap == 1) {
                put_byte(p, '(')
                put_expr(p, e)
                put_byte(p, ')')
                return
            }
        }
    }
    put_expr(p, e)
}

fn put_expr(p: ptr<P>, e: u64) {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        put_ref(p, get(p, e, 2))
        return
    }
    if (kd == N_IMM) {
        put_signed(p, get(p, e, 2), get(p, e, 3))
        return
    }
    if (kd == N_BINOP) {
        var op: slice<u8> = text_of(p, get(p, e, 2))
        if (!plain_op(op)) {
            unsupported("une opération écrite en fonction (min, max, fma...)")
        }
        put_side(p, get(p, e, 4), op, 0)
        put_byte(p, ' ')
        put_ref(p, get(p, e, 2))
        put_byte(p, ' ')
        put_side(p, get(p, e, 5), op, 1)
        return
    }
    if (kd == N_COND) {
        if (get(p, e, 6) != 0) {
            put_str(p, "signed ")
        }
        put_expr(p, get(p, e, 4))
        put_byte(p, ' ')
        put_ref(p, get(p, e, 2))
        put_byte(p, ' ')
        put_expr(p, get(p, e, 5))
        return
    }
    if (kd == N_BOOLOP) {
        put_byte(p, '(')
        put_expr(p, get(p, e, 4))
        put_byte(p, ' ')
        put_ref(p, get(p, e, 2))
        put_byte(p, ' ')
        put_expr(p, get(p, e, 5))
        put_byte(p, ')')
        return
    }
    if (kd == N_NOT) {
        var inner: u64 = get(p, e, 4)
        if (get(p, inner, 0) == N_COND) {
            put_str(p, "!(")
            put_expr(p, inner)
            put_byte(p, ')')
        } else {
            put_byte(p, '!')
            put_expr(p, inner)
        }
        return
    }
    unsupported("une expression hors du premier jalon")
}

// str(stmt) : x = v, x += v, return v
fn stmt_text(p: ptr<P>, st: u64) -> u64 {
    var m: u64 = mark(p)
    var kd: u64 = get(p, st, 0)
    if (kd == N_VARDECL) {
        put_ref(p, get(p, st, 2))
        put_str(p, " = ")
        put_expr(p, get(p, st, 4))
    } else if (kd == N_ASSIGN) {
        put_expr(p, get(p, st, 4))
        put_byte(p, ' ')
        put_ref(p, get(p, st, 2))
        put_str(p, "= ")
        put_expr(p, get(p, st, 5))
    } else if (get(p, st, 4) == NIL) {
        put_str(p, "return")
    } else {
        put_str(p, "return ")
        put_expr(p, get(p, st, 4))
    }
    return since(p, m)
}

// --- les instructions --------------------------------------------------------------------------

fn reg_op(p: ptr<P>, r: u64, bits: u64) -> u64 {
    return node(p, O_REG, 0, r, bits, 0, 0, 0)
}

fn imm_op(p: ptr<P>, v: u64, negative: u64) -> u64 {
    return node(p, O_IMM, 0, v, negative, 0, 0, 0)
}

// un opérande comme le texte des instructions le montre : la variable qui occupe le registre
fn put_operand(c: ptr<C>, o: u64) {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, o, 0)
    if (kd == O_IMM) {
        put_signed(p, get(p, o, 2), get(p, o, 3))
        return
    }
    var r: u64 = get(p, o, 2)
    var who: u64 = c[0].owner[r]
    if (kd == O_MEM) {
        put_byte(p, '[')
        put_operand(c, reg_op(p, r, 64))
        var d: u64 = get(p, o, 3)
        if ((d >> 63) == 1) {
            put_str(p, " - ")
            put_number(p, 0 - d)
        } else {
            put_str(p, " + ")
            put_number(p, d)
        }
        put_byte(p, ']')
        return
    }
    if ((c[0].lent & (1 << r)) != 0 || who == NONE) {
        var shown: slice<u8> = reg_name(r, get(p, o, 3))
        put_str(p, shown)
        return
    }
    if (who == SELF) {
        var self_name: slice<u8> = reg64(r)
        put_str(p, self_name)
        return
    }
    put_ref(p, c[0].vname[who])
}

fn instr(c: ptr<C>, kind: u64, mnemonic: slice<u8>, ops: u64, line: u64, origin: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var mn: u64 = word_ref(p, mnemonic)
    var m: u64 = mark(p)
    put_ref(p, mn)
    var o: u64 = ops
    var first: u64 = 1
    while (o != NIL) {
        if (first == 1) {
            put_byte(p, ' ')
        } else {
            put_str(p, ", ")
        }
        first = 0
        put_operand(c, o)
        o = get(p, o, 7)
    }
    return node(p, kind, line, mn, since(p, m), ops, origin, P_NONE)
}

fn emit(c: ptr<C>, mnemonic: slice<u8>, ops: u64) {
    c[0].out = append(c[0].p, c[0].out, instr(c, I_INSTR, mnemonic, ops, c[0].line, c[0].origin))
}

fn emit2(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64) {
    set(c[0].p, a, 7, b)
    emit(c, mnemonic, a)
}

fn emit3(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64, d: u64) {
    set(c[0].p, a, 7, b)
    set(c[0].p, b, 7, d)
    emit(c, mnemonic, a)
}

// --- les temporaires (sema._Fn.temp) -----------------------------------------------------------

fn live_here(c: ptr<C>, v: u64) -> bool {
    var p: ptr<P> = c[0].p
    if (c[0].returned != NONE) {
        return (c[0].returned & (1 << v)) != 0
    }
    var s: u64 = c[0].seg[v]
    if (s == NIL) {
        return 1
    }
    while (s != NIL) {
        if (get(p, s, 2) <= c[0].at && c[0].at <= get(p, s, 3)) {
            return 1
        }
        s = get(p, s, 7)
    }
    return 0
}

// les registres de variables dont aucune ne vit ici
fn dead_here(c: ptr<C>) -> u64 {
    if (c[0].at == NONE) {
        return 0
    }
    var seen: u64 = 0
    var held: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        var bit: u64 = 1 << c[0].vreg[v]
        seen = seen | bit
        if (live_here(c, v)) {
            held = held | bit
        }
    }
    return seen & (held ^ 0xFFFFFFFFFFFFFFFF) & (c[0].temps ^ 0xFFFFFFFFFFFFFFFF)
}

fn temp(c: ptr<C>) -> u64 {
    var busy: u64 = c[0].reserved | c[0].temps
    for (var r: u64 = 0; r < NREG; r += 1) {
        if (c[0].owner[r] != NONE) {
            busy = busy | (1 << r)
        }
    }
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        var r: u64 = pool_reg(k)
        if ((busy & (1 << r)) == 0) {
            c[0].temps = c[0].temps | (1 << r)
            return r
        }
    }
    var dead: u64 = dead_here(c)
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        var r: u64 = pool_reg(k)
        if ((dead & (1 << r)) != 0) {
            c[0].lent = c[0].lent | (1 << r)
            c[0].temps = c[0].temps | (1 << r)
            return r
        }
    }
    unsupported("plus de registre libre pour un résultat intermédiaire")
    return 0
}

fn release(c: ptr<C>, r: u64) {
    var keep: u64 = (1 << r) ^ 0xFFFFFFFFFFFFFFFF
    c[0].temps = c[0].temps & keep
    c[0].lent = c[0].lent & keep
}

// --- les expressions entières (exprs.Lowerer : gen_int, int_binop, int_apply) -------------------

fn var_of(c: ptr<C>, e: u64) -> u64 {
    var v: u64 = vindex(c, get(c[0].p, e, 2))
    if (v == NONE) {
        unsupported("un nom qui n'est pas une variable de la fonction")
    }
    return v
}

fn reg_of(c: ptr<C>, e: u64) -> u64 {
    return c[0].vreg[var_of(c, e)]
}

// les registres que l'expression lit (bits)
fn regs_read(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        return 1 << reg_of(c, e)
    }
    if (kd == N_BINOP) {
        return regs_read(c, get(p, e, 4)) | regs_read(c, get(p, e, 5))
    }
    return 0
}

fn is_kind(p: ptr<P>, e: u64, kd: u64) -> bool {
    return get(p, e, 0) == kd
}

fn op_is(p: ptr<P>, e: u64, w: slice<u8>) -> bool {
    var op: slice<u8> = text_of(p, get(p, e, 2))
    return word_is(op, w)
}

fn fits32(p: ptr<P>, e: u64) -> bool {
    var v: u64 = get(p, e, 2)
    if (get(p, e, 3) != 0) {
        return v >= 0xFFFFFFFF80000000
    }
    return v < 0x80000000
}

fn int_simple(c: ptr<C>, e: u64) -> bool {
    var p: ptr<P> = c[0].p
    if (is_kind(p, e, N_NAME)) {
        return 1
    }
    return is_kind(p, e, N_IMM) && fits32(p, e)
}

fn operand(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (is_kind(p, e, N_NAME)) {
        return reg_op(p, reg_of(c, e), 64)
    }
    if (is_kind(p, e, N_IMM)) {
        return imm_op(p, get(p, e, 2), get(p, e, 3))
    }
    unsupported("un opérande hors du premier jalon")
    return 0
}

// k pour une constante 2^k (k >= 1), sinon 0
fn log2_of(p: ptr<P>, e: u64) -> u64 {
    if (!is_kind(p, e, N_IMM) || get(p, e, 3) != 0) {
        return 0
    }
    var v: u64 = get(p, e, 2)
    if (v <= 1 || (v & (v - 1)) != 0) {
        return 0
    }
    var k: u64 = 0
    while (v > 1) {
        v = v >> 1
        k += 1
    }
    return k
}

fn gen_int(c: ptr<C>, e: u64, t: u64) {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_BINOP) {
        int_binop(c, e, t)
        return
    }
    if (kd == N_IMM && get(p, e, 2) == 0) {
        emit2(c, "xor", reg_op(p, t, 32), reg_op(p, t, 32))  // l'idiome du zéro
        return
    }
    if (kd == N_NAME && reg_of(c, e) == t) {
        return
    }
    if (kd == N_NAME || kd == N_IMM) {
        emit2(c, "mov", reg_op(p, t, 64), operand(c, e))
        return
    }
    unsupported("une expression hors du premier jalon")
}

fn int_apply(c: ptr<C>, op: u64, t: u64, rhs: u64) {
    var p: ptr<P> = c[0].p
    var o: slice<u8> = text_of(p, op)
    var mnemonic: slice<u8> = "add"
    if (word_is(o, "-")) {
        mnemonic = "sub"
    } else if (word_is(o, "*")) {
        mnemonic = "imul"
    } else if (word_is(o, "&")) {
        mnemonic = "and"
    } else if (word_is(o, "|")) {
        mnemonic = "or"
    } else if (word_is(o, "^")) {
        mnemonic = "xor"
    } else if (word_is(o, "<<")) {
        mnemonic = "shl"
    } else if (!word_is(o, "+")) {
        unsupported("un opérateur hors du premier jalon (/, %, comparaison...)")
    }
    if (int_simple(c, rhs)) {
        emit2(c, mnemonic, reg_op(p, t, 64), operand(c, rhs))
        return
    }
    var tmp: u64 = temp(c)
    gen_int(c, rhs, tmp)
    emit2(c, mnemonic, reg_op(p, t, 64), reg_op(p, tmp, 64))
    release(c, tmp)
}

// x & m, (x >> k) & m, m = 2^n - 1 : le champ sans copier x (exprs.Lowerer.bitfield)
fn bitfield(c: ptr<C>, e: u64, t: u64) -> bool {
    var p: ptr<P> = c[0].p
    var rhs: u64 = get(p, e, 5)
    if (!op_is(p, e, "&") || !is_kind(p, rhs, N_IMM) || get(p, rhs, 3) != 0) {
        return 0
    }
    var m: u64 = get(p, rhs, 2)
    var n: u64 = 0
    while (n < 64 && (m >> n) != 0) {
        n += 1
    }
    if (m == 0 || n > 32 || m != (1 << n) - 1) {
        return 0
    }
    var src: u64 = get(p, e, 4)
    var k: u64 = 0
    if (is_kind(p, src, N_BINOP) && op_is(p, src, ">>") && is_kind(p, get(p, src, 5), N_IMM)) {
        var by: u64 = get(p, src, 5)
        k = get(p, by, 2)
        if (get(p, by, 3) != 0 || k == 0 || k >= 64 || k + n > 64) {
            return 0
        }
        src = get(p, src, 4)
    }
    if (!is_kind(p, src, N_NAME)) {
        return 0
    }
    var width: u64 = 0
    if (n == 8 || n == 16 || n == 32) {
        width = n
    }
    if (k == 0 && width == 0) {
        return 0
    }
    var sc: u64 = reg_of(c, src)
    if (k == 0) {
        if (width == 32) {
            emit2(c, "mov", reg_op(p, t, 32), reg_op(p, sc, 32))
        } else {
            emit2(c, "movzx", reg_op(p, t, 32), reg_op(p, sc, width))
        }
        return 1
    }
    if (k == 8 && n == 8 && sc <= 3 && t <= 7) {   // ah..dh : sans préfixe REX
        emit2(c, "movzx", reg_op(p, t, 32), reg_op(p, sc, 9))
        return 1
    }
    emit3(c, "rorx", reg_op(p, t, 64), reg_op(p, sc, 64), imm_op(p, k, 0))
    if (width == 32) {
        emit2(c, "mov", reg_op(p, t, 32), reg_op(p, t, 32))
    } else if (width != 0) {
        emit2(c, "movzx", reg_op(p, t, 32), reg_op(p, t, width))
    } else {
        emit2(c, "and", reg_op(p, t, 64), imm_op(p, m, 0))
    }
    return 1
}

fn shift_by_imm(p: ptr<P>, e: u64, w: slice<u8>) -> bool {
    return is_kind(p, e, N_BINOP) && op_is(p, e, w) && is_kind(p, get(p, e, 4), N_NAME) && is_kind(p, get(p, e, 5), N_IMM)
}

fn imm_is(p: ptr<P>, e: u64, v: u64) -> bool {
    return is_kind(p, e, N_IMM) && get(p, e, 3) == 0 && get(p, e, 2) == v
}

// c & 63 : c, sinon NIL
fn masked63(p: ptr<P>, e: u64) -> u64 {
    if (is_kind(p, e, N_BINOP) && op_is(p, e, "&") && imm_is(p, get(p, e, 5), 63)) {
        return get(p, e, 4)
    }
    return NIL
}

fn turning_way(p: ptr<P>, main: u64, other: u64) -> bool {
    if (!is_kind(p, main, N_BINOP) || !is_kind(p, other, N_BINOP)) {
        return 0
    }
    var mo: slice<u8> = text_of(p, get(p, main, 2))
    var oo: slice<u8> = text_of(p, get(p, other, 2))
    var shifts: u64 = 0
    if ((word_is(mo, "<<") && word_is(oo, ">>")) || (word_is(mo, ">>") && word_is(oo, "<<"))) {
        shifts = 1
    }
    var a: u64 = get(p, main, 4)
    var b: u64 = get(p, other, 4)
    if (shifts == 0 || !is_kind(p, a, N_NAME) || !is_kind(p, b, N_NAME)) {
        return 0
    }
    if (!same_text(p, get(p, a, 2), get(p, b, 2))) {
        return 0
    }
    var k: u64 = masked63(p, get(p, main, 5))
    var left: u64 = masked63(p, get(p, other, 5))
    if (k == NIL || left == NIL || !is_kind(p, left, N_BINOP) || !op_is(p, left, "-") || !imm_is(p, get(p, left, 4), 64)) {
        return 0
    }
    var inner: u64 = masked63(p, get(p, left, 5))
    if (inner == NIL) {
        inner = get(p, left, 5)
    }
    return is_kind(p, k, N_NAME) && is_kind(p, inner, N_NAME) && same_text(p, get(p, k, 2), get(p, inner, 2))
}

// (x << (k & 63)) | (x >> ((64 - k) & 63)), dans un sens ou l'autre (exprs.turning)
fn turning(p: ptr<P>, e: u64) -> bool {
    if (!is_kind(p, e, N_BINOP) || !op_is(p, e, "|")) {
        return 0
    }
    return turning_way(p, get(p, e, 4), get(p, e, 5)) || turning_way(p, get(p, e, 5), get(p, e, 4))
}

fn int_binop(c: ptr<C>, e: u64, t: u64) {
    var p: ptr<P> = c[0].p
    var op: slice<u8> = text_of(p, get(p, e, 2))
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    if (turning(p, e)) {
        unsupported("une rotation par une variable (rol)")
    }
    var tbit: u64 = 1 << t
    if ((regs_read(c, rhs) & tbit) != 0) {
        if (commutative(op) && (regs_read(c, lhs) & tbit) == 0) {
            var x: u64 = lhs
            lhs = rhs
            rhs = x
        } else if (is_kind(p, lhs, N_NAME) && reg_of(c, lhs) == t && precedence(op) >= 1 && !word_is(op, "<<") && !word_is(op, ">>") && !word_is(op, "*")) {
            int_apply(c, get(p, e, 2), t, rhs)   // x = x op (... x ...) : la droite à part, puis op sur x
            return
        } else {
            var tmp: u64 = temp(c)
            int_binop(c, e, tmp)
            emit2(c, "mov", reg_op(p, t, 64), reg_op(p, tmp, 64))
            release(c, tmp)
            return
        }
    }
    if (word_is(op, "*")) {
        var k: u64 = log2_of(p, rhs)
        var other: u64 = lhs
        if (is_kind(p, lhs, N_IMM)) {
            k = log2_of(p, lhs)
            other = rhs
        }
        if (k != 0 && k < 64) {                // x * 2^k : shl
            var by: u64 = node(p, N_IMM, 0, k, 0, 0, 0, 0)
            var sh: u64 = node(p, N_BINOP, 0, word_ref(p, "<<"), 0, other, by, 0)
            int_binop(c, sh, t)
            return
        }
    }
    if (bitfield(c, e, t)) {
        return
    }
    if (word_is(op, "|")) {                    // (x << a) | (x >> b), a + b = 64 : rorx
        var left: u64 = lhs
        var right: u64 = rhs
        if (is_kind(p, left, N_BINOP) && op_is(p, left, ">>")) {
            left = rhs
            right = lhs
        }
        if (shift_by_imm(p, left, "<<") && shift_by_imm(p, right, ">>")) {
            var a: u64 = get(p, left, 5)
            var b: u64 = get(p, right, 5)
            var same: bool = same_text(p, get(p, get(p, left, 4), 2), get(p, get(p, right, 4), 2))
            if (same && get(p, a, 3) == 0 && get(p, b, 3) == 0 && get(p, a, 2) > 0 && get(p, b, 2) > 0 && get(p, a, 2) + get(p, b, 2) == 64) {
                emit3(c, "rorx", reg_op(p, t, 64), reg_op(p, reg_of(c, get(p, left, 4)), 64), imm_op(p, get(p, b, 2), 0))
                return
            }
        }
    }
    if (!plain_op(op) || word_is(op, "/") || word_is(op, "%")) {
        unsupported("un opérateur hors du premier jalon (/, %, min, max...)")
    }
    gen_int(c, lhs, t)
    if ((word_is(op, "<<") || word_is(op, ">>")) && is_kind(p, rhs, N_IMM)) {
        var mn: slice<u8> = "shl"
        if (word_is(op, ">>")) {
            mn = "shr"
        }
        emit2(c, mn, reg_op(p, t, 64), imm_op(p, get(p, rhs, 2) & 63, 0))
        return
    }
    if (word_is(op, "<<") || word_is(op, ">>")) {  // par une variable : shlx (BMI2)
        var mx: slice<u8> = "shlx"
        if (word_is(op, ">>")) {
            mx = "shrx"
        }
        if (is_kind(p, rhs, N_NAME)) {
            emit3(c, mx, reg_op(p, t, 64), reg_op(p, t, 64), operand(c, rhs))
            return
        }
        var tmp2: u64 = temp(c)
        gen_int(c, rhs, tmp2)
        emit3(c, mx, reg_op(p, t, 64), reg_op(p, t, 64), reg_op(p, tmp2, 64))
        release(c, tmp2)
        return
    }
    int_apply(c, get(p, e, 2), t, rhs)
}

// --- les instructions du source (sema._lower_block) ---------------------------------------------

fn focus(c: ptr<C>, e: u64) {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = var_of(c, e)
        c[0].owner[c[0].vreg[v]] = v
        return
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP) {
        focus(c, get(p, e, 4))
        focus(c, get(p, e, 5))
        return
    }
    if (kd == N_NOT) {
        focus(c, get(p, e, 4))
    }
}

// chaque nom une fois, dans l'ordre de sa première lecture (sema._focus d'un return)
fn focus_once(c: ptr<C>, e: u64) {
    var order: [u64; 64]
    var n: u64 = 0
    first_reads(c, e, &order[0], &n)
    for (var j: u64 = 0; j < n; j += 1) {
        c[0].owner[c[0].vreg[order[j]]] = order[j]
    }
}

fn first_reads(c: ptr<C>, e: u64, order: ptr<u64>, n: ptr<u64>) {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = var_of(c, e)
        for (var j: u64 = 0; j < n[0]; j += 1) {
            if (order[j] == v) {
                return
            }
        }
        order[n[0]] = v
        n[0] += 1
    } else if (kd == N_BINOP) {
        first_reads(c, get(p, e, 4), order, n)
        first_reads(c, get(p, e, 5), order, n)
    }
}

// les instructions sans pos reçoivent celle-ci (dans les boucles aussi)
fn tag(p: ptr<P>, head: u64, pos: u64) {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if ((kd == I_INSTR || kd == I_BR0 || kd == I_BR1) && get(p, k, 6) == P_NONE) {
            set(p, k, 6, pos)
        }
        if (kd == I_LOOP) {
            tag(p, get(p, k, 4), pos)
        }
        k = get(p, k, 7)
    }
}

fn label_ref(c: ptr<C>, what: slice<u8>, k: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var m: u64 = mark(p)
    put_str(p, ".L")
    put_ref(p, c[0].fname)
    put_byte(p, '_')
    put_str(p, what)
    put_number(p, k)
    return since(p, m)
}

fn ir_label(c: ptr<C>, l: u64) -> u64 {
    return node(c[0].p, I_LABEL, 0, l, 0, 0, 0, 0)
}

fn new_label(c: ptr<C>, what: slice<u8>) -> u64 {
    var k: u64 = c[0].if_count
    c[0].if_count += 1
    return label_ref(c, what, k)
}

fn jump_name(op: slice<u8>, inverse: u64) -> slice<u8> {
    var ops: slice<u8> = "<   <=  >   >=  ==  !=  "
    var direct: slice<u8> = "jb  jbe ja  jae je  jne "
    var inverted: slice<u8> = "jae ja  jbe jb  jne je  "
    var names: slice<u8> = direct
    if (inverse == 1) {
        names = inverted
    }
    for (var k: u64 = 0; k < 6; k += 1) {
        var n: u64 = 2
        if (ops[k * 4 + 1] == ' ') {
            n = 1
        }
        if (op.len == n && op[0] == ops[k * 4] && (n == 1 || op[1] == ops[k * 4 + 1])) {
            var len: u64 = 3
            if (names[k * 4 + 2] == ' ') {
                len = 2
            }
            return names[k * 4..k * 4 + len]
        }
    }
    unsupported("une comparaison inconnue")
    return names[0..2]
}

fn mirrored(p: ptr<P>, op: u64) -> u64 {
    var o: slice<u8> = text_of(p, op)
    if (word_is(o, "<")) {
        return word_ref(p, ">")
    }
    if (word_is(o, ">")) {
        return word_ref(p, "<")
    }
    if (word_is(o, "<=")) {
        return word_ref(p, ">=")
    }
    if (word_is(o, ">=")) {
        return word_ref(p, "<=")
    }
    return op
}

fn negated(p: ptr<P>, op: u64) -> u64 {
    var o: slice<u8> = text_of(p, op)
    if (word_is(o, "<")) {
        return word_ref(p, ">=")
    }
    if (word_is(o, ">=")) {
        return word_ref(p, "<")
    }
    if (word_is(o, "<=")) {
        return word_ref(p, ">")
    }
    if (word_is(o, ">")) {
        return word_ref(p, "<=")
    }
    if (word_is(o, "==")) {
        return word_ref(p, "!=")
    }
    return word_ref(p, "==")
}

// plus de ! : la comparaison contraire, De Morgan pour && et || (sema.normalize)
fn normalize(p: ptr<P>, e: u64, negate: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NOT) {
        return normalize(p, get(p, e, 4), 1 - negate)
    }
    if (kd == N_BOOLOP) {
        var op: u64 = get(p, e, 2)
        if (negate == 1) {
            var o: slice<u8> = text_of(p, op)
            if (word_is(o, "&&")) {
                op = word_ref(p, "||")
            } else {
                op = word_ref(p, "&&")
            }
        }
        var l: u64 = normalize(p, get(p, e, 4), negate)
        var r: u64 = normalize(p, get(p, e, 5), negate)
        return node(p, N_BOOLOP, get(p, e, 1), op, 0, l, r, 0)
    }
    if (kd != N_COND) {
        unsupported("une condition hors du premier jalon")
    }
    if (get(p, e, 6) != 0) {
        unsupported("une comparaison signée")
    }
    if (negate == 1) {
        return node(p, N_COND, get(p, e, 1), negated(p, get(p, e, 2)), 0, get(p, e, 4), get(p, e, 5), 0)
    }
    return e
}

fn side_ok(p: ptr<P>, e: u64) -> bool {
    return is_kind(p, e, N_NAME) || (is_kind(p, e, N_IMM) && fits32(p, e))
}

// saute à target quand c vaut when ; && et || s'arrêtent dès que le résultat est connu
fn cond_jumps(c: ptr<C>, e: u64, target: u64, when: u64, text: u64, skip: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = NIL
    if (get(p, e, 0) == N_COND) {
        var lhs: u64 = get(p, e, 4)
        var rhs: u64 = get(p, e, 5)
        var op: u64 = get(p, e, 2)
        if (is_kind(p, lhs, N_IMM) && !is_kind(p, rhs, N_IMM)) {  // 5 < x : la constante en second
            lhs = get(p, e, 5)
            rhs = get(p, e, 4)
            op = mirrored(p, op)
        }
        c[0].out = NIL
        c[0].line = get(p, e, 1)
        var tl: u64 = NONE
        var tr: u64 = NONE
        var lop: u64 = NIL
        var rop: u64 = NIL
        var wide: u64 = 0                      // cmp prend un imm32 : une constante plus large, ou à gauche, d'abord dans un registre
        if (is_kind(p, lhs, N_IMM) || (is_kind(p, rhs, N_IMM) && !fits32(p, rhs))) {
            wide = 1
        }
        if (wide == 1 && is_kind(p, rhs, N_IMM) && is_kind(p, lhs, N_BINOP)) {
            // (p7 >> p6) * x < (1 << 40) : l'expression d'abord (comparée à 0, pour son texte), puis la constante
            c[0].origin = cond_text(p, lhs, op, imm_node(p, 0, 0))
            tl = temp(c)
            gen_int(c, lhs, tl)
            lop = reg_op(p, tl, 64)
            tr = temp(c)
            rop = imm_op(p, get(p, rhs, 2), get(p, rhs, 3))
            var ml: u64 = mark(p)
            var tn: slice<u8> = reg64(tr)
            put_str(p, "mov ")
            put_str(p, tn)
            put_str(p, ", ")
            put_signed(p, get(p, rhs, 2), get(p, rhs, 3))
            var load_text: u64 = since(p, ml)
            var load_ops: u64 = reg_op(p, tr, 64)
            set(p, load_ops, 7, rop)
            var load: u64 = node(p, I_INSTR, get(p, e, 1), word_ref(p, "mov"), load_text, load_ops, NONE, P_NONE)
            c[0].out = append(p, c[0].out, load)
            rop = reg_op(p, tr, 64)
        } else {
            c[0].origin = cond_text(p, lhs, op, rhs)
            if (wide == 1 && is_kind(p, lhs, N_IMM)) {
                tl = temp(c)
                emit2(c, "mov", reg_op(p, tl, 64), operand(c, lhs))
            }
            if (is_kind(p, rhs, N_IMM) && !fits32(p, rhs)) {
                tr = temp(c)
                emit2(c, "mov", reg_op(p, tr, 64), operand(c, rhs))
            }
            // un côté qui est une expression : calculé dans un temporaire, au moment du test
            if (tl == NONE && !side_ok(p, lhs)) {
                tl = temp(c)
                gen_int(c, lhs, tl)
            }
            if (tr == NONE && !side_ok(p, rhs)) {
                tr = temp(c)
                gen_int(c, rhs, tr)
            }
            if (tl != NONE) {
                lop = reg_op(p, tl, 64)
            } else {
                lop = operand(c, lhs)
            }
            if (tr != NONE) {
                rop = reg_op(p, tr, 64)
            } else {
                rop = operand(c, rhs)
            }
        }
        out = c[0].out
        var m: u64 = mark(p)                   // cmp : les opérandes tels qu'écrits, un temporaire par son registre
        put_str(p, "cmp ")
        if (tl != NONE) {
            var ln64: slice<u8> = reg64(tl)
            put_str(p, ln64)
        } else {
            put_expr(p, lhs)
        }
        put_str(p, ", ")
        if (tr != NONE) {
            var rn64: slice<u8> = reg64(tr)
            put_str(p, rn64)
        } else {
            put_expr(p, rhs)
        }
        var ops: u64 = lop
        set(p, ops, 7, rop)
        var cmp_text: u64 = since(p, m)
        var cmp: u64 = node(p, I_INSTR, get(p, e, 1), word_ref(p, "cmp"), cmp_text, ops, NONE, P_NONE)
        if (tl != NONE) {
            release(c, tl)
        }
        if (tr != NONE) {
            release(c, tr)
        }
        if (!flags_set(p, out, lop, rop)) {
            out = append(p, out, cmp)
        }
        var o: slice<u8> = text_of(p, op)
        var jn: slice<u8> = jump_name(o, 1 - when)
        var jmn: u64 = word_ref(p, jn)
        var m2: u64 = mark(p)
        put_ref(p, jmn)
        put_str(p, " <")
        put_ref(p, text)
        put_byte(p, '>')
        var kind: u64 = I_BR0
        if (when == 1) {
            kind = I_BR1
        }
        var lab: u64 = node(p, O_LABEL, 0, target, 0, 0, 0, 0)
        var jcc: u64 = node(p, kind, get(p, e, 1), jmn, since(p, m2), lab, NONE, P_NONE)
        return append(p, out, jcc)
    }
    var l: u64 = get(p, e, 4)
    var r: u64 = get(p, e, 5)
    var both: u64 = 0                          // && vrai, || faux : les deux doivent tenir
    if (op_is(p, e, "&&")) {
        if (when == 1) {
            both = 1
        }
    } else if (when == 0) {
        both = 1
    }
    if (both == 1) {
        var other: u64 = skip
        if (skip == NONE) {
            other = new_label(c, "cond")
        }
        out = cond_jumps(c, l, other, 1 - when, text, NONE)
        out = append(p, out, cond_jumps(c, r, target, when, text, skip))
        if (skip == NONE) {
            out = append(p, out, ir_label(c, other))
        }
        return out
    }
    out = cond_jumps(c, l, target, when, text, NONE)
    return append(p, out, cond_jumps(c, r, target, when, text, skip))
}

// and t, b ; cmp t, 0 : le and a mis les drapeaux que le cmp mettrait (sema._flags_set)
fn flags_set(p: ptr<P>, before: u64, lop: u64, rop: u64) -> bool {
    var last: u64 = last_of(p, before)
    if (last == NIL || get(p, last, 0) != I_INSTR || get(p, last, 5) == NONE) {
        return 0
    }
    if (!mnemonic_is(p, last, "and") && !mnemonic_is(p, last, "or") && !mnemonic_is(p, last, "xor")) {
        return 0
    }
    var r: u64 = reg64_of(p, lop)
    var dest: u64 = reg64_of(p, get(p, last, 4))
    if (r == NONE || dest != r || get(p, rop, 0) != O_IMM) {
        return 0
    }
    return get(p, rop, 2) == 0
}

// str(Cond) : a op b
fn cond_text(p: ptr<P>, lhs: u64, op: u64, rhs: u64) -> u64 {
    var m: u64 = mark(p)
    put_expr(p, lhs)
    put_byte(p, ' ')
    put_ref(p, op)
    put_byte(p, ' ')
    put_expr(p, rhs)
    return since(p, m)
}

fn worded(p: ptr<P>, word: slice<u8>, cond: u64) -> u64 {
    var m: u64 = mark(p)
    put_str(p, word)
    put_expr(p, cond)
    put_byte(p, ')')
    return since(p, m)
}

fn last_jumps(p: ptr<P>, head: u64) -> bool {
    var last: u64 = last_of(p, head)
    if (last == NIL || get(p, last, 0) != I_INSTR) {
        return 0
    }
    var mn: slice<u8> = text_of(p, get(p, last, 2))
    return word_is(mn, "jmp") || word_is(mn, "ret")
}

fn lower_if(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var k: u64 = c[0].if_count
    c[0].if_count += 1
    var else_label: u64 = label_ref(c, "else", k)
    var end_label: u64 = label_ref(c, "endif", k)
    var cond: u64 = normalize(p, get(p, st, 4), 0)
    var then: u64 = get(p, st, 5)
    var orelse: u64 = get(p, st, 6)
    if (orelse == NIL && then != NIL && get(p, then, 7) == NIL && c[0].depth > 0) {
        var only: u64 = get(p, then, 0)
        if (only == N_BREAK || only == N_CONTINUE) { // if (c) { break } : un seul saut conditionnel
            var d: u64 = c[0].depth - 1
            var target: u64 = NIL
            var word: slice<u8> = "break si ("
            if (only == N_BREAK) {
                c[0].lend[d] = 1
                target = label_ref(c, "end", c[0].lk[d])
            } else {
                c[0].lnext[d] = 1
                target = label_ref(c, "next", c[0].lk[d])
                word = "continue si ("
            }
            return cond_jumps(c, cond, target, 1, worded(p, word, get(p, st, 4)), NONE)
        }
    }
    var target2: u64 = end_label
    if (orelse != NIL) {
        target2 = else_label
    }
    var out: u64 = cond_jumps(c, cond, target2, 0, worded(p, "si non (", get(p, st, 4)), NONE)
    var body: u64 = lower_block(c, then)
    var body_jumps: bool = last_jumps(p, body)
    out = append(p, out, body)
    if (orelse != NIL) {
        if (!body_jumps) {
            var lab: u64 = node(p, O_LABEL, 0, end_label, 0, 0, 0, 0)
            var jmp: u64 = node(p, I_INSTR, get(p, st, 1), word_ref(p, "jmp"), word_ref(p, "jmp <fin du if>"), lab, NONE, P_NONE)
            out = append(p, out, jmp)
        }
        out = append(p, out, ir_label(c, else_label))
        out = append(p, out, lower_block(c, orelse))
    }
    return append(p, out, ir_label(c, end_label))
}

fn lower_loop(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var k: u64 = c[0].loop_count
    var label: u64 = label_ref(c, "loop", k)
    c[0].loop_count += 1
    if (c[0].depth == 32) {
        unsupported("plus de 32 boucles imbriquées")
    }
    var d: u64 = c[0].depth
    c[0].lk[d] = k
    c[0].lend[d] = 0
    c[0].lnext[d] = 0
    c[0].depth += 1
    var body: u64 = lower_block(c, get(p, st, 5))
    c[0].depth -= 1
    if (c[0].lnext[d] == 1) {
        body = append(p, body, ir_label(c, label_ref(c, "next", k)))
    }
    body = append(p, body, lower_block(c, get(p, st, 6)))
    c[0].at = NONE                             // le test : à la fin du corps
    var cond: u64 = normalize(p, get(p, st, 4), 0)
    var last: u64 = cond
    while (get(p, last, 0) == N_BOOLOP && op_is(p, last, "&&")) {
        last = get(p, last, 5)
    }
    if (get(p, last, 0) == N_BOOLOP) {
        unsupported("une condition de boucle finie par ||")
    }
    focus(c, get(p, st, 4))
    var end_label: u64 = label_ref(c, "end", k)
    body = append(p, body, cond_jumps(c, cond, label, 1, word_ref(p, "début de boucle"), end_label))
    var out: u64 = node(p, I_LOOP, get(p, st, 1), label, 0, body, 0, 0)
    if (c[0].lend[d] == 1 || get(p, cond, 0) == N_BOOLOP) {
        set(p, out, 7, ir_label(c, end_label))
    }
    return out
}

fn lower_break(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (c[0].depth == 0) {
        unsupported("break hors d'une boucle")
    }
    var d: u64 = c[0].depth - 1
    var target: u64 = NIL
    var text: slice<u8> = "jmp <break: après la boucle>"
    var origin: slice<u8> = "break"
    if (get(p, st, 0) == N_BREAK) {
        c[0].lend[d] = 1
        target = label_ref(c, "end", c[0].lk[d])
    } else {
        c[0].lnext[d] = 1
        target = label_ref(c, "next", c[0].lk[d])
        text = "jmp <continue: test de la boucle>"
        origin = "continue"
    }
    var lab: u64 = node(p, O_LABEL, 0, target, 0, 0, 0, 0)
    return node(p, I_INSTR, get(p, st, 1), word_ref(p, "jmp"), word_ref(p, text), lab, word_ref(p, origin), P_NONE)
}

fn lower_assign(c: ptr<C>, st: u64, target: u64, op: u64, value: u64) -> u64 {
    var p: ptr<P> = c[0].p
    c[0].out = NIL
    c[0].line = get(p, st, 1)
    c[0].origin = stmt_text(p, st)
    var e: u64 = value
    var o: slice<u8> = text_of(p, op)
    if (o.len > 0) {
        e = node(p, N_BINOP, 0, op, 0, target, value, 0)
    }
    var tv: u64 = var_of(c, target)
    if (c[0].vflag[tv] == 1) {                 // un u8 (exprs.Lowerer.gen_typed)
        var t: u64 = c[0].vreg[tv]
        if (is_kind(p, e, N_IMM) && get(p, e, 2) != 0 && get(p, e, 3) == 0) {
            emit2(c, "mov", reg_op(p, t, 32), operand(c, e))
            return c[0].out
        }
        if (!canonical_u8(c, e)) {
            unsupported("un calcul sur un u8")
        }
    }
    gen_int(c, e, reg_of(c, target))
    return c[0].out
}

// une valeur déjà sous la forme 64 bits d'un u8 : une constante, un drapeau, & | ^ de telles valeurs
fn canonical_u8(c: ptr<C>, e: u64) -> bool {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM) {
        return 1
    }
    if (kd == N_NAME) {
        return c[0].vflag[var_of(c, e)] == 1
    }
    if (kd == N_BINOP && (op_is(p, e, "&") || op_is(p, e, "|") || op_is(p, e, "^"))) {
        return canonical_u8(c, get(p, e, 4)) && canonical_u8(c, get(p, e, 5))
    }
    return 0
}

fn lower_return(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    c[0].out = NIL
    c[0].line = get(p, st, 1)
    c[0].origin = stmt_text(p, st)
    var value: u64 = get(p, st, 4)
    if (value != NIL) {
        if (c[0].has_ret == 0) {
            unsupported("return avec une valeur sans type rendu")
        }
        var busy: u64 = 0
        if ((c[0].temps & 1) == 0) {
            busy = 1
            c[0].temps = c[0].temps | 1
        }
        gen_int(c, value, R_AX)
        if (busy == 1) {
            c[0].temps = c[0].temps & 0xFFFFFFFFFFFFFFFE
        }
    }
    emit(c, "ret", NIL)
    return c[0].out
}

fn lower_block(c: ptr<C>, head: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var nxt: u64 = get(p, k, 7)
        var kd: u64 = get(p, k, 0)
        var pos: u64 = vget(&c[0].pos, k)
        c[0].at = pos
        if (kd == N_LOOP) {
            c[0].at = NONE
        }
        c[0].returned = NONE
        if (kd == N_RETURN) {
            c[0].returned = reads(c, get(p, k, 4))
        }
        var got: u64 = NIL
        if (kd == N_VARDECL) {
            var v: u64 = vindex(c, get(p, k, 2))
            c[0].owner[c[0].vreg[v]] = v          // declare : la variable prend son registre
            if (get(p, k, 4) != NIL) {
                var name: u64 = node(p, N_NAME, get(p, k, 1), get(p, k, 2), 0, 0, 0, 0)
                got = lower_assign(c, k, name, word_ref(p, ""), get(p, k, 4))
            }
        } else if (kd == N_ASSIGN) {
            focus(c, get(p, k, 4))
            focus(c, get(p, k, 5))
            got = lower_assign(c, k, get(p, k, 4), get(p, k, 2), get(p, k, 5))
        } else if (kd == N_RETURN) {
            focus_once(c, get(p, k, 4))
            if (c[0].has_ret == 1) {             // le registre du résultat se montre lui-même
                var o: u64 = c[0].owner[R_AX]
                if (o == NONE || o == SELF || (c[0].returned & (1 << o)) == 0) {
                    c[0].owner[R_AX] = SELF
                }
            }
            got = lower_return(c, k)
        } else if (kd == N_IF) {
            focus(c, get(p, k, 4))
            got = lower_if(c, k)
        } else if (kd == N_LOOP) {
            got = lower_loop(c, k)
        } else {
            got = lower_break(c, k)
        }
        if (kd == N_LOOP) {
            tag(p, got, P_LOOP)
        } else {
            tag(p, got, pos)
        }
        out = append(p, out, got)
        k = nxt
    }
    return out
}

// --- mov d, s ; add d, k -> lea d, [s + k] (folds.fold_copies) ---------------------------------

fn instr_kind(p: ptr<P>, n: u64) -> bool {
    var kd: u64 = get(p, n, 0)
    return kd == I_INSTR || kd == I_BR0 || kd == I_BR1
}

fn mnemonic_is(p: ptr<P>, n: u64, w: slice<u8>) -> bool {
    var mn: slice<u8> = text_of(p, get(p, n, 2))
    return word_is(mn, w)
}

// aucune instruction à partir de n ne lit les drapeaux avant qu'une les écrive (dans la suite)
fn flags_dead(p: ptr<P>, n: u64) -> bool {
    var k: u64 = n
    while (k != NIL) {
        if (get(p, k, 0) != I_INSTR) {
            return 0                           // une étiquette, une boucle, un saut conditionnel
        }
        if (mnemonic_is(p, k, "jmp") || mnemonic_is(p, k, "ret")) {
            return 0
        }
        if (mnemonic_is(p, k, "add") || mnemonic_is(p, k, "sub") || mnemonic_is(p, k, "imul") || mnemonic_is(p, k, "cmp")) {
            return 1
        }
        if (mnemonic_is(p, k, "and") || mnemonic_is(p, k, "or") || mnemonic_is(p, k, "xor")) {
            return 1
        }
        if (mnemonic_is(p, k, "shl") || mnemonic_is(p, k, "shr")) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

fn reg64_of(p: ptr<P>, o: u64) -> u64 {
    if (o == NIL || get(p, o, 0) != O_REG || get(p, o, 3) != 64) {
        return NONE
    }
    return get(p, o, 2)
}

// "mov y, x" : y, puis x (les opérandes tels qu'écrits)
fn operand_text(p: ptr<P>, source: u64, second: u64) -> u64 {
    var s: slice<u8> = text_of(p, source)
    var a: u64 = 0
    while (s[a] != ' ') {
        a += 1
    }
    a += 1
    var comma: u64 = a
    while (s[comma] != ',') {
        comma += 1
    }
    var start: u64 = source >> 24
    if (second == 0) {
        return text_ref(start + a, comma - a)
    }
    return text_ref(start + comma + 2, s.len - comma - 2)
}

fn fold_copies(p: ptr<P>, head: u64) -> u64 {
    var out: u64 = head
    var prev: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        if (get(p, k, 0) == I_LOOP) {
            set(p, k, 4, fold_copies(p, get(p, k, 4)))
        }
        var nxt: u64 = get(p, k, 7)
        var folded: u64 = 0
        if (get(p, k, 0) == I_INSTR && get(p, k, 5) != NONE && mnemonic_is(p, k, "mov") && nxt != NIL && get(p, nxt, 0) == I_INSTR && get(p, nxt, 5) != NONE) {
            var dop: u64 = get(p, k, 4)
            var d: u64 = reg64_of(p, dop)
            var s: u64 = reg64_of(p, get(p, dop, 7))
            var add: u64 = 0
            if (mnemonic_is(p, nxt, "add")) {
                add = 1
            }
            var sub: u64 = 0
            if (mnemonic_is(p, nxt, "sub")) {
                sub = 1
            }
            var o1: u64 = get(p, nxt, 4)
            var o2: u64 = get(p, o1, 7)
            if (d != NONE && s != NONE && s != d && s != 4 && (add == 1 || sub == 1) && reg64_of(p, o1) == d && o2 != NIL && get(p, o2, 0) == O_IMM && flags_dead(p, get(p, nxt, 7))) {
                var v: u64 = get(p, o2, 2)
                if (sub == 1) {
                    v = 0 - v
                }
                var m: u64 = mark(p)
                put_str(p, "lea ")
                put_ref(p, operand_text(p, get(p, k, 3), 0))
                put_str(p, ", [")
                put_ref(p, operand_text(p, get(p, k, 3), 1))
                if ((v >> 63) == 1) {
                    put_str(p, " - ")
                    put_number(p, 0 - v)
                } else {
                    put_str(p, " + ")
                    put_number(p, v)
                }
                put_byte(p, ']')
                var lea_text: u64 = since(p, m)
                var dst: u64 = node(p, O_REG, 0, d, 64, 0, 0, 0)
                set(p, dst, 7, node(p, O_MEM, 0, s, v, 0, 0, 0))
                set(p, nxt, 2, word_ref(p, "lea"))
                set(p, nxt, 3, lea_text)
                set(p, nxt, 4, dst)
                if (prev == NIL) {             // le mov disparaît
                    out = nxt
                } else {
                    set(p, prev, 7, nxt)
                }
                folded = 1
            }
        }
        if (folded == 0 && get(p, k, 0) == I_INSTR && get(p, k, 5) != NONE && mnemonic_is(p, k, "mov")) {
            var md: u64 = reg64_of(p, get(p, k, 4))
            var ms: u64 = reg64_of(p, get(p, get(p, k, 4), 7))
            if (md != NONE && ms != NONE && md != ms && md != 4 && ms != 4) {
                var end: u64 = through(p, nxt, md, ms)
                if (end != NIL) {              // la copie meurt : ses accès passent par s
                    var dn: u64 = operand_text(p, get(p, k, 3), 0)
                    var sn: u64 = operand_text(p, get(p, k, 3), 1)
                    var j: u64 = nxt
                    while (j != get(p, end, 7)) {
                        set(p, j, 3, renamed_text(p, get(p, j, 3), dn, sn))
                        var o: u64 = get(p, j, 4)
                        while (o != NIL) {
                            if (get(p, o, 0) == O_MEM && get(p, o, 2) == md) {
                                set(p, o, 2, ms)
                            }
                            o = get(p, o, 7)
                        }
                        j = get(p, j, 7)
                    }
                    if (prev == NIL) {
                        out = nxt
                    } else {
                        set(p, prev, 7, nxt)
                    }
                    folded = 1
                }
            }
        }
        if (folded == 0) {
            prev = k
        }
        k = nxt
    }
    return out
}

// la vue d'un registre plus étroite que 32 bits, ou le registre lu comme valeur (folds._register_reads)
fn reads_reg(p: ptr<P>, n: u64, r: u64) -> bool {
    var dest_read: u64 = 1
    if (mnemonic_is(p, n, "mov") || mnemonic_is(p, n, "lea") || mnemonic_is(p, n, "movzx") || mnemonic_is(p, n, "rorx")) {
        dest_read = 0
    }
    if (mnemonic_is(p, n, "shlx") || mnemonic_is(p, n, "shrx")) {
        dest_read = 0
    }
    var o: u64 = get(p, n, 4)
    var at: u64 = 0
    while (o != NIL) {
        if (get(p, o, 0) == O_REG && get(p, o, 2) == r && (at > 0 || dest_read == 1)) {
            return 1
        }
        at += 1
        o = get(p, o, 7)
    }
    return 0
}

fn narrow_use(p: ptr<P>, n: u64, r: u64) -> bool {
    var o: u64 = get(p, n, 4)
    while (o != NIL) {
        if (get(p, o, 0) == O_REG && get(p, o, 2) == r && get(p, o, 3) != 64 && get(p, o, 3) != 32) {
            return 1
        }
        o = get(p, o, 7)
    }
    return 0
}

fn writes_reg(p: ptr<P>, n: u64, r: u64) -> bool {
    if (mnemonic_is(p, n, "cmp")) {
        return 0
    }
    var o: u64 = get(p, n, 4)
    return o != NIL && get(p, o, 0) == O_REG && get(p, o, 2) == r
}

// après mov d, s : l'instruction qui écrit d sans lire sa valeur, d lu seulement dans des adresses
// avant elle ; NIL s'il n'y en a pas, ou si s change avant (folds._through)
fn through(p: ptr<P>, from: u64, d: u64, s: u64) -> u64 {
    var k: u64 = from
    while (k != NIL) {
        if (get(p, k, 0) != I_INSTR || get(p, k, 5) == NONE || mnemonic_is(p, k, "jmp") || mnemonic_is(p, k, "ret")) {
            return NIL
        }
        if (reads_reg(p, k, d) || narrow_use(p, k, d)) {
            return NIL
        }
        if (writes_reg(p, k, d)) {
            return k
        }
        if (writes_reg(p, k, s)) {
            return NIL
        }
        k = get(p, k, 7)
    }
    return NIL
}

fn word_char(b: u8) -> bool {
    if ((b >= 'a' && b <= 'z') || (b >= 'A' && b <= 'Z')) {
        return 1
    }
    return (b >= '0' && b <= '9') || b == '_' || b == '.'
}

// le texte, chaque dn entier (ni lettre, chiffre, _ ou . autour) devenu sn
fn renamed_text(p: ptr<P>, text: u64, dn: u64, sn: u64) -> u64 {
    var m: u64 = mark(p)
    var t: slice<u8> = text_of(p, text)
    var d: slice<u8> = text_of(p, dn)
    var j: u64 = 0
    while (j < t.len) {
        var hit: u64 = 0
        if (j + d.len <= t.len && (j == 0 || !word_char(t[j - 1]))) {
            hit = 1
            for (var q: u64 = 0; q < d.len; q += 1) {
                if (t[j + q] != d[q]) {
                    hit = 0
                }
            }
            if (hit == 1 && j + d.len < t.len && word_char(t[j + d.len])) {
                hit = 0
            }
        }
        if (hit == 1) {
            put_ref(p, sn)
            j += d.len
        } else {
            put_byte(p, t[j])
            j += 1
        }
    }
    return since(p, m)
}

// --- l'IR en texte (irdump) ---------------------------------------------------------------------

fn quoted_ref(p: ptr<P>, w: ptr<Writer>, r: u64) {
    write_byte(w, '"')
    var s: slice<u8> = text_of(p, r)
    for (var j: u64 = 0; j < s.len; j += 1) {
        var b8: u8 = s[j]
        if (b8 == '\\' || b8 == '"') {
            write_byte(w, '\\')
            write_byte(w, b8)
        } else if (b8 == '\n') {
            write_str(w, "\\n")
        } else {
            write_byte(w, b8)
        }
    }
    write_byte(w, '"')
}

fn quoted_str(w: ptr<Writer>, s: slice<u8>) {
    write_byte(w, '"')
    write_str(w, s)
    write_byte(w, '"')
}

fn signed_out(w: ptr<Writer>, v: u64) {
    if ((v >> 63) == 1) {
        write_byte(w, '-')
        write_u64(w, 0 - v)
    } else {
        write_u64(w, v)
    }
}

fn dump_operand(p: ptr<P>, w: ptr<Writer>, o: u64) {
    var kd: u64 = get(p, o, 0)
    if (kd == O_REG) {
        write_str(w, "(RegOp ")
        var name: slice<u8> = reg_name(get(p, o, 2), get(p, o, 3))
        quoted_str(w, name)
    } else if (kd == O_IMM) {
        write_str(w, "(ImmOp ")
        if (get(p, o, 3) != 0) {
            signed_out(w, get(p, o, 2))
        } else {
            write_u64(w, get(p, o, 2))
        }
    } else if (kd == O_LABEL) {
        write_str(w, "(LabelOp ")
        quoted_ref(p, w, get(p, o, 2))
    } else {
        write_str(w, "(MemOp ")
        var base: slice<u8> = reg64(get(p, o, 2))
        quoted_str(w, base)
        write_str(w, " nil")
        if (get(p, o, 3) != 0) {
            write_str(w, " disp=")
            signed_out(w, get(p, o, 3))
        }
    }
    write_byte(w, ')')
}

fn dump_nodes(p: ptr<P>, w: ptr<Writer>, head: u64) {
    write_byte(w, '[')
    var k: u64 = head
    while (k != NIL) {
        if (k != head) {
            write_byte(w, ' ')
        }
        dump_node(p, w, k)
        k = get(p, k, 7)
    }
    write_byte(w, ']')
}

fn dump_node(p: ptr<P>, w: ptr<Writer>, n: u64) {
    var kd: u64 = get(p, n, 0)
    if (kd == I_LABEL) {
        write_str(w, "(IrLabel ")
        quoted_ref(p, w, get(p, n, 2))
        write_byte(w, ')')
        return
    }
    if (kd == I_LOOP) {
        write_str(w, "(IrLoop ")
        quoted_ref(p, w, get(p, n, 2))
        write_byte(w, ' ')
        dump_nodes(p, w, get(p, n, 4))
        write_str(w, " [] ")
        write_u64(w, get(p, n, 1))
        write_byte(w, ')')
        return
    }
    write_str(w, "(IrInstr ")
    quoted_ref(p, w, get(p, n, 2))
    write_str(w, " [")
    var o: u64 = get(p, n, 4)
    while (o != NIL) {
        if (o != get(p, n, 4)) {
            write_byte(w, ' ')
        }
        dump_operand(p, w, o)
        o = get(p, o, 7)
    }
    write_str(w, "] ")
    write_u64(w, get(p, n, 1))
    write_byte(w, ' ')
    quoted_ref(p, w, get(p, n, 3))
    if (kd == I_BR0) {
        write_str(w, " (BranchInfo nil 0)")
    } else if (kd == I_BR1) {
        write_str(w, " (BranchInfo nil 1)")
    }
    if (get(p, n, 5) != NONE) {
        write_str(w, " origin=")
        quoted_ref(p, w, get(p, n, 5))
    }
    var pos: u64 = get(p, n, 6)
    if (pos == P_LOOP) {
        write_str(w, " pos=-1")
    } else if (pos != P_NONE) {
        write_str(w, " pos=")
        write_u64(w, pos)
    }
    write_byte(w, ')')
}

// --- une fonction ------------------------------------------------------------------------------

fn collect(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            add_var(c, get(p, k, 2), get(p, k, 3), 0)
        } else if (kd == N_IF) {
            collect(c, get(p, k, 5))
            collect(c, get(p, k, 6))
        } else if (kd == N_LOOP) {
            collect(c, get(p, k, 5))
            collect(c, get(p, k, 6))
        }
        k = get(p, k, 7)
    }
}

// N_FATTR sans rien : ni @data, ni @hot, ni drapeaux, ni N_FATTR2 rempli
fn plain_attrs(p: ptr<P>, a: u64) -> bool {
    if (get(p, a, 2) != NIL || get(p, a, 3) != NIL || get(p, a, 4) != NIL || get(p, a, 5) != 0) {
        return 0
    }
    var more: u64 = get(p, a, 6)
    if (get(p, more, 2) != NONE || get(p, more, 3) != NONE || get(p, more, 4) != NONE) {
        return 0
    }
    return get(p, more, 5) == NIL && get(p, more, 6) == NIL
}

fn ends(p: ptr<P>, head: u64) -> bool {
    var last: u64 = last_of(p, head)
    return last != NIL && get(p, last, 0) == N_RETURN
}

fn lower_function(p: ptr<P>, w: ptr<Writer>, f: u64) {
    var cs: C
    var c: ptr<C> = &cs
    c[0].p = p
    c[0].f = f
    c[0].nv = 0
    c[0].fname = get(p, f, 2)
    if (!plain_attrs(p, get(p, f, 6))) {
        unsupported("une fonction avec des attributs")
    }
    var ret: u64 = get(p, f, 3)
    c[0].has_ret = 0
    if (ret != NONE) {
        var rt: slice<u8> = text_of(p, ret)
        if (!word_is(rt, "u64")) {
            unsupported("une fonction qui ne rend pas un u64")
        }
        c[0].has_ret = 1
    }
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        add_var(c, get(p, prm, 2), get(p, prm, 3), 1)
        prm = get(p, prm, 7)
    }
    var body: u64 = front_block(p, get(p, f, 5))
    var hs: H
    hs.n = 0
    body = hoist_block(p, &hs, body)
    collect(c, body)
    vec_init(u64, &c[0].pos)
    vec_init(u64, &c[0].loop_end)
    var count_nodes: u64 = p[0].nodes.len / NW
    for (var j: u64 = 0; j < count_nodes; j += 1) {
        vec_push_or_exit(u64, &c[0].pos, &p[0].heap, NONE)
        vec_push_or_exit(u64, &c[0].loop_end, &p[0].heap, NONE)
    }
    vec_init(u64, &c[0].use)
    vec_init(u64, &c[0].defs)
    vec_init(u64, &c[0].succ)
    c[0].npos = 1                              // 0 : l'entrée (les paramètres)
    grow(c, 0)
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1) {
            touch(c, 0, 1 << v, 1)
        }
    }
    visit(c, body)
    var start: u64 = flow(c, body, NONE, NONE, NONE)
    edge(c, 0, start)
    liveness(c)
    allocate(c)
    c[0].reserved = 0
    for (var r: u64 = 0; r < NREG; r += 1) {
        c[0].owner[r] = NONE
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 0) {
            c[0].reserved = c[0].reserved | (1 << c[0].vreg[v])
        } else {
            c[0].owner[c[0].vreg[v]] = v
        }
    }
    c[0].temps = 0
    c[0].lent = 0
    c[0].if_count = 0
    c[0].loop_count = 0
    c[0].depth = 0
    var ir: u64 = lower_block(c, body)
    if (!ends(p, body)) {
        if (c[0].has_ret == 1) {
            unsupported("une fonction qui rend un u64 sans return à la fin")
        }
        var end: u64 = get(p, f, 1)
        var k: u64 = body
        while (k != NIL) {
            if (get(p, k, 1) > end) {
                end = get(p, k, 1)
            }
            k = get(p, k, 7)
        }
        var implicit: u64 = node(p, I_INSTR, end, word_ref(p, "ret"), word_ref(p, "ret"), NIL, word_ref(p, "fin de la fonction: ret implicite"), P_NONE)
        ir = append(p, ir, implicit)
    }
    ir = fold_copies(p, ir)
    write_str(w, "(IrFunction ")
    quoted_ref(p, w, c[0].fname)
    write_byte(w, ' ')
    write_u64(w, get(p, f, 1))
    var np: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1) {
            if (np == 0) {
                write_str(w, " [")
            } else {
                write_byte(w, ' ')
            }
            np += 1
            write_byte(w, '[')
            quoted_ref(p, w, c[0].vname[v])
            write_byte(w, ' ')
            var rn: slice<u8> = reg64(c[0].vreg[v])
            quoted_str(w, rn)
            write_byte(w, ']')
        }
    }
    if (np > 0) {
        write_byte(w, ']')
    }
    if (ret != NONE) {
        write_str(w, " ret=")
        quoted_ref(p, w, ret)
    }
    write_str(w, " stack=(Frame [] 0 []) body=")
    dump_nodes(p, w, ir)
    write_str(w, ")\n")
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 2) {
        eprint("ir : un fichier\n")
        return 2
    }
    var (src: ptr<u8>, n: i64) = file_map(argv[1])
    if (n < 0) {
        eprint("ir : lecture impossible\n")
        return 2
    }
    var name: ptr<u8> = argv[1]
    var len: u64 = 0
    while (name[len] != 0) {
        len += 1
    }
    var p: P
    if (parse_source(&p, slice(name, len), slice(src, u64(n))) != 0) {
        return 2
    }
    if (p.imports.len + p.globals.len + p.structs.len + p.enums.len + p.externs.len != 0) {
        unsupported("des imports, des globales, des structs ou des externs")
    }
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    var fns: slice<u64> = vec_slice(u64, &p.functions)
    for (var j: u64 = 0; j < fns.len; j += 1) {
        lower_function(&p, &w, fns[j])
    }
    write_str(&w, "target=\"x86_64\"\n")
    writer_flush(&w)
    return 0
}
