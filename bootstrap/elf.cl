// bootstrap/elf.cl : l'assembleur de cpu-lang, écrit en cpu-lang (#257, épique #246) ; une
// bibliothèque (fin du fichier, #258), le programme elfas est bootstrap/elfas.cl.
//
//   cpu-lang build bootstrap/elfas.cl -o elfas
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
import std.asm.a64

const EL_NONE = 0xFFFFFFFFFFFFFFFF

// genres d'éléments
const K_BYTES = 1                              // octets (instruction, données) : A pool, B longueur
const K_JUMP = 2                               // saut vers une étiquette : A symbole, B condition (16 : jmp)
const K_ALIGN = 3                              // .p2align : A l'alignement (octets)
const K_LABEL = 4                              // A le symbole
const K_ZERO = 5                               // .zero : A octets
const K_SIZE = 6                               // .size s, .-s : A le symbole
const K_MAP = 7                                // aarch64 : un symbole $x (A = 2) ou $d (A = 1)
const K_LOC = 8                                // .loc, à l'instruction qui la suit : A l'indice dans LC_*
const K_CFI = 9                                // .cfi_* : A l'indice dans CF_*

// genres de réadressages à résoudre
const F_PC = 1                                 // [rip + s] : PC32 (local de la section : résolu)
const F_CALL = 2                               // call s : PLT32 (local de la section : résolu)
const F_ABS64 = 3                              // .quad s : R_X86_64_64
const F_ABS32S = 4                             // [r + s] : R_X86_64_32S
const F_TPOFF = 5                              // s@tpoff : R_X86_64_TPOFF32
const F_DIFF = 6                               // .long A - B
const F_ABS32 = 7                              // .long s : R_X86_64_32
const F_J26 = 10                               // aarch64 : b s
const F_C26 = 11                               // bl s
const F_B19 = 12                               // b.cond, cbz, cbnz
const F_B14 = 13                               // tbz, tbnz
const F_PG21 = 14                              // adrp
const F_ADDLO = 15                             // add :lo12:
const F_LDLO = 16                              // ldr / str [x, :lo12:s] : FX_TAIL la taille (log2)
const F_TPHI = 17                              // add :tprel_hi12:
const F_TPLO = 18                              // add :tprel_lo12_nc:
const F_SEC64 = 19                             // .debug_line : l'adresse sur 8 octets d'un point d'une section
const F_SECPC = 20                             // .eh_frame : PC32 vers un point d'une section
const F_SEC32 = 21                             // .debug_info : un décalage dans une section, sur 4 octets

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
// les tailles des tableaux globaux : des noms, pas des nombres (ir.cl, un module importé, #886)
const NSRC = 268435456
const NPOOLB = 67108864
const NNB = 65536
const NSD = 134217728
const NOB = 268435456
const NSH = 128
const NSHSTR = 4096
const NSTR = 67108864
const NCWD = 4096
const NPROD = 256

global SRC: [u8; NSRC]                   // le texte lu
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

global POOL: [u8; NPOOLB]
global POOL_N: u64 = 0

global FX_ITEM: [u64; NF]
global FX_AT: [u64; NF]
global FX_KIND: [u64; NF]
global FX_SYM: [u64; NF]
global FX_SYM2: [u64; NF]
global FX_ADD: [u64; NF]
global FX_TAIL: [u64; NF]
global FX_N: u64 = 0

global SY_AT: [u64; NS]                        // le nom : dans SRC, ou dans EL_NB si SY_NB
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
global SC_NAME: [u64; NSEC]                    // dans EL_NB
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

global EL_NB: [u8; NNB]                         // noms de sections, de symboles fabriqués
global NB_N: u64 = 0

global SD: [u8; NSD]                     // les octets des sections
global RL_SEC: [u64; NF]
global RL_OFF: [u64; NF]
global RL_TYPE: [u64; NF]
global RL_SYM: [u64; NF]                       // un symbole, ou SECSYM | section
global RL_ADD: [u64; NF]
global RL_N: u64 = 0
const SECSYM = 0x100000000

global NEED_GOT: u64 = 0
global OB: [u8; NOB]                     // l'objet
global OB_N: u64 = 0

global XS: [X64; 1]
global AS: [A64; 1]
global A64T: u64 = 0                            // 1 : la cible est aarch64
global SC_MAP: [u64; NSEC]                      // aarch64 : 0 rien, 1 données ($d), 2 instructions ($x)
const NM = 1048576
global MP_SEC: [u64; NM]                        // les symboles de correspondance retenus
global MP_OFF: [u64; NM]
global MP_K: [u64; NM]
global MP_N: u64 = 0

// débogage (#860) : les lignes (.file, .loc → .debug_line) et le déroulement (.cfi_* → .eh_frame)
const NL = 1048576
const NFL = 4096
global LC_FILE: [u64; NL]
global LC_LINE: [u64; NL]
global LC_COL: [u64; NL]
global LC_FLAGS: [u64; NL]                     // 1 : prologue_end
global LC_N: u64 = 0
global LC_CURCOL: u64 = 0
global LC_PEND: u64 = 0xFFFFFFFFFFFFFFFF      // la dernière .loc, pas encore attachée à une instruction
global FL_AT: [u64; NFL]                       // .file n "dir/nom" : le nom dans SRC, son répertoire
global FL_LEN: [u64; NFL]
global FL_DIR: [u64; NFL]
global FL_N: u64 = 0
global DR_AT: [u64; NFL]                       // les répertoires, dans l'ordre des .file
global DR_LEN: [u64; NFL]
global DR_N: u64 = 0
global CF_OP: [u64; NL]                        // CF_START, CF_END, ou l'opération DWARF
global CF_REG: [u64; NL]
global CF_VAL: [u64; NL]
global CF_SEC: [u64; NL]
global CF_POS: [u64; NL]
global CF_N: u64 = 0
global CF_IN: u64 = 0                          // 1 : entre .cfi_startproc et .cfi_endproc
global CF_CFA: u64 = 0                         // le décalage courant du CFA (.cfi_adjust_cfa_offset)
const CF_START = 0x100
const CF_END = 0x101
const NCI = 2048
global CI_FIRST: [u64; NCI]                    // les CIE écrits : leurs opérations, leur place
global CI_N: [u64; NCI]
global CI_AT: [u64; NCI]
global CI_K: u64 = 0

