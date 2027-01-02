// bootstrap/uacost.cl : le coût d'une instruction de l'IR relue, comme uarch/costs.py (#947).
//
// Une bibliothèque. uc_decode lit une IrInstr de l'arène (irread.cl) en UcOp ; uc_chosen donne
// la Cost que l'abaissement facture (sim/lower.py : costs.lookup(ua, instr, shape(instr)) ;
// sim/lower_a64.py : chosen_cost, ou rien pour un accès mémoire) :
//   - la table manuelle d'abord (uarch.cl : cost_index, `mov:rr`, `div:32`, `mov`), gardée pour un
//     diviseur (busy > 1), une instruction sérialisante ou un mov éliminé au renommage ;
//   - sinon la variante mesurée par uops.info (uarchjson.cl) dont les opérandes vont (match,
//     _compatible), convertie par from_uops_info : ports moins les accès mémoire, latence des
//     registres, slots ; sans ports mesurés (Gracemont), les ports déduits du débit mesuré
//     (_inferred_ports : round(uops / débit) en arithmétique entière, exactement la division
//     flottante arrondie de Python puis round à l'égalité paire).
// Une Cost calculée est écrite dans UcCtx.out ; uc_chosen rend UC_NONE (aucune), UC_MEMORY (un
// accès aarch64), UC_OUT (UcCtx.out) ou le rang de l'entrée de la table manuelle.
//
// Ce que Python refuserait par une exception (un registre inconnu, un port hors de PORT_DIGITS,
// un nombre illisible dans un texte de uops.info) est refusé avec le code 3.

import std.alloc
// std.json avant tout module qui importe std.float (std.io) : sinon le hachage du profil de
// _json_tape (json.profile) change avec l'ordre des imports et la compilation est refusée (#992)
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
import uarch
import uarchjson

const UC_REG = 1
const UC_MEM = 2
const UC_IMM = 3
const UC_LABEL = 4

const UC_NONE = 18446744073709551615
const UC_OUT = 18446744073709551614
const UC_MEMORY = 18446744073709551613

const UC_KEY = 512          // les octets d'une clé construite (mnémonique, forme, type d'opérande)

struct UcOp {
    kind: u64
    reg: u64            // UC_REG : le rang du registre dans IsaTab.regs
    name: slice<u8>           // UC_REG : son nom tel qu'écrit (RegOp.name)
    has_base: u64      // UC_MEM : les champs de MemOp
    base: slice<u8>
    has_index: u64
    index: slice<u8>
    scale: u64
    disp_neg: u64
    disp: u64
    has_size: u64
    size: slice<u8>
    neg: u64           // UC_IMM : le signe et la valeur absolue
    mag: u64
}

struct UcCtx {
    m: ptr<UaModel>
    t: ptr<IsaTab>
    lib: slice<u8>
    mnemonic: slice<u8>
    ops: Vec<UcOp>
    narrow: Vec<UcOp>   // les opérandes de GPR32_ONLY, r64 lus r32
    out: UaCost
    key: ptr<u8>
    keylen: u64
    found: Vec<u64>     // match : les variantes compatibles
    regidx: Vec<u64>    // _exec_latency : les opérandes registres de la variante
    upper: u64          // _exec_latency : 1 si la latence rendue est une borne supérieure
    // les classes de l'IR (irread.cl)
    c_instr: u64
    c_loop: u64
    c_reg: u64
    c_mem: u64
    c_imm: u64
    c_label: u64
}

fn uc_init(c: ptr<UcCtx>, m: ptr<UaModel>, t: ptr<IsaTab>, n: ptr<IrNodes>, lib: slice<u8>) {
    c[0].m = m
    c[0].t = t
    c[0].lib = lib
    c[0].mnemonic = ""
    vec_init(UcOp, &c[0].ops)
    vec_init(UcOp, &c[0].narrow)
    vec_init(u64, &c[0].out.ports)
    c[0].key = alloc_or_exit(u8, m[0].h, UC_KEY)
    c[0].keylen = 0
    vec_init(u64, &c[0].found)
    vec_init(u64, &c[0].regidx)
    c[0].c_instr = xr_class(n, "IrInstr")
    c[0].c_loop = xr_class(n, "IrLoop")
    c[0].c_reg = xr_class(n, "RegOp")
    c[0].c_mem = xr_class(n, "MemOp")
    c[0].c_imm = xr_class(n, "ImmOp")
    c[0].c_label = xr_class(n, "LabelOp")
}

fn uc_refuse(why: slice<u8>) {
    eprint("uarchdump : ")
    eprint(why)
    eprint(" (pas encore)\n")
    sys_exit_group(3)
}

fn uc_same(a: slice<u8>, b: slice<u8>) -> bool {
    if (a.len != b.len) {
        return 0
    }
    for (var i: u64 = 0; i < a.len; i += 1) {
        if (a[i] != b[i]) {
            return 0
        }
    }
    return 1
}

fn uc_starts(s: slice<u8>, p: slice<u8>) -> bool {
    if (s.len < p.len) {
        return 0
    }
    return uc_same(s[0..p.len], p)
}

fn uc_op(v: ptr<Vec<UcOp>>, i: u64) -> ptr<UcOp> {
    var d: ptr<UcOp> = v[0].data
    unsafe { return &d[i] }
}

fn uc_reg(c: ptr<UcCtx>, o: ptr<UcOp>) -> ptr<IsReg> {
    return is_reg_at(c[0].t, o[0].reg)
}

fn uc_gpr(c: ptr<UcCtx>, o: ptr<UcOp>) -> bool {
    var r: ptr<IsReg> = uc_reg(c, o)
    return r[0].gpr
}

fn uc_bits(c: ptr<UcCtx>, o: ptr<UcOp>) -> u64 {
    var r: ptr<IsReg> = uc_reg(c, o)
    return r[0].bits
}

fn uc_canon(c: ptr<UcCtx>, o: ptr<UcOp>) -> slice<u8> {
    var r: ptr<IsReg> = uc_reg(c, o)
    return r[0].canonical
}

fn uc_kind(v: ptr<Vec<UcOp>>, i: u64) -> u64 {
    var o: ptr<UcOp> = uc_op(v, i)
    return o[0].kind
}

// --- la clé construite -------------------------------------------------------------------------

fn uc_key_reset(c: ptr<UcCtx>) {
    c[0].keylen = 0
}

fn uc_key_add(c: ptr<UcCtx>, s: slice<u8>) {
    if (c[0].keylen + s.len > UC_KEY) {
        uc_refuse("une clé de coût trop longue")
    }
    var k: ptr<u8> = c[0].key
    for (var i: u64 = 0; i < s.len; i += 1) {
        unsafe { k[c[0].keylen + i] = s[i] }
    }
    c[0].keylen = c[0].keylen + s.len
}

