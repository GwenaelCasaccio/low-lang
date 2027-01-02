// bootstrap/isa.cl : la sémantique des instructions (isa.py) et les registres (registers.py) (#947).
//
// Une bibliothèque. Les tables sont remplies par bootstrap/isatab.cl (GÉNÉRÉ depuis les objets
// Python tant qu'ils existent) ; tout vit sur le tas du IsaTab :
//   - une Semantics est une IsSem : son arité, ses champs booléens en un masque (IS_*), ses
//     registres implicites en un texte (séparés par des espaces) ; un mnémonique qui n'est que dans
//     un ensemble d'isa.py (JCC, STACK, CONTROL...) a une IsSem hors de la table (in_table 0) :
//     is_semantics le lit comme isa.UNKNOWN ;
//   - un RegInfo est un IsReg, cherché par son nom comme any_reg_info (x86-64 d'abord, son nom en
//     minuscules ensuite, aarch64 enfin).

import std.alloc
import std.array
import std.hash
import std.io
import std.map
import std.option
import std.sys

// les champs booléens de Semantics (isatab.py : FLAGS, dans cet ordre)
const IS_DEST_WRITTEN = 1
const IS_DEST_READ = 2
const IS_WRITES_FLAGS = 4
const IS_READS_FLAGS = 8
const IS_ZERO_IDIOM = 16
const IS_ONES_IDIOM = 32
const IS_FUSES_WITH_JCC = 64
const IS_ADDRESS_ONLY = 128
const IS_BRANCH = 256
const IS_KNOWN = 512
const IS_SRC_WRITTEN = 1024
const IS_ARITY = 65536            // l'arité, au-dessus des drapeaux
const IS_FLAGS = 65535

// un registre : général (sinon vectoriel), s'il fusionne, s'il est d'aarch64
const IS_REG_GPR = 1
const IS_REG_MERGES = 2
const IS_REG_A64 = 4

// les ensembles d'isa.py (isatab.py : SETS, dans cet ordre)
const IS_SET_JCC = 1
const IS_SET_STACK = 2
const IS_SET_ONE_RESULT = 4
const IS_SET_JCC_A64 = 8
const IS_SET_CBZ_A64 = 16
const IS_SET_BRANCHES = 32
const IS_SET_JUMPS = 64
const IS_SET_CALLS = 128
const IS_SET_SYSCALLS = 256
const IS_SET_CONTROL = 512
const IS_SET_WRITES_FIRST = 1024

const IS_NONE = 18446744073709551615

struct IsSem {
    name: slice<u8>
    arity: u64
    flags: u64
    sets: u64
    reads: slice<u8>
    writes: slice<u8>
    in_table: bool
}

struct IsReg {
    name: slice<u8>
    canonical: slice<u8>
    gpr: bool
    bits: u64
    merges: bool
    a64: bool
}

struct IsaTab {
    h: ptr<Heap>
    sems: Vec<IsSem>
    sem_index: Map<Str, u64>
    regs: Vec<IsReg>
    reg_index: Map<Str, u64>
}

fn is_init(t: ptr<IsaTab>, h: ptr<Heap>) {
    t[0].h = h
    vec_init(IsSem, &t[0].sems)
    map_init(Str, u64, &t[0].sem_index)
    vec_init(IsReg, &t[0].regs)
    map_init(Str, u64, &t[0].reg_index)
}

// La valeur de la clé s dans la table m, IS_NONE si elle n'y est pas
fn is_get(m: ptr<Map<Str, u64>>, s: slice<u8>) -> u64 {
    var k: Str
    k.ptr = s.ptr
    k.len = s.len
    var o: Option<u64> = map_get(Str, u64, m, k)
    if (o.tag == Option.Some) {
        return o.Some
    }
    return IS_NONE
}

// La clé s (ses octets vivent autant que la table) vaut v dans la table m
fn is_put(m: ptr<Map<Str, u64>>, h: ptr<Heap>, s: slice<u8>, v: u64) {
    var k: Str
    k.ptr = s.ptr
    k.len = s.len
    map_put_or_exit(Str, u64, m, h, k, v)
}

fn is_die(s: slice<u8>) {
    eprint(s)
    sys_exit_group(3)
}

// Le rang de l'entrée du mnémonique m, IS_NONE si elle n'existe pas
fn is_find(t: ptr<IsaTab>, m: slice<u8>) -> u64 {
    return is_get(&t[0].sem_index, m)
}

fn is_sem_at(t: ptr<IsaTab>, k: u64) -> ptr<IsSem> {
    var d: ptr<IsSem> = t[0].sems.data
    unsafe { return &d[k] }
}

