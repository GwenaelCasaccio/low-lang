// bootstrap/sim_code.cl : le code qu'exécute une boucle et sa disposition en octets, comme
// sim/code.loop_code, analysis._straight_path, analysis._stack_syncs et sim/layout.code_layout
// (#947, étape 3, P4).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl. Le code : les
// instructions de la boucle (handles de l'arène d'irread), les blocs @cold où elle saute, puis les
// fonctions appelées, chacune entière ; une copie de la fonction de la boucle (récursion) a ses
// étiquettes locales suffixées de @rec (CqCtx.rec).
//
// La disposition x86-64 : Python assemble codegen.functions_asm des fonctions, une étiquette devant
// chaque instruction. Ici, le .s du compilateur (le même texte, octet pour octet) est découpé :
// les morceaux des fonctions, dans l'ordre de code_layout, une étiquette .Lcl_N devant chaque
// ligne d'instruction, assemblés en mémoire par elf.cl ; les valeurs des étiquettes donnent les
// décalages. aarch64 : 4 octets par instruction, chaque fonction alignée sur 64.

import std.alloc
import std.array
import std.io
import std.sys
import irarena
import irschema
import irread
import irwrite
import isa
import uacost
import sim_lower
import elf

const CQ_NONE = 18446744073709551615
const CQ_MSG = 4096

struct CqCtx {
    n: ptr<IrNodes>
    h: ptr<Heap>
    t: ptr<IsaTab>
    prog: u64
    f: u64              // la fonction de la boucle
    lp: u64             // la boucle (IrLoop)
    loop_label: slice<u8>
    loop_label_h: u64
    c_instr: u64
    c_loop: u64
    c_label: u64        // IrLabel
    c_lop: u64          // LabelOp
    c_mem: u64
    // le code
    ins: Vec<u64>       // les instructions (handles)
    rec: Vec<u64>       // 1 : une copie renommée (les étiquettes locales + @rec)
    owner: Vec<u64>     // la fonction de chaque instruction (handle)
    okey: Vec<u64>      // son rang dans owner.code() (l'instruction d'origine)
    labels: Vec<u64>    // par étiquette : le texte (handle), rec (1 : suivi de @rec), l'indice
    loop_size: u64
    callees_at: u64
    callees: Vec<u64>   // Code.callees : les fonctions après la boucle, dans l'ordre, une fois
    // fonction.code() : aplati dans fins, flab
    fins: Vec<u64>
    flab: Vec<u64>
    // les appelés en attente, vus
    pend_name: Vec<u64>  // des textes (handles de l'arène)
    pend_ok: Vec<u64>
    seen: Vec<u64>
    indirect: Vec<u64>  // les appelés possibles d'un appel indirect (fonctions)
    taken: Vec<u64>     // address_taken(program), calculé une fois (taken_done)
    taken_done: u64
    // l'erreur de loop_code (CodeError)
    msg: ptr<u8>
    nmsg: u64
    // le chemin droit (_straight_path), en indices du code ; has_path
    path: Vec<u64>
    rets: Vec<u64>
    // la disposition : par instruction du code
    off: Vec<u64>
    len: Vec<u64>
}

fn cq_g(v: ptr<Vec<u64>>, i: u64) -> u64 {
    var d: ptr<u64> = v[0].data
    unsafe { return d[i] }
}

fn cq_s(v: ptr<Vec<u64>>, i: u64, x: u64) {
    var d: ptr<u64> = v[0].data
    unsafe { d[i] = x }
}

fn cq_same(a: slice<u8>, b: slice<u8>) -> bool {
    return uc_same(a, b)
}

fn cq_init(q: ptr<CqCtx>, n: ptr<IrNodes>, h: ptr<Heap>, t: ptr<IsaTab>, prog: u64) {
    q[0].n = n
    q[0].h = h
    q[0].t = t
    q[0].prog = prog
    q[0].c_instr = xr_class(n, "IrInstr")
    q[0].c_loop = xr_class(n, "IrLoop")
    q[0].c_label = xr_class(n, "IrLabel")
    q[0].c_lop = xr_class(n, "LabelOp")
    q[0].c_mem = xr_class(n, "MemOp")
    vec_init(u64, &q[0].ins)
    vec_init(u64, &q[0].rec)
    vec_init(u64, &q[0].owner)
    vec_init(u64, &q[0].okey)
    vec_init(u64, &q[0].labels)
    vec_init(u64, &q[0].callees)
    vec_init(u64, &q[0].fins)
    vec_init(u64, &q[0].flab)
    vec_init(u64, &q[0].pend_name)
    vec_init(u64, &q[0].pend_ok)
    vec_init(u64, &q[0].seen)
    vec_init(u64, &q[0].indirect)
    vec_init(u64, &q[0].taken)
    q[0].taken_done = 0
    q[0].msg = alloc_or_exit(u8, h, CQ_MSG)
    q[0].nmsg = 0
    vec_init(u64, &q[0].path)
    vec_init(u64, &q[0].rets)
    vec_init(u64, &q[0].off)
    vec_init(u64, &q[0].len)
}

// --- les instructions --------------------------------------------------------------------------

fn cq_mnemonic(q: ptr<CqCtx>, h: u64) -> slice<u8> {
    var m: slice<u8> = xn_text(q[0].n, xw_get(q[0].n, h, "mnemonic"))
    return m
}

fn cq_flag(q: ptr<CqCtx>, h: u64, name: slice<u8>) -> u64 {
    var v: u64 = xw_get(q[0].n, h, name)
    if (xn_kind(q[0].n, v) != VK_INT) {
        return 0
    }
    return xn_word(q[0].n, v, 1)
}

fn cq_is(q: ptr<CqCtx>, h: u64, sets: u64) -> bool {
    var m: slice<u8> = cq_mnemonic(q, h)
    return is_in(q[0].t, m, sets)
}

