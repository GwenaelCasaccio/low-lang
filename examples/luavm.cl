// Un sous-ensemble de Lua : le bytecode de LuaJIT (à peu près), des valeurs en NaN-boxing, un
// interpréteur threadé par goto. De quoi comparer avec `luajit -joff`, son interpréteur seul.
//
//   python examples/lua/luac.py examples/lua/fib.lua -o fib.lbc     (le compilateur, en Python)
//   cpu-lang build examples/luavm.cl -o luavm
//   ./luavm fib.lbc
//   cpu-lang sim examples/luavm.cl                                  (la boucle, sur fib)
//
// Une valeur tient dans 64 bits. Un double est lui-même. Au-dessus de TAG (0xfff9 << 48), une
// valeur étiquetée : nil, false, true, une table (TABLE | son adresse, 48 bits). Les NaN de la machine
// (0xfff8 << 48, 0x7ff8 << 48) restent des nombres. Une case du cadre est lue deux fois, comme
// dans LuaJIT : en entier pour tester l'étiquette (b[x] < TAG), en double pour calculer (fb[x],
// le même octet vu par un ptr<f64>).
//
// Le bytecode, mots de 32 bits : `op | A << 8 | C << 16 | B << 24` ou `op | A << 8 | D << 16`.
// A, B, C : des cases du cadre courant ; D (rangé dans c) : une case, une constante (K[D]), une cible, un
// pc d'entrée (CALL). Une comparaison saute quand elle est vraie, à la cible écrite dans le mot suivant.
// Un cadre commence par son lien : la case 0 garde le pc de retour et, au-dessus du bit 32, le
// recul du cadre (8 × A) ; 0 : la fin du programme. Les paramètres suivent. CALL A D : le cadre
// appelé commence à la case A de l'appelant ; RET écrit le résultat dans cette case et recule
// de 8 × A octets, lus dans le lien sans relire le CALL, comme le lien de cadre de LuaJIT.
//
// Les cas rares sortent du chemin : erreur de type, clé hors de la table, pile pleine, table à
// agrandir (le seul appel, realloc). Ils sont @cold : placés après la fonction, et seul le
// chemin qui agrandit une table sauve des registres autour de son appel.

import std.file
import std.libc

extern fn printf(fmt: ptr<u8>, ...) -> i32

uarch golden_cove

enum Op: u8 {
    Ret0
    Ret1     // rend A
    Mov      // A = D
    KSet     // A = K[D] (un nombre, nil, true, false)
    AddVV    // A = B + C
    SubVV
    MulVV
    DivVV
    AddVN    // A = B + K[C]
    SubVN
    MulVN
    DivVN
    SubNV    // A = K[B] - C
    DivNV
    Unm      // A = -D
    IsLt     // si A < D : saute
    IsGe     // si non (A < D) : saute (NaN : saute)
    IsLe
    IsGt     // si non (A <= D)
    IsEq
    IsNe
    IsT      // si A est vrai (ni nil, ni false)
    IsF
    Jmp      // pc = D
    ForI     // A : indice, fin, pas, variable ; hors de l'intervalle : pc = D
    ForL     // indice += pas ; dans l'intervalle : pc = D
    TNew     // A = {}
    TGetV    // A = B[C]
    TSetV    // B[C] = A
    Len      // A = #D
    Call     // cadre en A, fonction D
    Print    // out[n] = A
    Not      // A = not D
}

const TAG: u64 = 0xfff9000000000000      // au-dessus : une valeur étiquetée
const TABLE: u64 = 0xfffa000000000000     // | l'adresse de son en-tête (TABS[k]), comme LuaJIT
const NIL: u64 = 0xffffffffffffffff
const FALSE: u64 = 0xfffffffffffffffe     // nil et false : les deux seules valeurs fausses
const TRUE: u64 = 0xfffffffffffffffd
const SIGN: u64 = 0x8000000000000000

const E_ARITH = 1      // arithmétique sur autre chose qu'un nombre
const E_COMPARE = 2    // < <= sur autre chose que deux nombres
const E_INDEX = 3      // t[k] : t n'est pas une table
const E_KEY = 4        // une clé qui n'est pas un entier de 1 à #t + 1 (pas de partie hachée)
const E_STACK = 5      // trop d'appels imbriqués
const E_TABLES = 6     // trop de tables
const E_MEMORY = 7
const E_FOR = 8        // for : début, fin ou pas qui n'est pas un nombre

