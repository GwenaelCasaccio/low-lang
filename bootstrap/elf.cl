// bootstrap/elf.cl : l'assembleur de cpu-lang, écrit en cpu-lang (#257, épique #246).
//
//   cpu-lang build bootstrap/elf.cl -o elfas
//   ./elfas prog.s -o prog.o                     // l'objet ELF que donnerait `as prog.s -o prog.o`
//
// Il lit le texte qu'écrit `cpu-lang asm` (ou `ir --asm`) et écrit l'objet directement : mêmes
// octets de section que l'assembleur GNU, mêmes réadressages, mêmes symboles ; l'éditeur de liens
// du système reste celui qui fait l'exécutable. Les instructions passent par std.asm.x64 (#232).
//
// Ce que gas décide et qu'il faut refaire à l'identique :
// - les sauts vers une étiquette de la même section commencent courts (eb, 70+cc) et deviennent
//   longs (e9, 0f 80+cc) tant que l'un d'eux ne tient pas : point fixe, en recalculant les
//   alignements à chaque tour ;
// - .p2align dans le code : les nop de gas (de 1 à 11 octets ; au-delà, le reste d'abord) ;
// - un appel vers un symbole global, ou absent, garde un réadressage R_X86_64_PLT32 ; un saut
//   vers un symbole de la section est résolu ; rip + symbole local de la section aussi ;
// - un réadressage vers un symbole local passe par le symbole de sa section (addend décalé) ;
// - .long A - B entre deux sections : R_X86_64_PC32 sur A, addend A + (P - B).
//
// Une forme inconnue est refusée (code 3, « elfas : ligne N : ... ») : jamais un objet faux.

import std.float
import std.io
import std.sys
import std.asm.x64

const NONE = 0xFFFFFFFFFFFFFFFF

// genres d'éléments
const K_BYTES = 1                              // octets (instruction, données) : A pool, B longueur
const K_JUMP = 2                               // saut vers une étiquette : A symbole, B condition (16 : jmp)
const K_ALIGN = 3                              // .p2align : A l'alignement (octets)
const K_LABEL = 4                              // A le symbole
const K_ZERO = 5                               // .zero : A octets
const K_SIZE = 6                               // .size s, .-s : A le symbole

// genres de réadressages à résoudre
const F_PC = 1                                 // [rip + s] : PC32 (local de la section : résolu)
const F_CALL = 2                               // call s : PLT32 (local de la section : résolu)
const F_ABS64 = 3                              // .quad s : R_X86_64_64
const F_ABS32S = 4                             // [r + s] : R_X86_64_32S
const F_TPOFF = 5                              // s@tpoff : R_X86_64_TPOFF32
const F_DIFF = 6                               // .long A - B
const F_ABS32 = 7                              // .long s : R_X86_64_32

const R_64 = 1
const R_PC32 = 2
const R_PLT32 = 4
const R_32 = 10
const R_32S = 11
const R_TPOFF32 = 23

// liaison des symboles
const B_LOCAL = 0
const B_GLOBAL = 1
const B_WEAK = 2

const NI = 4194304                             // éléments
const NF = 2097152                             // réadressages
const NS = 1048576                             // symboles
const NH = 2097152                             // table de hachage des symboles
const NSEC = 32

global SRC: [u8; 268435456]                   // le texte lu
global SRC_N: u64 = 0
global LINE: u64 = 0

global IT_K: [u64; NI]
global IT_SEC: [u64; NI]
global IT_A: [u64; NI]
global IT_B: [u64; NI]
global IT_C: [u64; NI]                         // K_JUMP : 1 s'il peut rester court
global IT_SIZE: [u64; NI]
global IT_OFF: [u64; NI]
global IT_N: u64 = 0

global POOL: [u8; 67108864]
global POOL_N: u64 = 0

global FX_ITEM: [u64; NF]
global FX_AT: [u64; NF]
global FX_KIND: [u64; NF]
global FX_SYM: [u64; NF]
global FX_SYM2: [u64; NF]
global FX_ADD: [u64; NF]
global FX_TAIL: [u64; NF]
global FX_N: u64 = 0

global SY_AT: [u64; NS]                        // le nom : dans SRC, ou dans NB si SY_NB
global SY_LEN: [u64; NS]
global SY_NB: [u64; NS]
global SY_SEC: [u64; NS]                       // 0 : non défini
global SY_VAL: [u64; NS]
global SY_BIND: [u64; NS]
global SY_TYPE: [u64; NS]                      // STT_*
global SY_SIZE: [u64; NS]
global SY_USED: [u64; NS]
global SY_ELF: [u64; NS]
global SY_N: u64 = 0
global HT: [u64; NH]

// sections : 1 .text, 2 .data, 3 .bss, puis dans l'ordre où elles paraissent
global SC_NAME: [u64; NSEC]                    // dans NB
global SC_NLEN: [u64; NSEC]
global SC_TYPE: [u64; NSEC]                    // SHT_PROGBITS 1, SHT_NOBITS 8
global SC_FLAGS: [u64; NSEC]
global SC_ALIGN: [u64; NSEC]
global SC_SIZE: [u64; NSEC]
global SC_DOFF: [u64; NSEC]                    // où sont ses octets dans SD
global SC_SYMUSED: [u64; NSEC]
global SC_ELF: [u64; NSEC]
global SC_RELA: [u64; NSEC]                    // indice ELF de sa .rela, 0 sans
global SC_DATA: [u64; NSEC]                    // 1 : son dernier contenu est une donnée, pas une instruction
global SC_N: u64 = 0
global CUR: u64 = 1

global NB: [u8; 65536]                         // noms de sections, de symboles fabriqués
global NB_N: u64 = 0

global SD: [u8; 134217728]                     // les octets des sections
global RL_SEC: [u64; NF]
global RL_OFF: [u64; NF]
global RL_TYPE: [u64; NF]
global RL_SYM: [u64; NF]                       // un symbole, ou SECSYM | section
global RL_ADD: [u64; NF]
global RL_N: u64 = 0
const SECSYM = 0x100000000

global NEED_GOT: u64 = 0
global OB: [u8; 268435456]                     // l'objet
global OB_N: u64 = 0

global XS: [X64; 1]

fn fail(what: slice<u8>) {
    var buf: [u8; 32]
    var n: u64 = 0
    var v: u64 = LINE
    if (v == 0) {
        buf[0] = '0'
        n = 1
    }
    while (v > 0) {
        buf[n] = u8('0' + v % 10)
        v = v / 10
        n += 1
    }
    var out: [u8; 32]
    for (var j: u64 = 0; j < n; j += 1) {
        out[j] = buf[n - 1 - j]
    }
    eprint("elfas : ligne ")
    eprint(out[0..n])
    eprint(" : ")
    eprint(what)
    eprint("\n")
    sys_exit_group(3)
}

fn src_eq(at: u64, n: u64, s: slice<u8>) -> u64 {
    if (n != s.len) {
        return 0
    }
    for (var j: u64 = 0; j < n; j += 1) {
        if (SRC[at + j] != s[j]) {
            return 0
        }
    }
    return 1
}

fn nb_put(s: slice<u8>) -> u64 {
    var at: u64 = NB_N
    for (var j: u64 = 0; j < s.len; j += 1) {
        NB[NB_N] = s[j]
        NB_N += 1
    }
    return at
}

