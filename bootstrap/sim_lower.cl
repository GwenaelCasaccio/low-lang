// bootstrap/sim_lower.cl : l'abaissement d'une boucle en uops, comme sim/lower.py et
// sim/lower_a64.py (#947, étape 3, P1).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl. lw_body abaisse les
// instructions d'une boucle de l'IR relue (irread.cl) sur un cœur : micro-fusion des charges,
// macro-fusion cmp + jcc, zero idiom, élimination des mov, renommage mémoire, accès découpés
// (x86) ; accès nommés, index, base mise à jour, atomiques LSE, accumulateur lu tard (aarch64).
// Les coûts viennent de uacost.cl (uc_chosen).
//
// Les registres canoniques, les emplacements de pile (`mem:rsp-8`) et les notes sont des textes
// internés (LwCtx.names) : un uop ne porte que des entiers. Les listes d'un uop ont une taille
// fixe ; une instruction qui les dépasse est refusée (code 3), jamais tronquée.

import std.alloc
import std.json
import std.array
import std.hash
import std.io
import std.map
import std.option
import std.sys
import irarena
import irschema
import irread
import irwrite
import isa
import uacost
import uarch

const LW_LOAD = 1
const LW_EXEC = 2
const LW_STA = 3
const LW_STD = 4
const LW_ELIM = 5

const LW_NONE = 18446744073709551615
const LW_RENAMED = 1        // LwUop.after : un store que le renommage mémoire cache
const LW_SRCS = 24          // les sources registres d'un uop
const LW_USRCS = 8          // les uops de la même instruction lus
const LW_WRITES = 16
const LW_NOTES = 8
const LW_CUR = 32           // les uops d'une instruction
const LW_BUF = 1024

struct LwUop {
    kind: u64
    ports: u64
    latency: u64
    nsrcs: u64
    srcs: [u64; 24]
    nusrcs: u64
    usrcs: [u64; 8]
    nwrites: u64
    writes: [u64; 16]
    secondary: u64
    busy: u64
    serial: u64
    late_reg: u64       // LW_NONE : aucune source lue tard
    late_n: u64
    after: u64          // 0 : aucun ; LW_RENAMED ; sinon le texte interné du mnémonique
    folded: u64
}

// Une LoweredInstr : ses instructions (first, count : 1 ou 2), ses uops dans LwCtx.uops
struct LwInstr {
    first: u64
    count: u64
    uop0: u64
    nuops: u64
    fused: u64
    nnotes: u64
    notes: [u64; 8]
    modeled: u64
    measured: u64
    renamed: u64
}

// La Cost facturée, copiée (uc_chosen peut réécrire UcCtx.out)
struct LwCost {
    n: u64
    ports: [u64; 16]
    latency: u64
    slotted: u64
    slots: u64
    busy: u64
    serial: u64
    measured: u64       // source "uops.info"
    form: u64           // textes de UaModel (0 : vide)
    note: u64
}

struct LwCtx {
    c: ptr<UcCtx>
    h: ptr<Heap>
    n: ptr<IrNodes>
    names: Vec<Str>
    index: Map<Str, u64>
    uops: Vec<LwUop>
    out: Vec<LwInstr>
    cur: ptr<LwUop>     // les uops de l'instruction en cours (LW_CUR)
    ncur: u64
    li: LwInstr         // l'instruction en cours
    cost: LwCost
    buf: ptr<u8>
    nbuf: u64
    flags_id: u64       // "flags"
    x30_id: u64
}

fn lw_init(s: ptr<LwCtx>, c: ptr<UcCtx>, n: ptr<IrNodes>) {
    s[0].c = c
    var m: ptr<UaModel> = c[0].m
    s[0].h = m[0].h
    s[0].n = n
    vec_init(Str, &s[0].names)
    map_init(Str, u64, &s[0].index)
    vec_init(LwUop, &s[0].uops)
    vec_init(LwInstr, &s[0].out)
    s[0].cur = alloc_or_exit(LwUop, s[0].h, LW_CUR)
    s[0].ncur = 0
    s[0].buf = alloc_or_exit(u8, s[0].h, LW_BUF)
    s[0].nbuf = 0
    var z: slice<u8> = ""
    lw_intern(s, z)                 // le rang 0 : le texte vide
    s[0].flags_id = lw_intern(s, "flags")
    s[0].x30_id = lw_intern(s, "x30")
}

fn lw_refuse(why: slice<u8>) {
    eprint("simdump : ")
    eprint(why)
    eprint(" (pas encore)\n")
    sys_exit_group(3)
}

// Le rang du texte t, copié sur le tas la première fois
fn lw_intern(s: ptr<LwCtx>, t: slice<u8>) -> u64 {
    var k: u64 = is_get(&s[0].index, t)
    if (k != IS_NONE) {
        return k
    }
    var p: ptr<u8> = alloc_or_exit(u8, s[0].h, t.len + 1)
    for (var i: u64 = 0; i < t.len; i += 1) {
        unsafe { p[i] = t[i] }
    }
    var e: Str
    e.ptr = p
    e.len = t.len
    k = s[0].names.len
    vec_push_or_exit(Str, &s[0].names, s[0].h, e)
    unsafe { is_put(&s[0].index, s[0].h, slice(p, t.len), k) }
    return k
}

fn lw_name(s: ptr<LwCtx>, k: u64) -> slice<u8> {
    var d: ptr<Str> = s[0].names.data
    unsafe { var e: ptr<Str> = &d[k] }
    unsafe { return slice(e[0].ptr, e[0].len) }
}

// --- le tampon des textes construits ----------------------------------------------------------

fn lw_b_reset(s: ptr<LwCtx>) {
    s[0].nbuf = 0
}

fn lw_b_add(s: ptr<LwCtx>, t: slice<u8>) {
    if (s[0].nbuf + t.len > LW_BUF) {
        lw_refuse("un texte trop long")
    }
    for (var i: u64 = 0; i < t.len; i += 1) {
        unsafe { s[0].buf[s[0].nbuf + i] = t[i] }
    }
    s[0].nbuf += t.len
}

// L'entier signé (neg, mag) en décimal, précédé de son signe si plus est 1 (format {:+d})
fn lw_b_int(s: ptr<LwCtx>, neg: u64, mag: u64, plus: u64) {
    if (neg == 1 && mag != 0) {
        lw_b_add(s, "-")
    } else if (plus == 1) {
        lw_b_add(s, "+")
    }
    var d: [u8; 24]
    var k: u64 = 24
    var x: u64 = mag
    while (1) {
        k -= 1
        d[k] = u8(x % 10) + '0'
        x = x / 10
        if (x == 0) {
            break
        }
    }
    lw_b_add(s, d[k..24])
}

fn lw_b_intern(s: ptr<LwCtx>) -> u64 {
    unsafe { return lw_intern(s, slice(s[0].buf, s[0].nbuf)) }
}

// --- l'instruction en cours -------------------------------------------------------------------