fn uc_key_byte(c: ptr<UcCtx>, b: u8) {
    if (c[0].keylen + 1 > UC_KEY) {
        uc_refuse("une clé de coût trop longue")
    }
    var k: ptr<u8> = c[0].key
    unsafe { k[c[0].keylen] = b }
    c[0].keylen = c[0].keylen + 1
}

fn uc_key_u64(c: ptr<UcCtx>, x: u64) {
    var digits: [u8; 20]
    var n: u64 = 0
    var y: u64 = x
    while (1) {
        digits[n] = u8(y % 10) + '0'
        y = y / 10
        n += 1
        if (y == 0) {
            break
        }
    }
    while (n > 0) {
        n -= 1
        uc_key_byte(c, digits[n])
    }
}

fn uc_key(c: ptr<UcCtx>) -> slice<u8> {
    unsafe { return slice(c[0].key, c[0].keylen) }
}

// --- l'instruction de l'arène ------------------------------------------------------------------

// le texte d'une valeur VK_STR, "" pour une autre (None : uc_is_str la distingue)
fn uc_text_or_empty(n: ptr<IrNodes>, v: u64) -> slice<u8> {
    if (xn_kind(n, v) == VK_STR) {
        var t: slice<u8> = xn_text(n, v)
        return t
    }
    return ""
}

// 1 pour une valeur VK_STR, 0 pour None
fn uc_str_flag(n: ptr<IrNodes>, v: u64) -> u64 {
    if (xn_kind(n, v) == VK_STR) {
        return 1
    }
    return 0
}

fn uc_slot(c: ptr<UcCtx>, v: ptr<Vec<UcOp>>) -> ptr<UcOp> {
    var o: Option<ptr<UcOp>> = vec_grow(UcOp, v, c[0].m[0].h, 1)
    if (o.tag == Option.None) {
        ua_no_memory()
    }
    var p: ptr<UcOp> = o.Some
    p[0].kind = 0
    p[0].reg = 0
    p[0].name = ""
    p[0].has_base = 0
    p[0].base = ""
    p[0].has_index = 0
    p[0].index = ""
    p[0].scale = 1
    p[0].disp_neg = 0
    p[0].disp = 0
    p[0].has_size = 0
    p[0].size = ""
    p[0].neg = 0
    p[0].mag = 0
    return p
}

fn uc_operand(c: ptr<UcCtx>, n: ptr<IrNodes>, h: u64) {
    var o: ptr<UcOp> = uc_slot(c, &c[0].ops)
    var cls: u64 = xn_aux(n, h)
    if (cls == c[0].c_reg) {
        o[0].kind = UC_REG
        var name: slice<u8> = xn_text(n, xw_get(n, h, "name"))
        var k: u64 = is_register(c[0].t, name)
        if (k == IS_NONE) {
            uc_refuse("un registre inconnu")
        }
        o[0].reg = k
        o[0].name = name
    } else if (cls == c[0].c_mem) {
        o[0].kind = UC_MEM
        var base: u64 = xw_get(n, h, "base")
        o[0].base = uc_text_or_empty(n, base)
        o[0].has_base = uc_str_flag(n, base)
        var index: u64 = xw_get(n, h, "index")
        o[0].index = uc_text_or_empty(n, index)
        o[0].has_index = uc_str_flag(n, index)
        var size: u64 = xw_get(n, h, "size")
        o[0].size = uc_text_or_empty(n, size)
        o[0].has_size = uc_str_flag(n, size)
        var s: u64 = xw_get(n, h, "scale")
        if (xn_aux(n, s) == 1) {
            uc_refuse("une échelle négative")
        }
        o[0].scale = xn_word(n, s, 1)
        var d: u64 = xw_get(n, h, "disp")
        o[0].disp_neg = xn_aux(n, d)
        o[0].disp = xn_word(n, d, 1)
    } else if (cls == c[0].c_imm) {
        o[0].kind = UC_IMM
        var v: u64 = xw_get(n, h, "value")
        o[0].neg = xn_aux(n, v)
        o[0].mag = xn_word(n, v, 1)
    } else if (cls == c[0].c_label) {
        o[0].kind = UC_LABEL
    } else {
        uc_refuse("un opérande inconnu")
    }
}

// L'IrInstr h dans c.mnemonic, c.ops
fn uc_decode(c: ptr<UcCtx>, n: ptr<IrNodes>, h: u64) {
    c[0].mnemonic = xn_text(n, xw_get(n, h, "mnemonic"))
    c[0].ops.len = 0
    var ops: u64 = xw_get(n, h, "operands")
    for (var i: u64 = 0; i < xn_aux(n, ops); i += 1) {
        uc_operand(c, n, xn_word(n, ops, 1 + i))
    }
}

// --- lower.shape, _width -----------------------------------------------------------------------

// lower.shape : r, v, m, i par opérande, dans la clé
fn uc_shape_key(c: ptr<UcCtx>) {
    for (var i: u64 = 0; i < c[0].ops.len; i += 1) {
        var o: ptr<UcOp> = uc_op(&c[0].ops, i)
        if (o[0].kind == UC_REG) {
            if (uc_gpr(c, o)) {
                uc_key_byte(c, 'r')
            } else {
                uc_key_byte(c, 'v')
            }
        } else if (o[0].kind == UC_MEM) {
            uc_key_byte(c, 'm')
        } else {
            uc_key_byte(c, 'i')
        }
    }
}

// la taille nommée d'un accès (costs._SIZE_BITS ; zmmword : _SIZE_BITS seulement), 0 : aucune
fn uc_size_bits(s: slice<u8>, zmm: bool) -> u64 {
    if (uc_same(s, "byte")) {
        return 8
    }
    if (uc_same(s, "word")) {
        return 16
    }
    if (uc_same(s, "dword")) {
        return 32
    }
    if (uc_same(s, "qword")) {
        return 64
    }
    if (uc_same(s, "xmmword")) {
        return 128
    }
    if (uc_same(s, "ymmword")) {
        return 256
    }
    if (zmm && uc_same(s, "zmmword")) {
        return 512
    }
    return 0
}

// costs._width (x86 : les registres et les tailles nommées ; aarch64 : les registres), 64 sans rien
fn uc_width(c: ptr<UcCtx>, sizes: bool) -> u64 {
    var best: u64 = 0
    var any: bool = 0
    for (var i: u64 = 0; i < c[0].ops.len; i += 1) {
        var o: ptr<UcOp> = uc_op(&c[0].ops, i)
        var b: u64 = 0
        var has: bool = 0
        if (o[0].kind == UC_REG) {
            b = uc_bits(c, o)
            has = 1
        } else if (sizes && o[0].kind == UC_MEM && (o[0].has_size == 1)) {
            b = uc_size_bits(o[0].size, 0)
            has = b != 0
        }
        if (has && (!any || b > best)) {
            best = b
            any = 1
        }
    }
    if (!any) {
        return 64
    }
    return best
}