fn cq_has_table(q: ptr<CqCtx>, h: u64) -> bool {
    return xn_kind(q[0].n, xw_get(q[0].n, h, "table")) == VK_OBJ
}

// Le texte (handle) du label du premier opérande, 0 si ce n'est pas un LabelOp
fn cq_label_node(q: ptr<CqCtx>, h: u64) -> u64 {
    var n: ptr<IrNodes> = q[0].n
    var ops: u64 = xw_get(n, h, "operands")
    if (xn_aux(n, ops) == 0) {
        return 0
    }
    var o: u64 = xn_word(n, ops, 1)
    if (xn_kind(n, o) != VK_OBJ || xn_aux(n, o) != q[0].c_lop) {
        return 0
    }
    return xw_get(n, o, "label")
}

// La cible de l'instruction k du code : son texte (handle), 0 si aucune
fn cq_target(q: ptr<CqCtx>, k: u64) -> u64 {
    return cq_label_node(q, cq_g(&q[0].ins, k))
}

// 1 si cette cible porte le suffixe @rec (code._renamed : une copie, hors appel, tail et le nom
// de la fonction)
fn cq_target_rec(q: ptr<CqCtx>, k: u64) -> u64 {
    var h: u64 = cq_g(&q[0].ins, k)
    var t: u64 = cq_label_node(q, h)
    if (t == 0 || cq_g(&q[0].rec, k) != 1 || cq_is(q, h, IS_SET_CALLS) || cq_flag(q, h, "tail") != 0) {
        return 0
    }
    var fname: slice<u8> = xn_text(q[0].n, xw_get(q[0].n, q[0].f, "name"))
    var tt: slice<u8> = xn_text(q[0].n, t)
    if (cq_same(tt, fname)) {
        return 0
    }
    return 1
}

// --- les étiquettes ----------------------------------------------------------------------------

fn cq_lname(q: ptr<CqCtx>, v: ptr<Vec<u64>>, i: u64) -> slice<u8> {
    var t: slice<u8> = xn_text(q[0].n, cq_g(v, 3 * i))
    return t
}

fn cq_lrec(v: ptr<Vec<u64>>, i: u64) -> u64 {
    return cq_g(v, 3 * i + 1)
}

fn cq_lat(v: ptr<Vec<u64>>, i: u64) -> u64 {
    return cq_g(v, 3 * i + 2)
}

fn cq_nlab(v: ptr<Vec<u64>>) -> u64 {
    var n: u64 = v[0].len
    var third: u64 = n / 3
    return third
}

fn cq_find(q: ptr<CqCtx>, v: ptr<Vec<u64>>, name: slice<u8>, rec: u64) -> u64 {
    for (var i: u64 = 0; i < cq_nlab(v); i += 1) {
        var li: slice<u8> = cq_lname(q, v, i)
        if (cq_lrec(v, i) == rec && cq_same(li, name)) {
            return i
        }
    }
    return CQ_NONE
}

// labels[name] = at (name : le handle d'un texte)
fn cq_put(q: ptr<CqCtx>, v: ptr<Vec<u64>>, name: u64, rec: u64, at: u64) {
    var nm: slice<u8> = xn_text(q[0].n, name)
    var i: u64 = cq_find(q, v, nm, rec)
    if (i != CQ_NONE) {
        cq_s(v, 3 * i + 2, at)
        return
    }
    vec_push_or_exit(u64, v, q[0].h, name)
    vec_push_or_exit(u64, v, q[0].h, rec)
    vec_push_or_exit(u64, v, q[0].h, at)
}

// l'indice désigné par name dans le code, CQ_NONE
fn cq_at(q: ptr<CqCtx>, name: slice<u8>, rec: u64) -> u64 {
    var i: u64 = cq_find(q, &q[0].labels, name, rec)
    if (i == CQ_NONE) {
        return CQ_NONE
    }
    return cq_lat(&q[0].labels, i)
}

// --- IrFunction.code, IrLoop.instrs et labels ----------------------------------------------------

fn cq_walk(q: ptr<CqCtx>, l: u64, ins: ptr<Vec<u64>>, labs: ptr<Vec<u64>>) {
    var n: ptr<IrNodes> = q[0].n
    for (var k: u64 = 0; k < xn_aux(n, l); k += 1) {
        var x: u64 = xn_word(n, l, 1 + k)
        var cls: u64 = xn_aux(n, x)
        if (cls == q[0].c_instr) {
            vec_push_or_exit(u64, ins, q[0].h, x)
        } else if (cls == q[0].c_label) {
            cq_put(q, labs, xw_get(n, x, "name"), 0, ins[0].len)
        } else if (cls == q[0].c_loop) {
            cq_put(q, labs, xw_get(n, x, "label"), 0, ins[0].len)
            cq_walk(q, xw_get(n, x, "body"), ins, labs)
        } else {
            lw_refuse("un nœud inconnu dans le code")
        }
    }
}

// f.code() dans q.fins, q.flab
fn cq_code_of(q: ptr<CqCtx>, f: u64) {
    q[0].fins.len = 0
    q[0].flab.len = 0
    cq_put(q, &q[0].flab, xw_get(q[0].n, f, "name"), 0, 0)
    cq_walk(q, xw_get(q[0].n, f, "body"), &q[0].fins, &q[0].flab)
}

fn cq_is_back_edge(q: ptr<CqCtx>, k: u64) -> bool {
    var h: u64 = cq_g(&q[0].ins, k)
    if (!cq_is(q, h, IS_SET_BRANCHES | IS_SET_JUMPS)) {
        return 0
    }
    var t: u64 = cq_target(q, k)
    if (t == 0 || cq_target_rec(q, k) != 0) {
        return 0
    }
    var tt: slice<u8> = xn_text(q[0].n, t)
    if (cq_same(tt, q[0].loop_label)) {
        return 1
    }
    return 0
}