fn sym_byte(k: u64, j: u64) -> u8 {
    if (SY_NB[k] == 1) {
        return NB[SY_AT[k] + j]
    }
    return SRC[SY_AT[k] + j]
}

// le symbole nommé SRC[at..at+n], créé s'il n'existe pas
fn sym_of(at: u64, n: u64) -> u64 {
    var h: u64 = 14695981039346656037
    for (var j: u64 = 0; j < n; j += 1) {
        h = (h ^ u64(SRC[at + j])) * 1099511628211
    }
    var slot: u64 = h & (NH - 1)
    while (HT[slot] != 0) {
        var k: u64 = HT[slot] - 1
        if (SY_LEN[k] == n) {
            var same: u64 = 1
            for (var q: u64 = 0; q < n; q += 1) {
                if (sym_byte(k, q) != SRC[at + q]) {
                    same = 0
                    break
                }
            }
            if (same == 1) {
                return k
            }
        }
        slot = (slot + 1) & (NH - 1)
    }
    if (SY_N >= NS) {
        fail("trop de symboles")
    }
    var id: u64 = SY_N
    SY_N += 1
    SY_AT[id] = at
    SY_LEN[id] = n
    SY_NB[id] = 0
    SY_SEC[id] = 0
    SY_VAL[id] = 0
    SY_BIND[id] = B_LOCAL
    SY_TYPE[id] = 0
    SY_SIZE[id] = 0
    SY_USED[id] = 0
    HT[slot] = id + 1
    return id
}

fn sym_is_l(k: u64) -> u64 {
    if (SY_LEN[k] >= 2 && sym_byte(k, 0) == '.' && sym_byte(k, 1) == 'L') {
        return 1
    }
    return 0
}

fn sec_new(name: slice<u8>, typ: u64, flags: u64) -> u64 {
    SC_N += 1
    var s: u64 = SC_N
    SC_NAME[s] = nb_put(name)
    SC_NLEN[s] = name.len
    SC_TYPE[s] = typ
    SC_FLAGS[s] = flags
    SC_ALIGN[s] = 1
    SC_SIZE[s] = 0
    SC_SYMUSED[s] = 0
    SC_RELA[s] = 0
    SC_DATA[s] = 0
    return s
}

fn sec_find(at: u64, n: u64) -> u64 {
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        if (SC_NLEN[s] == n) {
            var same: u64 = 1
            for (var j: u64 = 0; j < n; j += 1) {
                if (NB[SC_NAME[s] + j] != SRC[at + j]) {
                    same = 0
                }
            }
            if (same == 1) {
                return s
            }
        }
    }
    return 0
}

fn item(k: u64, a: u64, b: u64, size: u64) -> u64 {
    if (IT_N >= NI) {
        fail("trop d'éléments")
    }
    var i: u64 = IT_N
    IT_N += 1
    IT_K[i] = k
    IT_SEC[i] = CUR
    IT_A[i] = a
    IT_B[i] = b
    IT_C[i] = 0
    IT_SIZE[i] = size
    IT_OFF[i] = 0
    return i
}

fn fixup(it: u64, at: u64, kind: u64, s: u64, s2: u64, add: u64, tail: u64) {
    if (FX_N >= NF) {
        fail("trop de réadressages")
    }
    FX_ITEM[FX_N] = it
    FX_AT[FX_N] = at
    FX_KIND[FX_N] = kind
    FX_SYM[FX_N] = s
    FX_SYM2[FX_N] = s2
    FX_ADD[FX_N] = add
    FX_TAIL[FX_N] = tail
    FX_N += 1
}

// --- lecture -----------------------------------------------------------------------------------

fn is_space(c: u8) -> u64 {
    if (c == ' ' || c == 9) {
        return 1
    }
    return 0
}

fn is_name(c: u8) -> u64 {
    if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')) {
        return 1
    }
    if (c == '_' || c == '.' || c == '$' || c == '@') {
        return 1
    }
    return 0
}

// les blancs passés depuis at, jusqu'à end
fn skip(at: u64, end: u64) -> u64 {
    var p: u64 = at
    while (p < end && is_space(SRC[p]) == 1) {
        p += 1
    }
    return p
}

// un mot (lettres, chiffres, _ . $ @) depuis at : sa fin
fn word_end(at: u64, end: u64) -> u64 {
    var p: u64 = at
    while (p < end && is_name(SRC[p]) == 1) {
        p += 1
    }
    return p
}

global NUM_OK: u64 = 0

// un entier (décimal, 0x) dans SRC[at..end] entier ; NUM_OK = 0 si ce n'en est pas un
fn number(at: u64, end: u64) -> u64 {
    NUM_OK = 0
    var p: u64 = at
    var neg: u64 = 0
    if (p < end && SRC[p] == '-') {
        neg = 1
        p += 1
    }
    if (p >= end || SRC[p] < '0' || SRC[p] > '9') {
        return 0
    }
    var v: u64 = 0
    if (p + 1 < end && SRC[p] == '0' && (SRC[p + 1] == 'x' || SRC[p + 1] == 'X')) {
        p += 2
        if (p >= end) {
            return 0
        }
        while (p < end) {
            var c: u8 = SRC[p]
            var d: u64 = 0
            if (c >= '0' && c <= '9') {
                d = (u64(c) - 48)
            } else if (c >= 'a' && c <= 'f') {
                d = (u64(c) - 97) + 10
            } else if (c >= 'A' && c <= 'F') {
                d = (u64(c) - 65) + 10
            } else {
                return 0
            }
            v = (v << 4) | d
            p += 1
        }
    } else {
        while (p < end) {
            if (SRC[p] < '0' || SRC[p] > '9') {
                return 0
            }
            v = v * 10 + (u64(SRC[p]) - 48)
            p += 1
        }
    }
    NUM_OK = 1
    if (neg == 1) {
        return 0 - v
    }
    return v
}

// une expression : n | s | s + n | s - n | A - B | . - s ; dans EX_S1, EX_S2 (NONE : absent), EX_ADD
global EX_S1: u64 = 0
global EX_S2: u64 = 0
global EX_ADD: u64 = 0
global EX_DOT: u64 = 0                          // 1 : A est « . »
global EX_TP: u64 = 0                           // 1 : s@tpoff

fn expr(at: u64, end: u64) {
    EX_S1 = NONE
    EX_S2 = NONE
    EX_ADD = 0
    EX_DOT = 0
    EX_TP = 0
    var p: u64 = skip(at, end)
    var sign: u64 = 0
    var first: u64 = 1
    while (p < end) {
        if (first == 0) {
            if (SRC[p] == '+') {
                sign = 0
            } else if (SRC[p] == '-') {
                sign = 1
            } else {
                fail("expression")
            }
            p = skip(p + 1, end)
        } else if (SRC[p] == '-' && p + 1 < end && (SRC[p + 1] < '0' || SRC[p + 1] > '9')) {
            fail("expression")
        }
        first = 0
        var e: u64 = p
        if (SRC[e] == '-') {
            e += 1
        }
        e = word_end(e, end)
        if (e == p) {
            fail("expression")
        }
        var v: u64 = number(p, e)
        if (NUM_OK == 1) {
            if (sign == 1) {
                EX_ADD = EX_ADD - v
            } else {
                EX_ADD = EX_ADD + v
            }
        } else if (e == p + 1 && SRC[p] == '.') {
            if (sign == 1) {
                fail("expression")
            }
            EX_DOT = 1
        } else {
            var ne: u64 = e
            for (var q: u64 = p; q < e; q += 1) {
                if (SRC[q] == '@') {
                    if (src_eq(q, e - q, "@tpoff") == 1 || src_eq(q, e - q, "@TPOFF") == 1) {
                        EX_TP = 1
                        ne = q
                    } else {
                        fail("suffixe de symbole")
                    }
                }
            }
            var s: u64 = sym_of(p, ne - p)
            if (sign == 0 && EX_S1 == NONE && EX_DOT == 0) {
                EX_S1 = s
            } else if (sign == 1 && EX_S2 == NONE) {
                EX_S2 = s
            } else {
                fail("expression")
            }
        }
        p = skip(e, end)
    }
}