fn lw_note(s: ptr<LwCtx>, k: u64) {
    if (s[0].li.nnotes >= LW_NOTES) {
        lw_refuse("trop de notes pour une instruction")
    }
    s[0].li.notes[s[0].li.nnotes] = k
    s[0].li.nnotes += 1
}

fn lw_note_text(s: ptr<LwCtx>, t: slice<u8>) {
    lw_note(s, lw_intern(s, t))
}

fn lw_uop_at(s: ptr<LwCtx>, i: u64) -> ptr<LwUop> {
    unsafe { return &s[0].cur[i] }
}

// Un uop de plus à la fin de l'instruction en cours : genre, ports, latence ; le reste vide
fn lw_uop(s: ptr<LwCtx>, kind: u64, ports: u64, latency: u64) -> ptr<LwUop> {
    if (s[0].ncur >= LW_CUR) {
        lw_refuse("trop d'uops pour une instruction")
    }
    var u: ptr<LwUop> = lw_uop_at(s, s[0].ncur)
    s[0].ncur += 1
    u[0].kind = kind
    u[0].ports = ports
    u[0].latency = latency
    u[0].nsrcs = 0
    u[0].nusrcs = 0
    u[0].nwrites = 0
    u[0].secondary = 0
    u[0].busy = 1
    u[0].serial = 0
    u[0].late_reg = LW_NONE
    u[0].late_n = 0
    u[0].after = 0
    u[0].folded = 0
    return u
}

fn lw_src(u: ptr<LwUop>, r: u64) {
    if (u[0].nsrcs >= LW_SRCS) {
        lw_refuse("trop de sources pour un uop")
    }
    u[0].srcs[u[0].nsrcs] = r
    u[0].nsrcs += 1
}

fn lw_usrc(u: ptr<LwUop>, k: u64) {
    if (u[0].nusrcs >= LW_USRCS) {
        lw_refuse("trop d'uops lus par un uop")
    }
    u[0].usrcs[u[0].nusrcs] = k
    u[0].nusrcs += 1
}

fn lw_write(u: ptr<LwUop>, r: u64) {
    if (u[0].nwrites >= LW_WRITES) {
        lw_refuse("trop de registres écrits par un uop")
    }
    u[0].writes[u[0].nwrites] = r
    u[0].nwrites += 1
}

// Les sources de la liste l (un uop hors de cur : LwCtx.li n'en garde pas) copiées dans u
fn lw_srcs_from(u: ptr<LwUop>, l: ptr<LwUop>) {
    for (var i: u64 = 0; i < l[0].nsrcs; i += 1) {
        lw_src(u, l[0].srcs[i])
    }
}

fn lw_writes_from(u: ptr<LwUop>, l: ptr<LwUop>) {
    for (var i: u64 = 0; i < l[0].nwrites; i += 1) {
        lw_write(u, l[0].writes[i])
    }
}

fn lw_begin(s: ptr<LwCtx>, first: u64) {
    s[0].ncur = 0
    s[0].li.first = first
    s[0].li.count = 1
    s[0].li.uop0 = 0
    s[0].li.nuops = 0
    s[0].li.fused = 1
    s[0].li.nnotes = 0
    s[0].li.modeled = 1
    s[0].li.measured = 0
    s[0].li.renamed = 0
}

// L'instruction en cours rejoint le corps abaissé
fn lw_commit(s: ptr<LwCtx>) {
    s[0].li.uop0 = s[0].uops.len
    s[0].li.nuops = s[0].ncur
    for (var i: u64 = 0; i < s[0].ncur; i += 1) {
        var u: ptr<LwUop> = lw_uop_at(s, i)
        vec_push_or_exit(LwUop, &s[0].uops, s[0].h, u[0])
    }
    vec_push_or_exit(LwInstr, &s[0].out, s[0].h, s[0].li)
}

// --- les opérandes ------------------------------------------------------------------------------

fn lw_op(s: ptr<LwCtx>, i: u64) -> ptr<UcOp> {
    var c: ptr<UcCtx> = s[0].c
    return uc_op(&c[0].ops, i)
}

fn lw_nops(s: ptr<LwCtx>) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    return c[0].ops.len
}

fn lw_is_reg(s: ptr<LwCtx>, i: u64) -> bool {
    var o: ptr<UcOp> = lw_op(s, i)
    return o[0].kind == UC_REG
}

fn lw_is_mem(s: ptr<LwCtx>, i: u64) -> bool {
    var o: ptr<UcOp> = lw_op(s, i)
    return o[0].kind == UC_MEM
}

fn lw_is_imm(s: ptr<LwCtx>, i: u64) -> bool {
    var o: ptr<UcOp> = lw_op(s, i)
    return o[0].kind == UC_IMM
}

fn lw_reg(s: ptr<LwCtx>, i: u64) -> ptr<IsReg> {
    return uc_reg(s[0].c, lw_op(s, i))
}

fn lw_vec(s: ptr<LwCtx>, i: u64) -> bool {
    var r: ptr<IsReg> = lw_reg(s, i)
    if (lw_gpr(r)) {
        return 0
    }
    return 1
}

// Le registre canonique de l'opérande i, interné
fn lw_canon(s: ptr<LwCtx>, i: u64) -> u64 {
    var r: ptr<IsReg> = lw_reg(s, i)
    var t: slice<u8> = r[0].canonical
    return lw_intern(s, t)
}

// lower_a64._reg : LW_NONE pour le registre zéro
fn lw_a64_reg(s: ptr<LwCtx>, i: u64) -> u64 {
    var r: ptr<IsReg> = lw_reg(s, i)
    var t: slice<u8> = r[0].canonical
    if (uc_same(t, "xzr")) {
        return LW_NONE
    }
    return lw_intern(s, t)
}

// MemOp.address_regs (sans rip), ajoutés aux sources de u ; zero : sans le registre zéro
fn lw_address(s: ptr<LwCtx>, u: ptr<LwUop>, i: u64, zero: u64) {
    var o: ptr<UcOp> = lw_op(s, i)
    var base: slice<u8> = o[0].base
    var index: slice<u8> = o[0].index
    if (o[0].has_base == 1 && !uc_same(base, "rip") && !(zero == 1 && uc_same(base, "xzr"))) {
        lw_src(u, lw_intern(s, base))
    }
    if (o[0].has_index == 1 && !uc_same(index, "rip") && !(zero == 1 && uc_same(index, "xzr"))) {
        lw_src(u, lw_intern(s, index))
    }
}

// Le premier opérande mémoire, LW_NONE sans lui
fn lw_first_mem(s: ptr<LwCtx>) -> u64 {
    for (var i: u64 = 0; i < lw_nops(s); i += 1) {
        if (lw_is_mem(s, i)) {
            return i
        }
    }
    return LW_NONE
}