// IrLoop.has_branches : un saut, un appel, autre que le retour au début
fn cq_has_branches(q: ptr<CqCtx>) -> bool {
    for (var k: u64 = 0; k < q[0].loop_size; k += 1) {
        if (cq_is(q, cq_g(&q[0].ins, k), IS_SET_CONTROL) && !cq_is_back_edge(q, k)) {
            return 1
        }
    }
    return 0
}

fn cq_push(q: ptr<CqCtx>, h: u64, rec: u64, owner: u64, key: u64) {
    vec_push_or_exit(u64, &q[0].ins, q[0].h, h)
    vec_push_or_exit(u64, &q[0].rec, q[0].h, rec)
    vec_push_or_exit(u64, &q[0].owner, q[0].h, owner)
    vec_push_or_exit(u64, &q[0].okey, q[0].h, key)
}

// La boucle seule : ses instructions, ses étiquettes (la sienne : 0)
fn cq_loop_only(q: ptr<CqCtx>) {
    var n: ptr<IrNodes> = q[0].n
    q[0].ins.len = 0
    q[0].rec.len = 0
    q[0].owner.len = 0
    q[0].okey.len = 0
    q[0].labels.len = 0
    cq_put(q, &q[0].labels, q[0].loop_label_h, 0, 0)
    cq_walk(q, xw_get(n, q[0].lp, "body"), &q[0].ins, &q[0].labels)
    for (var k: u64 = 0; k < q[0].ins.len; k += 1) {
        vec_push_or_exit(u64, &q[0].rec, q[0].h, 0)
        vec_push_or_exit(u64, &q[0].owner, q[0].h, q[0].f)
        vec_push_or_exit(u64, &q[0].okey, q[0].h, CQ_NONE)
    }
    q[0].loop_size = q[0].ins.len
    q[0].callees_at = q[0].ins.len
    // les rangs d'origine dans f.code()
    cq_code_of(q, q[0].f)
    var j: u64 = 0
    for (var k: u64 = 0; k < q[0].ins.len; k += 1) {
        var h: u64 = cq_g(&q[0].ins, k)
        while (j < q[0].fins.len && cq_g(&q[0].fins, j) != h) {
            j += 1
        }
        if (j == q[0].fins.len) {
            lw_refuse("une instruction de boucle hors de sa fonction")
        }
        cq_s(&q[0].okey, k, j)
    }
}

// --- les erreurs -------------------------------------------------------------------------------

fn cq_say(q: ptr<CqCtx>, s: slice<u8>) {
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (q[0].nmsg < CQ_MSG) {
            unsafe { q[0].msg[q[0].nmsg] = s[i] }
            q[0].nmsg += 1
        }
    }
}

fn cq_say_u64(q: ptr<CqCtx>, x: u64) {
    var b: [u8; 24]
    var k: u64 = 24
    var v: u64 = x
    while (1) {
        k -= 1
        var dg: u64 = v % 10
        b[k] = u8(48 + dg)
        v = v / 10
        if (v == 0) {
            break
        }
    }
    cq_say(q, b[k..24])
}

fn cq_error(q: ptr<CqCtx>) -> slice<u8> {
    return slice(q[0].msg, q[0].nmsg)
}

// --- les appels --------------------------------------------------------------------------------

fn cq_function(q: ptr<CqCtx>, name: slice<u8>) -> u64 {
    var n: ptr<IrNodes> = q[0].n
    var fns: u64 = xw_get(n, q[0].prog, "functions")
    for (var i: u64 = 0; i < xn_aux(n, fns); i += 1) {
        var f: u64 = xn_word(n, fns, 1 + i)
        var fnm: slice<u8> = xn_text(n, xw_get(n, f, "name"))
        if (cq_same(fnm, name)) {
            return f
        }
    }
    return CQ_NONE
}

fn cq_is_extern(q: ptr<CqCtx>, name: slice<u8>) -> bool {
    var n: ptr<IrNodes> = q[0].n
    var ex: u64 = xw_get(n, q[0].prog, "externs")
    for (var i: u64 = 0; i < xn_aux(n, ex); i += 1) {
        var e: slice<u8> = xn_text(n, xn_word(n, ex, 1 + i))
        if (cq_same(e, name)) {
            return 1
        }
    }
    return 0
}

// code.address_taken : les fonctions dont le programme prend l'adresse, dans son ordre
fn cq_address_taken(q: ptr<CqCtx>) {
    if (q[0].taken_done == 1) {
        return
    }
    q[0].taken_done = 1
    var n: ptr<IrNodes> = q[0].n
    var fns: u64 = xw_get(n, q[0].prog, "functions")
    var nf: u64 = xn_aux(n, fns)
    var mark: ptr<u64> = alloc_or_exit(u64, q[0].h, nf + 1)
    for (var i: u64 = 0; i < nf; i += 1) {
        unsafe { mark[i] = 0 }
    }
    for (var i: u64 = 0; i < nf; i += 1) {
        cq_code_of(q, xn_word(n, fns, 1 + i))
        for (var j: u64 = 0; j < q[0].fins.len; j += 1) {
            var h: u64 = cq_g(&q[0].fins, j)
            var ops: u64 = xw_get(n, h, "operands")
            var mn: slice<u8> = cq_mnemonic(q, h)
            var adrp: bool = cq_same(mn, "adrp")
            for (var k: u64 = 0; k < xn_aux(n, ops); k += 1) {
                var o: u64 = xn_word(n, ops, 1 + k)
                var nm: slice<u8> = ""
                var has: u64 = 0
                if (xn_aux(n, o) == q[0].c_mem) {
                    var sym: u64 = xw_get(n, o, "symbol")
                    if (xn_kind(n, sym) == VK_STR) {
                        nm = xn_text(n, sym)
                        has = 1
                    }
                } else if (adrp && xn_aux(n, o) == q[0].c_lop) {
                    nm = xn_text(n, xw_get(n, o, "label"))
                    has = 1
                }
                if (has == 1) {
                    for (var g: u64 = 0; g < nf; g += 1) {
                        var gn: slice<u8> = xn_text(n, xw_get(n, xn_word(n, fns, 1 + g), "name"))
                        if (cq_same(gn, nm)) {
                            unsafe { mark[g] = 1 }
                        }
                    }
                }
            }
        }
    }
    for (var i: u64 = 0; i < nf; i += 1) {
        unsafe { var on: u64 = mark[i] }
        if (on == 1) {
            vec_push_or_exit(u64, &q[0].taken, q[0].h, xn_word(n, fns, 1 + i))
        }
    }
    dealloc(u64, q[0].h, mark, nf + 1)
}