// --- instructions ------------------------------------------------------------------------------

global OP_SYM: u64 = 0                          // l'opérande est un symbole nu (sauts, appels)
global M_SYM: u64 = 0                           // le symbole du déplacement (mémoire), NONE sinon
global M_TP: u64 = 0

fn ptr_size(at: u64, n: u64) -> u64 {
    if (src_eq(at, n, "byte") == 1) {
        return 1
    }
    if (src_eq(at, n, "word") == 1) {
        return 2
    }
    if (src_eq(at, n, "dword") == 1) {
        return 4
    }
    if (src_eq(at, n, "qword") == 1) {
        return 8
    }
    if (src_eq(at, n, "xmmword") == 1) {
        return 16
    }
    if (src_eq(at, n, "ymmword") == 1) {
        return 32
    }
    return 0
}

fn reg_at(at: u64, n: u64) -> u64 {
    return x64_reg(slice(&SRC[at], n))
}

// [ ... ] : base, index, scale, déplacement (nombre et symbole)
fn mem(at: u64, end: u64) {
    var p: u64 = skip(at, end)
    var sign: u64 = 0
    var first: u64 = 1
    while (p < end) {
        if (first == 0) {
            if (SRC[p] == '+') {
                sign = 0
            } else if (SRC[p] == '-') {
                sign = 1
            } else {
                fail("opérande mémoire")
            }
            p = skip(p + 1, end)
        }
        first = 0
        var e: u64 = word_end(p, end)
        if (e == p) {
            fail("opérande mémoire")
        }
        if (e < end && SRC[e] == '*') {
            var r: u64 = reg_at(p, e - p)
            var se: u64 = word_end(e + 1, end)
            var sc: u64 = number(e + 1, se)
            if (r == XR_NONE || NUM_OK == 0 || sign == 1 || XS[0].index != XR_NONE) {
                fail("opérande mémoire")
            }
            XS[0].index = r
            XS[0].scale = sc
            p = skip(se, end)
        } else {
            var r2: u64 = reg_at(p, e - p)
            var v: u64 = number(p, e)
            if (r2 != XR_NONE) {
                if (sign == 1) {
                    fail("opérande mémoire")
                }
                if (XS[0].base == XR_NONE) {
                    XS[0].base = r2
                } else if (XS[0].index == XR_NONE) {
                    XS[0].index = r2
                    XS[0].scale = 1
                } else {
                    fail("opérande mémoire")
                }
            } else if (NUM_OK == 1) {
                if (sign == 1) {
                    XS[0].disp = XS[0].disp - v
                } else {
                    XS[0].disp = XS[0].disp + v
                }
            } else {
                if (sign == 1 || M_SYM != NONE) {
                    fail("opérande mémoire")
                }
                var ne: u64 = e
                for (var q: u64 = p; q < e; q += 1) {
                    if (SRC[q] == '@') {
                        if (src_eq(q, e - q, "@tpoff") == 1) {
                            M_TP = 1
                            ne = q
                        } else {
                            fail("suffixe de symbole")
                        }
                    }
                }
                M_SYM = sym_of(p, ne - p)
            }
            p = skip(e, end)
        }
    }
}

// l'opérande j de l'instruction, SRC[at..end] (sans blancs autour)
fn operand(j: u64, at: u64, end: u64) {
    var p: u64 = at
    var size: u64 = 0
    var e: u64 = word_end(p, end)
    var ps: u64 = ptr_size(p, e - p)
    if (ps != 0) {
        var p2: u64 = skip(e, end)
        var e2: u64 = word_end(p2, end)
        if (src_eq(p2, e2 - p2, "ptr") == 0) {
            fail("opérande")
        }
        size = ps
        p = skip(e2, end)
        e = word_end(p, end)
    }
    if (e + 1 < end && SRC[e] == ':' && src_eq(p, e - p, "fs") == 1) {
        XS[0].seg = 0x64
        p = e + 1
    } else if (e + 1 < end && SRC[e] == ':' && src_eq(p, e - p, "gs") == 1) {
        XS[0].seg = 0x65
        p = e + 1
    }
    if (p < end && SRC[p] == '[') {
        if (SRC[end - 1] != ']') {
            fail("opérande mémoire")
        }
        mem(p + 1, end - 1)
        x64_mem_op(&XS[0], j, size)
        return
    }
    if (size != 0) {
        fail("opérande")
    }
    var r: u64 = reg_at(p, end - p)
    if (r != XR_NONE) {
        x64_reg_op(&XS[0], j, r)
        return
    }
    var v: u64 = number(p, end)
    if (NUM_OK == 1) {
        x64_imm_op(&XS[0], j, v)
        return
    }
    if (word_end(p, end) == end && j == 0) {
        var se: u64 = end
        if (end - p > 4 && src_eq(end - 4, 4, "@PLT") == 1) {
            se = end - 4                       // call f@PLT : gas garde le réadressage PLT32
        }
        OP_SYM = sym_of(p, se - p)
        return
    }
    fail("opérande")
}

fn pool_put(b: u8) {
    POOL[POOL_N] = b
    POOL_N += 1
}

fn insn(at: u64, end: u64) {
    x64_clear(&XS[0])
    OP_SYM = NONE
    M_SYM = NONE
    M_TP = 0
    var e: u64 = word_end(at, end)
    var p: u64 = at
    if (src_eq(p, e - p, "lock") == 1) {
        XS[0].lock = 1
        p = skip(e, end)
        e = word_end(p, end)
    }
    var cc: u64 = 0
    XS[0].mn = x64_mnemonic(slice(&SRC[p], e - p), &cc)
    XS[0].cc = cc
    if (XS[0].mn == XM_BAD) {
        fail("mnémonique inconnue")
    }
    var q: u64 = skip(e, end)
    var j: u64 = 0
    while (q < end) {
        var c: u64 = q
        var depth: u64 = 0
        while (c < end && (SRC[c] != ',' || depth > 0)) {
            if (SRC[c] == '[') {
                depth += 1
            } else if (SRC[c] == ']') {
                depth -= 1
            }
            c += 1
        }
        var oe: u64 = c
        while (oe > q && is_space(SRC[oe - 1]) == 1) {
            oe -= 1
        }
        if (j >= 3) {
            fail("trop d'opérandes")
        }
        operand(j, q, oe)
        j += 1
        q = c
        if (q < end) {
            q = skip(q + 1, end)
        }
    }
    if (OP_SYM != NONE) {
        if (j != 1) {
            fail("opérande")
        }
        SC_DATA[CUR] = 0
        if (XS[0].mn == XM_CALL) {
            var at0: u64 = POOL_N
            pool_put(0xE8)
            for (var z: u64 = 0; z < 4; z += 1) {
                pool_put(0)
            }
            var it: u64 = item(K_BYTES, at0, 5, 5)
            fixup(it, 1, F_CALL, OP_SYM, NONE, 0, 0)
            return
        }
        if (XS[0].mn == XM_JMP) {
            item(K_JUMP, OP_SYM, 16, 5)
            return
        }
        if (XS[0].mn == XM_JCC) {
            item(K_JUMP, OP_SYM, XS[0].cc, 6)
            return
        }
        fail("opérande")
    }
    if (M_SYM != NONE) {
        XS[0].dsym = 1
    }
    var add: u64 = XS[0].disp
    if (M_SYM != NONE) {
        XS[0].disp = 0
    }
    if (x64_encode(&XS[0]) != 0) {
        fail("forme d'instruction inconnue")
    }
    var at1: u64 = POOL_N
    for (var b: u64 = 0; b < XS[0].len; b += 1) {
        pool_put(XS[0].out[b])
    }
    var it2: u64 = item(K_BYTES, at1, XS[0].len, XS[0].len)
    SC_DATA[CUR] = 0
    if (M_SYM != NONE) {
        if (XS[0].dat == XR_NONE) {
            fail("déplacement symbolique")
        }
        var kind: u64 = F_ABS32S
        if (M_TP == 1) {
            kind = F_TPOFF
        } else if (XS[0].base != XR_NONE && (XS[0].base & XR_RIP) != 0) {
            kind = F_PC
        }
        fixup(it2, XS[0].dat, kind, M_SYM, NONE, add, XS[0].len - XS[0].dat - 4)
    }
}