// Les registres implicites d'un texte d'isa (séparés par des espaces), ajoutés comme sources
// (writes 0) ou écritures (writes 1) de u
fn lw_implicit(s: ptr<LwCtx>, u: ptr<LwUop>, t: slice<u8>, writes: u64) {
    var a: u64 = 0
    for (var i: u64 = 0; i <= t.len; i += 1) {
        if (i == t.len || t[i] == ' ') {
            if (i > a) {
                var k: u64 = lw_intern(s, t[a..i])
                if (writes == 1) {
                    lw_write(u, k)
                } else {
                    lw_src(u, k)
                }
            }
            a = i + 1
        }
    }
}

// les champs bool lus par des fonctions (ir.cl : un bool écrit d'un appel)
fn lw_has_slots(k: ptr<UaCost>) -> bool {
    return k[0].has_slots
}

fn lw_renaming(u: ptr<Uarch>) -> bool {
    return u[0].memory_renaming
}

fn lw_renaming_in_place(u: ptr<Uarch>) -> bool {
    return u[0].memory_renaming_in_place
}

fn lw_fusion(u: ptr<Uarch>) -> bool {
    return u[0].macro_fusion
}

fn lw_merges(r: ptr<IsReg>) -> bool {
    return r[0].merges
}

fn lw_gpr(r: ptr<IsReg>) -> bool {
    return r[0].gpr
}

// --- la Cost ------------------------------------------------------------------------------------

fn lw_cost_from(s: ptr<LwCtx>, k: ptr<UaCost>) {
    var c: ptr<UcCtx> = s[0].c
    var m: ptr<UaModel> = c[0].m
    if (k[0].ports.len > 16) {
        lw_refuse("une Cost de plus de 16 uops")
    }
    var d: ptr<u64> = k[0].ports.data
    s[0].cost.n = k[0].ports.len
    for (var i: u64 = 0; i < k[0].ports.len; i += 1) {
        unsafe { s[0].cost.ports[i] = d[i] }
    }
    s[0].cost.latency = k[0].latency
    var hs: bool = lw_has_slots(k)
    s[0].cost.slotted = 0
    if (hs) {
        s[0].cost.slotted = 1
    }
    s[0].cost.slots = k[0].slots
    s[0].cost.busy = k[0].busy
    s[0].cost.serial = k[0].serial
    var src: slice<u8> = ua_bytes(m, k[0].source)
    s[0].cost.measured = 0
    if (uc_same(src, "uops.info")) {
        s[0].cost.measured = 1
    }
    s[0].cost.form = k[0].form
    s[0].cost.note = k[0].note
}

// Une Cost d'un uop sur ports, latence 1, de la table (le coût supposé d'une instruction inconnue)
fn lw_cost_one(s: ptr<LwCtx>, ports: u64) {
    s[0].cost.n = 1
    s[0].cost.ports[0] = ports
    s[0].cost.latency = 1
    s[0].cost.slotted = 0
    s[0].cost.slots = 0
    s[0].cost.busy = 1
    s[0].cost.serial = 0
    s[0].cost.measured = 0
    s[0].cost.form = 0
    s[0].cost.note = 0
}

// Les ports de la classe "alu" du cœur ; has : 0 si elle n'existe pas ou est vide
fn lw_alu(s: ptr<LwCtx>, u: ptr<Uarch>) -> (u64, u64) {
    var d: ptr<UaClass> = u[0].port_classes.data
    for (var i: u64 = 0; i < u[0].port_classes.len; i += 1) {
        unsafe { var k: ptr<UaClass> = &d[i] }
        var c: ptr<UcCtx> = s[0].c
        var b: slice<u8> = ua_bytes(c[0].m, k[0].name)
        if (uc_same(b, "alu")) {
            var mask: u64 = 0
            var w: ptr<u64> = k[0].units.data
            for (var j: u64 = 0; j < k[0].units.len; j += 1) {
                unsafe { mask = mask | 1 << w[j] }
            }
            if (k[0].units.len == 0) {
                return (0, 0)
            }
            return (1, mask)
        }
    }
    return (0, 0)
}

// La Cost de l'instruction h sur u (uc_chosen), dans s.cost ; rend 1 si le modèle la connaît.
// L'instruction est décodée à nouveau ensuite : uc_chosen peut réécrire ses opérandes.
fn lw_cost(s: ptr<LwCtx>, u: ptr<Uarch>, h: u64) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    uc_decode(c, s[0].n, h)
    var k: u64 = uc_chosen(c, u)
    var known: u64 = 1
    if (k == UC_NONE || k == UC_MEMORY) {
        known = 0
    } else if (k == UC_OUT) {
        lw_cost_from(s, &c[0].out)
    } else {
        lw_cost_from(s, uc_cost_at(u, k))
    }
    uc_decode(c, s[0].n, h)
    return known
}

// --- x86-64 : sim/lower.py ----------------------------------------------------------------------

// lower._slot : [rsp + d] sans index, le texte `mem:rsp+d` interné ; LW_NONE sinon
fn lw_x86_slot(s: ptr<LwCtx>, i: u64) -> u64 {
    var o: ptr<UcOp> = lw_op(s, i)
    var base: slice<u8> = o[0].base
    if (o[0].has_base == 0 || !uc_same(base, "rsp") || o[0].has_index == 1) {
        return LW_NONE
    }
    lw_b_reset(s)
    lw_b_add(s, "mem:rsp")
    lw_b_int(s, o[0].disp_neg, o[0].disp, 1)
    return lw_b_intern(s)
}

fn lw_in_place(m: slice<u8>) -> bool {
    if (uc_same(m, "add") || uc_same(m, "sub") || uc_same(m, "and") || uc_same(m, "or")) {
        return 1
    }
    if (uc_same(m, "xor") || uc_same(m, "inc") || uc_same(m, "dec") || uc_same(m, "neg")) {
        return 1
    }
    if (uc_same(m, "not") || uc_same(m, "shl") || uc_same(m, "shr") || uc_same(m, "sar")) {
        return 1
    }
    return 0
}

// lower._renamed_store
fn lw_renamed_store(s: ptr<LwCtx>, u: ptr<Uarch>) -> u64 {
    var renaming: bool = lw_renaming(u)
    var in_place: bool = lw_renaming_in_place(u)
    if (!renaming || lw_nops(s) == 0 || !lw_is_mem(s, 0)) {
        return 0
    }
    var sources: u64 = 0
    for (var i: u64 = 1; i < lw_nops(s); i += 1) {
        if (lw_is_reg(s, i)) {
            if (lw_vec(s, i)) {
                return 0
            }
            sources += 1
        }
    }
    var uctx: ptr<UcCtx> = s[0].c
    var m: slice<u8> = uctx[0].mnemonic
    if (uc_same(m, "mov")) {
        return 1
    }
    if (lw_in_place(m) && (sources == 0 || in_place)) {
        return 1
    }
    return 0
}