// code._indirect sur les instructions lo..hi du code : 0, ou 1 (q.indirect rempli), ou 2 (erreur)
fn cq_indirect(q: ptr<CqCtx>, lo: u64, hi: u64) -> u64 {
    for (var k: u64 = lo; k < hi; k += 1) {
        var h: u64 = cq_g(&q[0].ins, k)
        if (cq_is(q, h, IS_SET_CALLS) && cq_label_node(q, h) == 0) {
            cq_address_taken(q)
            if (q[0].taken.len == 0) {
                cq_say(q, "appel indirect (")
                var src: slice<u8> = xn_text(q[0].n, xw_get(q[0].n, h, "source"))
                cq_say(q, src)
                cq_say(q, ", ligne ")
                cq_say_u64(q, xn_word(q[0].n, xw_get(q[0].n, h, "line"), 1))
                cq_say(q, ") : aucune fonction du programme dont l'adresse est prise (&f), la cible n'est pas ")
                cq_say(q, "connue : la boucle n'est pas simulée")
                return 2
            }
            q[0].indirect.len = 0
            for (var j: u64 = 0; j < q[0].taken.len; j += 1) {
                vec_push_or_exit(u64, &q[0].indirect, q[0].h, cq_g(&q[0].taken, j))
            }
            return 1
        }
    }
    return 0
}

fn cq_pend(q: ptr<CqCtx>, name: u64, ok: u64) {
    vec_push_or_exit(u64, &q[0].pend_name, q[0].h, name)
    vec_push_or_exit(u64, &q[0].pend_ok, q[0].h, ok)
}

fn cq_pend_indirect(q: ptr<CqCtx>) {
    for (var j: u64 = 0; j < q[0].indirect.len; j += 1) {
        cq_pend(q, xw_get(q[0].n, cq_g(&q[0].indirect, j), "name"), 1)
    }
}

// pending += [target(i) for i in code[lo..hi] if call or tail]
fn cq_pend_calls(q: ptr<CqCtx>, lo: u64, hi: u64) {
    for (var k: u64 = lo; k < hi; k += 1) {
        var h: u64 = cq_g(&q[0].ins, k)
        if (cq_is(q, h, IS_SET_CALLS) || cq_flag(q, h, "tail") == 1) {
            cq_pend(q, cq_label_node(q, h), cq_label_node(q, h) != 0)
        }
    }
}

fn cq_seen(q: ptr<CqCtx>, name: slice<u8>) -> bool {
    for (var i: u64 = 0; i < q[0].seen.len; i += 1) {
        var sn: slice<u8> = xn_text(q[0].n, cq_g(&q[0].seen, i))
        if (cq_same(sn, name)) {
            return 1
        }
    }
    return 0
}

// --- les blocs @cold ---------------------------------------------------------------------------

// dict(fn.cold)[start] : le label après le bloc (handle), 0 si start n'en commence aucun
fn cq_cold_end(q: ptr<CqCtx>, start: slice<u8>) -> u64 {
    var n: ptr<IrNodes> = q[0].n
    var cold: u64 = xw_get(n, q[0].f, "cold")
    var out: u64 = 0
    for (var i: u64 = 0; i < xn_aux(n, cold); i += 1) {
        var p: u64 = xn_word(n, cold, 1 + i)
        var st: slice<u8> = xn_text(n, xn_word(n, p, 1))
        if (cq_same(st, start)) {
            out = xn_word(n, p, 2)
        }
    }
    return out
}

// f.code() de la fonction de la boucle : where[name], CQ_NONE
fn cq_where(q: ptr<CqCtx>, name: slice<u8>) -> u64 {
    var i: u64 = cq_find(q, &q[0].flab, name, 0)
    if (i == CQ_NONE) {
        return CQ_NONE
    }
    return cq_lat(&q[0].flab, i)
}

// wanted += [t for i in code[lo..hi] if t in starts and t not in labels and not a call]
fn cq_want(q: ptr<CqCtx>, lo: u64, hi: u64, wanted: ptr<Vec<u64>>) {
    for (var k: u64 = lo; k < hi; k += 1) {
        var h: u64 = cq_g(&q[0].ins, k)
        var t: u64 = cq_label_node(q, h)
        if (t != 0 && !cq_is(q, h, IS_SET_CALLS)) {
            var name: slice<u8> = xn_text(q[0].n, t)
            if (cq_cold_end(q, name) != 0 && cq_at(q, name, 0) == CQ_NONE) {
                vec_push_or_exit(u64, wanted, q[0].h, t)
            }
        }
    }
}