// --- directives --------------------------------------------------------------------------------

// .byte .short .long .quad : la liste des valeurs, chacune sur n octets
fn data(at: u64, end: u64, n: u64) {
    var start: u64 = POOL_N
    var fx0: u64 = FX_N
    var p: u64 = skip(at, end)
    var off: u64 = 0
    while (p < end) {
        var c: u64 = p
        while (c < end && SRC[c] != ',') {
            c += 1
        }
        var ve: u64 = c
        while (ve > p && is_space(SRC[ve - 1]) == 1) {
            ve -= 1
        }
        expr(p, ve)
        if (EX_DOT == 1 || EX_TP == 1) {
            fail("donnée")
        }
        var v: u64 = EX_ADD
        if (EX_S1 != NONE) {
            v = 0
            var kind: u64 = F_ABS64
            if (EX_S2 != NONE) {
                kind = F_DIFF
                if (n != 4) {
                    fail("différence de symboles")
                }
            } else if (n == 4) {
                kind = F_ABS32
            } else if (n != 8) {
                fail("donnée symbolique")
            }
            fixup(IT_N, off, kind, EX_S1, EX_S2, EX_ADD, 0)
        } else if (EX_S2 != NONE) {
            fail("donnée")
        }
        for (var b: u64 = 0; b < n; b += 1) {
            pool_put(u8((v >> (8 * b)) & 255))
        }
        off += n
        p = c
        if (p < end) {
            p = skip(p + 1, end)
        }
    }
    if (FX_N > fx0 && IT_N > 0 && FX_ITEM[fx0] != IT_N) {
        fail("donnée")
    }
    item(K_BYTES, start, off, off)
    SC_DATA[CUR] = 1
}

// .double, .float : chaque nombre, le plus proche (std.float), sur n octets
fn fdata(at: u64, end: u64, n: u64) {
    var start: u64 = POOL_N
    var p: u64 = skip(at, end)
    while (p < end) {
        var c: u64 = p
        while (c < end && SRC[c] != ',') {
            c += 1
        }
        var ve: u64 = c
        while (ve > p && is_space(SRC[ve - 1]) == 1) {
            ve -= 1
        }
        var bits: u64 = 0
        if (n == 8) {
            var (x: f64, used: u64) = float_parse(slice(&SRC[p], ve - p))
            if (used != ve - p || used == 0) {
                fail(".double")
            }
            bits = bitcast(x)
        } else {
            var (y: f32, used2: u64) = float_parse_f32(slice(&SRC[p], ve - p))
            if (used2 != ve - p || used2 == 0) {
                fail(".float")
            }
            var (z: f64, used3: u64) = float_parse(slice(&SRC[p], ve - p))
            var zb: u64 = bitcast(z)
            var ze: u64 = (zb >> 52) & 2047
            if (ze >= 897 && ze < 1151 && (zb & 0x1FFFFFFF) == 0x10000000) {
                fail(".float : au milieu de deux f32, gas n'arrondit pas au pair")
            }
            var b32: u32 = bitcast(y)
            bits = u64(b32)
        }
        for (var b: u64 = 0; b < n; b += 1) {
            pool_put(u8((bits >> (8 * b)) & 255))
        }
        p = c
        if (p < end) {
            p = skip(p + 1, end)
        }
    }
    var len: u64 = POOL_N - start
    item(K_BYTES, start, len, len)
    SC_DATA[CUR] = 1
}

// .asciz "..." (0 final), .ascii
fn ascii(at: u64, end: u64, zero: u64) {
    var start: u64 = POOL_N
    var p: u64 = skip(at, end)
    if (p >= end || SRC[p] != '"') {
        fail("chaîne")
    }
    p += 1
    while (p < end && SRC[p] != '"') {
        var c: u8 = SRC[p]
        if (c == 92) {
            p += 1
            var d: u8 = SRC[p]
            if (d == 'n') {
                pool_put(10)
            } else if (d == 't') {
                pool_put(9)
            } else if (d == 'r') {
                pool_put(13)
            } else if (d == 'b') {
                pool_put(8)
            } else if (d == 'f') {
                pool_put(12)
            } else if (d >= '0' && d <= '7') {
                var v: u64 = 0
                var k: u64 = 0
                while (k < 3 && p < end && SRC[p] >= '0' && SRC[p] <= '7') {
                    v = v * 8 + (u64(SRC[p]) - 48)
                    p += 1
                    k += 1
                }
                p -= 1
                pool_put(u8(v & 255))
            } else if (d == 'x') {
                var h: u64 = 0
                p += 1
                while (p < end && ((SRC[p] >= '0' && SRC[p] <= '9') || (SRC[p] >= 'a' && SRC[p] <= 'f') || (SRC[p] >= 'A' && SRC[p] <= 'F'))) {
                    var hc: u8 = SRC[p]
                    if (hc <= '9') {
                        h = h * 16 + (u64(hc) - 48)
                    } else if (hc >= 'a') {
                        h = h * 16 + (u64(hc) - 97) + 10
                    } else {
                        h = h * 16 + (u64(hc) - 65) + 10
                    }
                    p += 1
                }
                p -= 1
                pool_put(u8(h & 255))
            } else {
                pool_put(d)
            }
        } else {
            pool_put(c)
        }
        p += 1
    }
    if (p >= end) {
        fail("chaîne")
    }
    if (zero == 1) {
        pool_put(0)
    }
    var n: u64 = POOL_N - start
    item(K_BYTES, start, n, n)
    SC_DATA[CUR] = 1
}