// lower._folded : 1 (replié au renommage), 0 (immédiat trop grand), LW_NONE (pas la règle)
fn lw_folded(s: ptr<LwCtx>, u: ptr<Uarch>) -> u64 {
    var uctx: ptr<UcCtx> = s[0].c
    var m: slice<u8> = uctx[0].mnemonic
    if (u[0].imm_fold_limit == 0 || lw_nops(s) == 0) {
        return LW_NONE
    }
    if (!uc_same(m, "add") && !uc_same(m, "sub") && !uc_same(m, "inc") && !uc_same(m, "dec")) {
        return LW_NONE
    }
    if (!lw_is_reg(s, 0)) {
        return LW_NONE
    }
    var mag: u64 = LW_NONE
    for (var i: u64 = 1; i < lw_nops(s); i += 1) {
        if (lw_is_imm(s, i)) {
            var o: ptr<UcOp> = lw_op(s, i)
            mag = o[0].mag
            break
        }
    }
    if (mag == LW_NONE) {
        if (lw_nops(s) != 1) {
            return LW_NONE
        }
        mag = 1
    }
    if (mag <= u[0].imm_fold_limit) {
        return 1
    }
    return 0
}

// Les notes du coût : inconnu, ou sa source (et sa note)
fn lw_cost_notes(s: ptr<LwCtx>, known: u64, a64: u64) {
    if (known == 0) {
        lw_note_text(s, "coût inconnu du modèle: 1 uop ALU, latence 1 supposés")
        return
    }
    if (a64 == 1) {
        lw_note_text(s, "modèle LLVM du Neoverse N2")
    } else if (s[0].cost.measured == 1) {
        lw_b_reset(s)
        lw_b_add(s, "uops.info: ")
        var c: ptr<UcCtx> = s[0].c
        var form: slice<u8> = ua_bytes(c[0].m, s[0].cost.form)
        lw_b_add(s, form)
        lw_note(s, lw_b_intern(s))
    } else {
        lw_note_text(s, "table manuelle")
    }
    lw_cost_note(s)
}

// La note de la Cost, s'il y en a une
fn lw_cost_note(s: ptr<LwCtx>) {
    var c: ptr<UcCtx> = s[0].c
    var note: slice<u8> = ua_bytes(c[0].m, s[0].cost.note)
    if (note.len > 0) {
        lw_note_text(s, note)
    }
}

// lower._lower_stack : push, pop, call, ret
fn lw_x86_stack(s: ptr<LwCtx>, u: ptr<Uarch>) {
    var uctx: ptr<UcCtx> = s[0].c
    var m: slice<u8> = uctx[0].mnemonic
    var reg: u64 = LW_NONE
    if (lw_nops(s) > 0 && lw_is_reg(s, 0)) {
        reg = lw_canon(s, 0)
    }
    if (uc_same(m, "pop") || uc_same(m, "ret")) {
        var l: ptr<LwUop> = lw_uop(s, LW_LOAD, u[0].load_ports, u[0].load_latency_gpr)
        if (uc_same(m, "pop") && reg != LW_NONE) {
            lw_write(l, reg)
        }
    }
    for (var k: u64 = 0; k < s[0].cost.n; k += 1) {
        var p: u64 = s[0].cost.ports[k]
        var inside: bool = 0
        if ((p & u[0].load_ports) == p || (p & u[0].store_addr_ports) == p || (p & u[0].store_data_ports) == p) {
            inside = 1
        }
        if (!inside) {
            lw_uop(s, LW_EXEC, p, 1)
        }
    }
    if (uc_same(m, "push") || uc_same(m, "call")) {
        lw_uop(s, LW_STA, u[0].store_addr_ports, 1)
        var d: ptr<LwUop> = lw_uop(s, LW_STD, u[0].store_data_ports, 1)
        if (uc_same(m, "push") && reg != LW_NONE) {
            lw_src(d, reg)
        }
    }
    lw_note_text(s, "pile: rsp suivi par le stack engine (pas de chaîne)")
    if (uc_same(m, "ret")) {
        lw_note_text(s, "adresse de retour prédite (RSB)")
    }
    s[0].li.fused = 1
    if (s[0].cost.slotted == 1) {
        s[0].li.fused = s[0].cost.slots
    }
    s[0].li.measured = s[0].cost.measured
}

// Les deux derniers registres (regs[-2:]) ont le même canonique (un ensemble d'un élément)
fn lw_same_last(s: ptr<LwCtx>) -> bool {
    var a: u64 = LW_NONE
    var b: u64 = LW_NONE
    for (var i: u64 = 0; i < lw_nops(s); i += 1) {
        if (lw_is_reg(s, i)) {
            a = b
            b = lw_canon(s, i)
        }
    }
    if (b == LW_NONE) {
        return 0
    }
    if (a == LW_NONE || a == b) {
        return 1
    }
    return 0
}

fn lw_nregs(s: ptr<LwCtx>) -> u64 {
    var k: u64 = 0
    for (var i: u64 = 0; i < lw_nops(s); i += 1) {
        if (lw_is_reg(s, i)) {
            k += 1
        }
    }
    return k
}

// Les registres de IrInstr.reads, ajoutés aux sources de u
fn lw_reads(s: ptr<LwCtx>, u: ptr<LwUop>, h: u64) {
    var n: ptr<IrNodes> = s[0].n
    var r: u64 = xw_get(n, h, "reads")
    for (var i: u64 = 0; i < xn_aux(n, r); i += 1) {
        var t: slice<u8> = xn_text(n, xn_word(n, r, 1 + i))
        lw_src(u, lw_intern(s, t))
    }
}