const TABLES = 4096
const OUT_MAX = 4096
const SLOTS = 1048576   // 8 Mio de cadres

struct Tab {
    data: u64          // l'adresse des valeurs (realloc), 0 : vide
    len: u64
    cap: u64
}

global TABS: [Tab; TABLES]
global OUT: [u64; OUT_MAX]

// fib(32), compilé par luac.py (--cl FIB) : le cas simulé
const FIB_K: [u64; 3] = [
    0x4000000000000000, 0x3ff0000000000000, 0x4040000000000000
]
const FIB_F: [u32; 2] = [0, 4]
const FIB_CODE: [u32; 14] = [
    0x00020203, 0x0004011e, 0x0000011f, 0x00000000, 0x00000122, 0x00000007, 0x00000101, 0x01010309,
    0x0004021e, 0x01000409, 0x0004031e, 0x02030404, 0x00000401, 0x00000000
]
global FIB_SLOTS: [u64; 4096]
// le même avec fib(15) (K[2] = 15.0) : 8 881 instructions de bytecode, ce que bench et le
// simulateur exécutent en entier (fib(32) en a 39 millions)
const FIB15_K: [u64; 3] = [
    0x4000000000000000, 0x3ff0000000000000, 0x402e000000000000
]

// le programme rend (0, nombre de valeurs affichées), ou (erreur | pc << 8, ...) ; `room` : les
// cases de `slots` qu'un cadre peut prendre (SLOTS moins le plus grand cadre)
@data(code = FIB_CODE, k = FIB15_K, entry = FIB_F, slots = FIB_SLOTS, room = 4000)
@hot(pc, ins, a, bb, c, b, fb, code, fk, p)   // le dispatch, les opérandes, le cadre, les constantes, une table
@expect(in_register(pc, ins, a, bb, c, b, fb, code, fk, p))
fn run(code: ptr<u32>, k: ptr<u64>, entry: ptr<u32>, slots: ptr<u64>, room: u64) -> (u64, u64) {
    var b: ptr<u64> = slots
    var fb: ptr<f64> = ptr<f64>(slots)
    var fk: ptr<f64> = ptr<f64>(k)
    var lim: u64 = u64(slots) + room * 8
    var tags: u64 = TAG
    var nout: u64 = 0
    var ntab: u64 = 0
    var x: u64 = 0
    var y: u64 = 0
    var a: u64 = 0
    var bb: u64 = 0
    var c: u64 = 0
    var n: u64 = 0
    var fi: f64 = 0.0
    var p: ptr<u64> = 0
    var q: ptr<u8> = 0
    b[0] = 0                                     // le lien du programme : pc de retour 0
    var pc: u64 = u64(entry[0])
    var ins: u64 = u64(code[pc])
    labels H = [h_ret0, h_ret1, h_mov, h_kset, h_addvv, h_subvv, h_mulvv, h_divvv, h_addvn, h_subvn, h_mulvn, h_divvn, h_subnv, h_divnv, h_unm, h_islt, h_isge, h_isle, h_isgt, h_iseq, h_isne, h_ist, h_isf, h_jmp, h_fori, h_forl, h_tnew, h_tgetv, h_tsetv, h_len, h_call, h_print, h_not, h_isltn, h_isgen, h_islen, h_isgtn, h_iseqn, h_isnen]
    // goto (ins & 255) : l'opcode masqué, une table de 256 entrées, donc sans borne ; LuaJIT : 3 ou 4
    @expect(dispatch_instrs <= 6)   // 5 sur x86, 6 sur aarch64 (adrp + add)
    while (1 == 1) {
        goto (ins & 255) H
    h_ret0:
        x = NIL
        a = b[0]                                 // le lien : pc de retour | (8 × A) << 32 (CALL)
        if (a == 0) {
            return (0, nout)
        }
        b[0] = x
        x = u64(b) - (a >> 32)                   // le cadre de l'appelant, sans relire le CALL
        b = ptr<u64>(x)
        fb = ptr<f64>(x)
        pc = a & 0xffffffff
        ins = u64(code[pc])
        goto (ins & 255) H
    h_ret1:
        a = ins >> 8 & 255
        x = b[a]
        a = b[0]
        if (a == 0) {
            return (0, nout)
        }
        b[0] = x                                 // la case A de l'appelant
        x = u64(b) - (a >> 32)                   // pas de ptr -= n : l'adresse, recalculée
        b = ptr<u64>(x)
        fb = ptr<f64>(x)
        pc = a & 0xffffffff
        ins = u64(code[pc])
        goto (ins & 255) H
    h_mov:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        b[a] = b[ins]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_kset:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        fb[a] = fk[ins]                          // les 64 bits, par un registre xmm (fk : les constantes)
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_addvv:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        @cold
        if (b[c] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] + fb[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_subvv:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        @cold
        if (b[c] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] - fb[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_mulvv:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        @cold
        if (b[c] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] * fb[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_divvv:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        @cold
        if (b[c] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] / fb[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_addvn:                                     // une constante d'un calcul est un nombre
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] + fk[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_subvn:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] - fk[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_mulvn:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] * fk[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_divvn:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[bb] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fb[bb] / fk[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_subnv:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[c] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fk[bb] - fb[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_divnv:
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        @cold
        if (b[c] >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        fb[a] = fk[bb] / fb[c]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_unm:                                       // le bit de signe : -0 et NaN compris
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        x = b[ins]
        @cold
        if (x >= tags) {
            return (E_ARITH | pc << 8, nout)
        }
        b[a] = x ^ SIGN
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_islt:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        @cold
        if (b[ins] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] < fb[ins]) {
            pc = u64(code[pc + 1])
        } else {
            pc += 2
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isge:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        @cold
        if (b[ins] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] < fb[ins]) {
            pc += 2
        } else {
            pc = u64(code[pc + 1])
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isle:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        @cold
        if (b[ins] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] <= fb[ins]) {
            pc = u64(code[pc + 1])
        } else {
            pc += 2
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isgt:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        @cold
        if (b[ins] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] <= fb[ins]) {
            pc += 2
        } else {
            pc = u64(code[pc + 1])
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_iseq:                                      // deux nombres : ==, NaN compris ; sinon les bits
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        x = b[a]
        y = b[ins]
        n = 0
        if (x < tags) {
            if (y < tags) {
                if (fb[a] == fb[ins]) {
                    n = 1
                }
            }
        } else {
            if (x == y) {
                n = 1
            }
        }
        if (n != 0) {
            pc = u64(code[pc + 1])
        } else {
            pc += 2
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isne:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        x = b[a]
        y = b[ins]
        n = 0
        if (x < tags) {
            if (y < tags) {
                if (fb[a] == fb[ins]) {
                    n = 1
                }
            }
        } else {
            if (x == y) {
                n = 1
            }
        }
        if (n == 0) {
            pc = u64(code[pc + 1])
        } else {
            pc += 2
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_ist:
        a = ins >> 8 & 255
        if (b[a] < FALSE) {
            pc = u64(code[pc + 1])
        } else {
            pc += 2
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isf:
        a = ins >> 8 & 255
        if (b[a] >= FALSE) {
            pc = u64(code[pc + 1])
        } else {
            pc += 2
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_jmp:
        pc = ins >> 16
        ins = u64(code[pc])
        goto (ins & 255) H
    h_fori:                                      // A : indice, A+1 : fin, A+2 : pas, A+3 : variable
        a = ins >> 8 & 255
        @cold
        if (b[a] >= tags) {
            return (E_FOR | pc << 8, nout)
        }
        @cold
        if (b[a + 1] >= tags) {
            return (E_FOR | pc << 8, nout)
        }
        @cold
        if (b[a + 2] >= tags) {
            return (E_FOR | pc << 8, nout)
        }
        n = 0
        if (fb[a + 2] > 0.0) {
            if (fb[a] <= fb[a + 1]) {
                n = 1
            }
        } else {
            if (fb[a] >= fb[a + 1]) {
                n = 1
            }
        }
        if (n != 0) {
            b[a + 3] = b[a]
            pc += 1
        } else {
            pc = ins >> 16
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_forl:                                      // l'index gardé en registre, le pas lu par son signe
        a = ins >> 8 & 255
        fi = fb[a] + fb[a + 2]
        fb[a] = fi
        if (i64(b[a + 2]) > 0) {                 // pas > 0 : les bits, comme un entier (NaN, ±0 : comme > 0.0)
            if (fi <= fb[a + 1]) {
                fb[a + 3] = fi
                pc = ins >> 16
                ins = u64(code[pc])
                goto (ins & 255) H
            }
        } else {
            if (fi >= fb[a + 1]) {
                fb[a + 3] = fi
                pc = ins >> 16
                ins = u64(code[pc])
                goto (ins & 255) H
            }
        }
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_tnew:
        a = ins >> 8 & 255
        @cold
        if (ntab == TABLES) {
            return (E_TABLES | pc << 8, nout)
        }
        x = ntab
        p = ptr<u64>(&TABS[x])                   // l'en-tête : données, longueur, place
        p[0] = 0
        p[1] = 0
        p[2] = 0
        b[a] = TABLE | u64(p)                    // l'adresse dans la valeur : plus de TABS[k] ensuite
        ntab += 1
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_tgetv:                                     // A = B[C] ; au-delà de #t : nil
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        x = b[bb]
        @cold
        if (x >> 48 != 0xfffa) {
            return (E_INDEX | pc << 8, nout)
        }
        @cold
        if (b[c] >= tags) {
            return (E_KEY | pc << 8, nout)
        }
        bb = u64(i64(fb[c]))                     // la clé, entière : dans bb, sans détour par la pile
        @cold
        if (f64(i64(bb)) != fb[c]) {
            return (E_KEY | pc << 8, nout)
        }
        bb = bb - 1                              // 0 et les négatifs : très grands, hors de la table
        p = ptr<u64>(x << 16 >> 16)              // l'en-tête, tiré de la valeur : données, longueur, place
        if (bb < p[1]) {
            p = ptr<u64>(p[0])
            b[a] = p[bb]
        } else {
            b[a] = NIL
        }
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_tsetv:                                     // B[C] = A ; à #t + 1 : la table grandit
        a = ins >> 8 & 255
        c = ins >> 16 & 255
        bb = ins >> 24
        x = b[bb]
        @cold
        if (x >> 48 != 0xfffa) {
            return (E_INDEX | pc << 8, nout)
        }
        @cold
        if (b[c] >= tags) {
            return (E_KEY | pc << 8, nout)
        }
        bb = u64(i64(fb[c]))
        @cold
        if (f64(i64(bb)) != fb[c]) {
            return (E_KEY | pc << 8, nout)
        }
        bb = bb - 1
        p = ptr<u64>(x << 16 >> 16)
        if (bb >= p[1]) {
            @cold
            if (bb != p[1]) {
                return (E_KEY | pc << 8, nout)
            }
            @cold
            if (bb == p[2]) {                     // pleine : le double, plus 8
                y = bb * 2 + 8
                q = realloc(ptr<u8>(p[0]), y * 8)
                @cold
                if (u64(q) == 0) {
                    return (E_MEMORY | pc << 8, nout)
                }
                p[0] = u64(q)
                p[2] = y
            }
            p[1] = bb + 1
        }
        p = ptr<u64>(p[0])
        p[bb] = b[a]
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_len:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        x = b[ins]
        @cold
        if (x >> 48 != 0xfffa) {
            return (E_INDEX | pc << 8, nout)
        }
        p = ptr<u64>(x << 16 >> 16)
        fb[a] = f64(i64(p[1]))
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_call:                                      // le cadre appelé commence à la case A
        a = ins >> 8 & 255
        b[a] = (pc + 1) | a << 35                // son lien : le pc de retour, et 8 × A (le recul du cadre)
        b += a
        fb += a
        @cold
        if (u64(b) > lim) {
            return (E_STACK | pc << 8, nout)
        }
        pc = ins >> 16                           // D : le pc d'entrée de l'appelée (appel statique, luac.py)
        ins = u64(code[pc])
        goto (ins & 255) H
    h_print:
        a = ins >> 8 & 255
        if (nout < OUT_MAX) {
            OUT[nout] = b[a]
        }
        nout += 1
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_not:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        if (b[ins] >= FALSE) {
            b[a] = TRUE
        } else {
            b[a] = FALSE
        }
        pc += 1
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isltn:                                     // A op K[D] : la constante lue dans fk, sans KSET
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] >= fk[ins]) {                  // saute quand la comparaison échoue, NaN compris (ISGE)
            pc += 2
        } else {
            pc = u64(code[pc + 1])
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isgen:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] < fk[ins]) {
            pc += 2
        } else {
            pc = u64(code[pc + 1])
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_islen:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] > fk[ins]) {
            pc += 2
        } else {
            pc = u64(code[pc + 1])
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isgtn:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        @cold
        if (b[a] >= tags) {
            return (E_COMPARE | pc << 8, nout)
        }
        if (fb[a] <= fk[ins]) {
            pc += 2
        } else {
            pc = u64(code[pc + 1])
        }
        ins = u64(code[pc])
        goto (ins & 255) H
    h_iseqn:                                     // A == K[D], un nombre : faux si A n'en est pas un
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        if (b[a] < tags) {
            if (fb[a] == fk[ins]) {
                pc = u64(code[pc + 1])
                ins = u64(code[pc])
                goto (ins & 255) H
            }
        }
        pc += 2
        ins = u64(code[pc])
        goto (ins & 255) H
    h_isnen:
        a = ins >> 8 & 255
        ins = ins >> 16                          // D, en place
        if (b[a] < tags) {
            if (fb[a] == fk[ins]) {
                pc += 2
                ins = u64(code[pc])
                goto (ins & 255) H
            }
        }
        pc = u64(code[pc + 1])
        ins = u64(code[pc])
        goto (ins & 255) H
    }
    return (0, nout)
}

fn error_text(e: u64) -> ptr<u8> {
    if (e == E_ARITH) {
        return "arithmétique sur une valeur qui n'est pas un nombre"
    }
    if (e == E_COMPARE) {
        return "comparaison de valeurs qui ne sont pas deux nombres"
    }
    if (e == E_INDEX) {
        return "indexation d'une valeur qui n'est pas une table"
    }
    if (e == E_KEY) {
        return "clé qui n'est pas un entier de 1 à #t + 1 (pas de partie hachée)"
    }
    if (e == E_STACK) {
        return "trop d'appels imbriqués"
    }
    if (e == E_TABLES) {
        return "trop de tables"
    }
    if (e == E_MEMORY) {
        return "mémoire épuisée"
    }
    return "for : début, fin ou pas qui n'est pas un nombre"
}

fn show(v: u64, f: f64) {
    if (v < TAG) {
        printf("%.14g\n", f)
    } else {
        if (v == NIL) {
            printf("nil\n")
        } else {
            if (v == TRUE) {
                printf("true\n")
            } else {
                if (v == FALSE) {
                    printf("false\n")
                } else {
                    printf("table: %lu\n", ((v << 16 >> 16) - u64(&TABS[0])) / 24)  // son numéro
                }
            }
        }
    }
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 2) {
        printf("usage : luavm programme.lbc (python examples/lua/luac.py programme.lua)\n")
        return 2
    }
    var path: ptr<u8> = argv[1]
    var (src: ptr<u8>, n: u64) = read_file(path)
    if (u64(src) == 0) {
        printf("luavm : %s ne s'ouvre pas\n", path)
        return 2
    }
    var head: ptr<u32> = ptr<u32>(src)
    var nk: u64 = u64(head[0])
    var nf: u64 = u64(head[1])
    var ncode: u64 = u64(head[2])
    var frame: u64 = u64(head[3])
    if (16 + nk * 8 + nf * 4 + ncode * 4 != n) {
        printf("luavm : %s n'est pas un bytecode de luac.py\n", path)
        return 2
    }
    var at: ptr<u8> = src
    var skip: u64 = 16
    at += skip
    var k: ptr<u64> = ptr<u64>(at)
    skip = nk * 8
    at += skip
    var entry: ptr<u32> = ptr<u32>(at)
    skip = nf * 4
    at += skip
    var code: ptr<u32> = ptr<u32>(at)
    var slots: ptr<u64> = alloc_u64(SLOTS)
    var (err: u64, count: u64) = run(code, k, entry, slots, SLOTS - frame - 1)
    var out: ptr<u64> = OUT
    var fout: ptr<f64> = ptr<f64>(out)
    var shown: u64 = count
    if (shown > OUT_MAX) {
        shown = OUT_MAX
    }
    var i: u64 = 0
    while (i < shown) {
        show(out[i], fout[i])
        i += 1
    }
    if (err != 0) {
        printf("luavm : erreur au pc %lu : %s\n", err >> 8, error_text(err & 255))
        return 1
    }
    return 0
}

// --- tests ----------------------------------------------------------------------------------

test "fib(15), le bytecode de luac.py" {
    var (err: u64, count: u64) = run(FIB_CODE, FIB15_K, FIB_F, FIB_SLOTS, 4000)
    assert(err == 0)
    assert(count == 1)
    var out: ptr<u64> = OUT
    var fout: ptr<f64> = ptr<f64>(out)
    assert(fout[0] == 610.0)
}