// --- la table manuelle -------------------------------------------------------------------------

fn uc_cost_at(u: ptr<Uarch>, k: u64) -> ptr<UaCost> {
    var d: ptr<UaCost> = u[0].costs.data
    unsafe { return &d[k] }
}

// le rang du coût de clé c.key, UC_NONE sans lui
fn uc_find_key(c: ptr<UcCtx>, u: ptr<Uarch>) -> u64 {
    var key: slice<u8> = uc_key(c)
    return is_get(&u[0].cost_index, key)
}

// Uarch.cost(m, shape, bits) : `m:shape`, `m:bits`, `m`
fn uc_manual(c: ptr<UcCtx>, u: ptr<Uarch>, bits: u64) -> u64 {
    uc_key_reset(c)
    uc_key_add(c, c[0].mnemonic)
    uc_key_byte(c, ':')
    uc_shape_key(c)
    var k: u64 = uc_find_key(c, u)
    if (k != UC_NONE) {
        return k
    }
    uc_key_reset(c)
    uc_key_add(c, c[0].mnemonic)
    uc_key_byte(c, ':')
    uc_key_u64(c, bits)
    k = uc_find_key(c, u)
    if (k != UC_NONE) {
        return k
    }
    uc_key_reset(c)
    uc_key_add(c, c[0].mnemonic)
    return uc_find_key(c, u)
}

// --- match -------------------------------------------------------------------------------------

fn uc_variant(x: ptr<UaUops>, k: u64) -> ptr<UaVariant> {
    var d: ptr<UaVariant> = x[0].variants.data
    unsafe { return &d[k] }
}

fn uc_word(v: ptr<Vec<u64>>, i: u64) -> u64 {
    var d: ptr<u64> = v[0].data
    unsafe { return d[i] }
}

// uops_info.canonical_mnemonic dans la clé
fn uc_canonical_key(c: ptr<UcCtx>) {
    var m: slice<u8> = c[0].mnemonic
    uc_key_reset(c)
    var prefix: slice<u8> = ""
    if (uc_starts(m, "cmov")) {
        prefix = "cmov"
    } else if (uc_starts(m, "set")) {
        prefix = "set"
    } else if (uc_starts(m, "j") && !uc_same(m, "jmp")) {
        prefix = "j"
    }
    if (prefix.len == 0) {
        uc_key_add(c, m)
        return
    }
    uc_key_add(c, prefix)
    var cc: slice<u8> = m[prefix.len..m.len]
    var alias: slice<u8> = uc_cc_alias(cc)
    uc_key_add(c, alias)
}

// uops_info._CC_ALIASES
fn uc_cc_alias(cc: slice<u8>) -> slice<u8> {
    if (uc_same(cc, "a")) {
        return "nbe"
    }
    if (uc_same(cc, "ae") || uc_same(cc, "nc")) {
        return "nb"
    }
    if (uc_same(cc, "e")) {
        return "z"
    }
    if (uc_same(cc, "ne")) {
        return "nz"
    }
    if (uc_same(cc, "g")) {
        return "nle"
    }
    if (uc_same(cc, "ge")) {
        return "nl"
    }
    if (uc_same(cc, "c") || uc_same(cc, "nae")) {
        return "b"
    }
    if (uc_same(cc, "na")) {
        return "be"
    }
    if (uc_same(cc, "ng")) {
        return "le"
    }
    if (uc_same(cc, "nge")) {
        return "l"
    }
    if (uc_same(cc, "pe")) {
        return "p"
    }
    if (uc_same(cc, "po")) {
        return "np"
    }
    return cc
}

// Les variantes du mnémonique canonique : (première, nombre) ; (0, 0) s'il n'en a pas
fn uc_variants(c: ptr<UcCtx>, x: ptr<UaUops>) -> (u64, u64) {
    uc_canonical_key(c)
    var key: slice<u8> = uc_key(c)
    var r: u64 = is_get(&x[0].index, key)
    if (r == IS_NONE) {
        return (0, 0)
    }
    var d: ptr<UaMnem> = x[0].names.data
    unsafe { var e: ptr<UaMnem> = &d[r] }
    return (e[0].first, e[0].count)
}

// costs._lea_form dans la clé
fn uc_lea_form(c: ptr<UcCtx>, o: ptr<UcOp>) {
    uc_key_reset(c)
    if ((o[0].has_base == 1) && uc_same(o[0].base, "rip")) {
        uc_key_add(c, "LEA_R_D32 (")
        return
    }
    uc_key_add(c, "LEA_")
    var first: bool = 1
    if ((o[0].has_base == 1) && o[0].base.len > 0) {
        uc_key_add(c, "B")
        first = 0
    }
    if ((o[0].has_index == 1) && o[0].index.len > 0) {
        if (!first) {
            uc_key_byte(c, '_')
        }
        if (o[0].scale > 1) {
            uc_key_add(c, "IS")
        } else {
            uc_key_add(c, "I")
        }
        first = 0
    }
    if (o[0].disp != 0) {
        if (!first) {
            uc_key_byte(c, '_')
        }
        if (((o[0].disp_neg == 1) && o[0].disp <= 128) || (!(o[0].disp_neg == 1) && o[0].disp <= 127)) {
            uc_key_add(c, "D8")
        } else {
            uc_key_add(c, "D32")
        }
    }
    uc_key_add(c, " (")
}

// int(s) d'un texte de chiffres ASCII (Python accepterait plus : refusé)
fn uc_number(s: slice<u8>) -> u64 {
    if (s.len == 0 || s.len > 6) {
        uc_refuse("un nombre illisible dans un texte de uops.info")
    }
    var x: u64 = 0
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] < '0' || s[i] > '9') {
            uc_refuse("un nombre illisible dans un texte de uops.info")
        }
        x = x * 10 + u64(s[i] - '0')
    }
    return x
}

// kind == letter + str(n)
fn uc_kind_is(kind: slice<u8>, letter: u8, n: u64) -> bool {
    if (kind.len < 2 || kind.len > 6 || kind[0] != letter || kind[1] == '0') {
        return 0
    }
    for (var i: u64 = 1; i < kind.len; i += 1) {
        if (kind[i] < '0' || kind[i] > '9') {
            return 0
        }
    }
    return uc_number(kind[1..kind.len]) == n
}

fn uc_high_byte(s: slice<u8>) -> bool {
    if (uc_same(s, "ah")) {
        return 1
    }
    if (uc_same(s, "bh")) {
        return 1
    }
    if (uc_same(s, "ch")) {
        return 1
    }
    return uc_same(s, "dh")
}