// lower._lower_one : l'instruction h (la first-ième de la boucle) sur le cœur x86 u
fn lw_x86_one(s: ptr<LwCtx>, u: ptr<Uarch>, h: u64, first: u64) {
    lw_begin(s, first)
    var known: u64 = lw_cost(s, u, h)
    var c: ptr<UcCtx> = s[0].c
    var t: ptr<IsaTab> = c[0].t
    var m: slice<u8> = c[0].mnemonic
    if (known == 0) {
        var (has: u64, alu: u64) = lw_alu(s, u)
        if (has == 0) {
            alu = 1 | 2 | 32 | 64          // _FALLBACK : {0, 1, 5, 6}
        }
        lw_cost_one(s, alu)
        s[0].li.modeled = 0
    }
    lw_cost_notes(s, known, 0)
    if (is_in(t, m, IS_SET_STACK)) {
        lw_x86_stack(s, u)
        return
    }
    var f: u64 = is_flags(t, m)
    var reads: slice<u8> = ""
    var writes_t: slice<u8> = ""
    var sk: u64 = is_find(t, m)
    if (sk != IS_NONE) {
        var sem: ptr<IsSem> = is_sem_at(t, sk)
        if (sem[0].in_table) {
            reads = sem[0].reads
            writes_t = sem[0].writes
        }
    }
    var nops: u64 = lw_nops(s)
    var nregs: u64 = lw_nregs(s)
    var dest_reg: bool = 0
    if (nops > 0 && f & IS_DEST_WRITTEN != 0 && lw_is_reg(s, 0)) {
        dest_reg = 1
    }
    var store: u64 = LW_NONE
    if (nops > 0 && f & IS_DEST_WRITTEN != 0 && lw_is_mem(s, 0)) {
        store = 0
    }
    // zero idiom : vxorps x, x, x / xor r, r
    if (f & IS_ZERO_IDIOM != 0 && nregs == nops && nops >= 2 && lw_same_last(s)) {
        s[0].li.nnotes = 0
        lw_note_text(s, "zero idiom: éliminé au renommage, aucune dépendance")
        var z: ptr<LwUop> = lw_uop(s, LW_ELIM, 0, 0)
        var r0: u64 = LW_NONE
        for (var i: u64 = 0; i < nops; i += 1) {
            if (r0 == LW_NONE && lw_is_reg(s, i)) {
                r0 = lw_canon(s, i)
            }
        }
        lw_write(z, r0)
        if (f & IS_WRITES_FLAGS != 0) {
            lw_write(z, s[0].flags_id)
        }
        s[0].li.fused = 1
        s[0].li.modeled = 1
        s[0].li.measured = 1
        return
    }
    var ones: bool = 0
    if (f & IS_ONES_IDIOM != 0 && nregs == nops && lw_same_last(s)) {
        ones = 1
    }
    if (ones) {
        lw_note_text(s, "toutes les voies à 1 : aucune dépendance, mais un µop s'exécute")
    }
    // les sources, rangées dans un uop de travail hors de cur
    var srcs: LwUop
    srcs.nsrcs = 0
    srcs.nwrites = 0
    var mem_src: u64 = LW_NONE
    for (var i: u64 = 0; i < nops; i += 1) {
        if (lw_is_reg(s, i)) {
            var r: ptr<IsReg> = lw_reg(s, i)
            var merges: bool = lw_merges(r)
            if (!ones && (i > 0 || f & IS_DEST_READ != 0 || merges || f & IS_DEST_WRITTEN == 0)) {
                lw_src(&srcs, lw_canon(s, i))
            }
        } else if (lw_is_mem(s, i)) {
            if (f & IS_ADDRESS_ONLY != 0) {
                lw_address(s, &srcs, i, 0)
            } else if (i > 0 || f & IS_DEST_READ != 0 || f & IS_DEST_WRITTEN == 0) {
                mem_src = i
            }
        }
    }
    if (f & IS_READS_FLAGS != 0) {
        lw_src(&srcs, s[0].flags_id)
    }
    lw_implicit(s, &srcs, reads, 0)
    lw_reads(s, &srcs, h)
    // un accès plus large que le chemin de données est découpé
    var width: u64 = 0
    var vector: bool = 0
    for (var i: u64 = 0; i < nops; i += 1) {
        if (lw_is_reg(s, i) && lw_vec(s, i)) {
            vector = 1
            var r: ptr<IsReg> = lw_reg(s, i)
            if (r[0].bits > width) {
                width = r[0].bits
            }
        }
    }
    if (u[0].datapath_bits == 0) {
        lw_refuse("un chemin de données de 0 bit")
    }
    var pieces: u64 = width / u[0].datapath_bits
    if (pieces < 1) {
        pieces = 1
    }
    var has_load: bool = 0
    var load_idx: u64 = 0
    if (mem_src != LW_NONE) {
        var lat: u64 = u[0].load_latency_gpr
        if (vector) {
            lat = u[0].load_latency_vec
        }
        var slot: u64 = lw_x86_slot(s, mem_src)
        var late: bool = 0
        var renaming: bool = lw_renaming(u)
        if (slot != LW_NONE && renaming && !vector) {
            late = 1
        }
        for (var k: u64 = 0; k < pieces; k += 1) {
            var l: ptr<LwUop> = lw_uop(s, LW_LOAD, u[0].load_ports, lat)
            lw_address(s, l, mem_src, 0)
            if (slot != LW_NONE) {
                lw_src(l, slot)
            }
            if (k > 0) {
                l[0].secondary = 1
            }
            if (late) {
                l[0].late_reg = slot
                l[0].late_n = lat + 1
                l[0].after = LW_RENAMED
            }
        }
        if (late) {
            lw_note_text(s, "relit la pile: si le store précédent y a mis un registre (mov), ou l'a modifiée en place avec un immédiat, sa valeur vient au renommage (renommage mémoire) ; sinon, transfert store→load")
        } else if (slot != LW_NONE) {
            lw_note_text(s, "relit la pile: attend le store précédent au même endroit (transfert store→load)")
        }
        has_load = 1
        load_idx = pieces - 1
        if (pieces > 1) {
            lw_pieces_note(s, "accès ", width, pieces, u[0].datapath_bits)
        }
    }
    // les écritures
    var w: LwUop
    w.nwrites = 0
    if (dest_reg) {
        lw_write(&w, lw_canon(s, 0))
    }
    if (f & IS_WRITES_FLAGS != 0) {
        lw_write(&w, s[0].flags_id)
    }
    lw_implicit(s, &w, writes_t, 1)
    if (f & IS_SRC_WRITTEN != 0 && nops > 1 && lw_is_reg(s, 1)) {
        lw_write(&w, lw_canon(s, 1))
    }
    if (s[0].cost.n > 0) {
        // tous les uops d'exécution partent des entrées ; le dernier rend le résultat
        for (var k: u64 = 0; k < s[0].cost.n; k += 1) {
            var last: bool = k == s[0].cost.n - 1
            var lat2: u64 = 1
            if (last) {
                lat2 = s[0].cost.latency
            }
            var e: ptr<LwUop> = lw_uop(s, LW_EXEC, s[0].cost.ports[k], lat2)
            lw_srcs_from(e, &srcs)
            if (has_load) {
                for (var j: u64 = 0; j < pieces; j += 1) {
                    lw_usrc(e, j)
                }
            }
            if (last && (store == LW_NONE || s[0].cost.serial != 0)) {
                lw_writes_from(e, &w)
            }
            if (last) {
                e[0].busy = s[0].cost.busy
                e[0].serial = s[0].cost.serial
            }
        }
    } else if (store == LW_NONE) {
        if (has_load) {
            var l2: ptr<LwUop> = lw_uop_at(s, load_idx)
            l2[0].nwrites = 0
            lw_writes_from(l2, &w)
            l2[0].nusrcs = 0
            for (var j: u64 = 0; j < load_idx; j += 1) {
                lw_usrc(l2, j)
            }
        } else {
            var fo: u64 = lw_folded(s, u)
            var e2: ptr<LwUop> = lw_uop(s, LW_ELIM, 0, 0)
            if (fo == 0) {
                e2[0].kind = LW_EXEC
                e2[0].ports = u[0].imm_fold_ports
                e2[0].latency = 1
            } else if (fo == 1) {
                e2[0].folded = 1
            }
            lw_srcs_from(e2, &srcs)
            lw_writes_from(e2, &w)
        }
    }
    if (store != LW_NONE) {
        var any: bool = s[0].ncur > 0
        var data_src: u64 = s[0].ncur - 1
        var slot2: u64 = lw_x86_slot(s, store)
        for (var k: u64 = 0; k < pieces; k += 1) {
            var a: ptr<LwUop> = lw_uop(s, LW_STA, u[0].store_addr_ports, 1)
            lw_address(s, a, store, 0)
            var d: ptr<LwUop> = lw_uop(s, LW_STD, u[0].store_data_ports, 1)
            if (any) {
                lw_usrc(d, data_src)
            } else {
                lw_srcs_from(d, &srcs)
            }
            if (slot2 != LW_NONE && k == pieces - 1) {
                lw_write(d, slot2)
            }
        }
        if (pieces > 1 && mem_src == LW_NONE) {
            lw_pieces_note(s, "écriture ", width, pieces, u[0].datapath_bits)
        }
    }
    // micro-fusion : une charge va avec le premier uop d'exécution, sta + std partagent un slot
    var execs: u64 = 0
    for (var i: u64 = 0; i < s[0].ncur; i += 1) {
        var x: ptr<LwUop> = lw_uop_at(s, i)
        if (x[0].kind == LW_EXEC) {
            execs += 1
        }
    }
    var stores: u64 = 0
    if (store != LW_NONE) {
        stores = pieces
    }
    var fused: u64 = 1
    if (s[0].cost.slotted == 1) {
        fused = s[0].cost.slots
    } else {
        if (execs + stores > fused) {
            fused = execs + stores
        }
        if (mem_src != LW_NONE && pieces > fused) {
            fused = pieces
        }
    }
    s[0].li.fused = fused
    s[0].li.measured = s[0].cost.measured
    s[0].li.renamed = lw_renamed_store(s, u)
}