// code._with_cold
fn cq_with_cold(q: ptr<CqCtx>) {
    var n: ptr<IrNodes> = q[0].n
    var cold: u64 = xw_get(n, q[0].f, "cold")
    if (xn_aux(n, cold) == 0) {
        return
    }
    var wanted: Vec<u64>
    vec_init(u64, &wanted)
    cq_want(q, 0, q[0].ins.len, &wanted)
    if (wanted.len == 0) {
        return
    }
    cq_code_of(q, q[0].f)
    var nc: u64 = q[0].fins.len
    // after : where du premier bloc (le plus petit where des débuts)
    var after: u64 = CQ_NONE
    for (var i: u64 = 0; i < xn_aux(n, cold); i += 1) {
        var cstart: slice<u8> = xn_text(n, xn_word(n, xn_word(n, cold, 1 + i), 1))
        var where0: u64 = cq_where(q, cstart)
        if (where0 == CQ_NONE) {
            lw_refuse("un bloc @cold sans étiquette")
        }
        if (after == CQ_NONE || where0 < after) {
            after = where0
        }
    }
    // last : la dernière instruction de la boucle dans f.code()
    var last: u64 = CQ_NONE
    for (var k: u64 = 0; k < q[0].loop_size; k += 1) {
        var j: u64 = cq_g(&q[0].okey, k)
        if (j != CQ_NONE && (last == CQ_NONE || j > last)) {
            last = j
        }
    }
    if (last == CQ_NONE) {
        lw_refuse("une boucle hors de sa fonction")
    }
    var sentinel: u64 = last
    if (last + 1 < after && last + 1 < nc) {
        sentinel = last + 1
    }
    cq_push(q, cq_g(&q[0].fins, sentinel), 0, q[0].f, sentinel)
    var w: u64 = 0
    while (w < wanted.len) {
        var start: slice<u8> = xn_text(n, cq_g(&wanted, w))
        w += 1
        if (cq_at(q, start, 0) != CQ_NONE) {
            continue
        }
        var end: slice<u8> = xn_text(n, cq_cold_end(q, start))
        var lo: u64 = cq_where(q, start)
        var hi: u64 = cq_where(q, end)
        if (lo == CQ_NONE || hi == CQ_NONE) {
            lw_refuse("un bloc @cold sans étiquette")
        }
        var base: u64 = q[0].ins.len
        for (var i: u64 = 0; i < cq_nlab(&q[0].flab); i += 1) {
            var at: u64 = cq_lat(&q[0].flab, i)
            var ln: slice<u8> = cq_lname(q, &q[0].flab, i)
            if (lo <= at && at <= hi && cq_at(q, ln, 0) == CQ_NONE) {
                cq_put(q, &q[0].labels, cq_g(&q[0].flab, 3 * i), 0, base + at - lo)
            }
        }
        for (var j: u64 = lo; j < hi; j += 1) {
            cq_push(q, cq_g(&q[0].fins, j), 0, q[0].f, j)
        }
        cq_want(q, base, q[0].ins.len, &wanted)
    }
    vec_free(u64, &wanted, q[0].h)
}

// --- loop_code ---------------------------------------------------------------------------------

// Le code de la boucle lp de f : 0, ou 1 si CodeError (q.msg ; le code est alors la boucle seule)
fn cq_loop_code(q: ptr<CqCtx>, f: u64, lp: u64) -> u64 {
    q[0].f = f
    q[0].lp = lp
    q[0].loop_label_h = xw_get(q[0].n, lp, "label")
    q[0].loop_label = xn_text(q[0].n, q[0].loop_label_h)
    q[0].nmsg = 0
    cq_loop_only(q)
    var r: u64 = cq_follow(q)
    if (r != 0) {
        cq_loop_only(q)
        q[0].callees_at = 0                // analysis : Code(...) sans callees_at, son défaut 0
    }
    q[0].callees.len = 0
    for (var k: u64 = q[0].loop_size; k < q[0].ins.len; k += 1) {
        var o: u64 = cq_g(&q[0].owner, k)
        var dup: bool = 0
        for (var j: u64 = 0; j < q[0].callees.len; j += 1) {
            if (cq_g(&q[0].callees, j) == o) {
                dup = 1
            }
        }
        if (!dup) {
            vec_push_or_exit(u64, &q[0].callees, q[0].h, o)
        }
    }
    return r
}

fn cq_follow(q: ptr<CqCtx>) -> u64 {
    var n: ptr<IrNodes> = q[0].n
    cq_with_cold(q)
    q[0].callees_at = q[0].ins.len
    q[0].indirect.len = 0
    var ind: u64 = cq_indirect(q, 0, q[0].ins.len)
    if (ind == 2) {
        return 1
    }
    var branches: bool = cq_has_branches(q)
    if (!branches) {
        for (var k: u64 = 0; k < q[0].ins.len; k += 1) {
            if (cq_is(q, cq_g(&q[0].ins, k), IS_SET_SYSCALLS)) {
                cq_say(q, "appel système : le noyau, dont le code n'est pas connu, la boucle n'est pas simulée")
                return 1
            }
        }
    }
    q[0].pend_name.len = 0
    q[0].pend_ok.len = 0
    q[0].seen.len = 0
    cq_pend_calls(q, 0, q[0].ins.len)
    cq_pend_indirect(q)
    var fname: slice<u8> = xn_text(n, xw_get(n, q[0].f, "name"))
    var p: u64 = 0
    while (p < q[0].pend_name.len) {
        var name_h: u64 = cq_g(&q[0].pend_name, p)
        var ok: u64 = cq_g(&q[0].pend_ok, p)
        var name: slice<u8> = ""
        if (ok == 1) {
            name = xn_text(n, name_h)
        }
        p += 1
        if (ok == 0 || cq_seen(q, name)) {
            continue
        }
        if (cq_is_extern(q, name)) {
            if (branches) {
                continue
            }
            cq_say(q, "appel de '")
            cq_say(q, name)
            cq_say(q, "' (externe, libc) : son code n'est pas connu, la boucle n'est pas simulée")
            return 1
        }
        vec_push_or_exit(u64, &q[0].seen, q[0].h, name_h)
        var callee: u64 = q[0].f
        var own: bool = cq_same(name, fname)
        if (!own) {
            callee = cq_function(q, name)
        }
        if (callee == CQ_NONE) {
            cq_say(q, "fonction appelée '")
            cq_say(q, name)
            cq_say(q, "' introuvable")
            return 1
        }
        cq_code_of(q, callee)
        var base: u64 = q[0].ins.len
        var rec: u64 = 0
        if (own) {
            rec = 1
        }
        for (var i: u64 = 0; i < cq_nlab(&q[0].flab); i += 1) {
            var r: u64 = rec
            var ln: slice<u8> = cq_lname(q, &q[0].flab, i)
            if (own && cq_same(ln, name)) {
                r = 0
            }
            cq_put(q, &q[0].labels, cq_g(&q[0].flab, 3 * i), r, base + cq_lat(&q[0].flab, i))
        }
        for (var j: u64 = 0; j < q[0].fins.len; j += 1) {
            cq_push(q, cq_g(&q[0].fins, j), rec, callee, j)
        }
        if (q[0].indirect.len == 0) {
            var more: u64 = cq_indirect(q, base, q[0].ins.len)
            if (more == 2) {
                return 1
            }
            if (more == 1) {
                cq_pend_indirect(q)
            }
        }
        cq_pend_calls(q, base, q[0].ins.len)
    }
    return 0
}