// _mem_width : le plus large des registres, 0 sans registre
fn uc_mem_width(c: ptr<UcCtx>, ops: ptr<Vec<UcOp>>) -> u64 {
    var best: u64 = 0
    for (var i: u64 = 0; i < ops[0].len; i += 1) {
        var o: ptr<UcOp> = uc_op(ops, i)
        if (o[0].kind == UC_REG && uc_bits(c, o) > best) {
            best = uc_bits(c, o)
        }
    }
    return best
}

// 2^e > mag (e de 0 à 64 et plus)
fn uc_below_power(mag: u64, e: u64) -> bool {
    if (e >= 64) {
        return 1
    }
    return mag < (1 << e)
}

// Un immédiat dans la plage d'un opérande `iN` (costs._compatible)
fn uc_imm_fits(c: ptr<UcCtx>, ops: ptr<Vec<UcOp>>, o: ptr<UcOp>, kind: slice<u8>) -> bool {
    var bits: u64 = uc_number(kind[1..kind.len])
    if (bits == 0) {
        uc_refuse("un immédiat de 0 bit dans un texte de uops.info")
    }
    var dest: ptr<UcOp> = uc_op(ops, 0)
    var width: u64 = 64
    if (dest[0].kind == UC_REG) {
        width = uc_bits(c, dest)
    }
    if (o[0].neg == 1) {
        // -(1 << (bits - 1)) <= value
        return bits - 1 >= 64 || o[0].mag <= (1 << (bits - 1))
    }
    if (bits >= width) {
        return uc_below_power(o[0].mag, bits)
    }
    return uc_below_power(o[0].mag, bits - 1)
}

fn uc_compatible(c: ptr<UcCtx>, ops: ptr<Vec<UcOp>>, v: ptr<UaVariant>, strict: bool) -> bool {
    var m: ptr<UaModel> = c[0].m
    if (v[0].operands.len != ops[0].len) {
        return 0
    }
    for (var i: u64 = 0; i < ops[0].len; i += 1) {
        var o: ptr<UcOp> = uc_op(ops, i)
        var kind: slice<u8> = ua_bytes(m, uc_word(&v[0].operands, i))
        if (o[0].kind == UC_REG) {
            var r: ptr<IsReg> = uc_reg(c, o)
            var prefix: u8 = 'v'
            if (r[0].gpr) {
                prefix = 'r'
            }
            var ok: bool = 0
            if (uc_high_byte(o[0].name)) {
                ok = uc_same(kind, "r8h")
            } else {
                ok = uc_kind_is(kind, prefix, r[0].bits)
            }
            var scalar_view: bool = 0
            if (prefix == 'v' && r[0].bits == 128 && (uc_same(kind, "v32") || uc_same(kind, "v64"))) {
                scalar_view = 1
            }
            if (!ok && !scalar_view) {
                return 0
            }
        } else if (o[0].kind == UC_MEM) {
            if (uc_same(c[0].mnemonic, "lea")) {
                if (!uc_same(kind, "agen")) {
                    return 0
                }
            } else {
                if (kind.len == 0 || kind[0] != 'm') {
                    return 0
                }
                var width: u64 = 0
                if (o[0].has_size == 1) {
                    width = uc_size_bits(o[0].size, 1)
                }
                if (width == 0 && strict) {
                    width = uc_mem_width(c, ops)
                }
                if (width != 0 && !uc_kind_is(kind, 'm', width)) {
                    return 0
                }
            }
        } else if (o[0].kind == UC_IMM) {
            if (kind.len == 0 || kind[0] != 'i') {
                return 0
            }
            if (!uc_imm_fits(c, ops, o, kind)) {
                return 0
            }
        } else {
            if (!uc_same(kind, "rel")) {
                return 0
            }
        }
    }
    return 1
}

// la somme des bits des immédiats d'une variante (la plus petite encodage d'abord)
fn uc_imm_bits(m: ptr<UaModel>, v: ptr<UaVariant>) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < v[0].operands.len; i += 1) {
        var kind: slice<u8> = ua_bytes(m, uc_word(&v[0].operands, i))
        if (kind.len > 0 && kind[0] == 'i') {
            s = s + uc_number(kind[1..kind.len])
        }
    }
    return s
}

// costs.match : le rang de la variante dans x.variants, UC_NONE sans elle
fn uc_match(c: ptr<UcCtx>, u: ptr<Uarch>, ops: ptr<Vec<UcOp>>) -> u64 {
    if (!u[0].has_uops_data) {
        return UC_NONE
    }
    var x: ptr<UaUops> = uj_load(c[0].m, c[0].lib, u[0].uops_data)
    var (first: u64, count: u64) = uc_variants(c, x)
    var lea: bool = 0
    if (uc_same(c[0].mnemonic, "lea")) {
        for (var i: u64 = 0; i < ops[0].len && !lea; i += 1) {
            var o: ptr<UcOp> = uc_op(ops, i)
            if (o[0].kind == UC_MEM) {
                uc_lea_form(c, o)
                lea = 1
            }
        }
    }
    for (var pass: u64 = 0; pass < 2; pass += 1) {
        c[0].found.len = 0
        for (var k: u64 = first; k < first + count; k += 1) {
            var v: ptr<UaVariant> = uc_variant(x, k)
            if (lea) {
                var form: slice<u8> = ua_bytes(c[0].m, v[0].form)
                var prefix: slice<u8> = uc_key(c)
                if (!uc_starts(form, prefix)) {
                    continue
                }
            }
            var strict: bool = pass == 0
            if (uc_compatible(c, ops, v, strict)) {
                vec_push_or_exit(u64, &c[0].found, c[0].m[0].h, k)
            }
        }
        if (c[0].found.len > 0) {
            var best: u64 = uc_word(&c[0].found, 0)
            var least: u64 = uc_imm_bits(c[0].m, uc_variant(x, best))
            for (var j: u64 = 1; j < c[0].found.len; j += 1) {
                var k: u64 = uc_word(&c[0].found, j)
                var b: u64 = uc_imm_bits(c[0].m, uc_variant(x, k))
                if (b < least) {
                    least = b
                    best = k
                }
            }
            return best
        }
    }
    return UC_NONE
}

// --- la conversion -----------------------------------------------------------------------------

fn uc_lat(v: ptr<UaVariant>, k: u64) -> ptr<UaLatency> {
    var d: ptr<UaLatency> = v[0].latency.data
    unsafe { return &d[k] }
}

// la clé key dans la latence
fn uc_lat_has(l: ptr<UaLatency>, key: u64) -> bool {
    for (var i: u64 = 0; i < l[0].count; i += 1) {
        if ((l[0].order >> (4 * i)) & 15 == key) {
            return 1
        }
    }
    return 0
}

fn uc_lat_need(l: ptr<UaLatency>, key: u64) -> u64 {
    if (!uc_lat_has(l, key)) {
        uc_refuse("une latence sans from ni to")
    }
    return uj_lat_get(l, key)
}