// `accès 256 bits découpé en 2 × 128 bits` (ou `écriture ... découpée`)
fn lw_pieces_note(s: ptr<LwCtx>, what: slice<u8>, width: u64, pieces: u64, bits: u64) {
    lw_b_reset(s)
    lw_b_add(s, what)
    lw_b_int(s, 0, width, 0)
    if (uc_same(what, "accès ")) {
        lw_b_add(s, " bits découpé en ")
    } else {
        lw_b_add(s, " bits découpée en ")
    }
    lw_b_int(s, 0, pieces, 0)
    lw_b_add(s, " × ")
    lw_b_int(s, 0, bits, 0)
    lw_b_add(s, " bits")
    lw_note(s, lw_b_intern(s))
}

// lower.fuses : first suivi du saut jcc forment un seul uop
fn lw_fuses(t: ptr<IsaTab>, first: slice<u8>, jcc: slice<u8>) -> bool {
    if (is_flags(t, first) & IS_FUSES_WITH_JCC == 0) {
        return 0
    }
    var cc: slice<u8> = jcc
    if (cc.len > 0 && cc[0] == 'j') {
        cc = cc[1..cc.len]
    }
    if (uc_same(first, "test") || uc_same(first, "and")) {
        return 1
    }
    var never: bool = lw_never_fused(cc)
    if (uc_same(first, "inc") || uc_same(first, "dec")) {
        if (!never && !lw_on_carry(cc)) {
            return 1
        }
        return 0
    }
    if (never) {
        return 0
    }
    return 1
}

fn lw_never_fused(cc: slice<u8>) -> bool {
    if (uc_same(cc, "o") || uc_same(cc, "no") || uc_same(cc, "s") || uc_same(cc, "ns")) {
        return 1
    }
    if (uc_same(cc, "p") || uc_same(cc, "pe") || uc_same(cc, "np") || uc_same(cc, "po")) {
        return 1
    }
    return 0
}

fn lw_on_carry(cc: slice<u8>) -> bool {
    if (uc_same(cc, "b") || uc_same(cc, "nae") || uc_same(cc, "c") || uc_same(cc, "ae") || uc_same(cc, "nb")) {
        return 1
    }
    if (uc_same(cc, "nc") || uc_same(cc, "a") || uc_same(cc, "nbe") || uc_same(cc, "be") || uc_same(cc, "na")) {
        return 1
    }
    return 0
}

// lower._macro_fuse : l'instruction en cours (décodée dans s.c, mnémonique first) et le saut jcc ;
// rend 1 si elles sont fusionnées (le saut compté dans li.count)
fn lw_macro_fuse(s: ptr<LwCtx>, u: ptr<Uarch>, first: slice<u8>, jcc: slice<u8>) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    if (!lw_fuses(c[0].t, first, jcc)) {
        return 0
    }
    var has_mem: bool = 0
    var has_imm: bool = 0
    for (var i: u64 = 0; i < lw_nops(s); i += 1) {
        if (lw_is_mem(s, i)) {
            has_mem = 1
        }
        if (lw_is_imm(s, i)) {
            has_imm = 1
        }
    }
    if (has_mem && has_imm) {
        return 0
    }
    var n: u64 = 0
    var at: u64 = 0
    for (var i: u64 = 0; i < s[0].ncur; i += 1) {
        var x: ptr<LwUop> = lw_uop_at(s, i)
        if (x[0].kind == LW_EXEC) {
            n += 1
            at = i
        }
    }
    if (n != 1) {
        return 0
    }
    var e: ptr<LwUop> = lw_uop_at(s, at)
    e[0].ports = u[0].branch_ports
    lw_note_text(s, "macro-fusion avec le saut: 1 seul uop (ports de branchement)")
    s[0].li.count = 2
    s[0].li.renamed = 0
    return 1
}

// --- aarch64 : sim/lower_a64.py -----------------------------------------------------------------

fn lw_a64_atomic_result(m: slice<u8>) -> u64 {
    if (uc_starts(m, "cas")) {
        return 0
    }
    return 1
}

// lower_a64._slot : [x29, #d] ou [xsp, #d] sans index, symbole ni écriture de la base
fn lw_a64_slot(s: ptr<LwCtx>, i: u64, k: u64, size: u64, sym: u64) -> u64 {
    var o: ptr<UcOp> = lw_op(s, i)
    var base: slice<u8> = o[0].base
    var size_t: slice<u8> = o[0].size
    if (o[0].has_base == 0 || !(uc_same(base, "x29") || uc_same(base, "xsp"))) {
        return LW_NONE
    }
    if (o[0].has_index == 1 || sym == 1 || o[0].has_size == 1 && uc_same(size_t, "!")) {
        return LW_NONE
    }
    var add: u64 = k * size
    var neg: u64 = 0
    var mag: u64 = 0
    if (o[0].disp_neg == 1) {
        if (o[0].disp > add) {
            neg = 1
            mag = o[0].disp - add
        } else {
            mag = add - o[0].disp
        }
    } else {
        mag = o[0].disp + add
    }
    lw_b_reset(s)
    lw_b_add(s, "mem:")
    lw_b_add(s, base)
    lw_b_int(s, neg, mag, 1)
    return lw_b_intern(s)
}