// .section NOM[,"drapeaux"[,@type]]
fn section(at: u64, end: u64) {
    var p: u64 = skip(at, end)
    var e: u64 = word_end(p, end)
    while (e < end && SRC[e] == '-') {         // .note.GNU-stack
        e = word_end(e + 1, end)
    }
    var s: u64 = sec_find(p, e - p)
    if (s == 0) {
        var flags: u64 = 0
        var typ: u64 = 1
        var q: u64 = skip(e, end)
        if (src_eq(p, e - p, ".rodata") == 1) {
            flags = 2
        } else if (src_eq(p, e - p, ".tbss") == 1) {
            flags = 2 | 1 | 1024
            typ = 8
        } else if (src_eq(p, e - p, ".tdata") == 1) {
            flags = 2 | 1 | 1024
        }
        if (q < end && SRC[q] == ',') {
            q = skip(q + 1, end)
            if (q >= end || SRC[q] != '"') {
                fail(".section")
            }
            q += 1
            flags = 0
            while (q < end && SRC[q] != '"') {
                var c: u8 = SRC[q]
                if (c == 'a') {
                    flags = flags | 2
                } else if (c == 'w') {
                    flags = flags | 1
                } else if (c == 'x') {
                    flags = flags | 4
                } else if (c == 'T') {
                    flags = flags | 1024
                } else {
                    fail(".section : drapeau")
                }
                q += 1
            }
            q = skip(q + 1, end)
            if (q < end && SRC[q] == ',') {
                q = skip(q + 1, end)
                var te: u64 = word_end(q, end)
                if (src_eq(q, te - q, "@nobits") == 1) {
                    typ = 8
                } else if (src_eq(q, te - q, "@progbits") == 1) {
                    typ = 1
                } else {
                    fail(".section : type")
                }
            }
        }
        var name: [u8; 256]
        if (e - p > 255) {
            fail(".section")
        }
        for (var j: u64 = 0; j < e - p; j += 1) {
            name[j] = SRC[p + j]
        }
        s = sec_new(name[0..e - p], typ, flags)
        if (SC_N >= NSEC - 2) {
            fail("trop de sections")
        }
    }
    CUR = s
}

// .p2align n, .globl s, .type s, @function, .size s, expr, .zero n ...
fn directive(at: u64, end: u64) {
    var e: u64 = word_end(at, end)
    var n: u64 = e - at
    var p: u64 = skip(e, end)
    if (src_eq(at, n, ".text") == 1) {
        CUR = 1
    } else if (src_eq(at, n, ".data") == 1) {
        CUR = 2
    } else if (src_eq(at, n, ".bss") == 1) {
        CUR = 3
    } else if (src_eq(at, n, ".section") == 1) {
        section(p, end)
    } else if (src_eq(at, n, ".intel_syntax") == 1) {
        return
    } else if (src_eq(at, n, ".globl") == 1 || src_eq(at, n, ".global") == 1) {
        var s: u64 = sym_of(p, word_end(p, end) - p)
        SY_BIND[s] = B_GLOBAL
    } else if (src_eq(at, n, ".weak") == 1) {
        var w: u64 = sym_of(p, word_end(p, end) - p)
        SY_BIND[w] = B_WEAK
    } else if (src_eq(at, n, ".type") == 1) {
        var te: u64 = word_end(p, end)
        var t: u64 = sym_of(p, te - p)
        var q: u64 = skip(te, end)
        if (q < end && SRC[q] == ',') {
            q = skip(q + 1, end)
        }
        var qe: u64 = word_end(q, end)
        if (src_eq(q, qe - q, "@function") == 1) {
            SY_TYPE[t] = 2
        } else if (src_eq(q, qe - q, "@object") == 1) {
            SY_TYPE[t] = 1
        } else if (src_eq(q, qe - q, "@tls_object") == 1) {
            SY_TYPE[t] = 6
        } else if (src_eq(q, qe - q, "@notype") == 1) {
            SY_TYPE[t] = 0
        } else {
            fail(".type")
        }
    } else if (src_eq(at, n, ".size") == 1) {
        var se: u64 = word_end(p, end)
        var z: u64 = sym_of(p, se - p)
        var q2: u64 = skip(se, end)
        if (q2 >= end || SRC[q2] != ',') {
            fail(".size")
        }
        expr(q2 + 1, end)
        if (EX_DOT == 1 && EX_S2 == z && EX_S1 == NONE && EX_ADD == 0) {
            item(K_SIZE, z, 0, 0)
        } else if (EX_DOT == 0 && EX_S1 == NONE && EX_S2 == NONE) {
            SY_SIZE[z] = EX_ADD
        } else {
            fail(".size")
        }
    } else if (src_eq(at, n, ".p2align") == 1 || src_eq(at, n, ".balign") == 1 || src_eq(at, n, ".align") == 1) {
        var v: u64 = number(p, word_end(p, end))
        if (NUM_OK == 0 || word_end(p, end) != end) {
            fail(".p2align")
        }
        var a: u64 = v
        if (src_eq(at, n, ".p2align") == 1) {
            a = 1 << v
        }
        if (a > SC_ALIGN[CUR]) {
            SC_ALIGN[CUR] = a
        }
        item(K_ALIGN, a, SC_DATA[CUR], 0)       // après une donnée, gas commence par un 90
    } else if (src_eq(at, n, ".zero") == 1 || src_eq(at, n, ".skip") == 1 || src_eq(at, n, ".space") == 1) {
        var zn: u64 = number(p, word_end(p, end))
        if (NUM_OK == 0 || word_end(p, end) != end) {
            fail(".zero")
        }
        item(K_ZERO, zn, 0, zn)
        SC_DATA[CUR] = 1
    } else if (src_eq(at, n, ".byte") == 1) {
        data(p, end, 1)
    } else if (src_eq(at, n, ".short") == 1 || src_eq(at, n, ".word") == 1 || src_eq(at, n, ".value") == 1) {
        data(p, end, 2)
    } else if (src_eq(at, n, ".long") == 1 || src_eq(at, n, ".int") == 1) {
        data(p, end, 4)
    } else if (src_eq(at, n, ".quad") == 1) {
        data(p, end, 8)
    } else if (src_eq(at, n, ".double") == 1) {
        fdata(p, end, 8)
    } else if (src_eq(at, n, ".float") == 1) {
        fdata(p, end, 4)
    } else if (src_eq(at, n, ".asciz") == 1 || src_eq(at, n, ".string") == 1) {
        ascii(p, end, 1)
    } else if (src_eq(at, n, ".ascii") == 1) {
        ascii(p, end, 0)
    } else {
        fail("directive inconnue")
    }
}

fn label(at: u64, n: u64) {
    var s: u64 = sym_of(at, n)
    if (SY_SEC[s] != 0) {
        fail("symbole défini deux fois")
    }
    SY_SEC[s] = CUR
    item(K_LABEL, s, 0, 0)
}

fn read_all() {
    var p: u64 = 0
    while (p < SRC_N) {
        LINE += 1
        var e: u64 = p
        var inq: u64 = 0
        var cm: u64 = NONE
        while (e < SRC_N && SRC[e] != 10) {
            if (SRC[e] == '"') {
                inq = 1 - inq
            } else if (SRC[e] == 92 && inq == 1) {
                e += 1
            } else if (SRC[e] == '#' && inq == 0 && cm == NONE) {
                cm = e
            }
            e += 1
        }
        var end: u64 = e
        if (cm != NONE) {
            end = cm
        }
        var s: u64 = skip(p, end)
        while (end > s && (is_space(SRC[end - 1]) == 1 || SRC[end - 1] == 13)) {
            end -= 1
        }
        if (s < end) {
            var w: u64 = word_end(s, end)
            if (w < end && SRC[w] == ':' && w > s) {
                label(s, w - s)
                s = skip(w + 1, end)
            }
        }
        if (s < end) {
            if (SRC[s] == '.') {
                directive(s, end)
            } else {
                insn(s, end)
            }
        }
        p = e + 1
    }
}