fn uc_in(v: ptr<Vec<u64>>, x: u64) -> bool {
    for (var i: u64 = 0; i < v[0].len; i += 1) {
        if (uc_word(v, i) == x) {
            return 1
        }
    }
    return 0
}

// une latence qui compte : "reg" dans lat et lat["from"] dans les sources
fn uc_path(c: ptr<UcCtx>, v: ptr<UaVariant>, l: ptr<UaLatency>) -> bool {
    if (!uc_lat_has(l, UA_LAT_REG)) {
        return 0
    }
    var from: u64 = uc_lat_need(l, UA_LAT_FROM)
    if (uc_in(&c[0].regidx, from)) {
        return 1
    }
    return uc_in(&v[0].flags_idx, from)
}

// "reg" dans lat.get("upper_bound", [])
fn uc_upper(m: ptr<UaModel>, l: ptr<UaLatency>) -> bool {
    if (!uc_lat_has(l, UA_LAT_UPPER_BOUND)) {
        return 0
    }
    for (var i: u64 = 0; i < l[0].upper_bound.len; i += 1) {
        var b: slice<u8> = ua_bytes(m, uc_word(&l[0].upper_bound, i))
        if (uc_same(b, "reg")) {
            return 1
        }
    }
    return 0
}

// costs._exec_latency : la latence ; c.upper : 1 si c'est une borne supérieure
fn uc_exec_latency(c: ptr<UcCtx>, v: ptr<UaVariant>) -> u64 {
    if (v[0].operand_idx.len != c[0].ops.len) {
        uc_refuse("une variante dont operand_idx n'a pas un rang par opérande")
    }
    c[0].regidx.len = 0
    for (var i: u64 = 0; i < c[0].ops.len; i += 1) {
        if (uc_kind(&c[0].ops, i) == UC_REG) {
            vec_push_or_exit(u64, &c[0].regidx, c[0].m[0].h, uc_word(&v[0].operand_idx, i))
        }
    }
    var to_reg: bool = 0
    for (var k: u64 = 0; k < v[0].latency.len; k += 1) {
        var l: ptr<UaLatency> = uc_lat(v, k)
        if (uc_path(c, v, l) && uc_in(&c[0].regidx, uc_lat_need(l, UA_LAT_TO))) {
            to_reg = 1
        }
    }
    var best: u64 = 0
    c[0].upper = 0
    for (var k: u64 = 0; k < v[0].latency.len; k += 1) {
        var l: ptr<UaLatency> = uc_lat(v, k)
        if (uc_path(c, v, l) && (!to_reg || uc_in(&c[0].regidx, uc_lat_need(l, UA_LAT_TO)))) {
            if (l[0].reg > best) {
                best = l[0].reg
                c[0].upper = 0
                if (uc_upper(c[0].m, l)) {
                    c[0].upper = 1
                }
            }
        }
    }
    return best
}

// costs.PORT_DIGITS
fn uc_port_digit(b: u8) -> u64 {
    if (b >= '0' && b <= '9') {
        return u64(b - '0')
    }
    if (b == 'A') {
        return 10
    }
    if (b == 'B') {
        return 11
    }
    uc_refuse("un port hors de PORT_DIGITS")
    return 0
}

// costs.parse_ports dans c.out.ports : '1*p01+2*p5' -> {0,1}, {5}, {5}
fn uc_parse_ports(c: ptr<UcCtx>, spec: slice<u8>) {
    var k: u64 = 0
    while (k <= spec.len) {
        var end: u64 = k
        while (end < spec.len && spec[end] != '+') {
            end += 1
        }
        if (end > k) {
            var part: slice<u8> = spec[k..end]
            var star: u64 = 0
            while (star + 1 < part.len) {
                if (part[star] == '*' && part[star + 1] == 'p') {
                    break
                }
                star += 1
            }
            var count: slice<u8> = part
            var mask: u64 = 0
            if (star + 1 < part.len) {
                count = part[0..star]
                for (var i: u64 = star + 2; i < part.len; i += 1) {
                    mask = mask | (1 << uc_port_digit(part[i]))
                }
            }
            var n: u64 = uc_number(count)
            for (var i: u64 = 0; i < n; i += 1) {
                vec_push_or_exit(u64, &c[0].out.ports, c[0].m[0].h, mask)
            }
        }
        k = end + 1
    }
}

// list.remove(mask) s'il y est : le premier égal
fn uc_remove(v: ptr<Vec<u64>>, mask: u64) {
    var d: ptr<u64> = v[0].data
    for (var i: u64 = 0; i < v[0].len; i += 1) {
        unsafe { var x: u64 = d[i] }
        if (x == mask) {
            for (var j: u64 = i; j + 1 < v[0].len; j += 1) {
                unsafe { d[j] = d[j + 1] }
            }
            v[0].len = v[0].len - 1
            return
        }
    }
}

// Le texte t (octets du tas c.key : copiés si neufs) dans la table des textes du modèle
fn uc_intern(c: ptr<UcCtx>, s: slice<u8>) -> u64 {
    var t: u64 = is_get(&c[0].m[0].text_index, s)
    if (t != IS_NONE) {
        return t
    }
    var p: ptr<u8> = alloc_or_exit(u8, c[0].m[0].h, s.len + 1)
    for (var i: u64 = 0; i < s.len; i += 1) {
        unsafe { p[i] = s[i] }
    }
    unsafe { return ua_text(c[0].m, slice(p, s.len)) }
}

fn uc_note(c: ptr<UcCtx>, s: slice<u8>) {
    if (c[0].keylen > 0) {
        uc_key_add(c, "; ")
    }
    uc_key_add(c, s)
}

// c.out : une Cost mesurée, ses ports déjà dans c.out.ports
fn uc_out(c: ptr<UcCtx>, v: ptr<UaVariant>, latency: u64, has_slots: u64, slots: u64) {
    c[0].out.key = 0
    c[0].out.latency = latency
    var note: slice<u8> = uc_key(c)
    c[0].out.note = uc_intern(c, note)
    c[0].out.has_slots = has_slots == 1
    c[0].out.slots = slots
    c[0].out.source = uc_intern(c, "uops.info")
    c[0].out.form = v[0].form
    c[0].out.busy = 1
    c[0].out.serial = 0
}

fn uc_has_mem(c: ptr<UcCtx>) -> bool {
    for (var i: u64 = 0; i < c[0].ops.len; i += 1) {
        if (uc_kind(&c[0].ops, i) == UC_MEM) {
            return 1
        }
    }
    return 0
}