// MemOp.symbol de l'opérande i de l'instruction h : 1 s'il en a un
fn lw_symbol(s: ptr<LwCtx>, h: u64, i: u64) -> u64 {
    var n: ptr<IrNodes> = s[0].n
    var ops: u64 = xw_get(n, h, "operands")
    var o: u64 = xn_word(n, ops, 1 + i)
    if (xn_kind(n, xw_get(n, o, "symbol")) == VK_STR) {
        return 1
    }
    return 0
}

// lower_a64._memory : ldr / ldp / str / stp / ldar / ldapr / stlr
fn lw_a64_memory(s: ptr<LwCtx>, u: ptr<Uarch>, h: u64) {
    var uctx: ptr<UcCtx> = s[0].c
    var m: slice<u8> = uctx[0].mnemonic
    var mi: u64 = lw_first_mem(s)
    var sym: u64 = lw_symbol(s, h, mi)
    var nops: u64 = lw_nops(s)
    var nregs: u64 = lw_nregs(s)
    var r0: u64 = LW_NONE
    var r1: u64 = LW_NONE
    for (var i: u64 = 0; i < nops; i += 1) {
        if (lw_is_reg(s, i)) {
            if (r0 == LW_NONE) {
                r0 = i
            } else if (r1 == LW_NONE) {
                r1 = i
            }
        }
    }
    var size: u64 = 8
    var fp: bool = 0
    if (nregs > 0) {
        var r: ptr<IsReg> = lw_reg(s, r0)
        size = r[0].bits / 8
        if (size < 1) {
            size = 1
        }
        var gpr: bool = lw_gpr(r)
        if (!gpr) {
            fp = 1
        }
    }
    lw_note_text(s, "modèle LLVM du Neoverse N2")
    var o: ptr<UcOp> = lw_op(s, mi)
    var (has_alu: u64, alu: u64) = lw_alu(s, u)
    if (o[0].has_index == 1 && fp && size == 16) {
        var e: ptr<LwUop> = lw_uop(s, LW_EXEC, alu, 1)
        lw_address(s, e, mi, 1)
        lw_note_text(s, "adresse base + index (registre q) : un uop entier de plus")
    }
    if (uc_same(m, "ldar") || uc_same(m, "ldapr") || uc_same(m, "stlr")) {
        lw_note_text(s, "ordonné (acquire / release) : un accès simple pour le modèle, l'ordre n'est pas facturé")
    }
    var k: u64 = 0
    if (uc_starts(m, "ld")) {
        for (var i: u64 = 0; i < nops; i += 1) {
            if (lw_is_reg(s, i)) {
                var lat: u64 = u[0].load_latency_gpr
                if (lw_vec(s, i)) {
                    lat = u[0].load_latency_vec
                }
                var slot: u64 = lw_a64_slot(s, mi, k, size, sym)
                var dest: u64 = lw_a64_reg(s, i)
                var before: u64 = s[0].ncur
                var l: ptr<LwUop> = lw_uop(s, LW_LOAD, u[0].load_ports, lat)
                lw_address(s, l, mi, 1)
                if (slot != LW_NONE) {
                    lw_src(l, slot)
                }
                if (dest != LW_NONE) {
                    lw_write(l, dest)
                }
                if (k > 0) {
                    l[0].secondary = 1
                }
                if (fp && before > 0) {
                    lw_usrc(l, 0)
                }
                k += 1
            }
        }
    } else {
        for (var i: u64 = 0; i < nops; i += 1) {
            if (lw_is_reg(s, i)) {
                var src: u64 = lw_a64_reg(s, i)
                var slot2: u64 = lw_a64_slot(s, mi, k, size, sym)
                var a: ptr<LwUop> = lw_uop(s, LW_STA, u[0].store_addr_ports, 1)
                lw_address(s, a, mi, 1)
                var dlat: u64 = 1
                if (fp) {
                    dlat = 2
                }
                var d: ptr<LwUop> = lw_uop(s, LW_STD, u[0].store_data_ports, dlat)
                if (src != LW_NONE) {
                    lw_src(d, src)
                }
                if (slot2 != LW_NONE) {
                    lw_write(d, slot2)
                }
                k += 1
                if (uc_same(m, "stp")) {
                    break
                }
            }
        }
        if (uc_same(m, "stp") && nregs == 2) {
            var dst2: ptr<LwUop> = lw_uop_at(s, s[0].ncur - 1)
            var second: u64 = lw_a64_reg(s, r1)
            if (second != LW_NONE) {
                lw_src(dst2, second)
            }
            var slot3: u64 = lw_a64_slot(s, mi, 1, size, sym)
            if (slot3 != LW_NONE) {
                lw_write(dst2, slot3)
            }
        }
    }
    // _writeback : [x, #d]! ou un immédiat après l'accès (post-indexé)
    var wb: bool = 0
    var osize: slice<u8> = o[0].size
    var obase: slice<u8> = o[0].base
    if (o[0].has_size == 1 && uc_same(osize, "!")) {
        wb = 1
    }
    for (var i: u64 = mi + 1; i < nops; i += 1) {
        if (lw_is_imm(s, i)) {
            wb = 1
        }
    }
    if (wb) {
        var b: u64 = lw_intern(s, obase)
        var e2: ptr<LwUop> = lw_uop(s, LW_EXEC, alu, 1)
        lw_src(e2, b)
        lw_write(e2, b)
        lw_note_text(s, "mise à jour de la base (pré/post-indexé) : un uop entier")
    }
}

// lower_a64._NO_DEST
fn lw_a64_no_dest(t: ptr<IsaTab>, m: slice<u8>) -> bool {
    if (uc_same(m, "cmp") || uc_same(m, "tst") || uc_same(m, "fcmp") || uc_same(m, "b") || uc_same(m, "br")) {
        return 1
    }
    if (uc_same(m, "ret") || uc_same(m, "bl") || uc_same(m, "blr")) {
        return 1
    }
    return is_in(t, m, IS_SET_JCC_A64 | IS_SET_CBZ_A64)
}

fn lw_a64_reads_dest(m: slice<u8>) -> bool {
    if (uc_same(m, "movk") || uc_same(m, "fmla") || uc_same(m, "mla") || uc_same(m, "udot")) {
        return 1
    }
    return uc_same(m, "bit")
}