// --- placement ---------------------------------------------------------------------------------

fn layout() {
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        SC_SIZE[s] = 0
    }
    for (var i: u64 = 0; i < IT_N; i += 1) {
        var sec: u64 = IT_SEC[i]
        var off: u64 = SC_SIZE[sec]
        IT_OFF[i] = off
        var k: u64 = IT_K[i]
        if (k == K_LABEL) {
            SY_VAL[IT_A[i]] = off
        } else if (k == K_ALIGN) {
            var a: u64 = IT_A[i]
            IT_SIZE[i] = (a - (off & (a - 1))) & (a - 1)
        } else if (k == K_SIZE) {
            SY_SIZE[IT_A[i]] = off - SY_VAL[IT_A[i]]
        }
        SC_SIZE[sec] = off + IT_SIZE[i]
    }
}

fn fits8(d: u64) -> u64 {
    if (d <= 127 || d >= 0xFFFFFFFFFFFFFF80) {
        return 1
    }
    return 0
}

fn relax() {
    for (var i: u64 = 0; i < IT_N; i += 1) {
        if (IT_K[i] == K_JUMP) {
            var t: u64 = IT_A[i]
            if (SY_SEC[t] == IT_SEC[i]) {
                IT_C[i] = 1
                IT_SIZE[i] = 2
            }
        }
    }
    var changed: u64 = 1
    while (changed == 1) {
        layout()
        changed = 0
        for (var j: u64 = 0; j < IT_N; j += 1) {
            if (IT_K[j] == K_JUMP && IT_C[j] == 1 && IT_SIZE[j] == 2) {
                var d: u64 = SY_VAL[IT_A[j]] - (IT_OFF[j] + 2)
                if (fits8(d) == 0) {
                    if (IT_B[j] == 16) {
                        IT_SIZE[j] = 5
                    } else {
                        IT_SIZE[j] = 6
                    }
                    changed = 1
                }
            }
        }
    }
}

// --- émission ----------------------------------------------------------------------------------


fn hexv(c: u8) -> u64 {
    if (c <= '9') {
        return (u64(c) - 48)
    }
    return (u64(c) - 97) + 10
}

fn nop(at: u64, n: u64) {
    var t: slice<u8> = "90 6690 0f1f00 0f1f4000 0f1f440000 660f1f440000 0f1f8000000000 0f1f840000000000 660f1f840000000000 662e0f1f840000000000 66662e0f1f840000000000 "
    var p: u64 = 0
    for (var k: u64 = 1; k < n; k += 1) {
        while (t[p] != ' ') {
            p += 1
        }
        p += 1
    }
    for (var j: u64 = 0; j < n; j += 1) {
        SD[at + j] = u8(hexv(t[p + 2 * j]) * 16 + hexv(t[p + 2 * j + 1]))
    }
}

fn fill_nops(at: u64, n: u64) {
    var p: u64 = at
    var r: u64 = n % 11
    if (r != 0) {
        nop(p, r)
        p += r
    }
    for (var k: u64 = 0; k < n / 11; k += 1) {
        nop(p, 11)
        p += 11
    }
}

fn put32(at: u64, v: u64) {
    for (var j: u64 = 0; j < 4; j += 1) {
        SD[at + j] = u8((v >> (8 * j)) & 255)
    }
}

fn reloc(sec: u64, off: u64, typ: u64, s: u64, add: u64) {
    if (RL_N >= NF) {
        fail("trop de réadressages")
    }
    var sym: u64 = s
    var a: u64 = add
    if (SY_BIND[s] == B_LOCAL && SY_SEC[s] != 0 && typ != R_TPOFF32) {
        sym = SECSYM | SY_SEC[s]
        a = add + SY_VAL[s]
        SC_SYMUSED[SY_SEC[s]] = 1
    } else {
        SY_USED[s] = 1
    }
    if (typ == R_TPOFF32) {
        NEED_GOT = 1
    }
    RL_SEC[RL_N] = sec
    RL_OFF[RL_N] = off
    RL_TYPE[RL_N] = typ
    RL_SYM[RL_N] = sym
    RL_ADD[RL_N] = a
    RL_N += 1
}

fn local_in(s: u64, sec: u64) -> u64 {
    if (SY_SEC[s] == sec && SY_BIND[s] == B_LOCAL) {
        return 1
    }
    return 0
}

fn emit() {
    var total: u64 = 0
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        SC_DOFF[s] = total
        if (SC_TYPE[s] != 8) {
            total += SC_SIZE[s]
        }
    }
    if (total > 134217728) {
        fail("sections trop grandes")
    }
    for (var i: u64 = 0; i < IT_N; i += 1) {
        var sec: u64 = IT_SEC[i]
        if (SC_TYPE[sec] == 8) {
            if (IT_K[i] == K_BYTES) {
                fail("des octets dans une section @nobits")
            }
            continue
        }
        var at: u64 = SC_DOFF[sec] + IT_OFF[i]
        var k: u64 = IT_K[i]
        if (k == K_BYTES) {
            for (var b: u64 = 0; b < IT_B[i]; b += 1) {
                SD[at + b] = POOL[IT_A[i] + b]
            }
        } else if (k == K_ZERO) {
            for (var z: u64 = 0; z < IT_A[i]; z += 1) {
                SD[at + z] = 0
            }
        } else if (k == K_ALIGN) {
            if ((SC_FLAGS[sec] & 4) != 0 && IT_B[i] == 1 && IT_SIZE[i] > 0) {
                SD[at] = 0x90
                fill_nops(at + 1, IT_SIZE[i] - 1)
            } else if ((SC_FLAGS[sec] & 4) != 0) {
                fill_nops(at, IT_SIZE[i])
            } else {
                for (var z2: u64 = 0; z2 < IT_SIZE[i]; z2 += 1) {
                    SD[at + z2] = 0
                }
            }
        } else if (k == K_JUMP) {
            var size: u64 = IT_SIZE[i]
            var cc: u64 = IT_B[i]
            var t: u64 = IT_A[i]
            if (size == 2) {
                if (cc == 16) {
                    SD[at] = 0xEB
                } else {
                    SD[at] = u8(0x70 + cc)
                }
                SD[at + 1] = u8((SY_VAL[t] - (IT_OFF[i] + 2)) & 255)
            } else {
                var f: u64 = at + 1
                if (cc == 16) {
                    SD[at] = 0xE9
                } else {
                    SD[at] = 0x0F
                    SD[at + 1] = u8(0x80 + cc)
                    f = at + 2
                }
                if (IT_C[i] == 1) {
                    put32(f, SY_VAL[t] - (IT_OFF[i] + size))
                } else {
                    put32(f, 0)
                    reloc(sec, f - SC_DOFF[sec], R_PLT32, t, 0 - 4)
                }
            }
        }
    }
    for (var x: u64 = 0; x < FX_N; x += 1) {
        var it: u64 = FX_ITEM[x]
        var sec2: u64 = IT_SEC[it]
        var off: u64 = IT_OFF[it] + FX_AT[x]
        var fat: u64 = SC_DOFF[sec2] + off
        var s1: u64 = FX_SYM[x]
        var kind: u64 = FX_KIND[x]
        var add: u64 = FX_ADD[x]
        if (kind == F_PC) {
            var ea: u64 = add - 4 - FX_TAIL[x]
            if (local_in(s1, sec2) == 1) {
                put32(fat, SY_VAL[s1] + ea - off)
            } else {
                reloc(sec2, off, R_PC32, s1, ea)
            }
        } else if (kind == F_CALL) {
            if (local_in(s1, sec2) == 1) {
                put32(fat, SY_VAL[s1] - 4 - off)
            } else {
                reloc(sec2, off, R_PLT32, s1, 0 - 4)
            }
        } else if (kind == F_ABS64) {
            reloc(sec2, off, R_64, s1, add)
        } else if (kind == F_ABS32) {
            reloc(sec2, off, R_32, s1, add)
        } else if (kind == F_ABS32S) {
            reloc(sec2, off, R_32S, s1, add)
        } else if (kind == F_TPOFF) {
            reloc(sec2, off, R_TPOFF32, s1, add)
        } else if (kind == F_DIFF) {
            var s2: u64 = FX_SYM2[x]
            if (SY_SEC[s1] == 0 || SY_SEC[s2] == 0) {
                LINE = 0
                fail("différence avec un symbole non défini")
            }
            if (SY_SEC[s1] == SY_SEC[s2]) {
                put32(fat, SY_VAL[s1] - SY_VAL[s2] + add)
            } else if (SY_SEC[s2] == sec2) {
                reloc(sec2, off, R_PC32, s1, add + off - SY_VAL[s2])
            } else {
                LINE = 0
                fail("différence entre sections")
            }
        }
    }
}

