// bootstrap/sim_lower.cl : l'abaissement d'une boucle en uops, comme sim/lower.py et
// sim/lower_a64.py (#947, étape 3, P1).
//
// Un outil (préfixe sim_) : hors du sous-ensemble gelé, compilé par ir.cl. sl_body abaisse les
// instructions d'une boucle de l'IR relue (irread.cl) sur un cœur : micro-fusion des charges,
// macro-fusion cmp + jcc, zero idiom, élimination des mov, renommage mémoire, accès découpés
// (x86) ; accès nommés, index, base mise à jour, atomiques LSE, accumulateur lu tard (aarch64).
// Les coûts viennent de uacost.cl (uc_chosen).
//
// Les registres canoniques, les emplacements de pile (`mem:rsp-8`) et les notes sont des textes
// internés (SlCtx.names) : un uop ne porte que des entiers. Les listes d'un uop ont une taille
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

const SL_LOAD = 1
const SL_EXEC = 2
const SL_STA = 3
const SL_STD = 4
const SL_ELIM = 5

const SL_NONE = 18446744073709551615
const SL_RENAMED = 1        // SlUop.after : un store que le renommage mémoire cache
const SL_SRCS = 24          // les sources registres d'un uop
const SL_USRCS = 8          // les uops de la même instruction lus
const SL_WRITES = 16
const SL_NOTES = 8
const SL_CUR = 32           // les uops d'une instruction
const SL_BUF = 1024

struct SlUop {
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
    late_reg: u64       // SL_NONE : aucune source lue tard
    late_n: u64
    after: u64          // 0 : aucun ; SL_RENAMED ; sinon le texte interné du mnémonique
    folded: u64
}