// costs._register_twin : la forme registre d'une forme mémoire (v elle-même sans elle)
fn uc_twin(c: ptr<UcCtx>, x: ptr<UaUops>, v: ptr<UaVariant>) -> ptr<UaVariant> {
    var m: ptr<UaModel> = c[0].m
    var want: Vec<u64>
    vec_init(u64, &want)
    for (var i: u64 = 0; i < v[0].operands.len; i += 1) {
        var t: u64 = uc_word(&v[0].operands, i)
        var kind: slice<u8> = ua_bytes(m, t)
        if (kind.len > 0 && kind[0] == 'm') {
            var rest: slice<u8> = kind[1..kind.len]
            uc_key_reset(c)
            if (uc_same(rest, "128") || uc_same(rest, "256") || uc_same(rest, "512")) {
                uc_key_byte(c, 'v')
            } else {
                uc_key_byte(c, 'r')
            }
            uc_key_add(c, rest)
            var key: slice<u8> = uc_key(c)
            t = is_get(&m[0].text_index, key)
            if (t == IS_NONE) {
                vec_free(u64, &want, m[0].h)
                return v   // un texte que nulle variante n'a
            }
        }
        vec_push_or_exit(u64, &want, m[0].h, t)
    }
    var (first: u64, count: u64) = uc_variants(c, x)
    var found: ptr<UaVariant> = v
    for (var k: u64 = first; k < first + count; k += 1) {
        var w: ptr<UaVariant> = uc_variant(x, k)
        if (w[0].operands.len == want.len) {
            var same: bool = 1
            for (var i: u64 = 0; i < want.len && same; i += 1) {
                same = uc_word(&w[0].operands, i) == uc_word(&want, i)
            }
            if (same) {
                found = w
                break
            }
        }
    }
    vec_free(u64, &want, m[0].h)
    return found
}

// round(uops / tp) de Python : la division flottante correctement arrondie, puis l'arrondi à
// l'entier pair le plus proche, en arithmétique entière. tp : les bits d'un f64 positif et normal
// (un autre : refusé, sauf l'infini : 0). Rend au plus 2^20 (assez pour min(len(pool), ...)).
fn uc_round_div(uops: u64, tp: u64) -> u64 {
    var exp: u64 = (tp >> 52) & 2047
    var frac: u64 = tp & 4503599627370495
    if (tp >> 63 != 0 || exp == 0) {
        uc_refuse("un débit négatif ou sous-normal")
    }
    if (exp == 2047) {
        if (frac != 0) {
            uc_refuse("un débit NaN")
        }
        return 0
    }
    if (uops == 0) {
        return 0
    }
    if (uops >= 1 << 20) {
        uc_refuse("trop de uops")
    }
    var mant: u64 = frac | (1 << 52)   // tp = mant * 2^(exp - 1075)
    // uops / mant < 1 : ses bits après la virgule, du premier 1 : 53 bits, la garde, le reste
    var r: u64 = uops
    var p: u64 = 0          // uops / mant dans [2^-p, 2^(1-p))
    var s: u64 = 0
    var taken: u64 = 0
    while (taken < 54) {
        r = r << 1
        var bit: u64 = 0
        if (r >= mant) {
            bit = 1
            r = r - mant
        }
        if (taken == 0) {
            p += 1
            if (bit == 1) {
                s = 1
                taken = 1
            }
        } else {
            s = (s << 1) | bit
            taken += 1
        }
    }
    var guard: u64 = s & 1
    s = s >> 1              // 53 bits : uops / mant ~ s * 2^(-p - 52)
    if (guard == 1 && (r != 0 || s & 1 == 1)) {
        s += 1
        if (s == 1 << 53) {
            s = 1 << 52
            p -= 1
        }
    }
    // uops / tp ~ s * 2^(1075 - (p + 52 + exp)) : s << shift_pos, ou s >> shift_neg
    var shift_pos: u64 = 0
    var shift_neg: u64 = 0
    if (1075 >= p + 52 + exp) {
        shift_pos = 1075 - (p + 52 + exp)
    } else {
        shift_neg = (p + 52 + exp) - 1075
    }
    if (shift_pos > 0) {
        if (shift_pos > 900) {
            uc_refuse("un débit trop petit")
        }
        return 1 << 20      // au moins 2^53 : plus que tout pool
    }
    if (shift_neg > 60) {
        return 0
    }
    if (shift_neg == 0) {
        if (s >= 1 << 20) {
            return 1 << 20
        }
        return s
    }
    var whole: u64 = s >> shift_neg
    var rest: u64 = s & ((1 << shift_neg) - 1)
    var half: u64 = 1 << (shift_neg - 1)
    if (rest > half || (rest == half && whole & 1 == 1)) {
        whole += 1
    }
    if (whole >= 1 << 20) {
        return 1 << 20
    }
    return whole
}

fn uc_class(c: ptr<UcCtx>, u: ptr<Uarch>, name: slice<u8>) -> ptr<UaClass> {
    var d: ptr<UaClass> = u[0].port_classes.data
    for (var i: u64 = 0; i < u[0].port_classes.len; i += 1) {
        unsafe { var k: ptr<UaClass> = &d[i] }
        var b: slice<u8> = ua_bytes(c[0].m, k[0].name)
        if (uc_same(b, name)) {
            return k
        }
    }
    uc_refuse("une classe d'unités absente de port_classes")
    return d
}

// costs._inferred_ports dans c.out.ports
fn uc_inferred_ports(c: ptr<UcCtx>, u: ptr<Uarch>, x: ptr<UaUops>, v: ptr<UaVariant>) {
    var m: slice<u8> = c[0].mnemonic
    c[0].out.ports.len = 0
    if (uc_has_mem(c) && (uc_starts(m, "mov") || uc_starts(m, "vmov") || uc_starts(m, "vbroadcast"))) {
        return
    }
    var twin: ptr<UaVariant> = uc_twin(c, x, v)
    var uops: u64 = 0
    if (twin[0].has_uops) {
        uops = twin[0].uops
    } else if (v[0].has_uops) {
        uops = v[0].uops
    }
    if (is_in(c[0].t, m, IS_SET_STACK)) {
        uops = 0
        if (v[0].has_uops && v[0].uops > 0) {
            uops = v[0].uops - 1
        }
    }
    if (uops == 0) {
        return
    }
    var cls: slice<u8> = "alu"
    if (is_in(c[0].t, m, IS_SET_CONTROL)) {
        cls = "branch"
    } else if (uc_starts(m, "v")) {
        cls = "vector"
    }
    var pool: ptr<UaClass> = uc_class(c, u, cls)
    var tp: u64 = 4607182418800017408   // 1.0
    if (twin[0].has_throughput && twin[0].throughput << 1 != 0) {
        tp = twin[0].throughput
    }
    var k: u64 = uc_round_div(uops, tp)
    if (k > pool[0].units.len) {
        k = pool[0].units.len
    }
    if (k < 1) {
        k = 1
    }
    var mask: u64 = 0
    for (var i: u64 = 0; i < k && i < pool[0].units.len; i += 1) {
        var port: u64 = uc_word(&pool[0].units, i)
        if (port > 63) {
            uc_refuse("un port hors d'un masque de 64 bits")
        }
        mask = mask | (1 << port)
    }
    for (var i: u64 = 0; i < uops; i += 1) {
        vec_push_or_exit(u64, &c[0].out.ports, c[0].m[0].h, mask)
    }
}