// --- l'objet ELF -------------------------------------------------------------------------------

fn ob(v: u64, n: u64) {
    for (var j: u64 = 0; j < n; j += 1) {
        OB[OB_N] = u8((v >> (8 * j)) & 255)
        OB_N += 1
    }
}

fn ob_at(at: u64, v: u64, n: u64) {
    for (var j: u64 = 0; j < n; j += 1) {
        OB[at + j] = u8((v >> (8 * j)) & 255)
    }
}

fn ob_align(a: u64) {
    while ((OB_N & (a - 1)) != 0) {
        OB[OB_N] = 0
        OB_N += 1
    }
}

fn ob_str(s: slice<u8>) {
    for (var j: u64 = 0; j < s.len; j += 1) {
        OB[OB_N] = s[j]
        OB_N += 1
    }
}

global SH_NAME: [u64; 128]
global SH_TYPE: [u64; 128]
global SH_FLAGS: [u64; 128]
global SH_OFF: [u64; 128]
global SH_SIZE: [u64; 128]
global SH_LINK: [u64; 128]
global SH_INFO: [u64; 128]
global SH_ALIGN: [u64; 128]
global SH_ENT: [u64; 128]
global SH_N: u64 = 0
global SHSTR: [u8; 4096]
global SHSTR_N: u64 = 0

fn shstr(s: slice<u8>) -> u64 {
    var at: u64 = SHSTR_N
    for (var j: u64 = 0; j < s.len; j += 1) {
        SHSTR[SHSTR_N] = s[j]
        SHSTR_N += 1
    }
    SHSTR[SHSTR_N] = 0
    SHSTR_N += 1
    return at
}

fn shdr(name: u64, typ: u64, flags: u64, align: u64, ent: u64) -> u64 {
    SH_N += 1
    var k: u64 = SH_N
    SH_NAME[k] = name
    SH_TYPE[k] = typ
    SH_FLAGS[k] = flags
    SH_OFF[k] = 0
    SH_SIZE[k] = 0
    SH_LINK[k] = 0
    SH_INFO[k] = 0
    SH_ALIGN[k] = align
    SH_ENT[k] = ent
    return k
}

global STR: [u8; 67108864]                     // .strtab
global STR_N: u64 = 0

fn str_sym(k: u64) -> u64 {
    var at: u64 = STR_N
    for (var j: u64 = 0; j < SY_LEN[k]; j += 1) {
        STR[STR_N] = sym_byte(k, j)
        STR_N += 1
    }
    STR[STR_N] = 0
    STR_N += 1
    return at
}

fn sym_entry(name: u64, info: u64, shndx: u64, value: u64, size: u64) {
    ob(name, 4)
    ob(info, 1)
    ob(0, 1)
    ob(shndx, 2)
    ob(value, 8)
    ob(size, 8)
}