// L'entrée du mnémonique m, créée hors de la table si elle n'existe pas
fn is_entry(t: ptr<IsaTab>, m: slice<u8>) -> ptr<IsSem> {
    var k: u64 = is_find(t, m)
    if (k != IS_NONE) {
        return is_sem_at(t, k)
    }
    k = t[0].sems.len
    is_put(&t[0].sem_index, t[0].h, m, k)
    var o: Option<ptr<IsSem>> = vec_grow(IsSem, &t[0].sems, t[0].h, 1)
    if (o.tag == Option.None) {
        is_die("isa : mémoire refusée\n")
    }
    var s: ptr<IsSem> = o.Some
    s[0].name = m
    s[0].arity = 0
    s[0].flags = 0
    s[0].sets = 0
    s[0].reads = ""
    s[0].writes = ""
    s[0].in_table = 0
    return s
}

// Une entrée d'isa.TABLE (isatab.cl) : mask, l'arité fois IS_ARITY et les drapeaux
fn is_sem(t: ptr<IsaTab>, m: slice<u8>, mask: u64, reads: slice<u8>, writes: slice<u8>) {
    var s: ptr<IsSem> = is_entry(t, m)
    if (s[0].in_table) {
        is_die("isa : une instruction écrite deux fois\n")
    }
    s[0].arity = mask / IS_ARITY
    s[0].flags = mask & IS_FLAGS
    s[0].reads = reads
    s[0].writes = writes
    s[0].in_table = 1
}

// Les ensembles d'isa.py d'un mnémonique (isatab.cl)
fn is_set(t: ptr<IsaTab>, m: slice<u8>, sets: u64) {
    var s: ptr<IsSem> = is_entry(t, m)
    s[0].sets = s[0].sets | sets
}

// Un registre (isatab.cl)
fn is_reg(t: ptr<IsaTab>, name: slice<u8>, canonical: slice<u8>, bits: u64, what: u64) {
    if (is_get(&t[0].reg_index, name) != IS_NONE) {
        is_die("isa : un registre écrit deux fois\n")
    }
    is_put(&t[0].reg_index, t[0].h, name, t[0].regs.len)
    var o: Option<ptr<IsReg>> = vec_grow(IsReg, &t[0].regs, t[0].h, 1)
    if (o.tag == Option.None) {
        is_die("isa : mémoire refusée\n")
    }
    var r: ptr<IsReg> = o.Some
    r[0].name = name
    r[0].canonical = canonical
    r[0].gpr = what & IS_REG_GPR != 0
    r[0].bits = bits
    r[0].merges = what & IS_REG_MERGES != 0
    r[0].a64 = what & IS_REG_A64 != 0
}

// Les drapeaux de isa.semantics(m) : ceux de l'entrée, ceux d'isa.UNKNOWN hors de la table
fn is_flags(t: ptr<IsaTab>, m: slice<u8>) -> u64 {
    var k: u64 = is_find(t, m)
    if (k != IS_NONE) {
        var s: ptr<IsSem> = is_sem_at(t, k)
        if (s[0].in_table) {
            return s[0].flags
        }
    }
    return IS_DEST_WRITTEN | IS_DEST_READ
}

// m dans l'un des ensembles du masque sets
fn is_in(t: ptr<IsaTab>, m: slice<u8>, sets: u64) -> bool {
    var k: u64 = is_find(t, m)
    if (k == IS_NONE) {
        return 0
    }
    var s: ptr<IsSem> = is_sem_at(t, k)
    return s[0].sets & sets != 0
}

fn is_reg_at(t: ptr<IsaTab>, k: u64) -> ptr<IsReg> {
    var d: ptr<IsReg> = t[0].regs.data
    unsafe { return &d[k] }
}

fn is_reg_find(t: ptr<IsaTab>, name: slice<u8>) -> u64 {
    return is_get(&t[0].reg_index, name)
}

// Le rang du registre de ce nom comme any_reg_info le trouve, IS_NONE s'il n'existe pas : le
// nom tel quel (les deux cibles : aucun nom commun, isatab.py le vérifie), puis en minuscules
// parmi ceux de x86-64 (un nom non ASCII : refusé, Python les abaisse autrement)
fn is_register(t: ptr<IsaTab>, name: slice<u8>) -> u64 {
    var k: u64 = is_reg_find(t, name)
    if (k != IS_NONE) {
        return k
    }
    var upper: bool = 0
    for (var i: u64 = 0; i < name.len; i += 1) {
        if (name[i] >= 128) {
            is_die("isa : un nom de registre non ASCII (pas encore)\n")
        }
        if (name[i] >= 'A' && name[i] <= 'Z') {
            upper = 1
        }
    }
    if (!upper || name.len > 16) {
        return IS_NONE
    }
    var low: [u8; 16]
    for (var i: u64 = 0; i < name.len; i += 1) {
        var c: u8 = name[i]
        if (c >= 'A' && c <= 'Z') {
            c = c + 32
        }
        low[i] = c
    }
    k = is_reg_find(t, low[0..name.len])
    if (k == IS_NONE) {
        return IS_NONE
    }
    var r: ptr<IsReg> = is_reg_at(t, k)
    if (r[0].a64) {
        return IS_NONE
    }
    return k
}