// set(code.labels.values()) - {0} : targets[i] = 1
fn cq_targets(q: ptr<CqCtx>, targets: ptr<Vec<u64>>) {
    targets[0].len = 0
    for (var k: u64 = 0; k < q[0].ins.len; k += 1) {
        vec_push_or_exit(u64, targets, q[0].h, 0)
    }
    for (var i: u64 = 0; i < cq_nlab(&q[0].labels); i += 1) {
        var at: u64 = cq_lat(&q[0].labels, i)
        if (at != 0 && at < q[0].ins.len) {
            cq_s(targets, at, 1)
        }
    }
}

// --- analysis._straight_path -------------------------------------------------------------------

// q.path : les instructions d'une itération ; 0 si None
fn cq_straight_path(q: ptr<CqCtx>) -> u64 {
    q[0].path.len = 0
    q[0].rets.len = 0
    var at_pc: u64 = 0
    var n: u64 = q[0].ins.len
    while (q[0].path.len <= 100000) {
        if (at_pc >= n || (q[0].rets.len == 0 && at_pc >= q[0].loop_size)) {
            return 1
        }
        var h: u64 = cq_g(&q[0].ins, at_pc)
        vec_push_or_exit(u64, &q[0].path, q[0].h, at_pc)
        if (cq_is_back_edge(q, at_pc)) {
            if (q[0].rets.len == 0) {
                return 1
            }
            return 0
        }
        var m: slice<u8> = cq_mnemonic(q, h)
        if (cq_is(q, h, IS_SET_CALLS)) {
            var t: u64 = cq_target(q, at_pc)
            var rec: u64 = cq_target_rec(q, at_pc)
            if (t == 0 || q[0].rets.len > 64) {
                return 0
            }
            var tt: slice<u8> = xn_text(q[0].n, t)
            var at: u64 = cq_at(q, tt, rec)
            if (at == CQ_NONE) {
                return 0
            }
            vec_push_or_exit(u64, &q[0].rets, q[0].h, at_pc + 1)
            at_pc = at
        } else if (cq_same(m, "ret")) {
            if (q[0].rets.len == 0) {
                return 0
            }
            q[0].rets.len -= 1
            at_pc = cq_g(&q[0].rets, q[0].rets.len)
        } else if (cq_is(q, h, IS_SET_BRANCHES | IS_SET_JUMPS) || cq_has_table(q, h)) {
            return 0
        } else {
            at_pc += 1
        }
    }
    return 0
}

// --- la disposition ----------------------------------------------------------------------------

// Les fonctions de la disposition : f, puis les appelés autres que f, dans l'ordre
fn cq_layout_fns(q: ptr<CqCtx>, out: ptr<Vec<u64>>) {
    out[0].len = 0
    vec_push_or_exit(u64, out, q[0].h, q[0].f)
    for (var j: u64 = 0; j < q[0].callees.len; j += 1) {
        var c: u64 = cq_g(&q[0].callees, j)
        if (c != q[0].f) {
            vec_push_or_exit(u64, out, q[0].h, c)
        }
    }
}

// layout._fixed_layout : aarch64
fn cq_layout_a64(q: ptr<CqCtx>) {
    var fns: Vec<u64>
    vec_init(u64, &fns)
    cq_layout_fns(q, &fns)
    var starts: ptr<u64> = alloc_or_exit(u64, q[0].h, fns.len + 1)
    var start: u64 = 0
    for (var i: u64 = 0; i < fns.len; i += 1) {
        unsafe { starts[i] = start }
        cq_code_of(q, cq_g(&fns, i))
        var end: u64 = start + 4 * q[0].fins.len + 63
        var blocks: u64 = end / 64
        start = blocks * 64
    }
    q[0].off.len = 0
    q[0].len.len = 0
    for (var k: u64 = 0; k < q[0].ins.len; k += 1) {
        var o: u64 = cq_g(&q[0].owner, k)
        var at: u64 = 0
        for (var i: u64 = 0; i < fns.len; i += 1) {
            if (cq_g(&fns, i) == o) {
                unsafe { at = starts[i] }
            }
        }
        vec_push_or_exit(u64, &q[0].off, q[0].h, at + 4 * cq_g(&q[0].okey, k))
        vec_push_or_exit(u64, &q[0].len, q[0].h, 4)
    }
    dealloc(u64, q[0].h, starts, fns.len + 1)
    vec_free(u64, &fns, q[0].h)
}