fn write_elf(machine: u64) {
    // en-têtes de section : les sections, chacune suivie de sa .rela
    shstr("")
    var has_rela: [u64; NSEC]
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        has_rela[s] = 0
    }
    for (var r: u64 = 0; r < RL_N; r += 1) {
        has_rela[RL_SEC[r]] = 1
    }
    for (var s2: u64 = 1; s2 <= SC_N; s2 += 1) {
        var nm: [u8; 256]
        for (var j: u64 = 0; j < SC_NLEN[s2]; j += 1) {
            nm[j] = NB[SC_NAME[s2] + j]
        }
        var k: u64 = shdr(shstr(nm[0..SC_NLEN[s2]]), SC_TYPE[s2], SC_FLAGS[s2], SC_ALIGN[s2], 0)
        SC_ELF[s2] = k
        if (has_rela[s2] == 1) {
            var rn: [u8; 264]
            rn[0] = '.'
            rn[1] = 'r'
            rn[2] = 'e'
            rn[3] = 'l'
            rn[4] = 'a'
            for (var j2: u64 = 0; j2 < SC_NLEN[s2]; j2 += 1) {
                rn[5 + j2] = nm[j2]
            }
            SC_RELA[s2] = shdr(shstr(rn[0..5 + SC_NLEN[s2]]), 4, 64, 8, 24)
            SH_INFO[SC_RELA[s2]] = k
        }
    }
    var symtab: u64 = shdr(shstr(".symtab"), 2, 0, 8, 24)
    var strtab: u64 = shdr(shstr(".strtab"), 3, 0, 1, 0)
    var shstrtab: u64 = shdr(shstr(".shstrtab"), 3, 0, 1, 0)
    for (var s3: u64 = 1; s3 <= SC_N; s3 += 1) {
        if (SC_RELA[s3] != 0) {
            SH_LINK[SC_RELA[s3]] = symtab
        }
    }
    SH_LINK[symtab] = strtab

    // en-tête ELF (complété à la fin)
    OB_N = 64
    for (var s4: u64 = 1; s4 <= SC_N; s4 += 1) {
        var k2: u64 = SC_ELF[s4]
        ob_align(SC_ALIGN[s4])
        SH_OFF[k2] = OB_N
        SH_SIZE[k2] = SC_SIZE[s4]
        if (SC_TYPE[s4] != 8) {
            for (var b: u64 = 0; b < SC_SIZE[s4]; b += 1) {
                OB[OB_N] = SD[SC_DOFF[s4] + b]
                OB_N += 1
            }
        }
    }

    // la table des symboles : nul, sections, locaux nommés, puis globaux
    STR[0] = 0
    STR_N = 1
    ob_align(8)
    var st0: u64 = OB_N
    sym_entry(0, 0, 0, 0, 0)
    var nsym: u64 = 1
    for (var s5: u64 = 1; s5 <= SC_N; s5 += 1) {
        if (SC_SYMUSED[s5] == 1) {
            sym_entry(0, 3, SC_ELF[s5], 0, 0)
            SC_SYMUSED[s5] = nsym
            nsym += 1
        }
    }
    for (var y: u64 = 0; y < SY_N; y += 1) {
        if (SY_BIND[y] == B_LOCAL && SY_SEC[y] != 0 && sym_is_l(y) == 0) {
            var ty: u64 = SY_TYPE[y]
            if ((SC_FLAGS[SY_SEC[y]] & 1024) != 0) {
                ty = 6
            }
            sym_entry(str_sym(y), ty, SC_ELF[SY_SEC[y]], SY_VAL[y], SY_SIZE[y])
            SY_ELF[y] = nsym
            nsym += 1
        }
    }
    var first_global: u64 = nsym
    for (var g: u64 = 0; g < SY_N; g += 1) {
        var bind: u64 = SY_BIND[g]
        var keep: u64 = 0
        if (bind != B_LOCAL) {
            keep = 1
        } else if (SY_SEC[g] == 0 && SY_USED[g] == 1) {
            keep = 1
            bind = B_GLOBAL
        }
        if (keep == 1) {
            var ty2: u64 = SY_TYPE[g]
            var nd: u64 = 0
            if (SY_SEC[g] != 0) {
                nd = SC_ELF[SY_SEC[g]]
                if ((SC_FLAGS[SY_SEC[g]] & 1024) != 0) {
                    ty2 = 6
                }
            }
            var bb: u64 = 1
            if (bind == B_WEAK) {
                bb = 2
            }
            sym_entry(str_sym(g), (bb << 4) | ty2, nd, SY_VAL[g], SY_SIZE[g])
            SY_ELF[g] = nsym
            nsym += 1
        }
    }
    if (NEED_GOT == 1) {
        var gat: u64 = STR_N
        var got: slice<u8> = "_GLOBAL_OFFSET_TABLE_"
        for (var q: u64 = 0; q < got.len; q += 1) {
            STR[STR_N] = got[q]
            STR_N += 1
        }
        STR[STR_N] = 0
        STR_N += 1
        sym_entry(gat, 0x10, 0, 0, 0)
        nsym += 1
    }
    SH_OFF[symtab] = st0
    SH_SIZE[symtab] = OB_N - st0
    SH_INFO[symtab] = first_global

    // les réadressages, section par section
    for (var s6: u64 = 1; s6 <= SC_N; s6 += 1) {
        if (SC_RELA[s6] != 0) {
            ob_align(8)
            var r0: u64 = OB_N
            for (var r2: u64 = 0; r2 < RL_N; r2 += 1) {
                if (RL_SEC[r2] == s6) {
                    var sy: u64 = RL_SYM[r2]
                    var idx: u64 = 0
                    if ((sy & SECSYM) != 0) {
                        idx = SC_SYMUSED[sy & (SECSYM - 1)]
                    } else {
                        idx = SY_ELF[sy]
                    }
                    ob(RL_OFF[r2], 8)
                    ob((idx << 32) | RL_TYPE[r2], 8)
                    ob(RL_ADD[r2], 8)
                }
            }
            SH_OFF[SC_RELA[s6]] = r0
            SH_SIZE[SC_RELA[s6]] = OB_N - r0
        }
    }
    SH_OFF[strtab] = OB_N
    SH_SIZE[strtab] = STR_N
    for (var c: u64 = 0; c < STR_N; c += 1) {
        OB[OB_N] = STR[c]
        OB_N += 1
    }
    SH_OFF[shstrtab] = OB_N
    SH_SIZE[shstrtab] = SHSTR_N
    for (var c2: u64 = 0; c2 < SHSTR_N; c2 += 1) {
        OB[OB_N] = SHSTR[c2]
        OB_N += 1
    }
    ob_align(8)
    var shoff: u64 = OB_N
    for (var z: u64 = 0; z < 64; z += 1) {
        OB[OB_N] = 0
        OB_N += 1
    }
    for (var h: u64 = 1; h <= SH_N; h += 1) {
        ob(SH_NAME[h], 4)
        ob(SH_TYPE[h], 4)
        ob(SH_FLAGS[h], 8)
        ob(0, 8)
        ob(SH_OFF[h], 8)
        ob(SH_SIZE[h], 8)
        ob(SH_LINK[h], 4)
        ob(SH_INFO[h], 4)
        ob(SH_ALIGN[h], 8)
        ob(SH_ENT[h], 8)
    }
    OB[0] = 0x7F
    OB[1] = 'E'
    OB[2] = 'L'
    OB[3] = 'F'
    OB[4] = 2
    OB[5] = 1
    OB[6] = 1
    for (var e: u64 = 7; e < 16; e += 1) {
        OB[e] = 0
    }
    ob_at(16, 1, 2)
    ob_at(18, machine, 2)
    ob_at(20, 1, 4)
    ob_at(24, 0, 8)
    ob_at(32, 0, 8)
    ob_at(40, shoff, 8)
    ob_at(48, 0, 4)
    ob_at(52, 64, 2)
    ob_at(54, 0, 2)
    ob_at(56, 0, 2)
    ob_at(58, 64, 2)
    ob_at(60, SH_N + 1, 2)
    ob_at(62, shstrtab, 2)
}

fn arg_is(a: ptr<u8>, s: slice<u8>) -> u64 {
    for (var j: u64 = 0; j < s.len; j += 1) {
        if (a[j] != s[j]) {
            return 0
        }
    }
    if (a[s.len] != 0) {
        return 0
    }
    return 1
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var na: u64 = u64(argc)
    var input: u64 = 0
    var output: u64 = 0
    for (var k: u64 = 1; k < na; k += 1) {
        if (arg_is(argv[k], "-o") == 1 && k + 1 < na) {
            output = k + 1
            k += 1
        } else if (arg_is(argv[k], "--target") == 1 && k + 1 < na) {
            if (arg_is(argv[k + 1], "x86_64") == 0) {
                eprint("elfas : seule la cible x86_64 est écrite\n")
                return 3
            }
            k += 1
        } else {
            input = k
        }
    }
    if (input == 0 || output == 0) {
        eprint("elfas : FICHIER.s -o FICHIER.o\n")
        return 2
    }
    var in_fd: i64 = sys_openat(-100, argv[input], 0, 0)
    if (in_fd < 0) {
        eprint("elfas : lecture impossible\n")
        return 2
    }
    SRC_N = 0
    while (1) {
        var got: i64 = sys_read(i32(in_fd), &SRC[SRC_N], 268435456 - SRC_N)
        if (got < 0) {
            eprint("elfas : lecture impossible\n")
            return 2
        }
        if (got == 0) {
            break
        }
        SRC_N += u64(got)
        if (SRC_N >= 268435456) {
            eprint("elfas : fichier trop grand\n")
            return 3
        }
    }
    sys_close(i32(in_fd))
    sec_new(".text", 1, 2 | 4)
    sec_new(".data", 1, 2 | 1)
    sec_new(".bss", 8, 2 | 1)
    CUR = 1
    read_all()
    relax()
    emit()
    write_elf(62)
    var fd: i64 = sys_openat(-100, argv[output], 1 | 64 | 512, 420)
    if (fd < 0) {
        eprint("elfas : écriture impossible\n")
        return 2
    }
    var done: u64 = 0
    while (done < OB_N) {
        var w: i64 = sys_write(i32(fd), &OB[done], OB_N - done)
        if (w <= 0) {
            eprint("elfas : écriture impossible\n")
            return 2
        }
        done += u64(w)
    }
    sys_close(i32(fd))
    return 0
}