// costs._inferred_cost
fn uc_inferred_cost(c: ptr<UcCtx>, u: ptr<Uarch>, x: ptr<UaUops>, v: ptr<UaVariant>) {
    uc_inferred_ports(c, u, x, v)
    var latency: u64 = 0
    var upper: bool = 0
    if (c[0].out.ports.len > 0) {
        latency = uc_exec_latency(c, v)
        upper = c[0].upper == 1
        if (latency == 0) {
            latency = 1
        }
    }
    uc_key_reset(c)
    if (c[0].out.ports.len > 0) {
        uc_note(c, "ports déduits du débit mesuré")
    }
    if (upper) {
        uc_note(c, "latence: borne sup.")
    }
    uc_out(c, v, latency, 0, 0)
}

// costs.from_uops_info dans c.out
fn uc_from_uops(c: ptr<UcCtx>, u: ptr<Uarch>, x: ptr<UaUops>, v: ptr<UaVariant>) {
    var flags: u64 = is_flags(c[0].t, c[0].mnemonic)
    var indexed: bool = 0
    var loads: u64 = 0
    var stores: u64 = 0
    for (var i: u64 = 0; i < c[0].ops.len; i += 1) {
        var o: ptr<UcOp> = uc_op(&c[0].ops, i)
        if (o[0].kind == UC_MEM) {
            if ((o[0].has_index == 1) && o[0].index.len > 0) {
                indexed = 1
            }
            if (flags & IS_ADDRESS_ONLY == 0 && (i > 0 || flags & IS_DEST_READ != 0 || flags & IS_DEST_WRITTEN == 0)) {
                loads += 1
            }
            if (i == 0 && flags & IS_DEST_WRITTEN != 0) {
                stores += 1
            }
        }
    }
    var spec: slice<u8> = ua_bytes(c[0].m, v[0].ports)
    if (spec.len == 0 && u[0].port_classes.len > 0) {
        uc_inferred_cost(c, u, x, v)
        return
    }
    c[0].out.ports.len = 0
    uc_parse_ports(c, spec)
    for (var i: u64 = 0; i < loads; i += 1) {
        uc_remove(&c[0].out.ports, u[0].load_ports)
    }
    for (var i: u64 = 0; i < stores; i += 1) {
        uc_remove(&c[0].out.ports, u[0].store_addr_ports)
    }
    for (var i: u64 = 0; i < stores; i += 1) {
        uc_remove(&c[0].out.ports, u[0].store_data_ports)
    }
    var groups: u64 = c[0].out.ports.len
    var latency: u64 = 0
    var upper: bool = 0
    if (groups > 0) {
        latency = uc_exec_latency(c, v)
        upper = c[0].upper == 1
        if (latency == 0) {
            latency = 1
        }
    }
    var has_slots: u64 = 0
    if (v[0].has_slots) {
        has_slots = 1
    }
    var slots: u64 = v[0].slots
    if (indexed && v[0].has_slots_indexed) {
        has_slots = 1
        slots = v[0].slots_indexed
    }
    uc_key_reset(c)
    if (groups == 0 && loads == 0 && stores == 0 && v[0].has_uops && v[0].uops == 0) {
        uc_note(c, "éliminé au renommage")
    }
    if (indexed && v[0].has_slots_indexed && has_slots == 1 && v[0].has_slots && slots > v[0].slots) {
        uc_note(c, "adressage indexé: dé-lamination, ")
        uc_key_u64(c, slots)
        uc_key_add(c, " slots")
    }
    if (upper) {
        uc_note(c, "latence: borne sup.")
    }
    uc_out(c, v, latency, has_slots, slots)
}

// costs._r32 : le registre de 32 bits du registre canonique (x86-64)
fn uc_r32(c: ptr<UcCtx>, canonical: slice<u8>) -> u64 {
    var t: ptr<IsaTab> = c[0].t
    for (var k: u64 = 0; k < t[0].regs.len; k += 1) {
        var r: ptr<IsReg> = is_reg_at(t, k)
        if (!r[0].a64 && r[0].gpr && r[0].bits == 32 && uc_same(r[0].canonical, canonical)) {
            return k
        }
    }
    uc_refuse("un registre de 64 bits sans moitié de 32 bits")
    return 0
}

fn uc_gpr32_only(m: slice<u8>) -> bool {
    if (uc_same(m, "vmovmskps")) {
        return 1
    }
    if (uc_same(m, "vmovmskpd")) {
        return 1
    }
    return uc_same(m, "vpmovmskb")
}

// c.narrow : c.ops, un registre de 64 bits lu comme sa moitié de 32 bits
fn uc_narrow(c: ptr<UcCtx>) {
    c[0].narrow.len = 0
    for (var i: u64 = 0; i < c[0].ops.len; i += 1) {
        var o: ptr<UcOp> = uc_op(&c[0].ops, i)
        var p: ptr<UcOp> = uc_slot(c, &c[0].narrow)
        o = uc_op(&c[0].ops, i)
        p[0].kind = o[0].kind
        p[0].reg = o[0].reg
        p[0].name = o[0].name
        p[0].has_base = o[0].has_base
        p[0].base = o[0].base
        p[0].has_index = o[0].has_index
        p[0].index = o[0].index
        p[0].scale = o[0].scale
        p[0].disp_neg = o[0].disp_neg
        p[0].disp = o[0].disp
        p[0].has_size = o[0].has_size
        p[0].size = o[0].size
        p[0].neg = o[0].neg
        p[0].mag = o[0].mag
        if (o[0].kind == UC_REG && uc_bits(c, o) == 64) {
            var canonical: slice<u8> = uc_canon(c, o)
            p[0].reg = uc_r32(c, canonical)
        }
    }
}

// `imul r, imm` encodé `imul r, r, imm` : le premier opérande deux fois
fn uc_imul(c: ptr<UcCtx>) {
    if (!uc_same(c[0].mnemonic, "imul") || c[0].ops.len != 2 || uc_kind(&c[0].ops, 1) != UC_IMM) {
        return
    }
    var p: ptr<UcOp> = uc_slot(c, &c[0].ops)
    var d: ptr<UcOp> = c[0].ops.data
    unsafe { var a: ptr<UcOp> = &d[0] }
    unsafe { var b: ptr<UcOp> = &d[1] }
    p[0].kind = b[0].kind
    p[0].neg = b[0].neg
    p[0].mag = b[0].mag
    b[0].kind = a[0].kind
    b[0].reg = a[0].reg
    b[0].name = a[0].name
    b[0].has_base = a[0].has_base
    b[0].base = a[0].base
    b[0].has_index = a[0].has_index
    b[0].index = a[0].index
    b[0].scale = a[0].scale
    b[0].disp_neg = a[0].disp_neg
    b[0].disp = a[0].disp
    b[0].has_size = a[0].has_size
    b[0].size = a[0].size
    b[0].neg = a[0].neg
    b[0].mag = a[0].mag
}