// Une ligne du .s : une instruction (4 espaces, puis ni directive ni commentaire)
fn cq_instr_line(s: slice<u8>) -> bool {
    if (s.len < 5) {
        return 0
    }
    if (s[0] != ' ' || s[1] != ' ' || s[2] != ' ' || s[3] != ' ') {
        return 0
    }
    if (s[4] != '.' && s[4] != '#' && s[4] != ' ') {
        return 1
    }
    return 0
}

fn cq_line_is(s: slice<u8>, a: slice<u8>, b: slice<u8>, c: slice<u8>) -> bool {
    if (s.len != a.len + b.len + c.len) {
        return 0
    }
    if (cq_same(s[0..a.len], a) && cq_same(s[a.len..a.len + b.len], b) && cq_same(s[a.len + b.len..s.len], c)) {
        return 1
    }
    return 0
}

// `    .size name, .-name` : la fin du morceau de la fonction
fn cq_is_size(line: slice<u8>, name: slice<u8>) -> bool {
    var k: u64 = 10 + name.len
    if (line.len <= k) {
        return 0
    }
    var head: slice<u8> = line[0..10]
    if (!cq_same(head, "    .size ")) {
        return 0
    }
    var nm: slice<u8> = line[10..k]
    if (!cq_same(nm, name)) {
        return 0
    }
    if (line[k] != ',') {
        return 0
    }
    return 1
}

fn cq_emit(buf: ptr<Vec<u8>>, h: ptr<Heap>, s: slice<u8>) {
    for (var i: u64 = 0; i < s.len; i += 1) {
        vec_push_or_exit(u8, buf, h, s[i])
    }
}

fn cq_emit_u64(buf: ptr<Vec<u8>>, h: ptr<Heap>, x: u64) {
    var b: [u8; 24]
    var k: u64 = 24
    var v: u64 = x
    while (1) {
        k -= 1
        var dg: u64 = v % 10
        b[k] = u8(48 + dg)
        v = v / 10
        if (v == 0) {
            break
        }
    }
    cq_emit(buf, h, b[k..24])
}

// Le morceau de la fonction name dans le .s : ses lignes, de `    .p2align 6` à `    .size` ;
// chaque ligne d'instruction précédée de .Lcl_N (N à partir de *mark). Rend le nombre
// d'instructions, CQ_NONE si la fonction n'est pas dans le texte
fn cq_chunk(q: ptr<CqCtx>, stext: slice<u8>, name: slice<u8>, buf: ptr<Vec<u8>>, mark: u64) -> u64 {
    var i: u64 = 0
    var prev_lo: u64 = CQ_NONE
    var prev_hi: u64 = 0
    var found: u64 = CQ_NONE
    while (i < stext.len) {
        var j: u64 = i
        while (j < stext.len && stext[j] != '\n') {
            j += 1
        }
        var line: slice<u8> = stext[i..j]
        if (prev_lo != CQ_NONE && cq_line_is(line, name, ":", "") && cq_same(stext[prev_lo..prev_hi], "    .p2align 6")) {
            found = prev_lo
            break
        }
        prev_lo = i
        prev_hi = j
        i = j + 1
    }
    if (found == CQ_NONE) {
        return CQ_NONE
    }
    var count: u64 = 0
    i = found
    while (i < stext.len) {
        var j: u64 = i
        while (j < stext.len && stext[j] != '\n') {
            j += 1
        }
        var line: slice<u8> = stext[i..j]
        if (cq_is_size(line, name)) {
            break
        }
        if (cq_instr_line(line)) {
            cq_emit(buf, q[0].h, ".Lcl_")
            cq_emit_u64(buf, q[0].h, mark + count)
            cq_emit(buf, q[0].h, ":\n")
            count += 1
        }
        cq_emit(buf, q[0].h, line)
        cq_emit(buf, q[0].h, "\n")
        i = j + 1
    }
    return count
}