// lower_a64._lower_one : l'instruction h (la first-ième de la boucle) sur le cœur aarch64 u
fn lw_a64_one(s: ptr<LwCtx>, u: ptr<Uarch>, h: u64, first: u64) {
    lw_begin(s, first)
    var known: u64 = lw_cost(s, u, h)
    var c: ptr<UcCtx> = s[0].c
    var t: ptr<IsaTab> = c[0].t
    var m: slice<u8> = c[0].mnemonic
    var nops: u64 = lw_nops(s)
    var (has_alu: u64, alu: u64) = lw_alu(s, u)
    if (uc_atomic(m)) {
        var mi: u64 = lw_first_mem(s)
        var want: u64 = lw_a64_atomic_result(m)
        var e: ptr<LwUop> = lw_uop(s, LW_EXEC, s[0].cost.ports[0], s[0].cost.latency)
        var out: u64 = LW_NONE
        var k: u64 = 0
        for (var i: u64 = 0; i < nops; i += 1) {
            if (lw_is_reg(s, i)) {
                var r: u64 = lw_a64_reg(s, i)
                if (r != LW_NONE) {
                    lw_src(e, r)
                }
                if (k == want) {
                    out = r
                }
                k += 1
            }
        }
        lw_address(s, e, mi, 1)
        if (out != LW_NONE) {
            lw_write(e, out)
        }
        e[0].serial = s[0].cost.serial
        lw_note_text(s, "atomique LSE")
        lw_cost_note(s)
        return
    }
    if (uc_same(m, "prfm")) {
        var l: ptr<LwUop> = lw_uop(s, LW_LOAD, u[0].load_ports, u[0].load_latency_gpr)
        lw_address(s, l, lw_first_mem(s), 1)
        lw_note_text(s, "préchargement : aucun registre écrit")
        return
    }
    if (uc_a64_memory(m)) {
        lw_a64_memory(s, u, h)
        return
    }
    if (known == 0) {
        lw_cost_one(s, alu)
        s[0].li.modeled = 0
    }
    lw_cost_notes(s, known, 1)
    var nregs: u64 = lw_nregs(s)
    var has_dest: bool = 0
    if (!lw_a64_no_dest(t, m) && nregs > 0) {
        has_dest = 1
    }
    var srcs: LwUop
    srcs.nsrcs = 0
    var seen: u64 = 0
    var r0: u64 = LW_NONE
    for (var i: u64 = 0; i < nops; i += 1) {
        if (lw_is_reg(s, i)) {
            if (seen == 0) {
                r0 = i
            }
            if (seen > 0 || !has_dest || lw_a64_reads_dest(m)) {
                var r: u64 = lw_a64_reg(s, i)
                if (r != LW_NONE) {
                    lw_src(&srcs, r)
                }
            }
            seen += 1
        }
    }
    if (uc_same(m, "cset") || uc_same(m, "csel") || is_in(t, m, IS_SET_JCC_A64)) {
        lw_src(&srcs, s[0].flags_id)
    }
    if (uc_same(m, "ret")) {
        lw_src(&srcs, s[0].x30_id)
    }
    var w: LwUop
    w.nwrites = 0
    if (has_dest) {
        var dest: u64 = lw_a64_reg(s, r0)
        if (dest != LW_NONE) {
            lw_write(&w, dest)
        }
    }
    if (uc_same(m, "cmp") || uc_same(m, "tst") || uc_same(m, "fcmp") || uc_same(m, "adds") || uc_same(m, "subs")) {
        lw_write(&w, s[0].flags_id)
    }
    if (uc_same(m, "bl") || uc_same(m, "blr")) {
        lw_write(&w, s[0].x30_id)
    }
    for (var k: u64 = 0; k < s[0].cost.n; k += 1) {
        var last: bool = k == s[0].cost.n - 1
        var lat: u64 = 1
        if (last) {
            lat = s[0].cost.latency
        }
        var e2: ptr<LwUop> = lw_uop(s, LW_EXEC, s[0].cost.ports[k], lat)
        lw_srcs_from(e2, &srcs)
        if (last) {
            lw_writes_from(e2, &w)
            e2[0].busy = s[0].cost.busy
            e2[0].serial = s[0].cost.serial
        }
    }
    if (s[0].ncur == 0) {
        var z: ptr<LwUop> = lw_uop(s, LW_ELIM, 0, 0)
        lw_srcs_from(z, &srcs)
        lw_writes_from(z, &w)
    }
    var late: u64 = 0
    if (uc_same(m, "fmla") || uc_same(m, "udot")) {
        late = 2
    }
    if (late > 0 && r0 != LW_NONE) {
        var acc: u64 = lw_a64_reg(s, r0)
        if (acc != LW_NONE) {
            if (s[0].cost.latency < late) {
                lw_refuse("une latence d'accumulation négative")
            }
            var z2: ptr<LwUop> = lw_uop_at(s, s[0].ncur - 1)
            z2[0].late_reg = acc
            z2[0].late_n = late
            z2[0].after = lw_intern(s, m)
            lw_b_reset(s)
            lw_b_add(s, "accumulateur lu 2 cycles plus tard : d'une ")
            lw_b_add(s, m)
            lw_b_add(s, " à la suivante, ")
            lw_b_int(s, 0, s[0].cost.latency - late, 0)
            lw_b_add(s, " cycles (guide d'optimisation d'Arm)")
            lw_note(s, lw_b_intern(s))
        }
    }
}

// --- le corps d'une boucle ----------------------------------------------------------------------

// lower.lower_body : les instructions hs (handles de l'arène, n d'entre elles) sur le cœur u ;
// targets[i] = 1 : l'instruction i est la cible d'un saut (jamais fusionnée avec la précédente).
// Le corps abaissé est dans s.out (vidé d'abord), ses uops dans s.uops.
fn lw_body(s: ptr<LwCtx>, u: ptr<Uarch>, hs: ptr<u64>, targets: ptr<u64>, n: u64) {
    s[0].out.len = 0
    s[0].uops.len = 0
    var c: ptr<UcCtx> = s[0].c
    var arch: slice<u8> = ua_bytes(c[0].m, u[0].isa)
    var a64: bool = uc_same(arch, "aarch64")
    var t: ptr<IsaTab> = c[0].t
    var i: u64 = 0
    while (i < n) {
        unsafe { var h: u64 = hs[i] }
        if (a64) {
            lw_a64_one(s, u, h, i)
            lw_commit(s)
            i += 1
            continue
        }
        lw_x86_one(s, u, h, i)
        var fused: u64 = 0
        var nt: u64 = 0
        if (i + 1 < n) {
            unsafe { nt = targets[i + 1] }
        }
        var fusion: bool = lw_fusion(u)
        if (fusion && i + 1 < n && nt == 0) {
            unsafe { var hj: u64 = hs[i + 1] }
            var nn: ptr<IrNodes> = s[0].n
            var jm: slice<u8> = xn_text(nn, xw_get(nn, hj, "mnemonic"))
            if (is_in(t, jm, IS_SET_JCC)) {
                var cf: ptr<UcCtx> = s[0].c
                var first: slice<u8> = cf[0].mnemonic
                fused = lw_macro_fuse(s, u, first, jm)
            }
        }
        lw_commit(s)
        i += 1 + fused
    }
}