// costs.lookup(ua, instr, shape(instr)) sur c.ops (changé pour imul)
fn uc_lookup(c: ptr<UcCtx>, u: ptr<Uarch>) -> u64 {
    var rr: bool = c[0].ops.len == 2
    for (var i: u64 = 0; i < c[0].ops.len && rr; i += 1) {
        var o: ptr<UcOp> = uc_op(&c[0].ops, i)
        if (o[0].kind != UC_REG || !uc_gpr(c, o)) {
            rr = 0
        }
    }
    // la forme est celle de l'instruction écrite : la table manuelle d'abord, avant imul
    var manual: u64 = uc_manual_shape_first(c, u)
    if (manual != UC_NONE) {
        var k: ptr<UaCost> = uc_cost_at(u, manual)
        if (k[0].busy > 1 || k[0].serial != 0) {
            return manual
        }
        if (rr && k[0].ports.len == 0 && k[0].latency == 0) {
            return manual
        }
    }
    var v: u64 = uc_match(c, u, &c[0].ops)
    if (v == UC_NONE && uc_gpr32_only(c[0].mnemonic)) {
        uc_narrow(c)
        v = uc_match(c, u, &c[0].narrow)
    }
    if (v != UC_NONE) {
        var x: ptr<UaUops> = uj_load(c[0].m, c[0].lib, u[0].uops_data)
        uc_from_uops(c, u, x, uc_variant(x, v))
        return UC_OUT
    }
    return manual
}

// Uarch.cost(m, shape(instr), _width(instr)) : la forme des opérandes écrits, la largeur après
// imul (les mêmes registres : inchangée), puis imul changé dans c.ops
fn uc_manual_shape_first(c: ptr<UcCtx>, u: ptr<Uarch>) -> u64 {
    var bits: u64 = uc_width(c, 1)
    uc_key_reset(c)
    uc_key_add(c, c[0].mnemonic)
    uc_key_byte(c, ':')
    uc_shape_key(c)
    var k: u64 = uc_find_key(c, u)
    uc_imul(c)
    if (k != UC_NONE) {
        return k
    }
    uc_key_reset(c)
    uc_key_add(c, c[0].mnemonic)
    uc_key_byte(c, ':')
    uc_key_u64(c, bits)
    k = uc_find_key(c, u)
    if (k != UC_NONE) {
        return k
    }
    uc_key_reset(c)
    uc_key_add(c, c[0].mnemonic)
    return uc_find_key(c, u)
}

// --- aarch64 : lower_a64.chosen_cost -----------------------------------------------------------

fn uc_atomic(m: slice<u8>) -> bool {
    if (uc_same(m, "ldadd") || uc_same(m, "ldadda") || uc_same(m, "ldaddl") || uc_same(m, "ldaddal")) {
        return 1
    }
    if (uc_same(m, "swp") || uc_same(m, "swpa") || uc_same(m, "swpl") || uc_same(m, "swpal")) {
        return 1
    }
    if (uc_same(m, "cas")) {
        return 1
    }
    if (uc_same(m, "casa")) {
        return 1
    }
    if (uc_same(m, "casl")) {
        return 1
    }
    return uc_same(m, "casal")
}

// lower_a64.is_memory
fn uc_a64_memory(m: slice<u8>) -> bool {
    if (uc_atomic(m)) {
        return 0
    }
    if (uc_same(m, "prfm") || uc_starts(m, "ldr") || uc_starts(m, "ldp") || uc_starts(m, "str")) {
        return 1
    }
    if (uc_starts(m, "stp")) {
        return 1
    }
    if (uc_starts(m, "ldar")) {
        return 1
    }
    if (uc_starts(m, "ldapr")) {
        return 1
    }
    return uc_starts(m, "stlr")
}

// lower_a64._lanes : ce qui suit le premier point du premier registre qui en a un ("" sans lui)
fn uc_lanes(c: ptr<UcCtx>) -> slice<u8> {
    for (var i: u64 = 0; i < c[0].ops.len; i += 1) {
        var o: ptr<UcOp> = uc_op(&c[0].ops, i)
        if (o[0].kind == UC_REG) {
            var name: slice<u8> = o[0].name
            for (var k: u64 = 0; k < name.len; k += 1) {
                if (name[k] == '.') {
                    return name[k + 1..name.len]
                }
            }
        }
    }
    return ""
}

fn uc_a64(c: ptr<UcCtx>, u: ptr<Uarch>) -> u64 {
    var m: slice<u8> = c[0].mnemonic
    if (uc_atomic(m)) {
        var k: u64 = uc_manual(c, u, 64)
        if (k != UC_NONE) {
            return k
        }
        c[0].out.ports.len = 0
        vec_push_or_exit(u64, &c[0].out.ports, c[0].m[0].h, u[0].load_ports)
        c[0].out.key = 0
        c[0].out.latency = u[0].load_latency_gpr
        c[0].out.note = 0
        c[0].out.has_slots = 0
        c[0].out.slots = 0
        c[0].out.source = uc_intern(c, "table")
        c[0].out.form = 0
        c[0].out.busy = 1
        c[0].out.serial = 0
        return UC_OUT
    }
    if (uc_a64_memory(m)) {
        return UC_MEMORY
    }
    var lanes: slice<u8> = uc_lanes(c)
    if (lanes.len == 0) {
        return uc_manual(c, u, uc_width(c, 0))
    }
    // fadd.4s, puis fadd.v:<forme>, puis fadd.v
    uc_key_reset(c)
    uc_key_add(c, m)
    uc_key_byte(c, '.')
    uc_key_add(c, lanes)
    var k: u64 = uc_find_key(c, u)
    if (k != UC_NONE) {
        return k
    }
    uc_key_reset(c)
    uc_key_add(c, m)
    uc_key_add(c, ".v:")
    uc_shape_key(c)
    k = uc_find_key(c, u)
    if (k != UC_NONE) {
        return k
    }
    uc_key_reset(c)
    uc_key_add(c, m)
    uc_key_add(c, ".v")
    return uc_find_key(c, u)
}

// La Cost que l'abaissement facture pour l'instruction décodée (uc_decode) sur le cœur u
fn uc_chosen(c: ptr<UcCtx>, u: ptr<Uarch>) -> u64 {
    var arch: slice<u8> = ua_bytes(c[0].m, u[0].isa)
    if (uc_same(arch, "aarch64")) {
        return uc_a64(c, u)
    }
    return uc_lookup(c, u)
}