fn el_fail(what: slice<u8>) {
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

// sec_prefix(at, n, s) : 1 si le nom SRC[at..at + n] est s, ou s suivi d'un point (.data.rel.ro
// pour .data)
fn sec_prefix(at: u64, n: u64, s: slice<u8>) -> u64 {
    if (n < s.len || src_eq(at, s.len, s) == 0) {
        return 0
    }
    if (n == s.len || SRC[at + s.len] == '.') {
        return 1
    }
    return 0
}

fn nb_put(s: slice<u8>) -> u64 {
    var at: u64 = NB_N
    for (var j: u64 = 0; j < s.len; j += 1) {
        EL_NB[NB_N] = s[j]
        NB_N += 1
    }
    return at
}

fn sym_byte(k: u64, j: u64) -> u8 {
    if (SY_NB[k] == 1) {
        return EL_NB[SY_AT[k] + j]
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
        el_fail("trop de symboles")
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

global EL_ATT: u64 = 0                           // .att_syntax : une instruction y est refusée
global EL_KEEPL: u64 = 0                         // -L : les étiquettes .L restent dans la table

fn sym_is_l(k: u64) -> u64 {
    if (EL_KEEPL == 0 && SY_LEN[k] >= 2 && sym_byte(k, 0) == '.' && sym_byte(k, 1) == 'L') {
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

fn sec_is(s: u64, name: slice<u8>) -> u64 {
    if (SC_NLEN[s] != name.len) {
        return 0
    }
    for (var j: u64 = 0; j < name.len; j += 1) {
        if (EL_NB[SC_NAME[s] + j] != name[j]) {
            return 0
        }
    }
    return 1
}

fn sec_find(at: u64, n: u64) -> u64 {
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        if (SC_NLEN[s] == n) {
            var same: u64 = 1
            for (var j: u64 = 0; j < n; j += 1) {
                if (EL_NB[SC_NAME[s] + j] != SRC[at + j]) {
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
        el_fail("trop d'éléments")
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
        el_fail("trop de réadressages")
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

fn el_is_space(c: u8) -> u64 {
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
    while (p < end && el_is_space(SRC[p]) == 1) {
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
fn el_number(at: u64, end: u64) -> u64 {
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

// une expression : n | s | s + n | s - n | A - B | . - s ; dans EX_S1, EX_S2 (EL_NONE : absent), EX_ADD
global EX_S1: u64 = 0
global EX_S2: u64 = 0
global EX_ADD: u64 = 0
global EX_DOT: u64 = 0                          // 1 : A est « . »
global EX_TP: u64 = 0                           // 1 : s@tpoff

fn el_expr(at: u64, end: u64) {
    EX_S1 = EL_NONE
    EX_S2 = EL_NONE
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
                el_fail("expression")
            }
            p = skip(p + 1, end)
        } else if (SRC[p] == '-' && p + 1 < end && (SRC[p + 1] < '0' || SRC[p + 1] > '9')) {
            el_fail("expression")
        }
        first = 0
        var e: u64 = p
        if (SRC[e] == '-') {
            e += 1
        }
        e = word_end(e, end)
        if (e == p) {
            el_fail("expression")
        }
        var v: u64 = el_number(p, e)
        if (NUM_OK == 1) {
            if (sign == 1) {
                EX_ADD = EX_ADD - v
            } else {
                EX_ADD = EX_ADD + v
            }
        } else if (e == p + 1 && SRC[p] == '.') {
            if (sign == 1) {
                el_fail("expression")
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
                        el_fail("suffixe de symbole")
                    }
                }
            }
            var s: u64 = sym_of(p, ne - p)
            if (sign == 0 && EX_S1 == EL_NONE && EX_DOT == 0) {
                EX_S1 = s
            } else if (sign == 1 && EX_S2 == EL_NONE) {
                EX_S2 = s
            } else {
                el_fail("expression")
            }
        }
        p = skip(e, end)
    }
}

// --- instructions ------------------------------------------------------------------------------

global OP_SYM: u64 = 0                          // l'opérande est un symbole nu (sauts, appels)
global M_SYM: u64 = 0                           // le symbole du déplacement (mémoire), EL_NONE sinon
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
fn el_mem(at: u64, end: u64) {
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
                el_fail("opérande mémoire")
            }
            p = skip(p + 1, end)
        }
        first = 0
        var e: u64 = word_end(p, end)
        if (e == p) {
            el_fail("opérande mémoire")
        }
        if (e < end && SRC[e] == '*') {
            var r: u64 = reg_at(p, e - p)
            var se: u64 = word_end(e + 1, end)
            var sc: u64 = el_number(e + 1, se)
            if (r == XR_NONE || NUM_OK == 0 || sign == 1 || XS[0].index != XR_NONE) {
                el_fail("opérande mémoire")
            }
            XS[0].index = r
            XS[0].scale = sc
            p = skip(se, end)
        } else {
            var r2: u64 = reg_at(p, e - p)
            var v: u64 = el_number(p, e)
            if (r2 != XR_NONE) {
                if (sign == 1) {
                    el_fail("opérande mémoire")
                }
                if (XS[0].base == XR_NONE) {
                    XS[0].base = r2
                } else if (XS[0].index == XR_NONE) {
                    XS[0].index = r2
                    XS[0].scale = 1
                } else {
                    el_fail("opérande mémoire")
                }
            } else if (NUM_OK == 1) {
                if (sign == 1) {
                    XS[0].disp = XS[0].disp - v
                } else {
                    XS[0].disp = XS[0].disp + v
                }
            } else {
                if (sign == 1 || M_SYM != EL_NONE) {
                    el_fail("opérande mémoire")
                }
                var ne: u64 = e
                for (var q: u64 = p; q < e; q += 1) {
                    if (SRC[q] == '@') {
                        if (src_eq(q, e - q, "@tpoff") == 1) {
                            M_TP = 1
                            ne = q
                        } else {
                            el_fail("suffixe de symbole")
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
fn el_operand(j: u64, at: u64, end: u64) {
    var p: u64 = at
    var size: u64 = 0
    var e: u64 = word_end(p, end)
    var ps: u64 = ptr_size(p, e - p)
    if (ps != 0) {
        var p2: u64 = skip(e, end)
        var e2: u64 = word_end(p2, end)
        if (src_eq(p2, e2 - p2, "ptr") == 0) {
            el_fail("opérande")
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
            el_fail("opérande mémoire")
        }
        el_mem(p + 1, end - 1)
        x64_mem_op(&XS[0], j, size)
        return
    }
    if (size != 0) {
        el_fail("opérande")
    }
    var r: u64 = reg_at(p, end - p)
    if (r != XR_NONE) {
        x64_reg_op(&XS[0], j, r)
        return
    }
    var v: u64 = el_number(p, end)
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
    el_fail("opérande")
}

fn pool_put(b: u8) {
    POOL[POOL_N] = b
    POOL_N += 1
}

fn insn(at: u64, end: u64) {
    loc_flush()
    x64_clear(&XS[0])
    OP_SYM = EL_NONE
    M_SYM = EL_NONE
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
        el_fail("mnémonique inconnue")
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
        while (oe > q && el_is_space(SRC[oe - 1]) == 1) {
            oe -= 1
        }
        if (j >= 4) {
            el_fail("trop d'opérandes")
        }
        el_operand(j, q, oe)
        j += 1
        q = c
        if (q < end) {
            q = skip(q + 1, end)
        }
    }
    if (OP_SYM != EL_NONE) {
        if (j != 1) {
            el_fail("opérande")
        }
        SC_DATA[CUR] = 0
        if (XS[0].mn == XM_CALL) {
            var at0: u64 = POOL_N
            pool_put(0xE8)
            for (var z: u64 = 0; z < 4; z += 1) {
                pool_put(0)
            }
            var it: u64 = item(K_BYTES, at0, 5, 5)
            fixup(it, 1, F_CALL, OP_SYM, EL_NONE, 0, 0)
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
        el_fail("opérande")
    }
    if (M_SYM != EL_NONE) {
        XS[0].dsym = 1
    }
    var add: u64 = XS[0].disp
    if (M_SYM != EL_NONE) {
        XS[0].disp = 0
    }
    if (x64_encode(&XS[0]) != 0) {
        el_fail("forme d'instruction inconnue")
    }
    var at1: u64 = POOL_N
    for (var b: u64 = 0; b < XS[0].len; b += 1) {
        pool_put(XS[0].out[b])
    }
    var it2: u64 = item(K_BYTES, at1, XS[0].len, XS[0].len)
    SC_DATA[CUR] = 0
    if (M_SYM != EL_NONE) {
        if (XS[0].dat == XR_NONE) {
            el_fail("déplacement symbolique")
        }
        var kind: u64 = F_ABS32S
        if (M_TP == 1) {
            kind = F_TPOFF
        } else if (XS[0].base != XR_NONE && (XS[0].base & XR_RIP) != 0) {
            kind = F_PC
        }
        fixup(it2, XS[0].dat, kind, M_SYM, EL_NONE, add, XS[0].len - XS[0].dat - 4)
    }
}

// --- aarch64 -----------------------------------------------------------------------------------
//
// Les symboles de correspondance ($x avant des instructions, $d avant des données) suivent les
// règles de gas : un changement d'état les pose (une instruction, .zero, .p2align ; .byte, .word...
// seulement dans une section de code ou après un premier état), un alignement de code dont le
// bourrage n'est pas un multiple de 4 commence par des zéros ($d) puis des nop ($x) ; de deux
// symboles à la même adresse, le dernier reste ; un symbole à la fin de sa section disparaît.

fn map_to(state: u64) {
    if (SC_MAP[CUR] != state) {
        SC_MAP[CUR] = state
        item(K_MAP, state, 0, 0)
    }
}

// .byte, .word, .quad, .asciz, .double... : un $d dans le code, ou si la section a déjà un état
fn map_data() {
    if (A64T == 0 || SC_MAP[CUR] == 1) {
        return
    }
    if (SC_MAP[CUR] == 0 && (SC_FLAGS[CUR] & 4) == 0) {
        return
    }
    map_to(1)
}

global EL_A_SYM: u64 = 0                           // le symbole d'une étiquette ou d'un :lo12:...
global A_SPEC: u64 = 0                          // 0 nu, 1 :lo12:, 2 :tprel_hi12:, 3 :tprel_lo12_nc:

// :lo12:s, :tprel_hi12:s, :tprel_lo12_nc:s
fn a_spec(at: u64, end: u64) {
    var q: u64 = at + 1
    while (q < end && SRC[q] != ':') {
        q += 1
    }
    if (q >= end) {
        el_fail("opérande")
    }
    if (src_eq(at, q + 1 - at, ":lo12:") == 1) {
        A_SPEC = 1
    } else if (src_eq(at, q + 1 - at, ":tprel_hi12:") == 1) {
        A_SPEC = 2
    } else if (src_eq(at, q + 1 - at, ":tprel_lo12_nc:") == 1) {
        A_SPEC = 3
    } else {
        el_fail("réadressage inconnu")
    }
    var e: u64 = word_end(q + 1, end)
    if (e != end || e == q + 1) {
        el_fail("opérande")
    }
    EL_A_SYM = sym_of(q + 1, e - q - 1)
}

fn el_a_imm(at: u64, end: u64) -> u64 {
    var v: u64 = el_number(at, end)
    if (NUM_OK == 0) {
        el_fail("immédiat")
    }
    return v
}

// un décalage « lsl #n », une extension « sxtw », « sxtw #2 » : son genre (EL_NONE : ce n'en est pas un)
global SH_AMT: u64 = 0

fn a_shift(at: u64, end: u64) -> u64 {
    var e: u64 = word_end(at, end)
    var k: u64 = a64_shift(slice(&SRC[at], e - at))
    if (k == A_NONE) {
        return EL_NONE
    }
    var q: u64 = skip(e, end)
    SH_AMT = EL_NONE
    if (q < end) {
        if (SRC[q] != '#') {
            return EL_NONE
        }
        SH_AMT = el_a_imm(q + 1, end)
    }
    return k
}

// [x, #o], [x, x, lsl #3], [x, :lo12:s], [x, #o]! (l'opérande mémoire, sans les crochets)
fn el_a_mem(j: u64, at: u64, end: u64, pre: u64) {
    var a: ptr<A64> = &AS[0]
    a64_put(a, j, AK_MEM)
    var parts: [u64; 8]
    var np: u64 = 0
    var p: u64 = skip(at, end)
    while (p < end) {
        var c: u64 = p
        while (c < end && SRC[c] != ',') {
            c += 1
        }
        var oe: u64 = c
        while (oe > p && el_is_space(SRC[oe - 1]) == 1) {
            oe -= 1
        }
        if (np >= 3) {
            el_fail("opérande mémoire")
        }
        parts[2 * np] = p
        parts[2 * np + 1] = oe
        np += 1
        p = c
        if (p < end) {
            p = skip(p + 1, end)
        }
    }
    if (np == 0) {
        el_fail("opérande mémoire")
    }
    var base: u64 = a64_regno(slice(&SRC[parts[0]], parts[1] - parts[0]))
    if (base == A_NONE || a64_cls(base) != AC_X) {
        el_fail("base")
    }
    a[0].mbase = base
    if (pre == 1) {
        a[0].mode = 1
    }
    if (np >= 2) {
        var s: u64 = parts[2]
        var e: u64 = parts[3]
        if (SRC[s] == '#') {
            a[0].ofs = el_a_imm(s + 1, e)
        } else if (SRC[s] == ':') {
            a_spec(s, e)
            if (A_SPEC != 1) {
                el_fail("opérande mémoire")
            }
            a[0].lo12 = 1
        } else {
            var ix: u64 = a64_regno(slice(&SRC[s], e - s))
            if (ix == A_NONE || a64_cls(ix) > AC_W) {
                el_fail("index")
            }
            a[0].mindex = ix
        }
    }
    if (np == 3) {
        var k: u64 = a_shift(parts[4], parts[5])
        if (k == EL_NONE || a[0].mindex == A_NONE) {
            el_fail("opérande mémoire")
        }
        a[0].ext = k
        a[0].exta = SH_AMT
        if (SH_AMT == EL_NONE) {
            a[0].exta = A_NONE
        }
    }
}

fn a_operand(j: u64, at: u64, end: u64) {
    var a: ptr<A64> = &AS[0]
    var c: u8 = SRC[at]
    if (c == '[') {
        var e: u64 = end
        var pre: u64 = 0
        if (SRC[e - 1] == '!') {
            pre = 1
            e -= 1
        }
        if (SRC[e - 1] != ']') {
            el_fail("opérande mémoire")
        }
        el_a_mem(j, at + 1, e - 1, pre)
        return
    }
    if (c == '#') {
        var p0: u64 = skip(at + 1, end)
        var fl: u64 = 0
        var hex: u64 = 0
        for (var q0: u64 = p0; q0 < end; q0 += 1) {
            if (SRC[q0] == 'x' || SRC[q0] == 'X') {
                hex = 1
            } else if (SRC[q0] == '.' || SRC[q0] == 'e' || SRC[q0] == 'E') {
                fl = 1
            }
        }
        if (fl == 1 && hex == 0) {
            var (bits: u64, used: u64) = float_parse_bits(slice(&SRC[p0], end - p0))
            if (used != end - p0) {
                el_fail("immédiat flottant")
            }
            a64_put(a, j, AK_FIMM)
            a[0].imm[j] = bits
            return
        }
        a64_imm_op(a, j, el_a_imm(p0, end))
        return
    }
    if (c == '{') {
        if (SRC[end - 1] != '}') {
            el_fail("liste de registres")
        }
        var first: u64 = EL_NONE
        var count: u64 = 0
        var pl: u64 = skip(at + 1, end - 1)
        while (pl < end - 1) {
            var ce: u64 = pl
            while (ce < end - 1 && SRC[ce] != ',' && SRC[ce] != '-') {
                ce += 1
            }
            var re: u64 = ce
            while (re > pl && el_is_space(SRC[re - 1]) == 1) {
                re -= 1
            }
            var lr: u64 = a64_regno(slice(&SRC[pl], re - pl))
            if (lr == A_NONE || a64_cls(lr) != AC_V) {
                el_fail("liste de registres")
            }
            if (first == EL_NONE) {
                first = lr
                count = 1
            } else if (SRC[pl - 1] == '-' || (pl >= 2 && SRC[skip(pl - 1, pl) - 1] == '-')) {
                count = a64_num(lr) - a64_num(first) + 1
            } else {
                count += 1
            }
            pl = ce
            if (pl < end - 1) {
                pl = skip(pl + 1, end - 1)
            }
        }
        if (first == EL_NONE) {
            el_fail("liste de registres")
        }
        a64_put(a, j, AK_LIST)
        a[0].r[j] = first
        a[0].imm[j] = count
        return
    }
    if ((c >= '0' && c <= '9') || c == '-') {
        a64_imm_op(a, j, el_a_imm(at, end))
        return
    }
    if (c == ':') {
        a_spec(at, end)
        a64_imm_op(a, j, 0)
        return
    }
    var f0: u64 = a[0].form
    if ((j == 0 && (f0 == 'b' || f0 == 'j')) || (j == 1 && (f0 == 'p' || f0 == 'z')) || (j == 2 && f0 == 't')) {
        if (word_end(at, end) != end) {    // une étiquette, même nommée w6 ou h3
            el_fail("opérande")
        }
        EL_A_SYM = sym_of(at, end - at)
        a64_put(a, j, AK_SYM)
        a[0].imm[j] = 0
        return
    }
    var k: u64 = a_shift(at, end)
    if (k != EL_NONE) {
        a64_put(a, j, AK_SHIFT)
        a[0].shk[j] = k
        a[0].imm[j] = SH_AMT
        if (SH_AMT == EL_NONE) {
            a[0].imm[j] = 0
        }
        return
    }
    var r: u64 = a64_regno(slice(&SRC[at], end - at))
    if (r != A_NONE) {
        a64_reg_op(a, j, r)
        return
    }
    var f: u64 = a[0].form
    if (f == 'C' || f == 'Z' || f == 'I' || f == '7') {
        var cd: u64 = a64_cond(slice(&SRC[at], end - at))
        if (cd != A_NONE) {
            a64_put(a, j, AK_COND)
            a[0].imm[j] = cd
            return
        }
    }
    var nm: u64 = a64_name(slice(&SRC[at], end - at))
    if (nm != A_NONE) {
        a64_put(a, j, AK_NAME)
        a[0].imm[j] = nm
        return
    }
    var we: u64 = word_end(at, end)
    if (we != end) {
        el_fail("opérande")
    }
    if (EL_A_SYM != EL_NONE) {
        el_fail("deux symboles")
    }
    EL_A_SYM = sym_of(at, end - at)
    a64_put(a, j, AK_SYM)
    a[0].imm[j] = 0
}

fn a_insn(at: u64, end: u64) {
    loc_flush()
    var a: ptr<A64> = &AS[0]
    a64_clear(a)
    EL_A_SYM = EL_NONE
    A_SPEC = 0
    var e: u64 = word_end(at, end)
    if (a64_mnemonic(a, slice(&SRC[at], e - at)) != 0) {
        el_fail("mnémonique inconnue")
    }
    var q: u64 = skip(e, end)
    var j: u64 = 0
    while (q < end) {
        var c: u64 = q
        var depth: u64 = 0
        while (c < end && (SRC[c] != ',' || depth > 0)) {
            if (SRC[c] == '[' || SRC[c] == '{') {
                depth += 1
            } else if (SRC[c] == ']' || SRC[c] == '}') {
                depth -= 1
            }
            c += 1
        }
        var oe: u64 = c
        while (oe > q && el_is_space(SRC[oe - 1]) == 1) {
            oe -= 1
        }
        if (j >= 5) {
            el_fail("trop d'opérandes")
        }
        a_operand(j, q, oe)
        j += 1
        q = c
        if (q < end) {
            q = skip(q + 1, end)
        }
    }
    // des registres v, b, h, s, d, q : la table des vecteurs (add v0.4s, mov v0.16b, mov x0, v1.d[1])
    var fi: u64 = a[0].form
    if (fi != 'L' && fi != 'P' && fi != 'V' && fi != '8') {
        var vec: u64 = 0
        for (var o: u64 = 0; o < j; o += 1) {
            if ((a[0].k[o] == AK_REG && a64_cls(a[0].r[o]) >= AC_B) || a[0].k[o] == AK_LIST) {
                vec = 1
            }
        }
        if (vec == 1 && a64_vector(a, slice(&SRC[at], e - at)) != 0 && fi == 'M') {
            el_fail("mov")
        }
    }
    // [x], #o : l'adressage post-indexé
    if (j >= 2 && a[0].k[j - 1] == AK_IMM && a[0].k[j - 2] == AK_MEM && a[0].mode == 0 && a[0].ofs == 0 && a[0].mindex == A_NONE) {
        a[0].mode = 2
        a[0].ofs = a[0].imm[j - 1]
        a[0].k[j - 1] = AK_NONE
        a[0].n = j - 1
    }
    if (a64_encode(a) != 0) {
        el_fail("forme d'instruction inconnue")
    }
    map_to(2)
    if (SC_ALIGN[CUR] < 4) {
        SC_ALIGN[CUR] = 4
    }
    var at0: u64 = POOL_N
    for (var b: u64 = 0; b < 4; b += 1) {
        pool_put(u8((a[0].word >> (8 * b)) & 255))
    }
    var it: u64 = item(K_BYTES, at0, 4, 4)
    SC_DATA[CUR] = 0
    if (EL_A_SYM == EL_NONE) {
        return
    }
    var f: u64 = a[0].form
    var kind: u64 = 0
    var tail: u64 = 0
    if (A_SPEC == 0) {
        if (f == 'b' && a[0].base == 0x14000000) {
            kind = F_J26
        } else if (f == 'b') {
            kind = F_C26
        } else if (f == 'j' || f == 'z') {
            kind = F_B19
        } else if (f == 't') {
            kind = F_B14
        } else if (f == 'p' && a[0].base == 0x90000000) {
            kind = F_PG21
        } else {
            el_fail("opérande symbolique")
        }
    } else if (A_SPEC == 1 && a[0].lo12 == 1) {
        kind = F_LDLO
        tail = (a[0].word >> 30) & 3
        if ((a[0].word & 0x04800000) == 0x04800000) {
            tail = 4                           // ldr q, str q
        }
    } else if (A_SPEC == 1 && f == 'a') {
        kind = F_ADDLO
    } else if (A_SPEC == 2 && f == 'a') {
        kind = F_TPHI
    } else if (A_SPEC == 3 && f == 'a') {
        kind = F_TPLO
    } else {
        el_fail("opérande symbolique")
    }
    fixup(it, 0, kind, EL_A_SYM, EL_NONE, 0, tail)
}

// --- directives --------------------------------------------------------------------------------

// .byte .short .long .quad : la liste des valeurs, chacune sur n octets
fn data(at: u64, end: u64, n: u64) {
    map_data()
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
        while (ve > p && el_is_space(SRC[ve - 1]) == 1) {
            ve -= 1
        }
        el_expr(p, ve)
        if (EX_DOT == 1 || EX_TP == 1) {
            el_fail("donnée")
        }
        var v: u64 = EX_ADD
        if (EX_S1 != EL_NONE) {
            v = 0
            var kind: u64 = F_ABS64
            if (EX_S2 != EL_NONE) {
                kind = F_DIFF
                if (n != 4 && n != 8) {
                    el_fail("différence de symboles")
                }
            } else if (n == 4) {
                kind = F_ABS32
            } else if (n != 8) {
                el_fail("donnée symbolique")
            }
            fixup(IT_N, off, kind, EX_S1, EX_S2, EX_ADD, n)
        } else if (EX_S2 != EL_NONE) {
            el_fail("donnée")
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
        el_fail("donnée")
    }
    item(K_BYTES, start, off, off)
    SC_DATA[CUR] = 1
}

// .double, .float : chaque nombre, le plus proche (std.float), sur n octets
fn fdata(at: u64, end: u64, n: u64) {
    map_data()
    var start: u64 = POOL_N
    var p: u64 = skip(at, end)
    while (p < end) {
        var c: u64 = p
        while (c < end && SRC[c] != ',') {
            c += 1
        }
        var ve: u64 = c
        while (ve > p && el_is_space(SRC[ve - 1]) == 1) {
            ve -= 1
        }
        var bits: u64 = 0
        if (n == 8) {
            var (x: u64, used: u64) = float_parse_bits(slice(&SRC[p], ve - p))
            if (used != ve - p || used == 0) {
                el_fail(".double")
            }
            bits = x
        } else {
            var (y: u64, used2: u64) = float_parse_f32_bits(slice(&SRC[p], ve - p))
            if (used2 != ve - p || used2 == 0) {
                el_fail(".float")
            }
            var (zb: u64, used3: u64) = float_parse_bits(slice(&SRC[p], ve - p))
            var ze: u64 = (zb >> 52) & 2047
            if (ze >= 897 && ze < 1151 && (zb & 0x1FFFFFFF) == 0x10000000) {
                el_fail(".float : au milieu de deux f32, gas n'arrondit pas au pair")
            }
            bits = y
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
    map_data()
    var start: u64 = POOL_N
    var p: u64 = skip(at, end)
    if (p >= end || SRC[p] != '"') {
        el_fail("chaîne")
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
        el_fail("chaîne")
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
        // sans drapeaux écrits, ceux d'as, d'après le préfixe du nom : .data.rel.ro (les tables
        // de sauts) est allouée et écrivable, sinon elle ne serait pas chargée
        if (sec_prefix(p, e - p, ".rodata") == 1) {
            flags = 2
        } else if (sec_prefix(p, e - p, ".text") == 1) {
            flags = 2 | 4
        } else if (sec_prefix(p, e - p, ".data") == 1) {
            flags = 2 | 1
        } else if (sec_prefix(p, e - p, ".bss") == 1) {
            flags = 2 | 1
            typ = 8
        } else if (sec_prefix(p, e - p, ".tbss") == 1) {
            flags = 2 | 1 | 1024
            typ = 8
        } else if (sec_prefix(p, e - p, ".tdata") == 1) {
            flags = 2 | 1 | 1024
        }
        if (q < end && SRC[q] == ',') {
            q = skip(q + 1, end)
            if (q >= end || SRC[q] != '"') {
                el_fail(".section")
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
                    el_fail(".section : drapeau")
                }
                q += 1
            }
            q = skip(q + 1, end)
            if (q < end && SRC[q] == ',') {
                q = skip(q + 1, end)
                if (q < end && (SRC[q] == '%' || SRC[q] == '@')) {
                    q += 1
                }
                var te: u64 = word_end(q, end)
                if (src_eq(q, te - q, "nobits") == 1) {
                    typ = 8
                } else if (src_eq(q, te - q, "progbits") == 1) {
                    typ = 1
                } else {
                    el_fail(".section : type")
                }
            }
        }
        var name: [u8; 256]
        if (e - p > 255) {
            el_fail(".section")
        }
        for (var j: u64 = 0; j < e - p; j += 1) {
            name[j] = SRC[p + j]
        }
        s = sec_new(name[0..e - p], typ, flags)
        if (SC_N >= NSEC - 2) {
            el_fail("trop de sections")
        }
    }
    CUR = s
}

// --- débogage : .file, .loc, .cfi_* (#860) ---------------------------------------------------------

// une .loc vaut pour l'instruction qui la suit ; deux .loc de suite : la première vaut ici (comme gas)
fn loc_flush() {
    if (LC_PEND != EL_NONE) {
        item(K_LOC, LC_PEND, 0, 0)
        LC_PEND = EL_NONE
    }
}

// .file n "dir/nom" : le répertoire et le nom séparés au dernier « / », comme gas (DWARF 3) ; à la
// racine (« /x.cl »), le nom reste entier, dans le répertoire 0
fn dir_file(at: u64, end: u64) {
    var e: u64 = word_end(at, end)
    var n: u64 = el_number(at, e)
    if (NUM_OK == 0 || n == 0 || n >= NFL) {
        el_fail(".file : un numéro de fichier")
    }
    var q: u64 = skip(e, end)
    if (q >= end || end - q < 2 || SRC[q] != '"' || SRC[end - 1] != '"') {
        el_fail(".file")
    }
    var a: u64 = q + 1
    var z: u64 = end - 1
    var slash: u64 = EL_NONE
    for (var j: u64 = a; j < z; j += 1) {
        if (SRC[j] == 92 || SRC[j] == '"') {
            el_fail(".file : échappement")
        }
        if (SRC[j] == '/') {
            slash = j
        }
    }
    var dir: u64 = 0
    var name: u64 = a
    if (slash == a) {                          // « /x.cl » : le nom entier, sans répertoire (gas)
        slash = EL_NONE
    }
    if (slash != EL_NONE) {
        name = slash + 1
        for (var d: u64 = 1; d <= DR_N; d += 1) {
            if (DR_LEN[d] == slash - a) {
                var same: u64 = 1
                for (var k: u64 = 0; k < slash - a; k += 1) {
                    if (SRC[DR_AT[d] + k] != SRC[a + k]) {
                        same = 0
                    }
                }
                if (same == 1) {
                    dir = d
                }
            }
        }
        if (dir == 0) {
            if (DR_N + 1 >= NFL) {
                el_fail(".file : trop de répertoires")
            }
            DR_N += 1
            DR_AT[DR_N] = a
            DR_LEN[DR_N] = slash - a
            dir = DR_N
        }
    }
    FL_AT[n] = name
    FL_LEN[n] = z - name
    FL_DIR[n] = dir
    if (n > FL_N) {
        FL_N = n
    }
}

// .loc fichier ligne [colonne] [prologue_end]
fn dir_loc(at: u64, end: u64) {
    var fnum: u64 = 0
    var lnum: u64 = 0
    var cnum: u64 = 0
    var k: u64 = 0
    var p: u64 = at
    while (p < end && k < 3 && SRC[p] >= '0' && SRC[p] <= '9') {
        var e: u64 = word_end(p, end)
        var v: u64 = el_number(p, e)
        if (NUM_OK == 0) {
            el_fail(".loc")
        }
        if (k == 0) {
            fnum = v
        } else if (k == 1) {
            lnum = v
        } else {
            cnum = v
        }
        k += 1
        p = skip(e, end)
    }
    var flags: u64 = 0
    while (p < end) {
        var e2: u64 = word_end(p, end)
        if (src_eq(p, e2 - p, "prologue_end") == 1) {
            flags = flags | 1
        } else {
            el_fail(".loc : option")
        }
        p = skip(e2, end)
    }
    if (k < 2 || fnum == 0 || fnum > FL_N || FL_LEN[fnum] == 0) {
        el_fail(".loc : fichier")
    }
    if (LC_N >= NL) {
        el_fail("trop de .loc")
    }
    loc_flush()
    LC_FILE[LC_N] = fnum
    LC_LINE[LC_N] = lnum
    if (k == 3) {
        LC_CURCOL = cnum                       // la colonne reste celle de la dernière .loc qui en donne une
    }
    LC_COL[LC_N] = LC_CURCOL
    LC_FLAGS[LC_N] = flags
    LC_PEND = LC_N
    LC_N += 1
}

// un registre de .cfi_* : son numéro DWARF
fn cfi_reg(at: u64, end: u64) -> u64 {
    var p: u64 = skip(at, end)
    var e: u64 = word_end(p, end)
    if (skip(e, end) != end) {
        el_fail(".cfi : registre")
    }
    var v: u64 = el_number(p, e)
    if (NUM_OK == 1) {
        return v
    }
    if (A64T == 1) {
        if (src_eq(p, e - p, "sp") == 1) {
            return 31
        } else if (src_eq(p, e - p, "fp") == 1) {
            return 29
        } else if (src_eq(p, e - p, "lr") == 1) {
            return 30
        }
        var n: u64 = el_number(p + 1, e)
        if (NUM_OK == 1 && SRC[p] == 'x' && n <= 30) {
            return n
        }
        if (NUM_OK == 1 && (SRC[p] == 'v' || SRC[p] == 'd' || SRC[p] == 'q') && n <= 31) {
            return 64 + n
        }
        el_fail(".cfi : registre")
    }
    var t: slice<u8> = "rax rdx rcx rbx rsi rdi rbp rsp r8 r9 r10 r11 r12 r13 r14 r15 rip "
    var id: u64 = 0
    var w: u64 = 0
    while (w < t.len) {
        var we: u64 = w
        while (t[we] != ' ') {
            we += 1
        }
        if (we - w == e - p) {
            var same: u64 = 1
            for (var j: u64 = 0; j < e - p; j += 1) {
                if (t[w + j] != SRC[p + j]) {
                    same = 0
                }
            }
            if (same == 1) {
                return id
            }
        }
        id += 1
        w = we + 1
    }
    if (e - p >= 4 && src_eq(p, 3, "xmm") == 1) {
        var x: u64 = el_number(p + 3, e)
        if (NUM_OK == 1 && x < 16) {
            return 17 + x
        }
    }
    el_fail(".cfi : registre")
    return 0
}

// .cfi_* : une opération à sa place ; .cfi_adjust_cfa_offset devient le décalage qu'il donne
fn dir_cfi(at: u64, n: u64, p: u64, end: u64) {
    var op: u64 = EL_NONE
    var reg: u64 = 0
    var val: u64 = 0
    var comma: u64 = p
    while (comma < end && SRC[comma] != ',') {
        comma += 1
    }
    if (src_eq(at, n, ".cfi_startproc") == 1 && p == end) {
        if (CF_IN == 1) {
            el_fail(".cfi_startproc dans une procédure")
        }
        CF_IN = 1
        CF_CFA = 8
        if (A64T == 1) {
            CF_CFA = 0
        }
        op = CF_START
    } else if (CF_IN == 0) {
        el_fail(".cfi hors de .cfi_startproc")
    } else if (src_eq(at, n, ".cfi_endproc") == 1 && p == end) {
        CF_IN = 0
        op = CF_END
    } else if (src_eq(at, n, ".cfi_def_cfa_offset") == 1 || src_eq(at, n, ".cfi_adjust_cfa_offset") == 1) {
        val = el_number(p, end)
        if (NUM_OK == 0) {
            el_fail(".cfi : décalage")
        }
        if (src_eq(at, n, ".cfi_adjust_cfa_offset") == 1) {
            val = CF_CFA + val
        }
        CF_CFA = val
        op = 0x0E
    } else if (src_eq(at, n, ".cfi_offset") == 1 || src_eq(at, n, ".cfi_def_cfa") == 1) {
        if (comma >= end) {
            el_fail(".cfi : registre, décalage")
        }
        reg = cfi_reg(p, comma)
        val = el_number(skip(comma + 1, end), end)
        if (NUM_OK == 0) {
            el_fail(".cfi : décalage")
        }
        op = 0x80
        if (src_eq(at, n, ".cfi_def_cfa") == 1) {
            CF_CFA = val
            op = 0x0C
        }
    } else if (src_eq(at, n, ".cfi_restore") == 1) {
        reg = cfi_reg(p, end)
        op = 0xC0
    } else if (src_eq(at, n, ".cfi_def_cfa_register") == 1) {
        reg = cfi_reg(p, end)
        op = 0x0D
    } else if (src_eq(at, n, ".cfi_undefined") == 1) {
        reg = cfi_reg(p, end)
        op = 0x07
    } else {
        el_fail("directive .cfi inconnue")
    }
    if (op == 0x0C && (val >> 63) != 0) {
        el_fail(".cfi_def_cfa : décalage négatif")
    }
    if (CF_N + 2 >= NL) {
        el_fail("trop de .cfi")
    }
    CF_OP[CF_N] = op
    CF_REG[CF_N] = reg
    CF_VAL[CF_N] = val
    item(K_CFI, CF_N, 0, 0)
    CF_N += 1
}

// .uleb128, .sleb128 : des constantes
fn leb(at: u64, end: u64, sgn: u64) {
    map_data()
    var start: u64 = POOL_N
    var p: u64 = skip(at, end)
    while (p < end) {
        var c: u64 = p
        while (c < end && SRC[c] != ',') {
            c += 1
        }
        var ve: u64 = c
        while (ve > p && el_is_space(SRC[ve - 1]) == 1) {
            ve -= 1
        }
        var v: u64 = el_number(p, ve)
        if (NUM_OK == 0) {
            el_fail(".uleb128 : une constante")
        }
        if (sgn == 1) {
            pool_sleb(v)
        } else {
            pool_uleb(v)
        }
        p = c
        if (p < end) {
            p = skip(p + 1, end)
        }
    }
    item(K_BYTES, start, POOL_N - start, POOL_N - start)
    SC_DATA[CUR] = 1
}

fn pool_n(v: u64, n: u64) {
    for (var j: u64 = 0; j < n; j += 1) {
        pool_put(u8((v >> (8 * j)) & 255))
    }
}

fn pool_at(at: u64, v: u64, n: u64) {
    for (var j: u64 = 0; j < n; j += 1) {
        POOL[at + j] = u8((v >> (8 * j)) & 255)
    }
}

fn pool_uleb(v: u64) {
    var x: u64 = v
    while (1) {
        var b: u64 = x & 127
        x = x >> 7
        if (x == 0) {
            pool_put(u8(b))
            return
        }
        pool_put(u8(b | 128))
    }
}

fn pool_sleb(v: u64) {
    var x: u64 = v
    while (1) {
        var b: u64 = x & 127
        var neg: u64 = x >> 63
        x = x >> 7
        if (neg == 1) {
            x = x | 0xFE00000000000000
        }
        if ((x == 0 && (b & 64) == 0) || (x == EL_NONE && (b & 64) != 0)) {
            pool_put(u8(b))
            return
        }
        pool_put(u8(b | 128))
    }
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
        EL_ATT = 0
    } else if (src_eq(at, n, ".att_syntax") == 1 && A64T == 0) {
        EL_ATT = 1                               // des données seulement (benchrun : .quad f)
    } else if (src_eq(at, n, ".arch_extension") == 1 || src_eq(at, n, ".arch") == 1) {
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
        if (q < end && SRC[q] == '%') {
            q += 1
        } else if (q < end && SRC[q] == '@') {
            q += 1
        }
        var qe: u64 = word_end(q, end)
        if (src_eq(q, qe - q, "function") == 1) {
            SY_TYPE[t] = 2
        } else if (src_eq(q, qe - q, "object") == 1) {
            SY_TYPE[t] = 1
        } else if (src_eq(q, qe - q, "tls_object") == 1) {
            SY_TYPE[t] = 6
        } else if (src_eq(q, qe - q, "notype") == 1) {
            SY_TYPE[t] = 0
        } else {
            el_fail(".type")
        }
    } else if (src_eq(at, n, ".size") == 1) {
        var se: u64 = word_end(p, end)
        var z: u64 = sym_of(p, se - p)
        var q2: u64 = skip(se, end)
        if (q2 >= end || SRC[q2] != ',') {
            el_fail(".size")
        }
        el_expr(q2 + 1, end)
        if (EX_DOT == 1 && EX_S2 == z && EX_S1 == EL_NONE && EX_ADD == 0) {
            item(K_SIZE, z, 0, 0)
        } else if (EX_DOT == 0 && EX_S1 == EL_NONE && EX_S2 == EL_NONE) {
            SY_SIZE[z] = EX_ADD
        } else {
            el_fail(".size")
        }
    } else if (src_eq(at, n, ".p2align") == 1 || src_eq(at, n, ".balign") == 1 || src_eq(at, n, ".align") == 1) {
        var v: u64 = el_number(p, word_end(p, end))
        if (NUM_OK == 0 || word_end(p, end) != end) {
            el_fail(".p2align")
        }
        var a: u64 = v
        if (src_eq(at, n, ".p2align") == 1) {
            a = 1 << v
        }
        if (a > SC_ALIGN[CUR]) {
            SC_ALIGN[CUR] = a
        }
        if (A64T == 1 && a > 1) {
            if ((SC_FLAGS[CUR] & 4) != 0) {
                map_to(2)
            } else {
                map_to(1)
            }
        }
        item(K_ALIGN, a, SC_DATA[CUR], 0)       // après une donnée, gas commence par un 90
    } else if (src_eq(at, n, ".zero") == 1 || src_eq(at, n, ".skip") == 1 || src_eq(at, n, ".space") == 1) {
        var zn: u64 = el_number(p, word_end(p, end))
        if (NUM_OK == 0 || word_end(p, end) != end) {
            el_fail(".zero")
        }
        if (A64T == 1) {
            map_to(1)
        }
        item(K_ZERO, zn, 0, zn)
        SC_DATA[CUR] = 1
    } else if (src_eq(at, n, ".file") == 1) {
        dir_file(p, end)
    } else if (src_eq(at, n, ".loc") == 1) {
        dir_loc(p, end)
    } else if (n > 5 && src_eq(at, 5, ".cfi_") == 1) {
        dir_cfi(at, n, p, end)
    } else if (src_eq(at, n, ".uleb128") == 1) {
        leb(p, end, 0)
    } else if (src_eq(at, n, ".sleb128") == 1) {
        leb(p, end, 1)
    } else if (src_eq(at, n, ".byte") == 1) {
        data(p, end, 1)
    } else if (src_eq(at, n, ".word") == 1 && A64T == 1) {
        data(p, end, 4)
    } else if (src_eq(at, n, ".xword") == 1 || src_eq(at, n, ".dword") == 1) {
        data(p, end, 8)
    } else if (src_eq(at, n, ".short") == 1 || src_eq(at, n, ".word") == 1 || src_eq(at, n, ".value") == 1 || src_eq(at, n, ".hword") == 1) {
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
        el_fail("directive inconnue")
    }
}

fn label(at: u64, n: u64) {
    var s: u64 = sym_of(at, n)
    if (SY_SEC[s] != 0) {
        el_fail("symbole défini deux fois")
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
        var cm: u64 = EL_NONE
        while (e < SRC_N && SRC[e] != 10) {
            if (SRC[e] == '"') {
                inq = 1 - inq
            } else if (SRC[e] == 92 && inq == 1) {
                e += 1
            } else if (inq == 0 && cm == EL_NONE && A64T == 0 && SRC[e] == '#') {
                cm = e
            } else if (inq == 0 && cm == EL_NONE && A64T == 1 && SRC[e] == '/' && e + 1 < SRC_N && SRC[e + 1] == '/') {
                cm = e
            }
            e += 1
        }
        var end: u64 = e
        if (cm != EL_NONE) {
            end = cm
        }
        var s: u64 = skip(p, end)
        while (end > s && (el_is_space(SRC[end - 1]) == 1 || SRC[end - 1] == 13)) {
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
            } else if (A64T == 1) {
                a_insn(s, end)
            } else if (EL_ATT == 1) {
                el_fail("syntaxe AT&T : seulement des données")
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

fn get32(at: u64) -> u64 {
    var v: u64 = 0
    for (var j: u64 = 0; j < 4; j += 1) {
        v = v | (u64(SD[at + j]) << (8 * j))
    }
    return v
}

// aarch64 : le champ d'un saut vers un local de la section (bits de d >> 2 à la place shift)
fn a_patch(at: u64, d: u64, bits: u64, shift: u64) {
    put32(at, get32(at) | (((d >> 2) & ((1 << bits) - 1)) << shift))
}

fn reloc(sec: u64, off: u64, typ: u64, s: u64, add: u64) {
    if (RL_N >= NF) {
        el_fail("trop de réadressages")
    }
    var sym: u64 = s
    var a: u64 = add
    var keep: u64 = 0                          // 1 : le symbole lui-même, pas celui de sa section
    if ((A64T == 0 && typ == R_TPOFF32) || (A64T == 1 && (typ == 549 || typ == 551))) {
        keep = 1
    }
    if (A64T == 1 && SY_TYPE[s] == 2) {
        keep = 1                               // aarch64 : une fonction garde son symbole, comme gas
    }
    if (SY_BIND[s] == B_LOCAL && SY_SEC[s] != 0 && keep == 0) {
        sym = SECSYM | SY_SEC[s]
        a = add + SY_VAL[s]
        SC_SYMUSED[SY_SEC[s]] = 1
    } else {
        SY_USED[s] = 1
    }
    if (A64T == 0 && typ == R_TPOFF32) {
        NEED_GOT = 1
    }
    RL_SEC[RL_N] = sec
    RL_OFF[RL_N] = off
    RL_TYPE[RL_N] = typ
    RL_SYM[RL_N] = sym
    RL_ADD[RL_N] = a
    RL_N += 1
}

// un réadressage vers le symbole de la section target
fn reloc_sec(sec: u64, off: u64, typ: u64, target: u64, add: u64) {
    if (RL_N >= NF) {
        el_fail("trop de réadressages")
    }
    SC_SYMUSED[target] = 1
    RL_SEC[RL_N] = sec
    RL_OFF[RL_N] = off
    RL_TYPE[RL_N] = typ
    RL_SYM[RL_N] = SECSYM | target
    RL_ADD[RL_N] = add
    RL_N += 1
}

fn local_in(s: u64, sec: u64) -> u64 {
    if (SY_SEC[s] == sec && SY_BIND[s] == B_LOCAL) {
        return 1
    }
    return 0
}

// --- débogage : .debug_line et .eh_frame, une fois les adresses connues (#860) -------------------

// une ligne de la table : l'avance de ligne dl et d'adresse da (en instructions), comme
// emit_inc_line_addr de gas (base -5, portée 14, premier code spécial 13)
fn line_inc(dln: u64, dad: u64) {
    var line_delta: u64 = dln
    var da: u64 = dad
    var tmp: u64 = dln + 5
    var copy: u64 = 0
    if (tmp >= 14) {
        pool_put(3)                            // DW_LNS_advance_line
        pool_sleb(dln)
        line_delta = 0
        tmp = 5
        copy = 1
    }
    if (line_delta == 0 && da == 0) {
        pool_put(1)                            // DW_LNS_copy
        return
    }
    tmp += 13
    if (da < 256 + 17) {
        if (tmp + da * 14 <= 255) {
            pool_put(u8(tmp + da * 14))
            return
        }
        if (tmp + (da - 17) * 14 <= 255) {
            pool_put(8)                        // DW_LNS_const_add_pc
            pool_put(u8(tmp + (da - 17) * 14))
            return
        }
    }
    pool_put(2)                                // DW_LNS_advance_pc
    pool_uleb(da)
    if (copy == 1) {
        pool_put(1)
    } else {
        pool_put(u8(tmp))
    }
}

fn el_line_end(da: u64) {
    if (da == 17) {
        pool_put(8)
    } else if (da != 0) {
        pool_put(2)
        pool_uleb(da)
    }
    pool_put(0)                                // DW_LNE_end_sequence
    pool_put(1)
    pool_put(1)
}

global LS_DONE: [u64; NSEC]

// la séquence d'une section, de sa première ligne (l'élément first) à sa fin
fn line_seq(first: u64, start: u64) {
    var sec: u64 = IT_SEC[first]
    var mil: u64 = 1
    if (A64T == 1) {
        mil = 4
    }
    LQ_LINE = 1
    LQ_FILE = 1
    LQ_COL = 0
    LQ_LAST = EL_NONE
    for (var r: u64 = first; r < IT_N; r += 1) {
        if (IT_K[r] == K_LOC && IT_SEC[r] == sec) {
            line_row(r, start, mil)
        }
    }
    var tail: u64 = SC_SIZE[sec] - LQ_LAST
    el_line_end(tail / mil)
}

global LQ_LINE: u64 = 0
global LQ_FILE: u64 = 0
global LQ_COL: u64 = 0
global LQ_LAST: u64 = 0

fn line_row(r: u64, start: u64, mil: u64) {
    var l: u64 = IT_A[r]
    if (LC_FILE[l] != LQ_FILE) {
        pool_put(4)                            // DW_LNS_set_file
        pool_uleb(LC_FILE[l])
        LQ_FILE = LC_FILE[l]
    }
    if (LC_COL[l] != LQ_COL) {
        pool_put(5)                            // DW_LNS_set_column
        pool_uleb(LC_COL[l])
        LQ_COL = LC_COL[l]
    }
    if ((LC_FLAGS[l] & 1) != 0) {
        pool_put(10)                           // DW_LNS_set_prologue_end
    }
    var dln: u64 = LC_LINE[l] - LQ_LINE
    if (LQ_LAST == EL_NONE) {
        pool_put(0)                            // DW_LNE_set_address
        pool_put(9)
        pool_put(2)
        fixup(IT_N, POOL_N - start, F_SEC64, IT_SEC[r], 0, IT_OFF[r], 0)
        pool_n(0, 8)
        line_inc(dln, 0)
    } else {
        var gap: u64 = IT_OFF[r] - LQ_LAST
        if (gap % mil != 0) {
            el_fail(".loc : une instruction mal alignée")
        }
        line_inc(dln, gap / mil)
    }
    LQ_LINE = LC_LINE[l]
    LQ_LAST = IT_OFF[r]
}

fn gen_lines() {
    if (LC_N == 0) {
        return
    }
    LINE = 0
    var mil: u64 = 1
    if (A64T == 1) {
        mil = 4
    }
    var dls: u64 = 0
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        if (sec_is(s, ".debug_line") == 1) {
            dls = s                             // déjà ouverte (l'étiquette .Ldbg_line de dwarf.py)
        }
    }
    if (dls == 0) {
        dls = sec_new(".debug_line", 1, 0)
    }
    CUR = dls
    var start: u64 = POOL_N
    pool_n(0, 4)
    pool_n(3, 2)                               // DWARF 3, comme gas sans -gdwarf-5
    pool_n(0, 4)
    pool_put(u8(mil))
    pool_put(1)
    pool_put(0xFB)
    pool_put(14)
    pool_put(13)
    var lens: slice<u8> = "011110001001"
    for (var j: u64 = 0; j < lens.len; j += 1) {
        pool_put(lens[j] - 48)
    }
    for (var d: u64 = 1; d <= DR_N; d += 1) {
        for (var k: u64 = 0; k < DR_LEN[d]; k += 1) {
            pool_put(SRC[DR_AT[d] + k])
        }
        pool_put(0)
    }
    pool_put(0)
    for (var f: u64 = 1; f <= FL_N; f += 1) {
        if (FL_LEN[f] == 0) {
            el_fail(".file : un numéro manque")
        }
        for (var k2: u64 = 0; k2 < FL_LEN[f]; k2 += 1) {
            pool_put(SRC[FL_AT[f] + k2])
        }
        pool_put(0)
        pool_uleb(FL_DIR[f])
        pool_put(0)
        pool_put(0)
    }
    pool_put(0)
    pool_at(start + 6, POOL_N - (start + 10), 4)
    // une séquence par section, dans l'ordre de leur première ligne
    for (var z: u64 = 0; z < NSEC; z += 1) {
        LS_DONE[z] = 0
    }
    for (var i: u64 = 0; i < IT_N; i += 1) {
        if (IT_K[i] == K_LOC && LS_DONE[IT_SEC[i]] == 0) {
            LS_DONE[IT_SEC[i]] = 1
            line_seq(i, start)
        }
    }
    pool_at(start, POOL_N - start - 4, 4)
    item(K_BYTES, start, POOL_N - start, POOL_N - start)
}

// sans .debug_info dans le source (aarch64 : aarch64.py n'écrit que les lignes), gas en fait une
// unité (DWARF 3) : .debug_info (l'unité, puis un DW_TAG_subprogram par fonction de taille non
// nulle, dans l'ordre où gas crée ses symboles), .debug_abbrev, .debug_aranges, .debug_str. Le
// producteur est « cpu-lang elfas », ou celui de --producer (« GNU AS 2.46 » : les octets de gas)
global CWD: [u8; NCWD]
global PROD: [u8; NPROD]                         // --producer ; vide : le nôtre
global PROD_N: u64 = 0
global GI_FN: u64 = 0                          // le nombre de fonctions décrites

fn sec_off32(off: u64, target: u64, add: u64) {
    fixup(IT_N, off, F_SEC32, target, 0, add, 0)
}

fn uleb_len(v: u64) -> u64 {
    var n: u64 = 1
    var x: u64 = v >> 7
    while (x != 0) {
        n += 1
        x = x >> 7
    }
    return n
}

fn gi_described(k: u64) -> u64 {
    if (SY_TYPE[k] == 2 && SY_SEC[k] != 0 && SY_SIZE[k] != 0) {
        return 1
    }
    return 0
}

// .debug_str : le nom (le .file 1, répertoire compris), le répertoire courant, le producteur, puis
// le nom de chaque fonction ; rend où commence le premier nom de fonction
fn gi_strings(st: u64) -> u64 {
    var d1: u64 = FL_DIR[1]
    if (d1 != 0) {
        for (var k: u64 = 0; k < DR_LEN[d1]; k += 1) {
            pool_put(SRC[DR_AT[d1] + k])
        }
        pool_put('/')
    }
    for (var k2: u64 = 0; k2 < FL_LEN[1]; k2 += 1) {
        pool_put(SRC[FL_AT[1] + k2])
    }
    pool_put(0)
    var c: u64 = 0
    while (CWD[c] != 0) {
        pool_put(CWD[c])
        c += 1
    }
    pool_put(0)
    if (PROD_N == 0) {
        var prod: slice<u8> = "cpu-lang elfas"
        for (var k3: u64 = 0; k3 < prod.len; k3 += 1) {
            pool_put(prod[k3])
        }
    } else {
        for (var q: u64 = 0; q < PROD_N; q += 1) {
            pool_put(PROD[q])
        }
    }
    pool_put(0)
    var names: u64 = POOL_N - st
    for (var f: u64 = 0; f < SY_N; f += 1) {
        if (gi_described(f) == 1) {
            for (var j: u64 = 0; j < SY_LEN[f]; j += 1) {
                pool_put(sym_byte(f, j))
            }
            pool_put(0)
            GI_FN += 1
        }
    }
    return names
}

// les DW_TAG_subprogram ; DW_AT_type (ref_udata) désigne l'entrée « sans type » qui les suit
fn gi_subprograms(it: u64, strs: u64, names: u64) {
    var u: u64 = 1
    var off: u64 = 46 + GI_FN * (22 + u)
    while (uleb_len(off) != u) {
        u = uleb_len(off)
        off = 46 + GI_FN * (22 + u)
    }
    var at: u64 = names
    for (var f: u64 = 0; f < SY_N; f += 1) {
        if (gi_described(f) == 1) {
            pool_put(2)
            sec_off32(POOL_N - it, strs, at)
            pool_n(0, 4)                       // DW_AT_name
            if (SY_BIND[f] == B_GLOBAL) {
                pool_put(1)                    // DW_AT_external
            } else {
                pool_put(0)
            }
            pool_uleb(off)                     // DW_AT_type
            fixup(IT_N, POOL_N - it, F_ABS64, f, EL_NONE, 0, 0)
            pool_n(0, 8)                       // DW_AT_low_pc
            fixup(IT_N, POOL_N - it, F_ABS64, f, EL_NONE, SY_SIZE[f], 0)
            pool_n(0, 8)                       // DW_AT_high_pc
            at += SY_LEN[f] + 1
        }
    }
    pool_put(3)                                // DW_TAG_unspecified_type
    pool_put(0)
}

fn gen_info() {
    if (LC_N == 0) {
        return
    }
    var code: u64 = 0
    var dls: u64 = 0
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        if (sec_is(s, ".debug_info") == 1) {
            return
        }
        if (sec_is(s, ".debug_line") == 1) {
            dls = s
        }
        if (LS_DONE[s] == 1) {
            if (code != 0) {
                el_fail(".loc dans plusieurs sections : DW_AT_ranges pas encore")
            }
            code = s
        }
    }
    var cwd: i64 = sys_getcwd(&CWD[0], 4096)
    if (cwd <= 0) {
        el_fail("getcwd")
    }
    var info: u64 = sec_new(".debug_info", 1, 0)
    var abbrev: u64 = sec_new(".debug_abbrev", 1, 0)
    var aranges: u64 = sec_new(".debug_aranges", 1, 0)
    SC_ALIGN[aranges] = 16
    var strs: u64 = sec_new(".debug_str", 1, 0x30)
    CUR = strs
    var st: u64 = POOL_N
    var names: u64 = gi_strings(st)
    var at_dir: u64 = 0
    while (POOL[st + at_dir] != 0) {
        at_dir += 1
    }
    at_dir += 1
    var at_prod: u64 = at_dir
    while (POOL[st + at_prod] != 0) {
        at_prod += 1
    }
    at_prod += 1
    item(K_BYTES, st, POOL_N - st, POOL_N - st)
    // .debug_info
    CUR = info
    var it: u64 = POOL_N
    pool_n(0, 4)
    pool_n(3, 2)
    sec_off32(POOL_N - it, abbrev, 0)
    pool_n(0, 4)
    pool_put(8)
    pool_put(1)                                // l'abréviation 1 : DW_TAG_compile_unit
    sec_off32(POOL_N - it, dls, 0)
    pool_n(0, 4)                               // DW_AT_stmt_list
    fixup(IT_N, POOL_N - it, F_SEC64, code, 0, 0, 0)
    pool_n(0, 8)                               // DW_AT_low_pc
    fixup(IT_N, POOL_N - it, F_SEC64, code, 0, SC_SIZE[code], 0)
    pool_n(0, 8)                               // DW_AT_high_pc
    sec_off32(POOL_N - it, strs, 0)
    pool_n(0, 4)                               // DW_AT_name
    sec_off32(POOL_N - it, strs, at_dir)
    pool_n(0, 4)                               // DW_AT_comp_dir
    sec_off32(POOL_N - it, strs, at_prod)
    pool_n(0, 4)                               // DW_AT_producer
    pool_n(0x8001, 2)                          // DW_LANG_Mips_Assembler
    if (GI_FN > 0) {
        gi_subprograms(it, strs, names)
    }
    pool_at(it, POOL_N - it - 4, 4)
    item(K_BYTES, it, POOL_N - it, POOL_N - it)
    // .debug_abbrev
    CUR = abbrev
    var ab: u64 = POOL_N
    var abv: slice<u8> = "011100100611011201030e1b0e250e1305000000"
    if (GI_FN > 0) {
        abv = "011101100611011201030e1b0e250e13050000022e00030e3f0c4915110112010000033b00000000"
    }
    var h: u64 = 0
    while (h + 1 < abv.len) {
        pool_put(u8(hexv(abv[h]) * 16 + hexv(abv[h + 1])))
        h += 2
    }
    item(K_BYTES, ab, POOL_N - ab, POOL_N - ab)
    // .debug_aranges : une plage, alignée sur 16 octets
    CUR = aranges
    var ar: u64 = POOL_N
    pool_n(44, 4)
    pool_n(2, 2)
    sec_off32(POOL_N - ar, info, 0)
    pool_n(0, 4)
    pool_put(8)
    pool_put(0)
    pool_n(0, 4)
    fixup(IT_N, POOL_N - ar, F_SEC64, code, 0, 0, 0)
    pool_n(0, 8)
    pool_n(SC_SIZE[code], 8)
    pool_n(0, 16)
    item(K_BYTES, ar, POOL_N - ar, POOL_N - ar)
}

// une opération de déroulement, comme output_cfi_insn de gas (facteur des données -8)
fn cfi_op(k: u64) {
    var op: u64 = CF_OP[k]
    var reg: u64 = CF_REG[k]
    var val: u64 = CF_VAL[k]
    if (op == 0x0E && (val >> 63) != 0) {
        var mag0: u64 = 0 - val                // négatif (une sortie avant la fin) : divisé par -8
        pool_put(0x13)                         // DW_CFA_def_cfa_offset_sf
        pool_sleb(mag0 / 8)
    } else if (op == 0x0E) {
        pool_put(0x0E)                         // DW_CFA_def_cfa_offset
        pool_uleb(val)
    } else if (op == 0x0C) {
        pool_put(0x0C)                         // DW_CFA_def_cfa
        pool_uleb(reg)
        pool_uleb(val)
    } else if (op == 0x0D || op == 0x07) {
        pool_put(u8(op))                       // DW_CFA_def_cfa_register, DW_CFA_undefined
        pool_uleb(reg)
    } else if (op == 0xC0) {
        if (reg < 64) {
            pool_put(u8(0xC0 | reg))           // DW_CFA_restore
        } else {
            pool_put(0x06)                     // DW_CFA_restore_extended
            pool_uleb(reg)
        }
    } else {
        var q: u64 = 0                         // le décalage divisé par -8 (vers zéro, comme C)
        var neg: u64 = 0
        if ((val >> 63) != 0) {
            var mag: u64 = 0 - val
            q = mag / 8
        } else {
            q = 0 - (val / 8)
            if (val / 8 != 0) {
                neg = 1
            }
        }
        if (neg == 1) {
            pool_put(0x11)                     // DW_CFA_offset_extended_sf
            pool_uleb(reg)
            pool_sleb(q)
        } else if (reg >= 64) {
            pool_put(0x05)                     // DW_CFA_offset_extended
            pool_uleb(reg)
            pool_uleb(q)
        } else {
            pool_put(u8(0x80 | reg))           // DW_CFA_offset
            pool_uleb(q)
        }
    }
}

fn cfi_advance(d: u64) {
    if (d <= 0x3F) {
        pool_put(u8(0x40 | d))                 // DW_CFA_advance_loc
    } else if (d <= 0xFF) {
        pool_put(0x02)
        pool_put(u8(d))
    } else if (d <= 0xFFFF) {
        pool_put(0x03)
        pool_n(d, 2)
    } else {
        pool_put(0x04)
        pool_n(d, 4)
    }
}

fn cfi_same(a: u64, b: u64) -> u64 {
    if (CF_OP[a] == CF_OP[b] && CF_REG[a] == CF_REG[b] && CF_VAL[a] == CF_VAL[b]) {
        return 1
    }
    return 0
}

// .eh_frame : un CIE (« zR », pcrel sdata4) partagé par les FDE dont les opérations du début (avant
// la première avance) sont les mêmes : gas les met dans le CIE ; chaque FDE est aligné sur 4 octets,
// le dernier sur 8
fn gen_cfi() {
    if (CF_N == 0) {
        return
    }
    LINE = 0
    if (CF_IN == 1) {
        el_fail(".cfi_startproc sans .cfi_endproc")
    }
    for (var i: u64 = 0; i < IT_N; i += 1) {
        if (IT_K[i] == K_CFI) {
            CF_SEC[IT_A[i]] = IT_SEC[i]
            CF_POS[IT_A[i]] = IT_OFF[i]
        }
    }
    var eh: u64 = sec_new(".eh_frame", 1, 2)
    SC_ALIGN[eh] = 8
    CUR = eh
    var start: u64 = POOL_N
    var ist: u64 = POOL_N                      // le début de l'élément en cours
    var a: u64 = 0
    while (a < CF_N) {
        var b: u64 = a + 1
        while (CF_OP[b] != CF_END) {
            b += 1
        }
        if (CF_SEC[b] != CF_SEC[a]) {
            el_fail(".cfi : une procédure sur deux sections")
        }
        var lead: u64 = a + 1
        while (lead < b && CF_POS[lead] == CF_POS[a]) {
            lead += 1
        }
        var cie: u64 = EL_NONE
        for (var c: u64 = 0; c < CI_K; c += 1) {
            if (cie == EL_NONE && CI_N[c] == lead - a - 1) {
                var same: u64 = 1
                for (var j: u64 = 0; j < CI_N[c]; j += 1) {
                    if (cfi_same(CI_FIRST[c] + j, a + 1 + j) == 0) {
                        same = 0
                    }
                }
                if (same == 1) {
                    cie = c
                }
            }
        }
        if (cie == EL_NONE) {
            if (CI_K >= NCI) {
                el_fail("trop de CIE")
            }
            cie = CI_K
            CI_K += 1
            CI_FIRST[cie] = a + 1
            CI_N[cie] = lead - a - 1
            CI_AT[cie] = POOL_N - start
            pool_n(0, 4)
            pool_n(0, 4)                       // l'identifiant d'un CIE
            pool_put(1)
            pool_put('z')
            pool_put('R')
            pool_put(0)
            if (A64T == 1) {
                pool_uleb(4)
                pool_put(0x78)                 // -8
                pool_put(30)                   // x30 : l'adresse de retour
                pool_put(1)
                pool_put(0x1B)
                pool_put(0x0C)                 // DW_CFA_def_cfa sp, 0
                pool_put(31)
                pool_put(0)
            } else {
                pool_uleb(1)
                pool_put(0x78)
                pool_put(16)                   // rip
                pool_put(1)
                pool_put(0x1B)
                pool_put(0x0C)                 // DW_CFA_def_cfa rsp, 8
                pool_put(7)
                pool_put(8)
                pool_put(0x90)                 // DW_CFA_offset rip, cfa - 8
                pool_put(1)
            }
            for (var k: u64 = a + 1; k < lead; k += 1) {
                cfi_op(k)
            }
            while (((POOL_N - start) & 3) != 0) {
                pool_put(0)
            }
            pool_at(start + CI_AT[cie], POOL_N - (start + CI_AT[cie]) - 4, 4)
            if (A64T == 1 && cie == 0) {
                item(K_BYTES, ist, POOL_N - ist, POOL_N - ist)
                item(K_MAP, 1, 0, 0)            // l'alignement du premier CIE : $d, comme gas
                ist = POOL_N
            }
        }
        var fs: u64 = POOL_N
        pool_n(0, 4)
        pool_n(fs + 4 - (start + CI_AT[cie]), 4)
        fixup(IT_N, POOL_N - ist, F_SECPC, CF_SEC[a], 0, CF_POS[a], 0)
        pool_n(0, 4)
        pool_n(CF_POS[b] - CF_POS[a], 4)
        pool_put(0)
        var last: u64 = CF_POS[a]
        var unit: u64 = 1
        if (A64T == 1) {
            unit = 4
        }
        for (var k2: u64 = lead; k2 < b; k2 += 1) {
            if (CF_POS[k2] != last) {
                var gap: u64 = CF_POS[k2] - last
                cfi_advance(gap / unit)
                last = CF_POS[k2]
            }
            cfi_op(k2)
        }
        var fal: u64 = 4
        if (b + 1 == CF_N) {
            fal = 8
        }
        while (((POOL_N - start) & (fal - 1)) != 0) {
            pool_put(0)
        }
        pool_at(fs, POOL_N - fs - 4, 4)
        a = b + 1
    }
    item(K_BYTES, ist, POOL_N - ist, POOL_N - ist)
}

fn el_emit() {
    var total: u64 = 0
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        SC_DOFF[s] = total
        if (SC_TYPE[s] != 8) {
            total += SC_SIZE[s]
        }
    }
    if (total > 134217728) {
        el_fail("sections trop grandes")
    }
    for (var i: u64 = 0; i < IT_N; i += 1) {
        var sec: u64 = IT_SEC[i]
        if (SC_TYPE[sec] == 8) {
            if (IT_K[i] == K_BYTES) {
                el_fail("des octets dans une section @nobits")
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
        } else if (k == K_ALIGN && A64T == 1 && (SC_FLAGS[sec] & 4) != 0) {
            var fix: u64 = IT_SIZE[i] & 3
            for (var z3: u64 = 0; z3 < fix; z3 += 1) {
                SD[at + z3] = 0
            }
            for (var w: u64 = fix; w < IT_SIZE[i]; w += 4) {
                put32(at + w, 0xD503201F)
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
        } else if (kind == F_ABS64 && A64T == 1) {
            reloc(sec2, off, 257, s1, add)
        } else if (kind == F_ABS32 && A64T == 1) {
            reloc(sec2, off, 258, s1, add)
        } else if (kind == F_J26 || kind == F_C26) {
            if (local_in(s1, sec2) == 1) {
                a_patch(fat, SY_VAL[s1] - off, 26, 0)
            } else if (kind == F_J26) {
                reloc(sec2, off, 282, s1, 0)
            } else {
                reloc(sec2, off, 283, s1, 0)
            }
        } else if (kind == F_B19) {
            if (local_in(s1, sec2) == 1) {
                a_patch(fat, SY_VAL[s1] - off, 19, 5)
            } else {
                reloc(sec2, off, 280, s1, 0)
            }
        } else if (kind == F_B14) {
            if (local_in(s1, sec2) == 1) {
                a_patch(fat, SY_VAL[s1] - off, 14, 5)
            } else {
                reloc(sec2, off, 279, s1, 0)
            }
        } else if (kind == F_PG21) {
            reloc(sec2, off, 275, s1, 0)
        } else if (kind == F_ADDLO) {
            reloc(sec2, off, 277, s1, 0)
        } else if (kind == F_LDLO) {
            var lt: u64 = 278                  // LDST8, 16, 32, 64, 128_ABS_LO12_NC
            if (FX_TAIL[x] == 4) {
                lt = 299
            } else if (FX_TAIL[x] > 0) {
                lt = 283 + FX_TAIL[x]
            }
            reloc(sec2, off, lt, s1, 0)
        } else if (kind == F_TPHI) {
            reloc(sec2, off, 549, s1, 0)
        } else if (kind == F_TPLO) {
            reloc(sec2, off, 551, s1, 0)
        } else if (kind == F_SEC64) {
            var t64: u64 = R_64
            if (A64T == 1) {
                t64 = 257
            }
            reloc_sec(sec2, off, t64, s1, add)
        } else if (kind == F_SEC32) {
            var t32: u64 = R_32
            if (A64T == 1) {
                t32 = 258
            }
            reloc_sec(sec2, off, t32, s1, add)
        } else if (kind == F_SECPC) {
            var tpc: u64 = R_PC32
            if (A64T == 1) {
                tpc = 261
            }
            reloc_sec(sec2, off, tpc, s1, add)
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
                el_fail("différence avec un symbole non défini")
            }
            if (SY_SEC[s1] == SY_SEC[s2]) {
                var dv: u64 = SY_VAL[s1] - SY_VAL[s2] + add
                put32(fat, dv)
                if (FX_TAIL[x] == 8) {
                    put32(fat + 4, dv >> 32)
                }
            } else if (FX_TAIL[x] == 8) {
                LINE = 0
                el_fail("différence de 8 octets entre sections")
            } else if (SY_SEC[s2] == sec2 && A64T == 1) {
                reloc(sec2, off, 261, s1, add + off - SY_VAL[s2])
            } else if (SY_SEC[s2] == sec2) {
                reloc(sec2, off, R_PC32, s1, add + off - SY_VAL[s2])
            } else {
                LINE = 0
                el_fail("différence entre sections")
            }
        }
    }
}

// aarch64 : les symboles de correspondance, une fois les adresses connues
fn a_map_add(sec: u64, off: u64, k: u64, last: ptr<u64>) {
    var l: u64 = last[sec]
    if (l != EL_NONE && MP_OFF[l] == off) {
        MP_K[l] = k                            // le dernier à cette adresse reste
        return
    }
    if (MP_N >= NM) {
        el_fail("trop de symboles de correspondance")
    }
    MP_SEC[MP_N] = sec
    MP_OFF[MP_N] = off
    MP_K[MP_N] = k
    last[sec] = MP_N
    MP_N += 1
}

fn a_maps() {
    var last: [u64; NSEC]
    for (var s: u64 = 0; s < NSEC; s += 1) {
        last[s] = EL_NONE
    }
    for (var i: u64 = 0; i < IT_N; i += 1) {
        var sec: u64 = IT_SEC[i]
        if (IT_K[i] == K_MAP) {
            a_map_add(sec, IT_OFF[i], IT_A[i], &last[0])
        } else if (IT_K[i] == K_ALIGN && (SC_FLAGS[sec] & 4) != 0 && (IT_SIZE[i] & 3) != 0) {
            a_map_add(sec, IT_OFF[i], 1, &last[0])
            a_map_add(sec, IT_OFF[i] + (IT_SIZE[i] & 3), 2, &last[0])
        }
    }
    for (var m: u64 = 0; m < MP_N; m += 1) {
        if (MP_OFF[m] == SC_SIZE[MP_SEC[m]]) {
            MP_K[m] = 0                        // à la fin de sa section : retiré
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

global SH_NAME: [u64; NSH]
global SH_TYPE: [u64; NSH]
global SH_FLAGS: [u64; NSH]
global SH_OFF: [u64; NSH]
global SH_SIZE: [u64; NSH]
global SH_LINK: [u64; NSH]
global SH_INFO: [u64; NSH]
global SH_ALIGN: [u64; NSH]
global SH_ENT: [u64; NSH]
global SH_N: u64 = 0
global SHSTR: [u8; NSHSTR]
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

global STR: [u8; NSTR]                     // .strtab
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
            nm[j] = EL_NB[SC_NAME[s2] + j]
        }
        var ent: u64 = 0
        if ((SC_FLAGS[s2] & 0x10) != 0) {
            ent = 1                            // .debug_str : des chaînes à fusionner, d'un octet
        }
        var k: u64 = shdr(shstr(nm[0..SC_NLEN[s2]]), SC_TYPE[s2], SC_FLAGS[s2], SC_ALIGN[s2], ent)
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
        if (SC_SYMUSED[s5] == 1 || A64T == 1) {
            sym_entry(0, 3, SC_ELF[s5], 0, 0)
            SC_SYMUSED[s5] = nsym
            nsym += 1
        }
    }
    if (MP_N > 0) {
        var mx: u64 = STR_N
        STR[STR_N] = '$'
        STR[STR_N + 1] = 'x'
        STR[STR_N + 2] = 0
        STR[STR_N + 3] = '$'
        STR[STR_N + 4] = 'd'
        STR[STR_N + 5] = 0
        STR_N += 6
        for (var mp: u64 = 0; mp < MP_N; mp += 1) {
            if (MP_K[mp] != 0) {
                var mty: u64 = 0
                if ((SC_FLAGS[MP_SEC[mp]] & 1024) != 0) {
                    mty = 6
                }
                var mname: u64 = mx
                if (MP_K[mp] == 1) {
                    mname = mx + 3
                }
                sym_entry(mname, mty, SC_ELF[MP_SEC[mp]], MP_OFF[mp], 0)
                nsym += 1
            }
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

// --- bibliothèque en mémoire (#258) ------------------------------------------------------------
//
// Le texte assemblé sans fichier : les octets de chaque section et la liste des réadressages,
// pour un JIT qui place le code dans une zone mmap (std.jit) et applique lui-même les
// réadressages (elfas_patch). Le programme elfas (bootstrap/elfas.cl) passe par les mêmes
// fonctions. Les noms de la bibliothèque commencent par elfas_ ; ceux d'elf.cl qui croisaient
// ceux d'ir.cl et de parser.cl portent el_ / EL_ (un programme les importe ensemble).
//
//   import elf
//   if (elfas_assemble(texte, 0) != 0) { ... }    // 0 : x86-64, 1 : aarch64
//   var t: u64 = elfas_section(".text")           // 0 si absente
//   var code: ptr<u8> = elfas_bytes(t)            // elfas_size(t) octets
//   for (var r: u64 = 0; r < elfas_relocs(); r += 1) { ... elfas_rel_* (r) ... }
//
// Une ligne refusée arrête le processus (code 3, « elfas : ligne N : ... »), comme le programme.
// Chaque appel d'elfas_assemble repart de zéro : les résultats du précédent sont perdus.

// l'état vidé, la cible (0 x86-64, 1 aarch64) choisie, les sections .text, .data, .bss créées ;
// le producteur (--producer) reste
fn elfas_begin(a64: u64) {
    for (var k: u64 = SY_N; k > 0; k -= 1) {     // la table de hachage : les derniers d'abord,
        var h: u64 = 14695981039346656037         // un sondage ne traverse que des plus anciens
        for (var j: u64 = 0; j < SY_LEN[k - 1]; j += 1) {
            h = (h ^ u64(sym_byte(k - 1, j))) * 1099511628211
        }
        var slot: u64 = h & (NH - 1)
        while (HT[slot] != k) {
            slot = (slot + 1) & (NH - 1)
        }
        HT[slot] = 0
    }
    for (var s: u64 = 0; s < NSEC; s += 1) {
        SC_MAP[s] = 0
    }
    SRC_N = 0
    LINE = 0
    IT_N = 0
    POOL_N = 0
    FX_N = 0
    SY_N = 0
    SC_N = 0
    NB_N = 0
    RL_N = 0
    NEED_GOT = 0
    EL_ATT = 0
    OB_N = 0
    MP_N = 0
    SH_N = 0
    SHSTR_N = 0
    STR_N = 0
    for (var f: u64 = 0; f <= FL_N; f += 1) {    // les .file du texte précédent
        FL_AT[f] = 0
        FL_LEN[f] = 0
        FL_DIR[f] = 0
    }
    LC_N = 0
    LC_CURCOL = 0
    LC_PEND = EL_NONE
    FL_N = 0
    DR_N = 0
    CF_N = 0
    CF_IN = 0
    CF_CFA = 0
    CI_K = 0
    GI_FN = 0
    A64T = a64
    sec_new(".text", 1, 2 | 4)
    sec_new(".data", 1, 2 | 1)
    sec_new(".bss", 8, 2 | 1)
    CUR = 1
}

// le texte de SRC[0..SRC_N] lu, les sauts choisis, les sections de débogage (.loc, .cfi_*)
// faites, les octets et les réadressages écrits
fn elfas_run() {
    read_all()
    relax()
    gen_lines()
    gen_info()
    gen_cfi()
    layout()
    el_emit()
}

/// elfas_assemble(text, a64) : text assemblé pour x86-64 (a64 = 0) ou aarch64 (1) ; 0, ou 3 si
/// le texte est trop grand
fn elfas_assemble(text: slice<u8>, a64: u64) -> u64 {
    elfas_begin(a64)
    if (text.len >= 268435456) {
        return 3
    }
    for (var j: u64 = 0; j < text.len; j += 1) {
        SRC[j] = text[j]
    }
    SRC_N = text.len
    elfas_run()
    return 0
}

/// elfas_sections() : le nombre de sections, numérotées de 1 à elfas_sections()
fn elfas_sections() -> u64 {
    return SC_N
}

/// elfas_section(name) : le numéro de la section name, 0 si elle n'existe pas
fn elfas_section(name: slice<u8>) -> u64 {
    for (var s: u64 = 1; s <= SC_N; s += 1) {
        if (SC_NLEN[s] == name.len) {
            var same: u64 = 1
            for (var j: u64 = 0; j < name.len; j += 1) {
                if (EL_NB[SC_NAME[s] + j] != name[j]) {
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

/// elfas_section_name(s) : le nom de la section s
fn elfas_section_name(s: u64) -> slice<u8> {
    var at: u64 = SC_NAME[s]
    return EL_NB[at..at + SC_NLEN[s]]
}

/// elfas_size(s) : la taille de la section s, en octets
fn elfas_size(s: u64) -> u64 {
    return SC_SIZE[s]
}

/// elfas_align(s) : l'alignement de la section s (une puissance de 2)
fn elfas_align(s: u64) -> u64 {
    return SC_ALIGN[s]
}

/// elfas_flags(s) : ses drapeaux ELF (2 allouée, 1 écrivable, 4 exécutable) ; elfas_nobits(s) :
/// 1 si elle n'a pas d'octets (.bss : elfas_size(s) zéros à réserver)
fn elfas_flags(s: u64) -> u64 {
    return SC_FLAGS[s]
}

fn elfas_nobits(s: u64) -> u64 {
    if (SC_TYPE[s] == 8) {
        return 1
    }
    return 0
}

/// elfas_bytes(s) : ses octets, valables jusqu'au prochain elfas_assemble
fn elfas_bytes(s: u64) -> ptr<u8> {
    return &SD[SC_DOFF[s]]
}

/// elfas_relocs() : le nombre de réadressages, numérotés de 0 à elfas_relocs() - 1
fn elfas_relocs() -> u64 {
    return RL_N
}

/// elfas_rel_section(r) : la section où écrire ; elfas_rel_offset(r) : l'endroit, dans la section
fn elfas_rel_section(r: u64) -> u64 {
    return RL_SEC[r]
}

fn elfas_rel_offset(r: u64) -> u64 {
    return RL_OFF[r]
}

/// elfas_rel_type(r) : le type ELF (R_X86_64_* ou R_AARCH64_*, celui du .o) ; elfas_rel_addend(r)
fn elfas_rel_type(r: u64) -> u64 {
    return RL_TYPE[r]
}

fn elfas_rel_addend(r: u64) -> u64 {
    return RL_ADD[r]
}

/// elfas_rel_symbol(r) : le symbole visé (elfas_symbol_*), ou EL_NONE quand le réadressage vise
/// une section du texte, elfas_rel_target(r), comme le symbole de section d'un .o
fn elfas_rel_symbol(r: u64) -> u64 {
    if ((RL_SYM[r] & SECSYM) != 0) {
        return EL_NONE
    }
    return RL_SYM[r]
}

fn elfas_rel_target(r: u64) -> u64 {
    if ((RL_SYM[r] & SECSYM) != 0) {
        return RL_SYM[r] & (SECSYM - 1)
    }
    return SY_SEC[RL_SYM[r]]
}

/// elfas_symbol(name) : le numéro du symbole name, EL_NONE s'il n'apparaît pas
fn elfas_symbol(name: slice<u8>) -> u64 {
    for (var k: u64 = 0; k < SY_N; k += 1) {
        if (SY_LEN[k] == name.len) {
            var same: u64 = 1
            for (var j: u64 = 0; j < name.len; j += 1) {
                if (sym_byte(k, j) != name[j]) {
                    same = 0
                }
            }
            if (same == 1) {
                return k
            }
        }
    }
    return EL_NONE
}

/// elfas_symbol_name(k) : son nom
fn elfas_symbol_name(k: u64) -> slice<u8> {
    var at: u64 = SY_AT[k]
    if (SY_NB[k] == 1) {
        return EL_NB[at..at + SY_LEN[k]]
    }
    return SRC[at..at + SY_LEN[k]]
}

/// elfas_symbol_section(k) : sa section, 0 s'il n'est pas défini (à résoudre par l'appelant) ;
/// elfas_symbol_value(k) : son décalage dans la section
fn elfas_symbol_section(k: u64) -> u64 {
    return SY_SEC[k]
}

fn elfas_symbol_value(k: u64) -> u64 {
    return SY_VAL[k]
}

/// elfas_symbol_global(k) : 1 s'il est .globl (ou .weak)
fn elfas_symbol_global(k: u64) -> u64 {
    if (SY_BIND[k] == B_LOCAL) {
        return 0
    }
    return 1
}

fn el_put(at: ptr<u8>, v: u64, n: u64) {
    for (var j: u64 = 0; j < n; j += 1) {
        at[j] = u8((v >> (8 * j)) & 255)
    }
}

fn el_get32(at: ptr<u8>) -> u64 {
    var v: u64 = 0
    for (var j: u64 = 0; j < 4; j += 1) {
        v = v | (u64(at[j]) << (8 * j))
    }
    return v
}

// d tient-il sur bits bits signés ?
fn el_fits(d: u64, bits: u64) -> u64 {
    var half: u64 = 1 << (bits - 1)
    if (d + half < 2 * half) {
        return 1
    }
    return 0
}

// le champ de bits bits à shift de l'instruction en at remplacé par v
fn el_field(at: ptr<u8>, v: u64, bits: u64, shift: u64) {
    var m: u64 = ((1 << bits) - 1) << shift
    el_put(at, (el_get32(at) & (0xFFFFFFFF - m)) | ((v << shift) & m), 4)
}

/// elfas_patch(at, typ, p, v) : le réadressage typ appliqué en at, une fois le code placé : p est
/// l'adresse de at, v la valeur visée (symbole + addend). 0 ; 1 si v ne tient pas (trop loin,
/// pas aligné) ; 2 si le type n'est pas pris en charge (TLS). Pour la cible du dernier
/// elfas_assemble.
fn elfas_patch(at: ptr<u8>, typ: u64, p: u64, v: u64) -> u64 {
    var d: u64 = v - p
    if (A64T == 0) {
        if (typ == R_64) {
            el_put(at, v, 8)
        } else if (typ == R_PC32 || typ == R_PLT32) {
            if (el_fits(d, 32) == 0) {
                return 1
            }
            el_put(at, d, 4)
        } else if (typ == R_32) {
            if (v > 0xFFFFFFFF) {
                return 1
            }
            el_put(at, v, 4)
        } else if (typ == R_32S) {
            if (el_fits(v, 32) == 0) {
                return 1
            }
            el_put(at, v, 4)
        } else {
            return 2
        }
        return 0
    }
    return el_patch_a64(at, typ, d, v, p)
}

fn el_patch_a64(at: ptr<u8>, typ: u64, d: u64, v: u64, p: u64) -> u64 {
    if (typ == 257) {                             // ABS64
        el_put(at, v, 8)
    } else if (typ == 261) {                      // PREL32
        if (el_fits(d, 32) == 0) {
            return 1
        }
        el_put(at, d, 4)
    } else if (typ == 282 || typ == 283 || typ == 280 || typ == 279) {
        var bits: u64 = 26                       // JUMP26, CALL26 ; CONDBR19, TSTBR14 en bits 5
        var shift: u64 = 0
        if (typ == 280) {
            bits = 19
            shift = 5
        } else if (typ == 279) {
            bits = 14
            shift = 5
        }
        if ((d & 3) != 0 || el_fits(d, bits + 2) == 0) {
            return 1
        }
        el_field(at, d >> 2, bits, shift)
    } else if (typ == 275) {                      // ADR_PREL_PG_HI21
        var pages: u64 = (v >> 12) - (p >> 12)
        if (el_fits(pages, 21) == 0) {
            return 1
        }
        el_field(at, pages & 3, 2, 29)
        el_field(at, pages >> 2, 19, 5)
    } else if (typ == 277 || typ == 278) {        // ADD_ABS_LO12_NC, LDST8_ABS_LO12_NC
        el_field(at, v & 0xFFF, 12, 10)
    } else if (typ >= 284 && typ <= 286) {        // LDST16, 32, 64 : l'octet / 2, 4, 8
        el_field(at, (v & 0xFFF) >> (typ - 283), 12, 10)
    } else if (typ == 299) {                      // LDST128
        el_field(at, (v & 0xFFF) >> 4, 12, 10)
    } else {
        return 2
    }
    return 0
}