// Une LoweredInstr : ses instructions (first, count : 1 ou 2), ses uops dans SlCtx.uops
struct SlInstr {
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
struct SlCost {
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

struct SlCtx {
    c: ptr<UcCtx>
    h: ptr<Heap>
    n: ptr<IrNodes>
    names: Vec<Str>
    index: Map<Str, u64>
    uops: Vec<SlUop>
    out: Vec<SlInstr>
    cur: ptr<SlUop>     // les uops de l'instruction en cours (SL_CUR)
    ncur: u64
    li: SlInstr         // l'instruction en cours
    cost: SlCost
    buf: ptr<u8>
    nbuf: u64
    flags_id: u64       // "flags"
    x30_id: u64
}

fn sl_init(s: ptr<SlCtx>, c: ptr<UcCtx>, n: ptr<IrNodes>) {
    s[0].c = c
    var m: ptr<UaModel> = c[0].m
    s[0].h = m[0].h
    s[0].n = n
    vec_init(Str, &s[0].names)
    map_init(Str, u64, &s[0].index)
    vec_init(SlUop, &s[0].uops)
    vec_init(SlInstr, &s[0].out)
    s[0].cur = alloc_or_exit(SlUop, s[0].h, SL_CUR)
    s[0].ncur = 0
    s[0].buf = alloc_or_exit(u8, s[0].h, SL_BUF)
    s[0].nbuf = 0
    var z: slice<u8> = ""
    sl_intern(s, z)                 // le rang 0 : le texte vide
    s[0].flags_id = sl_intern(s, "flags")
    s[0].x30_id = sl_intern(s, "x30")
}

fn sl_refuse(why: slice<u8>) {
    eprint("simdump : ")
    eprint(why)
    eprint(" (pas encore)\n")
    sys_exit_group(3)
}

// Le rang du texte t, copié sur le tas la première fois
fn sl_intern(s: ptr<SlCtx>, t: slice<u8>) -> u64 {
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

fn sl_name(s: ptr<SlCtx>, k: u64) -> slice<u8> {
    var d: ptr<Str> = s[0].names.data
    unsafe { var e: ptr<Str> = &d[k] }
    unsafe { return slice(e[0].ptr, e[0].len) }
}

// --- le tampon des textes construits ----------------------------------------------------------

fn sl_b_reset(s: ptr<SlCtx>) {
    s[0].nbuf = 0
}

fn sl_b_add(s: ptr<SlCtx>, t: slice<u8>) {
    if (s[0].nbuf + t.len > SL_BUF) {
        sl_refuse("un texte trop long")
    }
    for (var i: u64 = 0; i < t.len; i += 1) {
        unsafe { s[0].buf[s[0].nbuf + i] = t[i] }
    }
    s[0].nbuf += t.len
}

// L'entier signé (neg, mag) en décimal, précédé de son signe si plus est 1 (format {:+d})
fn sl_b_int(s: ptr<SlCtx>, neg: u64, mag: u64, plus: u64) {
    if (neg == 1 && mag != 0) {
        sl_b_add(s, "-")
    } else if (plus == 1) {
        sl_b_add(s, "+")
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
    sl_b_add(s, d[k..24])
}

fn sl_b_intern(s: ptr<SlCtx>) -> u64 {
    unsafe { return sl_intern(s, slice(s[0].buf, s[0].nbuf)) }
}

// --- l'instruction en cours -------------------------------------------------------------------

fn sl_note(s: ptr<SlCtx>, k: u64) {
    if (s[0].li.nnotes >= SL_NOTES) {
        sl_refuse("trop de notes pour une instruction")
    }
    s[0].li.notes[s[0].li.nnotes] = k
    s[0].li.nnotes += 1
}

fn sl_note_text(s: ptr<SlCtx>, t: slice<u8>) {
    sl_note(s, sl_intern(s, t))
}

fn sl_uop_at(s: ptr<SlCtx>, i: u64) -> ptr<SlUop> {
    unsafe { return &s[0].cur[i] }
}

// Un uop de plus à la fin de l'instruction en cours : genre, ports, latence ; le reste vide
fn sl_uop(s: ptr<SlCtx>, kind: u64, ports: u64, latency: u64) -> ptr<SlUop> {
    if (s[0].ncur >= SL_CUR) {
        sl_refuse("trop d'uops pour une instruction")
    }
    var u: ptr<SlUop> = sl_uop_at(s, s[0].ncur)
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
    u[0].late_reg = SL_NONE
    u[0].late_n = 0
    u[0].after = 0
    u[0].folded = 0
    return u
}

fn sl_src(u: ptr<SlUop>, r: u64) {
    if (u[0].nsrcs >= SL_SRCS) {
        sl_refuse("trop de sources pour un uop")
    }
    u[0].srcs[u[0].nsrcs] = r
    u[0].nsrcs += 1
}

fn sl_usrc(u: ptr<SlUop>, k: u64) {
    if (u[0].nusrcs >= SL_USRCS) {
        sl_refuse("trop d'uops lus par un uop")
    }
    u[0].usrcs[u[0].nusrcs] = k
    u[0].nusrcs += 1
}

fn sl_write(u: ptr<SlUop>, r: u64) {
    if (u[0].nwrites >= SL_WRITES) {
        sl_refuse("trop de registres écrits par un uop")
    }
    u[0].writes[u[0].nwrites] = r
    u[0].nwrites += 1
}

// Les sources de la liste l (un uop hors de cur : SlCtx.li n'en garde pas) copiées dans u
fn sl_srcs_from(u: ptr<SlUop>, l: ptr<SlUop>) {
    for (var i: u64 = 0; i < l[0].nsrcs; i += 1) {
        sl_src(u, l[0].srcs[i])
    }
}

fn sl_writes_from(u: ptr<SlUop>, l: ptr<SlUop>) {
    for (var i: u64 = 0; i < l[0].nwrites; i += 1) {
        sl_write(u, l[0].writes[i])
    }
}

fn sl_begin(s: ptr<SlCtx>, first: u64) {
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
fn sl_commit(s: ptr<SlCtx>) {
    s[0].li.uop0 = s[0].uops.len
    s[0].li.nuops = s[0].ncur
    for (var i: u64 = 0; i < s[0].ncur; i += 1) {
        var u: ptr<SlUop> = sl_uop_at(s, i)
        vec_push_or_exit(SlUop, &s[0].uops, s[0].h, u[0])
    }
    vec_push_or_exit(SlInstr, &s[0].out, s[0].h, s[0].li)
}

// --- les opérandes ------------------------------------------------------------------------------

fn sl_op(s: ptr<SlCtx>, i: u64) -> ptr<UcOp> {
    var c: ptr<UcCtx> = s[0].c
    return uc_op(&c[0].ops, i)
}

fn sl_nops(s: ptr<SlCtx>) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    return c[0].ops.len
}

fn sl_is_reg(s: ptr<SlCtx>, i: u64) -> bool {
    var o: ptr<UcOp> = sl_op(s, i)
    return o[0].kind == UC_REG
}

fn sl_is_mem(s: ptr<SlCtx>, i: u64) -> bool {
    var o: ptr<UcOp> = sl_op(s, i)
    return o[0].kind == UC_MEM
}

fn sl_is_imm(s: ptr<SlCtx>, i: u64) -> bool {
    var o: ptr<UcOp> = sl_op(s, i)
    return o[0].kind == UC_IMM
}

fn sl_reg(s: ptr<SlCtx>, i: u64) -> ptr<IsReg> {
    return uc_reg(s[0].c, sl_op(s, i))
}

fn sl_vec(s: ptr<SlCtx>, i: u64) -> bool {
    var r: ptr<IsReg> = sl_reg(s, i)
    if (sl_gpr(r)) {
        return 0
    }
    return 1
}

// Le registre canonique de l'opérande i, interné
fn sl_canon(s: ptr<SlCtx>, i: u64) -> u64 {
    var r: ptr<IsReg> = sl_reg(s, i)
    var t: slice<u8> = r[0].canonical
    return sl_intern(s, t)
}

// lower_a64._reg : SL_NONE pour le registre zéro
fn sl_a64_reg(s: ptr<SlCtx>, i: u64) -> u64 {
    var r: ptr<IsReg> = sl_reg(s, i)
    var t: slice<u8> = r[0].canonical
    if (uc_same(t, "xzr")) {
        return SL_NONE
    }
    return sl_intern(s, t)
}

// MemOp.address_regs (sans rip), ajoutés aux sources de u ; zero : sans le registre zéro
fn sl_address(s: ptr<SlCtx>, u: ptr<SlUop>, i: u64, zero: u64) {
    var o: ptr<UcOp> = sl_op(s, i)
    var base: slice<u8> = o[0].base
    var index: slice<u8> = o[0].index
    if (o[0].has_base == 1 && !uc_same(base, "rip") && !(zero == 1 && uc_same(base, "xzr"))) {
        sl_src(u, sl_intern(s, base))
    }
    if (o[0].has_index == 1 && !uc_same(index, "rip") && !(zero == 1 && uc_same(index, "xzr"))) {
        sl_src(u, sl_intern(s, index))
    }
}

// Le premier opérande mémoire, SL_NONE sans lui
fn sl_first_mem(s: ptr<SlCtx>) -> u64 {
    for (var i: u64 = 0; i < sl_nops(s); i += 1) {
        if (sl_is_mem(s, i)) {
            return i
        }
    }
    return SL_NONE
}

// Les registres implicites d'un texte d'isa (séparés par des espaces), ajoutés comme sources
// (writes 0) ou écritures (writes 1) de u
fn sl_implicit(s: ptr<SlCtx>, u: ptr<SlUop>, t: slice<u8>, writes: u64) {
    var a: u64 = 0
    for (var i: u64 = 0; i <= t.len; i += 1) {
        if (i == t.len || t[i] == ' ') {
            if (i > a) {
                var k: u64 = sl_intern(s, t[a..i])
                if (writes == 1) {
                    sl_write(u, k)
                } else {
                    sl_src(u, k)
                }
            }
            a = i + 1
        }
    }
}

// les champs bool lus par des fonctions (ir.cl : un bool écrit d'un appel)
fn sl_has_slots(k: ptr<UaCost>) -> bool {
    return k[0].has_slots
}

fn sl_renaming(u: ptr<Uarch>) -> bool {
    return u[0].memory_renaming
}

fn sl_renaming_in_place(u: ptr<Uarch>) -> bool {
    return u[0].memory_renaming_in_place
}

fn sl_fusion(u: ptr<Uarch>) -> bool {
    return u[0].macro_fusion
}

fn sl_merges(r: ptr<IsReg>) -> bool {
    return r[0].merges
}

fn sl_gpr(r: ptr<IsReg>) -> bool {
    return r[0].gpr
}

// --- la Cost ------------------------------------------------------------------------------------

fn sl_cost_from(s: ptr<SlCtx>, k: ptr<UaCost>) {
    var c: ptr<UcCtx> = s[0].c
    var m: ptr<UaModel> = c[0].m
    if (k[0].ports.len > 16) {
        sl_refuse("une Cost de plus de 16 uops")
    }
    var d: ptr<u64> = k[0].ports.data
    s[0].cost.n = k[0].ports.len
    for (var i: u64 = 0; i < k[0].ports.len; i += 1) {
        unsafe { s[0].cost.ports[i] = d[i] }
    }
    s[0].cost.latency = k[0].latency
    var hs: bool = sl_has_slots(k)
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
fn sl_cost_one(s: ptr<SlCtx>, ports: u64) {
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
fn sl_alu(s: ptr<SlCtx>, u: ptr<Uarch>) -> (u64, u64) {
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
fn sl_cost(s: ptr<SlCtx>, u: ptr<Uarch>, h: u64) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    uc_decode(c, s[0].n, h)
    var k: u64 = uc_chosen(c, u)
    var known: u64 = 1
    if (k == UC_NONE || k == UC_MEMORY) {
        known = 0
    } else if (k == UC_OUT) {
        sl_cost_from(s, &c[0].out)
    } else {
        sl_cost_from(s, uc_cost_at(u, k))
    }
    uc_decode(c, s[0].n, h)
    return known
}

// --- x86-64 : sim/lower.py ----------------------------------------------------------------------

// lower._slot : [rsp + d] sans index, le texte `mem:rsp+d` interné ; SL_NONE sinon
fn sl_x86_slot(s: ptr<SlCtx>, i: u64) -> u64 {
    var o: ptr<UcOp> = sl_op(s, i)
    var base: slice<u8> = o[0].base
    if (o[0].has_base == 0 || !uc_same(base, "rsp") || o[0].has_index == 1) {
        return SL_NONE
    }
    sl_b_reset(s)
    sl_b_add(s, "mem:rsp")
    sl_b_int(s, o[0].disp_neg, o[0].disp, 1)
    return sl_b_intern(s)
}

fn sl_in_place(m: slice<u8>) -> bool {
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
fn sl_renamed_store(s: ptr<SlCtx>, u: ptr<Uarch>) -> u64 {
    var renaming: bool = sl_renaming(u)
    var in_place: bool = sl_renaming_in_place(u)
    if (!renaming || sl_nops(s) == 0 || !sl_is_mem(s, 0)) {
        return 0
    }
    var sources: u64 = 0
    for (var i: u64 = 1; i < sl_nops(s); i += 1) {
        if (sl_is_reg(s, i)) {
            if (sl_vec(s, i)) {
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
    if (sl_in_place(m) && (sources == 0 || in_place)) {
        return 1
    }
    return 0
}

// lower._folded : 1 (replié au renommage), 0 (immédiat trop grand), SL_NONE (pas la règle)
fn sl_folded(s: ptr<SlCtx>, u: ptr<Uarch>) -> u64 {
    var uctx: ptr<UcCtx> = s[0].c
    var m: slice<u8> = uctx[0].mnemonic
    if (u[0].imm_fold_limit == 0 || sl_nops(s) == 0) {
        return SL_NONE
    }
    if (!uc_same(m, "add") && !uc_same(m, "sub") && !uc_same(m, "inc") && !uc_same(m, "dec")) {
        return SL_NONE
    }
    if (!sl_is_reg(s, 0)) {
        return SL_NONE
    }
    var mag: u64 = SL_NONE
    for (var i: u64 = 1; i < sl_nops(s); i += 1) {
        if (sl_is_imm(s, i)) {
            var o: ptr<UcOp> = sl_op(s, i)
            mag = o[0].mag
            break
        }
    }
    if (mag == SL_NONE) {
        if (sl_nops(s) != 1) {
            return SL_NONE
        }
        mag = 1
    }
    if (mag <= u[0].imm_fold_limit) {
        return 1
    }
    return 0
}

// Les notes du coût : inconnu, ou sa source (et sa note)
fn sl_cost_notes(s: ptr<SlCtx>, known: u64, a64: u64) {
    if (known == 0) {
        sl_note_text(s, "coût inconnu du modèle: 1 uop ALU, latence 1 supposés")
        return
    }
    if (a64 == 1) {
        sl_note_text(s, "modèle LLVM du Neoverse N2")
    } else if (s[0].cost.measured == 1) {
        sl_b_reset(s)
        sl_b_add(s, "uops.info: ")
        var c: ptr<UcCtx> = s[0].c
        var form: slice<u8> = ua_bytes(c[0].m, s[0].cost.form)
        sl_b_add(s, form)
        sl_note(s, sl_b_intern(s))
    } else {
        sl_note_text(s, "table manuelle")
    }
    sl_cost_note(s)
}

// La note de la Cost, s'il y en a une
fn sl_cost_note(s: ptr<SlCtx>) {
    var c: ptr<UcCtx> = s[0].c
    var note: slice<u8> = ua_bytes(c[0].m, s[0].cost.note)
    if (note.len > 0) {
        sl_note_text(s, note)
    }
}

// lower._lower_stack : push, pop, call, ret
fn sl_x86_stack(s: ptr<SlCtx>, u: ptr<Uarch>) {
    var uctx: ptr<UcCtx> = s[0].c
    var m: slice<u8> = uctx[0].mnemonic
    var reg: u64 = SL_NONE
    if (sl_nops(s) > 0 && sl_is_reg(s, 0)) {
        reg = sl_canon(s, 0)
    }
    if (uc_same(m, "pop") || uc_same(m, "ret")) {
        var l: ptr<SlUop> = sl_uop(s, SL_LOAD, u[0].load_ports, u[0].load_latency_gpr)
        if (uc_same(m, "pop") && reg != SL_NONE) {
            sl_write(l, reg)
        }
    }
    for (var k: u64 = 0; k < s[0].cost.n; k += 1) {
        var p: u64 = s[0].cost.ports[k]
        var inside: bool = 0
        if ((p & u[0].load_ports) == p || (p & u[0].store_addr_ports) == p || (p & u[0].store_data_ports) == p) {
            inside = 1
        }
        if (!inside) {
            sl_uop(s, SL_EXEC, p, 1)
        }
    }
    if (uc_same(m, "push") || uc_same(m, "call")) {
        sl_uop(s, SL_STA, u[0].store_addr_ports, 1)
        var d: ptr<SlUop> = sl_uop(s, SL_STD, u[0].store_data_ports, 1)
        if (uc_same(m, "push") && reg != SL_NONE) {
            sl_src(d, reg)
        }
    }
    sl_note_text(s, "pile: rsp suivi par le stack engine (pas de chaîne)")
    if (uc_same(m, "ret")) {
        sl_note_text(s, "adresse de retour prédite (RSB)")
    }
    s[0].li.fused = 1
    if (s[0].cost.slotted == 1) {
        s[0].li.fused = s[0].cost.slots
    }
    s[0].li.measured = s[0].cost.measured
}

// Les deux derniers registres (regs[-2:]) ont le même canonique (un ensemble d'un élément)
fn sl_same_last(s: ptr<SlCtx>) -> bool {
    var a: u64 = SL_NONE
    var b: u64 = SL_NONE
    for (var i: u64 = 0; i < sl_nops(s); i += 1) {
        if (sl_is_reg(s, i)) {
            a = b
            b = sl_canon(s, i)
        }
    }
    if (b == SL_NONE) {
        return 0
    }
    if (a == SL_NONE || a == b) {
        return 1
    }
    return 0
}

fn sl_nregs(s: ptr<SlCtx>) -> u64 {
    var k: u64 = 0
    for (var i: u64 = 0; i < sl_nops(s); i += 1) {
        if (sl_is_reg(s, i)) {
            k += 1
        }
    }
    return k
}

// Les registres de IrInstr.reads, ajoutés aux sources de u
fn sl_reads(s: ptr<SlCtx>, u: ptr<SlUop>, h: u64) {
    var n: ptr<IrNodes> = s[0].n
    var r: u64 = xw_get(n, h, "reads")
    for (var i: u64 = 0; i < xn_aux(n, r); i += 1) {
        var t: slice<u8> = xn_text(n, xn_word(n, r, 1 + i))
        sl_src(u, sl_intern(s, t))
    }
}

// lower._lower_one : l'instruction h (la first-ième de la boucle) sur le cœur x86 u
fn sl_x86_one(s: ptr<SlCtx>, u: ptr<Uarch>, h: u64, first: u64) {
    sl_begin(s, first)
    var known: u64 = sl_cost(s, u, h)
    var c: ptr<UcCtx> = s[0].c
    var t: ptr<IsaTab> = c[0].t
    var m: slice<u8> = c[0].mnemonic
    if (known == 0) {
        var (has: u64, alu: u64) = sl_alu(s, u)
        if (has == 0) {
            alu = 1 | 2 | 32 | 64          // _FALLBACK : {0, 1, 5, 6}
        }
        sl_cost_one(s, alu)
        s[0].li.modeled = 0
    }
    sl_cost_notes(s, known, 0)
    if (is_in(t, m, IS_SET_STACK)) {
        sl_x86_stack(s, u)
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
    var nops: u64 = sl_nops(s)
    var nregs: u64 = sl_nregs(s)
    var dest_reg: bool = 0
    if (nops > 0 && f & IS_DEST_WRITTEN != 0 && sl_is_reg(s, 0)) {
        dest_reg = 1
    }
    var store: u64 = SL_NONE
    if (nops > 0 && f & IS_DEST_WRITTEN != 0 && sl_is_mem(s, 0)) {
        store = 0
    }
    // zero idiom : vxorps x, x, x / xor r, r
    if (f & IS_ZERO_IDIOM != 0 && nregs == nops && nops >= 2 && sl_same_last(s)) {
        s[0].li.nnotes = 0
        sl_note_text(s, "zero idiom: éliminé au renommage, aucune dépendance")
        var z: ptr<SlUop> = sl_uop(s, SL_ELIM, 0, 0)
        var r0: u64 = SL_NONE
        for (var i: u64 = 0; i < nops; i += 1) {
            if (r0 == SL_NONE && sl_is_reg(s, i)) {
                r0 = sl_canon(s, i)
            }
        }
        sl_write(z, r0)
        if (f & IS_WRITES_FLAGS != 0) {
            sl_write(z, s[0].flags_id)
        }
        s[0].li.fused = 1
        s[0].li.modeled = 1
        s[0].li.measured = 1
        return
    }
    var ones: bool = 0
    if (f & IS_ONES_IDIOM != 0 && nregs == nops && sl_same_last(s)) {
        ones = 1
    }
    if (ones) {
        sl_note_text(s, "toutes les voies à 1 : aucune dépendance, mais un µop s'exécute")
    }
    // les sources, rangées dans un uop de travail hors de cur
    var srcs: SlUop
    srcs.nsrcs = 0
    srcs.nwrites = 0
    var mem_src: u64 = SL_NONE
    for (var i: u64 = 0; i < nops; i += 1) {
        if (sl_is_reg(s, i)) {
            var r: ptr<IsReg> = sl_reg(s, i)
            var merges: bool = sl_merges(r)
            if (!ones && (i > 0 || f & IS_DEST_READ != 0 || merges || f & IS_DEST_WRITTEN == 0)) {
                sl_src(&srcs, sl_canon(s, i))
            }
        } else if (sl_is_mem(s, i)) {
            if (f & IS_ADDRESS_ONLY != 0) {
                sl_address(s, &srcs, i, 0)
            } else if (i > 0 || f & IS_DEST_READ != 0 || f & IS_DEST_WRITTEN == 0) {
                mem_src = i
            }
        }
    }
    if (f & IS_READS_FLAGS != 0) {
        sl_src(&srcs, s[0].flags_id)
    }
    sl_implicit(s, &srcs, reads, 0)
    sl_reads(s, &srcs, h)
    // un accès plus large que le chemin de données est découpé
    var width: u64 = 0
    var vector: bool = 0
    for (var i: u64 = 0; i < nops; i += 1) {
        if (sl_is_reg(s, i) && sl_vec(s, i)) {
            vector = 1
            var r: ptr<IsReg> = sl_reg(s, i)
            if (r[0].bits > width) {
                width = r[0].bits
            }
        }
    }
    if (u[0].datapath_bits == 0) {
        sl_refuse("un chemin de données de 0 bit")
    }
    var pieces: u64 = width / u[0].datapath_bits
    if (pieces < 1) {
        pieces = 1
    }
    var has_load: bool = 0
    var load_idx: u64 = 0
    if (mem_src != SL_NONE) {
        var lat: u64 = u[0].load_latency_gpr
        if (vector) {
            lat = u[0].load_latency_vec
        }
        var slot: u64 = sl_x86_slot(s, mem_src)
        var late: bool = 0
        var renaming: bool = sl_renaming(u)
        if (slot != SL_NONE && renaming && !vector) {
            late = 1
        }
        for (var k: u64 = 0; k < pieces; k += 1) {
            var l: ptr<SlUop> = sl_uop(s, SL_LOAD, u[0].load_ports, lat)
            sl_address(s, l, mem_src, 0)
            if (slot != SL_NONE) {
                sl_src(l, slot)
            }
            if (k > 0) {
                l[0].secondary = 1
            }
            if (late) {
                l[0].late_reg = slot
                l[0].late_n = lat + 1
                l[0].after = SL_RENAMED
            }
        }
        if (late) {
            sl_note_text(s, "relit la pile: si le store précédent y a mis un registre (mov), ou l'a modifiée en place avec un immédiat, sa valeur vient au renommage (renommage mémoire) ; sinon, transfert store→load")
        } else if (slot != SL_NONE) {
            sl_note_text(s, "relit la pile: attend le store précédent au même endroit (transfert store→load)")
        }
        has_load = 1
        load_idx = pieces - 1
        if (pieces > 1) {
            sl_pieces_note(s, "accès ", width, pieces, u[0].datapath_bits)
        }
    }
    // les écritures
    var w: SlUop
    w.nwrites = 0
    if (dest_reg) {
        sl_write(&w, sl_canon(s, 0))
    }
    if (f & IS_WRITES_FLAGS != 0) {
        sl_write(&w, s[0].flags_id)
    }
    sl_implicit(s, &w, writes_t, 1)
    if (f & IS_SRC_WRITTEN != 0 && nops > 1 && sl_is_reg(s, 1)) {
        sl_write(&w, sl_canon(s, 1))
    }
    if (s[0].cost.n > 0) {
        // tous les uops d'exécution partent des entrées ; le dernier rend le résultat
        for (var k: u64 = 0; k < s[0].cost.n; k += 1) {
            var last: bool = k == s[0].cost.n - 1
            var lat2: u64 = 1
            if (last) {
                lat2 = s[0].cost.latency
            }
            var e: ptr<SlUop> = sl_uop(s, SL_EXEC, s[0].cost.ports[k], lat2)
            sl_srcs_from(e, &srcs)
            if (has_load) {
                for (var j: u64 = 0; j < pieces; j += 1) {
                    sl_usrc(e, j)
                }
            }
            if (last && (store == SL_NONE || s[0].cost.serial != 0)) {
                sl_writes_from(e, &w)
            }
            if (last) {
                e[0].busy = s[0].cost.busy
                e[0].serial = s[0].cost.serial
            }
        }
    } else if (store == SL_NONE) {
        if (has_load) {
            var l2: ptr<SlUop> = sl_uop_at(s, load_idx)
            l2[0].nwrites = 0
            sl_writes_from(l2, &w)
            l2[0].nusrcs = 0
            for (var j: u64 = 0; j < load_idx; j += 1) {
                sl_usrc(l2, j)
            }
        } else {
            var fo: u64 = sl_folded(s, u)
            var e2: ptr<SlUop> = sl_uop(s, SL_ELIM, 0, 0)
            if (fo == 0) {
                e2[0].kind = SL_EXEC
                e2[0].ports = u[0].imm_fold_ports
                e2[0].latency = 1
            } else if (fo == 1) {
                e2[0].folded = 1
            }
            sl_srcs_from(e2, &srcs)
            sl_writes_from(e2, &w)
        }
    }
    if (store != SL_NONE) {
        var any: bool = s[0].ncur > 0
        var data_src: u64 = s[0].ncur - 1
        var slot2: u64 = sl_x86_slot(s, store)
        for (var k: u64 = 0; k < pieces; k += 1) {
            var a: ptr<SlUop> = sl_uop(s, SL_STA, u[0].store_addr_ports, 1)
            sl_address(s, a, store, 0)
            var d: ptr<SlUop> = sl_uop(s, SL_STD, u[0].store_data_ports, 1)
            if (any) {
                sl_usrc(d, data_src)
            } else {
                sl_srcs_from(d, &srcs)
            }
            if (slot2 != SL_NONE && k == pieces - 1) {
                sl_write(d, slot2)
            }
        }
        if (pieces > 1 && mem_src == SL_NONE) {
            sl_pieces_note(s, "écriture ", width, pieces, u[0].datapath_bits)
        }
    }
    // micro-fusion : une charge va avec le premier uop d'exécution, sta + std partagent un slot
    var execs: u64 = 0
    for (var i: u64 = 0; i < s[0].ncur; i += 1) {
        var x: ptr<SlUop> = sl_uop_at(s, i)
        if (x[0].kind == SL_EXEC) {
            execs += 1
        }
    }
    var stores: u64 = 0
    if (store != SL_NONE) {
        stores = pieces
    }
    var fused: u64 = 1
    if (s[0].cost.slotted == 1) {
        fused = s[0].cost.slots
    } else {
        if (execs + stores > fused) {
            fused = execs + stores
        }
        if (mem_src != SL_NONE && pieces > fused) {
            fused = pieces
        }
    }
    s[0].li.fused = fused
    s[0].li.measured = s[0].cost.measured
    s[0].li.renamed = sl_renamed_store(s, u)
}

// `accès 256 bits découpé en 2 × 128 bits` (ou `écriture ... découpée`)
fn sl_pieces_note(s: ptr<SlCtx>, what: slice<u8>, width: u64, pieces: u64, bits: u64) {
    sl_b_reset(s)
    sl_b_add(s, what)
    sl_b_int(s, 0, width, 0)
    if (uc_same(what, "accès ")) {
        sl_b_add(s, " bits découpé en ")
    } else {
        sl_b_add(s, " bits découpée en ")
    }
    sl_b_int(s, 0, pieces, 0)
    sl_b_add(s, " × ")
    sl_b_int(s, 0, bits, 0)
    sl_b_add(s, " bits")
    sl_note(s, sl_b_intern(s))
}

// lower.fuses : first suivi du saut jcc forment un seul uop
fn sl_fuses(t: ptr<IsaTab>, first: slice<u8>, jcc: slice<u8>) -> bool {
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
    var never: bool = sl_never_fused(cc)
    if (uc_same(first, "inc") || uc_same(first, "dec")) {
        if (!never && !sl_on_carry(cc)) {
            return 1
        }
        return 0
    }
    if (never) {
        return 0
    }
    return 1
}

fn sl_never_fused(cc: slice<u8>) -> bool {
    if (uc_same(cc, "o") || uc_same(cc, "no") || uc_same(cc, "s") || uc_same(cc, "ns")) {
        return 1
    }
    if (uc_same(cc, "p") || uc_same(cc, "pe") || uc_same(cc, "np") || uc_same(cc, "po")) {
        return 1
    }
    return 0
}

fn sl_on_carry(cc: slice<u8>) -> bool {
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
fn sl_macro_fuse(s: ptr<SlCtx>, u: ptr<Uarch>, first: slice<u8>, jcc: slice<u8>) -> u64 {
    var c: ptr<UcCtx> = s[0].c
    if (!sl_fuses(c[0].t, first, jcc)) {
        return 0
    }
    var has_mem: bool = 0
    var has_imm: bool = 0
    for (var i: u64 = 0; i < sl_nops(s); i += 1) {
        if (sl_is_mem(s, i)) {
            has_mem = 1
        }
        if (sl_is_imm(s, i)) {
            has_imm = 1
        }
    }
    if (has_mem && has_imm) {
        return 0
    }
    var n: u64 = 0
    var at: u64 = 0
    for (var i: u64 = 0; i < s[0].ncur; i += 1) {
        var x: ptr<SlUop> = sl_uop_at(s, i)
        if (x[0].kind == SL_EXEC) {
            n += 1
            at = i
        }
    }
    if (n != 1) {
        return 0
    }
    var e: ptr<SlUop> = sl_uop_at(s, at)
    e[0].ports = u[0].branch_ports
    sl_note_text(s, "macro-fusion avec le saut: 1 seul uop (ports de branchement)")
    s[0].li.count = 2
    s[0].li.renamed = 0
    return 1
}

// --- aarch64 : sim/lower_a64.py -----------------------------------------------------------------

fn sl_a64_atomic_result(m: slice<u8>) -> u64 {
    if (uc_starts(m, "cas")) {
        return 0
    }
    return 1
}

// lower_a64._slot : [x29, #d] ou [xsp, #d] sans index, symbole ni écriture de la base
fn sl_a64_slot(s: ptr<SlCtx>, i: u64, k: u64, size: u64, sym: u64) -> u64 {
    var o: ptr<UcOp> = sl_op(s, i)
    var base: slice<u8> = o[0].base
    var size_t: slice<u8> = o[0].size
    if (o[0].has_base == 0 || !(uc_same(base, "x29") || uc_same(base, "xsp"))) {
        return SL_NONE
    }
    if (o[0].has_index == 1 || sym == 1 || o[0].has_size == 1 && uc_same(size_t, "!")) {
        return SL_NONE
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
    sl_b_reset(s)
    sl_b_add(s, "mem:")
    sl_b_add(s, base)
    sl_b_int(s, neg, mag, 1)
    return sl_b_intern(s)
}

// MemOp.symbol de l'opérande i de l'instruction h : 1 s'il en a un
fn sl_symbol(s: ptr<SlCtx>, h: u64, i: u64) -> u64 {
    var n: ptr<IrNodes> = s[0].n
    var ops: u64 = xw_get(n, h, "operands")
    var o: u64 = xn_word(n, ops, 1 + i)
    if (xn_kind(n, xw_get(n, o, "symbol")) == VK_STR) {
        return 1
    }
    return 0
}

// lower_a64._memory : ldr / ldp / str / stp / ldar / ldapr / stlr
fn sl_a64_memory(s: ptr<SlCtx>, u: ptr<Uarch>, h: u64) {
    var uctx: ptr<UcCtx> = s[0].c
    var m: slice<u8> = uctx[0].mnemonic
    var mi: u64 = sl_first_mem(s)
    var sym: u64 = sl_symbol(s, h, mi)
    var nops: u64 = sl_nops(s)
    var nregs: u64 = sl_nregs(s)
    var r0: u64 = SL_NONE
    var r1: u64 = SL_NONE
    for (var i: u64 = 0; i < nops; i += 1) {
        if (sl_is_reg(s, i)) {
            if (r0 == SL_NONE) {
                r0 = i
            } else if (r1 == SL_NONE) {
                r1 = i
            }
        }
    }
    var size: u64 = 8
    var fp: bool = 0
    if (nregs > 0) {
        var r: ptr<IsReg> = sl_reg(s, r0)
        size = r[0].bits / 8
        if (size < 1) {
            size = 1
        }
        var gpr: bool = sl_gpr(r)
        if (!gpr) {
            fp = 1
        }
    }
    sl_note_text(s, "modèle LLVM du Neoverse N2")
    var o: ptr<UcOp> = sl_op(s, mi)
    var (has_alu: u64, alu: u64) = sl_alu(s, u)
    if (o[0].has_index == 1 && fp && size == 16) {
        var e: ptr<SlUop> = sl_uop(s, SL_EXEC, alu, 1)
        sl_address(s, e, mi, 1)
        sl_note_text(s, "adresse base + index (registre q) : un uop entier de plus")
    }
    if (uc_same(m, "ldar") || uc_same(m, "ldapr") || uc_same(m, "stlr")) {
        sl_note_text(s, "ordonné (acquire / release) : un accès simple pour le modèle, l'ordre n'est pas facturé")
    }
    var k: u64 = 0
    if (uc_starts(m, "ld")) {
        for (var i: u64 = 0; i < nops; i += 1) {
            if (sl_is_reg(s, i)) {
                var lat: u64 = u[0].load_latency_gpr
                if (sl_vec(s, i)) {
                    lat = u[0].load_latency_vec
                }
                var slot: u64 = sl_a64_slot(s, mi, k, size, sym)
                var dest: u64 = sl_a64_reg(s, i)
                var before: u64 = s[0].ncur
                var l: ptr<SlUop> = sl_uop(s, SL_LOAD, u[0].load_ports, lat)
                sl_address(s, l, mi, 1)
                if (slot != SL_NONE) {
                    sl_src(l, slot)
                }
                if (dest != SL_NONE) {
                    sl_write(l, dest)
                }
                if (k > 0) {
                    l[0].secondary = 1
                }
                if (fp && before > 0) {
                    sl_usrc(l, 0)
                }
                k += 1
            }
        }
    } else {
        for (var i: u64 = 0; i < nops; i += 1) {
            if (sl_is_reg(s, i)) {
                var src: u64 = sl_a64_reg(s, i)
                var slot2: u64 = sl_a64_slot(s, mi, k, size, sym)
                var a: ptr<SlUop> = sl_uop(s, SL_STA, u[0].store_addr_ports, 1)
                sl_address(s, a, mi, 1)
                var dlat: u64 = 1
                if (fp) {
                    dlat = 2
                }
                var d: ptr<SlUop> = sl_uop(s, SL_STD, u[0].store_data_ports, dlat)
                if (src != SL_NONE) {
                    sl_src(d, src)
                }
                if (slot2 != SL_NONE) {
                    sl_write(d, slot2)
                }
                k += 1
                if (uc_same(m, "stp")) {
                    break
                }
            }
        }
        if (uc_same(m, "stp") && nregs == 2) {
            var dst2: ptr<SlUop> = sl_uop_at(s, s[0].ncur - 1)
            var second: u64 = sl_a64_reg(s, r1)
            if (second != SL_NONE) {
                sl_src(dst2, second)
            }
            var slot3: u64 = sl_a64_slot(s, mi, 1, size, sym)
            if (slot3 != SL_NONE) {
                sl_write(dst2, slot3)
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
        if (sl_is_imm(s, i)) {
            wb = 1
        }
    }
    if (wb) {
        var b: u64 = sl_intern(s, obase)
        var e2: ptr<SlUop> = sl_uop(s, SL_EXEC, alu, 1)
        sl_src(e2, b)
        sl_write(e2, b)
        sl_note_text(s, "mise à jour de la base (pré/post-indexé) : un uop entier")
    }
}

// lower_a64._NO_DEST
fn sl_a64_no_dest(t: ptr<IsaTab>, m: slice<u8>) -> bool {
    if (uc_same(m, "cmp") || uc_same(m, "tst") || uc_same(m, "fcmp") || uc_same(m, "b") || uc_same(m, "br")) {
        return 1
    }
    if (uc_same(m, "ret") || uc_same(m, "bl") || uc_same(m, "blr")) {
        return 1
    }
    return is_in(t, m, IS_SET_JCC_A64 | IS_SET_CBZ_A64)
}

fn sl_a64_reads_dest(m: slice<u8>) -> bool {
    if (uc_same(m, "movk") || uc_same(m, "fmla") || uc_same(m, "mla") || uc_same(m, "udot")) {
        return 1
    }
    return uc_same(m, "bit")
}

// lower_a64._lower_one : l'instruction h (la first-ième de la boucle) sur le cœur aarch64 u
fn sl_a64_one(s: ptr<SlCtx>, u: ptr<Uarch>, h: u64, first: u64) {
    sl_begin(s, first)
    var known: u64 = sl_cost(s, u, h)
    var c: ptr<UcCtx> = s[0].c
    var t: ptr<IsaTab> = c[0].t
    var m: slice<u8> = c[0].mnemonic
    var nops: u64 = sl_nops(s)
    var (has_alu: u64, alu: u64) = sl_alu(s, u)
    if (uc_atomic(m)) {
        var mi: u64 = sl_first_mem(s)
        var want: u64 = sl_a64_atomic_result(m)
        var e: ptr<SlUop> = sl_uop(s, SL_EXEC, s[0].cost.ports[0], s[0].cost.latency)
        var out: u64 = SL_NONE
        var k: u64 = 0
        for (var i: u64 = 0; i < nops; i += 1) {
            if (sl_is_reg(s, i)) {
                var r: u64 = sl_a64_reg(s, i)
                if (r != SL_NONE) {
                    sl_src(e, r)
                }
                if (k == want) {
                    out = r
                }
                k += 1
            }
        }
        sl_address(s, e, mi, 1)
        if (out != SL_NONE) {
            sl_write(e, out)
        }
        e[0].serial = s[0].cost.serial
        sl_note_text(s, "atomique LSE")
        sl_cost_note(s)
        return
    }
    if (uc_same(m, "prfm")) {
        var l: ptr<SlUop> = sl_uop(s, SL_LOAD, u[0].load_ports, u[0].load_latency_gpr)
        sl_address(s, l, sl_first_mem(s), 1)
        sl_note_text(s, "préchargement : aucun registre écrit")
        return
    }
    if (uc_a64_memory(m)) {
        sl_a64_memory(s, u, h)
        return
    }
    if (known == 0) {
        sl_cost_one(s, alu)
        s[0].li.modeled = 0
    }
    sl_cost_notes(s, known, 1)
    var nregs: u64 = sl_nregs(s)
    var has_dest: bool = 0
    if (!sl_a64_no_dest(t, m) && nregs > 0) {
        has_dest = 1
    }
    var srcs: SlUop
    srcs.nsrcs = 0
    var seen: u64 = 0
    var r0: u64 = SL_NONE
    for (var i: u64 = 0; i < nops; i += 1) {
        if (sl_is_reg(s, i)) {
            if (seen == 0) {
                r0 = i
            }
            if (seen > 0 || !has_dest || sl_a64_reads_dest(m)) {
                var r: u64 = sl_a64_reg(s, i)
                if (r != SL_NONE) {
                    sl_src(&srcs, r)
                }
            }
            seen += 1
        }
    }
    if (uc_same(m, "cset") || uc_same(m, "csel") || is_in(t, m, IS_SET_JCC_A64)) {
        sl_src(&srcs, s[0].flags_id)
    }
    if (uc_same(m, "ret")) {
        sl_src(&srcs, s[0].x30_id)
    }
    var w: SlUop
    w.nwrites = 0
    if (has_dest) {
        var dest: u64 = sl_a64_reg(s, r0)
        if (dest != SL_NONE) {
            sl_write(&w, dest)
        }
    }
    if (uc_same(m, "cmp") || uc_same(m, "tst") || uc_same(m, "fcmp") || uc_same(m, "adds") || uc_same(m, "subs")) {
        sl_write(&w, s[0].flags_id)
    }
    if (uc_same(m, "bl") || uc_same(m, "blr")) {
        sl_write(&w, s[0].x30_id)
    }
    for (var k: u64 = 0; k < s[0].cost.n; k += 1) {
        var last: bool = k == s[0].cost.n - 1
        var lat: u64 = 1
        if (last) {
            lat = s[0].cost.latency
        }
        var e2: ptr<SlUop> = sl_uop(s, SL_EXEC, s[0].cost.ports[k], lat)
        sl_srcs_from(e2, &srcs)
        if (last) {
            sl_writes_from(e2, &w)
            e2[0].busy = s[0].cost.busy
            e2[0].serial = s[0].cost.serial
        }
    }
    if (s[0].ncur == 0) {
        var z: ptr<SlUop> = sl_uop(s, SL_ELIM, 0, 0)
        sl_srcs_from(z, &srcs)
        sl_writes_from(z, &w)
    }
    var late: u64 = 0
    if (uc_same(m, "fmla") || uc_same(m, "udot")) {
        late = 2
    }
    if (late > 0 && r0 != SL_NONE) {
        var acc: u64 = sl_a64_reg(s, r0)
        if (acc != SL_NONE) {
            if (s[0].cost.latency < late) {
                sl_refuse("une latence d'accumulation négative")
            }
            var z2: ptr<SlUop> = sl_uop_at(s, s[0].ncur - 1)
            z2[0].late_reg = acc
            z2[0].late_n = late
            z2[0].after = sl_intern(s, m)
            sl_b_reset(s)
            sl_b_add(s, "accumulateur lu 2 cycles plus tard : d'une ")
            sl_b_add(s, m)
            sl_b_add(s, " à la suivante, ")
            sl_b_int(s, 0, s[0].cost.latency - late, 0)
            sl_b_add(s, " cycles (guide d'optimisation d'Arm)")
            sl_note(s, sl_b_intern(s))
        }
    }
}

// --- le corps d'une boucle ----------------------------------------------------------------------

// lower.lower_body : les instructions hs (handles de l'arène, n d'entre elles) sur le cœur u ;
// targets[i] = 1 : l'instruction i est la cible d'un saut (jamais fusionnée avec la précédente).
// Le corps abaissé est dans s.out (vidé d'abord), ses uops dans s.uops.
fn sl_body(s: ptr<SlCtx>, u: ptr<Uarch>, hs: ptr<u64>, targets: ptr<u64>, n: u64) {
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
            sl_a64_one(s, u, h, i)
            sl_commit(s)
            i += 1
            continue
        }
        sl_x86_one(s, u, h, i)
        var fused: u64 = 0
        var nt: u64 = 0
        if (i + 1 < n) {
            unsafe { nt = targets[i + 1] }
        }
        var fusion: bool = sl_fusion(u)
        if (fusion && i + 1 < n && nt == 0) {
            unsafe { var hj: u64 = hs[i + 1] }
            var nn: ptr<IrNodes> = s[0].n
            var jm: slice<u8> = xn_text(nn, xw_get(nn, hj, "mnemonic"))
            if (is_in(t, jm, IS_SET_JCC)) {
                var cf: ptr<UcCtx> = s[0].c
                var first: slice<u8> = cf[0].mnemonic
                fused = sl_macro_fuse(s, u, first, jm)
            }
        }
        sl_commit(s)
        i += 1 + fused
    }
}