// layout.code_layout pour x86-64, depuis le .s du compilateur ; 0, ou 1 si le texte ne
// correspond pas à l'IR (refus)
fn cq_layout_x86(q: ptr<CqCtx>, stext: slice<u8>) -> u64 {
    var fns: Vec<u64>
    vec_init(u64, &fns)
    cq_layout_fns(q, &fns)
    var buf: Vec<u8>
    vec_init(u8, &buf)
    cq_emit(&buf, q[0].h, "    .intel_syntax noprefix\n    .text\n")
    var first: ptr<u64> = alloc_or_exit(u64, q[0].h, fns.len + 1)
    var total: u64 = 0
    for (var i: u64 = 0; i < fns.len; i += 1) {
        var f: u64 = cq_g(&fns, i)
        var name: slice<u8> = xn_text(q[0].n, xw_get(q[0].n, f, "name"))
        var c: u64 = cq_chunk(q, stext, name, &buf, total)
        cq_code_of(q, f)
        if (c == CQ_NONE || c != q[0].fins.len) {
            dealloc(u64, q[0].h, first, fns.len + 1)
            vec_free(u64, &fns, q[0].h)
            vec_free(u8, &buf, q[0].h)
            return 1
        }
        unsafe { first[i] = total }
        total += c
    }
    cq_emit(&buf, q[0].h, ".Lcl_end:\n")
    EL_KEEPL = 1
    if (elfas_assemble(slice(buf.data, buf.len), 0) != 0) {
        lw_refuse("un .s trop grand pour elf.cl")
    }
    var text: u64 = elfas_section(".text")
    var at: ptr<u64> = alloc_or_exit(u64, q[0].h, total + 1)
    for (var k: u64 = 0; k <= total; k += 1) {
        unsafe { at[k] = CQ_NONE }
    }
    for (var s: u64 = 0; s < SY_N; s += 1) {
        var nm: slice<u8> = elfas_symbol_name(s)
        if (nm.len > 5 && cq_same(nm[0..5], ".Lcl_") && elfas_symbol_section(s) == text) {
            var rest: slice<u8> = nm[5..nm.len]
            var v: u64 = elfas_symbol_value(s)
            if (cq_same(rest, "end")) {
                unsafe { at[total] = v }
            } else {
                var x: u64 = 0
                for (var j: u64 = 0; j < rest.len; j += 1) {
                    x = x * 10 + u64(rest[j] - 48)
                }
                if (x < total) {
                    unsafe { at[x] = v }
                }
            }
        }
    }
    for (var k: u64 = 0; k <= total; k += 1) {
        unsafe { var a0: u64 = at[k] }
        if (a0 == CQ_NONE) {
            lw_refuse("une étiquette .Lcl absente de l'objet")
        }
    }
    // lengths : jusqu'à la prochaine étiquette de valeur plus grande (bisect_right)
    q[0].off.len = 0
    q[0].len.len = 0
    for (var k: u64 = 0; k < q[0].ins.len; k += 1) {
        var o: u64 = cq_g(&q[0].owner, k)
        var base: u64 = CQ_NONE
        for (var i: u64 = 0; i < fns.len; i += 1) {
            if (cq_g(&fns, i) == o) {
                unsafe { base = first[i] }
            }
        }
        var key: u64 = cq_g(&q[0].okey, k)
        if (base == CQ_NONE || key == CQ_NONE) {
            lw_refuse("une instruction hors des fonctions disposées")
        }
        unsafe { var off: u64 = at[base + key] }
        var next: u64 = CQ_NONE
        for (var j: u64 = 0; j <= total; j += 1) {
            unsafe { var v: u64 = at[j] }
            if (v > off && (next == CQ_NONE || v < next)) {
                next = v
            }
        }
        if (next == CQ_NONE) {
            lw_refuse("une instruction après la fin du code")
        }
        vec_push_or_exit(u64, &q[0].off, q[0].h, off)
        vec_push_or_exit(u64, &q[0].len, q[0].h, next - off)
    }
    dealloc(u64, q[0].h, at, total + 1)
    dealloc(u64, q[0].h, first, fns.len + 1)
    vec_free(u64, &fns, q[0].h)
    vec_free(u8, &buf, q[0].h)
    return 0
}

// --- analysis._stack_syncs ---------------------------------------------------------------------

// analysis._writes_rsp : rsp écrit explicitement (premier opérande), hors push, pop, call, ret
fn cq_writes_rsp(q: ptr<CqCtx>, k: u64) -> bool {
    var n: ptr<IrNodes> = q[0].n
    var h: u64 = cq_g(&q[0].ins, k)
    if (cq_is(q, h, IS_SET_STACK)) {
        return 0
    }
    var ops: u64 = xw_get(n, h, "operands")
    if (xn_aux(n, ops) == 0) {
        return 0
    }
    var o: u64 = xn_word(n, ops, 1)
    if (xn_kind(n, o) != VK_OBJ || xn_aux(n, o) != xr_class(n, "RegOp")) {
        return 0
    }
    var rn: slice<u8> = xn_text(n, xw_get(n, o, "name"))
    var r: u64 = is_register(q[0].t, rn)
    if (r == IS_NONE) {
        return 0
    }
    var d: ptr<IsReg> = q[0].t[0].regs.data
    unsafe { var canon: slice<u8> = d[r].canonical }
    return cq_same(canon, "rsp")
}

// Les uops qui écrivent rsp après un call, ret, push ou pop : + latency
fn cq_stack_syncs(q: ptr<CqCtx>, s: ptr<LwCtx>, latency: u64) {
    var ni: u64 = q[0].ins.len
    var nl: u64 = q[0].loop_size
    var synced: ptr<u64> = alloc_or_exit(u64, q[0].h, ni + 1)
    for (var k: u64 = 0; k < ni; k += 1) {
        unsafe { synced[k] = 0 }
    }
    for (var k: u64 = 0; k < ni; k += 1) {
        if (!cq_writes_rsp(q, k)) {
            continue
        }
        // first[owner] : le premier indice de sa fonction dans le code
        var o: u64 = cq_g(&q[0].owner, k)
        var first: u64 = 0
        while (cq_g(&q[0].owner, first) != o) {
            first += 1
        }
        var j: u64 = k
        for (var step: u64 = 0; step < ni; step += 1) {
            if (k < nl) {
                var jj: u64 = j + nl - 1
                j = jj % nl
            } else {
                if (j == first) {
                    unsafe { synced[k] = 1 }
                    break
                }
                j -= 1
            }
            if (cq_is(q, cq_g(&q[0].ins, j), IS_SET_STACK)) {
                unsafe { synced[k] = 1 }
                break
            }
            if (cq_writes_rsp(q, j) || j == k) {
                break
            }
        }
    }
    var rsp_id: u64 = lw_intern(s, "rsp")
    var d: ptr<LwInstr> = s[0].out.data
    var du: ptr<LwUop> = s[0].uops.data
    for (var b: u64 = 0; b < s[0].out.len; b += 1) {
        unsafe { var li: ptr<LwInstr> = &d[b] }
        var hit: bool = 0
        for (var k: u64 = 0; k < li[0].count; k += 1) {
            unsafe { var sy: u64 = synced[li[0].first + k] }
            if (sy == 1) {
                hit = 1
            }
        }
        if (hit) {
            for (var k: u64 = 0; k < li[0].nuops; k += 1) {
                unsafe { var u: ptr<LwUop> = &du[li[0].uop0 + k] }
                for (var w: u64 = 0; w < u[0].nwrites; w += 1) {
                    if (u[0].writes[w] == rsp_id) {
                        u[0].latency += latency
                        break
                    }
                }
            }
        }
    }
    dealloc(u64, q[0].h, synced, ni + 1)
}
