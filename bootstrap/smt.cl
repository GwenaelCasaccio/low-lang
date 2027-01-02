// bootstrap/smt.cl : les termes du prouveur de --validate, écrits en cpu-lang 0 (#931, P2).
//
// Le portage ligne à ligne de src/cpu_lang/smtterm.py : des bit-vecteurs, des valeurs de vérité,
// des mémoires (adresse de 64 bits -> octet). Un terme est un numéro, sa ligne dans les tables :
// l'opération, la largeur (SM_BOOL une valeur de vérité, SM_ARRAY une mémoire), les arguments, un
// nombre (la valeur d'une constante, le bit bas d'un extract, les bits d'un sext) et un nom. Deux
// termes faits de la même façon sont la même ligne (hash-consing), avec les mêmes numéros que Python.
//
// Chaque terme est récrit à sa construction, comme smtterm.py : sommes linéaires triées par ligne,
// produits d'une constante distribués, décalages d'une constante en produit ou en tranche,
// extraits et concaténations recollés, lectures à travers les écritures, comparaisons
// `r + c < k` en intervalle. sm_evaluate donne la valeur d'un terme sous des valeurs de ses
// variables, des octets lus et des fonctions inconnues.
//
// Les largeurs de 65 à 256 bits (P7b : les vecteurs) : constantes, variables, fonctions inconnues,
// if, extract, concat, sommes et produits (et = entre eux) ; leurs nombres dans la réserve des
// nombres larges. Les autres opérations sur elles, et les largeurs au-delà, sont refusées
// (« largeur N : pas encore dans ir.cl »). Une erreur (SortError de Python) est retenue dans
// SM_ERR et SM_MSG ; plus aucune ligne n'est faite tant qu'elle n'est pas lue (sm_clear).
//
// Les arguments d'un terme de plusieurs opérandes (and, or, add, concat, app) se passent sur la
// pile SM_STK : (début, nombre). Chaque fonction rend SM_SP tel qu'elle l'a trouvé.

import std.io
import std.sys

const SM_BOOL = 0
const SM_ARRAY = 0xFFFFFFFFFFFFFFFF            // -1 en Python
const SM_NONE = 0xFFFFFFFFFFFFFFFF

// les opérations (smtterm.py)
const SM_CONST = 0
const SM_VAR = 1
const SM_MEM = 2
const SM_NOT = 3
const SM_AND = 4
const SM_OR = 5
const SM_ITE = 6
const SM_EQ = 7
const SM_ADD = 8
const SM_MUL = 9
const SM_BAND = 10
const SM_BOR = 11
const SM_BXOR = 12
const SM_BNOT = 13
const SM_SHL = 14
const SM_LSHR = 15
const SM_ASHR = 16
const SM_UDIV = 17
const SM_UREM = 18
const SM_SDIV = 19
const SM_SREM = 20
const SM_ULT = 21
const SM_ULE = 22
const SM_SLT = 23
const SM_SLE = 24
const SM_EXTRACT = 25
const SM_CONCAT = 26
const SM_SEXT = 27
const SM_SELECT = 28
const SM_STORE = 29
const SM_APP = 30
const SM_APPM = 31

const SM_NR = 262144                   // lignes
const SM_NA = 1048576                  // arguments, à la suite
const SM_NH = 1048576                  // la table de hachage des lignes (puissance de 2)
const SM_NSTK = 1048576                // la pile des opérandes
const SM_NTX = 1048576                 // le texte des noms
const SM_NN = 65536                    // les noms
const SM_NNH = 131072
const SM_NMK = 1048576                 // les clés des valeurs (octets lus, appels)
const SM_NME = 262144
const SM_NMH = 524288

global SM_OP: [u64; SM_NR]
global SM_W: [u64; SM_NR]
global SM_NUM: [u64; SM_NR]
global SM_NM: [u64; SM_NR]             // le nom : son numéro (0 : aucun)
global SM_AS: [u64; SM_NR]             // les arguments : SM_ARGS[SM_AS[t]..SM_AS[t] + SM_AN[t]]
global SM_AN: [u64; SM_NR]
global SM_ARGS: [u64; SM_NA]
global SM_N: u64 = 0
global SM_ARGN: u64 = 0
global SM_H: [u64; SM_NH]              // ligne + 1
global SM_HG: [u64; SM_NH]             // la génération de la case : une autre, la case est vide
global SM_GEN: u64 = 1

global SM_STK: [u64; SM_NSTK]
global SM_SP: u64 = 0

global SM_ERR: u64 = 0
global SM_MSG: [u8; 512]
global SM_MSGN: u64 = 0

// _terms : les coefficients d'une somme, par ligne (la génération SM_CGEN), et les lignes touchées
global SM_CO: [u64; SM_NR]
global SM_CG: [u64; SM_NR]
global SM_CGEN: u64 = 0
global SM_TL: [u64; SM_NR]
global SM_TLN: u64 = 0
// _junction : les éléments vus
global SM_SG: [u64; SM_NR]
global SM_SGEN: u64 = 0
global SM_SL: [u64; SM_NR]
global SM_SLN: u64 = 0
// substitute : ce qui est déjà fait
global SM_DG: [u64; SM_NR]
global SM_DV: [u64; SM_NR]
global SM_DGEN: u64 = 0
// evaluate : les valeurs déjà connues (memo)
global SM_MG: [u64; SM_NR]
global SM_MV: [u64; SM_NR]
global SM_MGEN: u64 = 0
// Values : les variables, puis les octets lus et les appels (une table de clés)
global SM_VG: [u64; SM_NR]
global SM_VV: [u64; SM_NR]
global SM_VGEN: u64 = 1
global SM_MK: [u64; SM_NMK]
global SM_MKN: u64 = 0
global SM_ES: [u64; SM_NME]
global SM_EL: [u64; SM_NME]
global SM_EV: [u64; SM_NME]
global SM_EN: u64 = 0
global SM_MH: [u64; SM_NMH]
global SM_MHG: [u64; SM_NMH]
global SM_MHGEN: u64 = 1

// les noms
global SM_TX: [u8; SM_NTX]
global SM_TXN: u64 = 0
global SM_NS: [u64; SM_NN]
global SM_NL: [u64; SM_NN]
global SM_NNN: u64 = 1
global SM_NHT: [u64; SM_NNH]

// --- les erreurs --------------------------------------------------------------------------------

// 1 si c'est la première erreur : l'appelant écrit alors son message (sm_say, sm_say_w)
fn sm_fail() -> u64 {
    if (SM_ERR != 0) {
        return 0
    }
    SM_ERR = 1
    SM_MSGN = 0
    return 1
}

fn sm_say(s: slice<u8>) {
    for (var j: u64 = 0; j < s.len; j += 1) {
        if (SM_MSGN < 512) {
            SM_MSG[SM_MSGN] = s[j]
            SM_MSGN += 1
        }
    }
}

fn sm_say_u(x: u64) {
    var d: [u8; 24]
    var n: u64 = 0
    var v: u64 = x
    d[0] = '0'
    if (v == 0) {
        n = 1
    }
    while (v > 0) {
        var digit: u64 = v % 10
        d[n] = u8(48 + digit)
        var rest: u64 = v / 10
        v = rest
        n += 1
    }
    while (n > 0) {
        n -= 1
        if (SM_MSGN < 512) {
            SM_MSG[SM_MSGN] = d[n]
            SM_MSGN += 1
        }
    }
}

// une largeur comme Python l'écrit : -1 pour une mémoire
fn sm_say_w(w: u64) {
    if (w == SM_ARRAY) {
        sm_say("-1")
        return
    }
    sm_say_u(w)
}

fn sm_message() -> slice<u8> {
    var n: u64 = SM_MSGN
    return SM_MSG[0..n]
}

fn sm_clear() {
    SM_ERR = 0
    SM_MSGN = 0
    SM_SP = 0
}

// --- la pile des opérandes ----------------------------------------------------------------------

fn sm_push(x: u64) {
    if (SM_SP >= SM_NSTK) {
        if (sm_fail() == 1) {
            sm_say("trop d'opérandes")
        }
        return
    }
    SM_STK[SM_SP] = x
    SM_SP += 1
}

fn sm_arg(t: u64, k: u64) -> u64 {
    return SM_ARGS[SM_AS[t] + k]
}

// tri par ligne (les dict et set de Python, triés) : des listes courtes
fn sm_sort(a: ptr<u64>, n: u64) {
    for (var i: u64 = 1; i < n; i += 1) {
        var x: u64 = a[i]
        var j: u64 = i
        while (j > 0 && a[j - 1] > x) {
            a[j] = a[j - 1]
            j -= 1
        }
        a[j] = x
    }
}

// --- les nombres ---------------------------------------------------------------------------------

fn sm_is_eq(x: u64, y: u64) -> u64 {
    if (x == y) {
        return 1
    }
    return 0
}

fn sm_is_lt(x: u64, y: u64) -> u64 {
    if (x < y) {
        return 1
    }
    return 0
}

fn sm_is_le(x: u64, y: u64) -> u64 {
    if (x <= y) {
        return 1
    }
    return 0
}

fn sm_mask(w: u64) -> u64 {
    if (w >= 64) {
        return 0xFFFFFFFFFFFFFFFF
    }
    return (1 << w) - 1
}

// v de w bits, son signe étendu à 64 bits (_signed, en complément à deux)
fn sm_sx(v: u64, w: u64) -> u64 {
    if (w >= 64 || w == 0) {
        return v
    }
    if (((v >> (w - 1)) & 1) == 1) {
        return v | (sm_mask(w) ^ 0xFFFFFFFFFFFFFFFF)
    }
    return v
}

// x < y, signés sur 64 bits
fn sm_slt(x: u64, y: u64) -> u64 {
    var sx: u64 = x ^ 0x8000000000000000
    var sy: u64 = y ^ 0x8000000000000000
    if (sx < sy) {
        return 1
    }
    return 0
}

fn sm_hash(h: u64, x: u64) -> u64 {
    var m: u64 = (h ^ x) * 0x9E3779B97F4A7C15
    return m ^ (m >> 29)
}

// --- les nombres larges (65 à 256 bits, P7b) -----------------------------------------------------
//
// Un nombre d'une largeur de plus de 64 bits s'écrit dans un u64 : tel quel s'il tient dans 64 bits
// (hors de la fenêtre SM_WTAG), sinon SM_WTAG | i, i son rang dans la réserve SM_WL (4 mots, le
// bas d'abord), où chaque valeur n'est qu'une fois. Deux nombres égaux s'écrivent donc pareil, et
// 0, 1, 2... restent 0, 1, 2 : les clés des dict de Python (une valeur, quelle que soit sa largeur).
// Le calcul se fait modulo 2^256, puis masqué à la largeur. Jusqu'à 64 bits, un nombre est le u64
// lui-même, comme avant. La réserve est projetée au premier nombre large.

const SM_WTAG = 0x5A5A5A5A00000000
const SM_WIDEST = 256
const SM_WCAP = 1048576                 // les nombres larges
const SM_WHCAP = 2097152                // leur table de hachage (puissance de 2)

global SM_WL: u64 = 0                   // 4 × SM_WCAP mots (mmap)
global SM_WH: u64 = 0                   // SM_WHCAP cases : rang + 1, 0 vide (mmap)
global SM_WN: u64 = 0

fn sm_wmap(bytes: u64) -> u64 {
    var m: i64 = sys_mmap(ptr<u8>(0), bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (m < 0) {
        return 0
    }
    return u64(m)
}

// 1 si e est un rang de la réserve
fn sm_wis(e: u64) -> u64 {
    if ((e >> 32) == (SM_WTAG >> 32) && (e & 0xFFFFFFFF) < SM_WN) {
        return 1
    }
    return 0
}

// les 4 mots du nombre e de w bits
fn sm_wget(e: u64, w: u64, out: ptr<u64>) {
    out[0] = e
    out[1] = 0
    out[2] = 0
    out[3] = 0
    if (w > 64 && w != SM_ARRAY && sm_wis(e) == 1) {
        var l: ptr<u64> = ptr<u64>(SM_WL)
        var at: u64 = (e & 0xFFFFFFFF) * 4
        for (var k: u64 = 0; k < 4; k += 1) {
            out[k] = l[at + k]
        }
    }
}

// les mots masqués à w bits
fn sm_wtrim(a: ptr<u64>, w: u64) {
    for (var k: u64 = 0; k < 4; k += 1) {
        var lo: u64 = k * 64
        if (w <= lo) {
            a[k] = 0
        } else if (w < lo + 64) {
            a[k] = a[k] & ((1 << (w - lo)) - 1)
        }
    }
}

// le nombre de w bits des mots a (masqués), écrit comme plus haut
fn sm_wput(a: ptr<u64>, w: u64) -> u64 {
    sm_wtrim(a, w)
    if (w <= 64) {
        return a[0]
    }
    if (a[1] == 0 && a[2] == 0 && a[3] == 0 && (a[0] >> 32) != (SM_WTAG >> 32)) {
        return a[0]
    }
    if (SM_WL == 0) {
        SM_WL = sm_wmap(32 * SM_WCAP)
        SM_WH = sm_wmap(8 * SM_WHCAP)
        if (SM_WL == 0 || SM_WH == 0) {
            SM_WL = 0
            if (sm_fail() == 1) {
                sm_say("mémoire épuisée")
            }
            return 0
        }
    }
    var l: ptr<u64> = ptr<u64>(SM_WL)
    var h: ptr<u64> = ptr<u64>(SM_WH)
    var hv: u64 = sm_hash(sm_hash(sm_hash(sm_hash(7, a[0]), a[1]), a[2]), a[3])
    var slot: u64 = hv & (SM_WHCAP - 1)
    while (h[slot] != 0) {
        var i: u64 = h[slot] - 1
        if (l[4 * i] == a[0] && l[4 * i + 1] == a[1] && l[4 * i + 2] == a[2] && l[4 * i + 3] == a[3]) {
            return SM_WTAG | i
        }
        slot = (slot + 1) & (SM_WHCAP - 1)
    }
    if (SM_WN >= SM_WCAP) {
        if (sm_fail() == 1) {
            sm_say("trop de nombres larges")
        }
        return 0
    }
    var n: u64 = SM_WN
    for (var k: u64 = 0; k < 4; k += 1) {
        l[4 * n + k] = a[k]
    }
    SM_WN += 1
    h[slot] = n + 1
    return SM_WTAG | n
}

// x + y de w bits (jusqu'à 64 : le u64, masqué plus tard comme avant)
fn sm_nadd(x: u64, y: u64, w: u64) -> u64 {
    if (w <= 64) {
        return x + y
    }
    var a: [u64; 4]
    var b: [u64; 4]
    sm_wget(x, w, &a[0])
    sm_wget(y, w, &b[0])
    var carry: u64 = 0
    for (var k: u64 = 0; k < 4; k += 1) {
        var s: u64 = a[k] + b[k]
        var c1: u64 = 0
        if (s < a[k]) {
            c1 = 1
        }
        var s2: u64 = s + carry
        if (s2 < s) {
            c1 = 1
        }
        a[k] = s2
        carry = c1
    }
    return sm_wput(&a[0], w)
}

// x * y de w bits, modulo 2^256 : des moitiés de 32 bits
fn sm_nmul(x: u64, y: u64, w: u64) -> u64 {
    if (w <= 64) {
        return x * y
    }
    var a: [u64; 4]
    var b: [u64; 4]
    sm_wget(x, w, &a[0])
    sm_wget(y, w, &b[0])
    var p: [u64; 8]
    var q: [u64; 8]
    var r: [u64; 8]
    for (var k: u64 = 0; k < 4; k += 1) {
        p[2 * k] = a[k] & 0xFFFFFFFF
        p[2 * k + 1] = a[k] >> 32
        q[2 * k] = b[k] & 0xFFFFFFFF
        q[2 * k + 1] = b[k] >> 32
        r[2 * k] = 0
        r[2 * k + 1] = 0
    }
    for (var i: u64 = 0; i < 8; i += 1) {
        var carry: u64 = 0
        for (var j: u64 = 0; i + j < 8; j += 1) {
            var t: u64 = r[i + j] + p[i] * q[j] + carry
            r[i + j] = t & 0xFFFFFFFF
            carry = t >> 32
        }
    }
    for (var k: u64 = 0; k < 4; k += 1) {
        a[k] = r[2 * k] | (r[2 * k + 1] << 32)
    }
    return sm_wput(&a[0], w)
}

// -x de w bits
fn sm_nneg(x: u64, w: u64) -> u64 {
    if (w <= 64) {
        return 0 - x
    }
    var a: [u64; 4]
    sm_wget(x, w, &a[0])
    var carry: u64 = 1
    for (var k: u64 = 0; k < 4; k += 1) {
        var s: u64 = (a[k] ^ 0xFFFFFFFFFFFFFFFF) + carry
        if (carry == 1 && s == 0) {
            carry = 1
        } else {
            carry = 0
        }
        a[k] = s
    }
    return sm_wput(&a[0], w)
}

// 2^w - 1
fn sm_nmask(w: u64) -> u64 {
    if (w <= 64) {
        return sm_mask(w)
    }
    var a: [u64; 4]
    for (var k: u64 = 0; k < 4; k += 1) {
        a[k] = 0xFFFFFFFFFFFFFFFF
    }
    return sm_wput(&a[0], w)
}

// (x de w bits) >> lo, masqué à size bits
fn sm_nshr(x: u64, lo: u64, w: u64, size: u64) -> u64 {
    if (w <= 64) {
        if (lo >= 64) {
            return 0
        }
        return (x >> lo) & sm_mask(size)
    }
    var a: [u64; 4]
    var r: [u64; 4]
    sm_wget(x, w, &a[0])
    var words: u64 = lo / 64
    var bits: u64 = lo % 64
    for (var k: u64 = 0; k < 4; k += 1) {
        var v: u64 = 0
        if (k + words < 4) {
            v = a[k + words] >> bits
            if (bits > 0 && k + words + 1 < 4) {
                v = v | (a[k + words + 1] << (64 - bits))
            }
        }
        r[k] = v
    }
    return sm_wput(&r[0], size)
}

// (h de wh bits) << wl | (l de wl bits), de wh + wl bits
fn sm_njoin(h: u64, wh: u64, l: u64, wl: u64) -> u64 {
    var w: u64 = wh + wl
    if (w <= 64) {
        if (wl >= 64) {
            return l
        }
        return (h << wl) | l
    }
    var a: [u64; 4]
    var b: [u64; 4]
    var r: [u64; 4]
    sm_wget(h, wh, &a[0])
    sm_wget(l, wl, &b[0])
    var words: u64 = wl / 64
    var bits: u64 = wl % 64
    for (var k: u64 = 0; k < 4; k += 1) {
        var v: u64 = 0
        if (k >= words) {
            v = a[k - words] << bits
            if (bits > 0 && k > words) {
                v = v | (a[k - words - 1] >> (64 - bits))
            }
        }
        r[k] = v | b[k]
    }
    return sm_wput(&r[0], w)
}

// le bit k du nombre x de w bits
fn sm_nbit(x: u64, w: u64, k: u64) -> u64 {
    if (w <= 64) {
        if (k >= 64) {
            return 0
        }
        return (x >> k) & 1
    }
    var a: [u64; 4]
    sm_wget(x, w, &a[0])
    return (a[k / 64] >> (k % 64)) & 1
}

// une largeur de plus de 64 bits qu'une opération ne connaît pas encore : SortError de Python
fn sm_wide_refused(w: u64) -> u64 {
    if (w != SM_ARRAY && w > 64) {
        if (sm_fail() == 1) {
            sm_say("largeur ")
            sm_say_u(w)
            sm_say(" : pas encore dans ir.cl")
        }
        return 1
    }
    return 0
}

// le nombre x en décimal (un large : ses 4 mots divisés par 10) ; sa largeur inconnue, un rang de la
// réserve est un large
fn sm_write_num(wr: ptr<Writer>, x: u64) {
    if (sm_wis(x) == 0) {
        write_u64(wr, x)
        return
    }
    var a: [u64; 8]
    var b: [u64; 4]
    sm_wget(x, 256, &b[0])
    for (var k: u64 = 0; k < 4; k += 1) {
        a[2 * k] = b[k] & 0xFFFFFFFF
        a[2 * k + 1] = b[k] >> 32
    }
    var d: [u8; 80]
    var n: u64 = 0
    var more: u64 = 1
    while (more == 1) {
        var rest: u64 = 0
        more = 0
        var k: u64 = 8
        while (k > 0) {
            k -= 1
            var cur: u64 = (rest << 32) | a[k]
            a[k] = cur / 10
            rest = cur % 10
            if (a[k] != 0) {
                more = 1
            }
        }
        d[n] = u8(48 + rest)
        n += 1
    }
    while (n > 0) {
        n -= 1
        write_byte(wr, d[n])
    }
}

// le nombre x de w bits en décimal : un large seulement au-delà de 64 bits
fn sm_write_numw(wr: ptr<Writer>, x: u64, w: u64) {
    if (w > 64 && w != SM_ARRAY) {
        sm_write_num(wr, x)
        return
    }
    write_u64(wr, x)
}

// en hexadécimal (show)
fn sm_write_hexnum(wr: ptr<Writer>, x: u64, w: u64) {
    if (w <= 64 || sm_wis(x) == 0) {
        sm_write_hex(wr, x)
        return
    }
    var a: [u64; 4]
    sm_wget(x, w, &a[0])
    var top: u64 = 3
    while (top > 0 && a[top] == 0) {
        top -= 1
    }
    sm_write_hex(wr, a[top])
    while (top > 0) {
        top -= 1
        for (var s: u64 = 16; s > 0; s -= 1) {
            var h: u64 = (a[top] >> ((s - 1) * 4)) & 15
            if (h < 10) {
                write_byte(wr, u8(48 + h))
            } else {
                write_byte(wr, u8(87 + h))
            }
        }
    }
}

// le masque d'un nombre de w bits, comme avant jusqu'à 64 ; un large est déjà masqué
fn sm_nmask64(w: u64) -> u64 {
    if (w <= 64) {
        return sm_mask(w)
    }
    return 0xFFFFFFFFFFFFFFFF
}

// --- les lignes ----------------------------------------------------------------------------------

fn sm_same(r: u64, o: u64, w: u64, st: u64, n: u64, num: u64) -> u64 {
    if (SM_OP[r] != o || SM_W[r] != w || SM_AN[r] != n || SM_NUM[r] != num) {
        return 0
    }
    var at: u64 = SM_AS[r]
    for (var k: u64 = 0; k < n; k += 1) {
        if (SM_ARGS[at + k] != SM_STK[st + k]) {
            return 0
        }
    }
    return 1
}

// _row : la ligne de (o, w, SM_STK[st..st + n], num, nm), faite si elle n'existe pas
fn sm_row(o: u64, w: u64, st: u64, n: u64, num: u64, nm: u64) -> u64 {
    if (SM_ERR != 0) {
        return 0
    }
    var wide: u64 = 0
    if (w != SM_ARRAY && w > 64) {
        wide = 1
        if (w <= SM_WIDEST && (o == SM_CONST || o == SM_VAR || o == SM_APP || o == SM_ITE || o == SM_EXTRACT || o == SM_CONCAT || o == SM_ADD || o == SM_MUL)) {
            wide = 0
        }
    }
    if (wide == 1) {
        if (sm_fail() == 1) {
            sm_say("largeur ")
            sm_say_u(w)
            sm_say(" : pas encore dans ir.cl")
        }
        return 0
    }
    var h: u64 = sm_hash(sm_hash(sm_hash(sm_hash(o, w), num), nm), n)
    for (var k: u64 = 0; k < n; k += 1) {
        h = sm_hash(h, SM_STK[st + k])
    }
    var slot: u64 = h & (SM_NH - 1)
    while (SM_HG[slot] == SM_GEN) {
        var r: u64 = SM_H[slot] - 1
        if (SM_NM[r] == nm && sm_same(r, o, w, st, n, num) == 1) {
            return r
        }
        slot = (slot + 1) & (SM_NH - 1)
    }
    if (SM_N >= SM_NR || SM_ARGN + n > SM_NA || SM_N * 2 >= SM_NH) {
        if (sm_fail() == 1) {
            sm_say("trop de termes")
        }
        return 0
    }
    var t: u64 = SM_N
    SM_N += 1
    SM_OP[t] = o
    SM_W[t] = w
    SM_NUM[t] = num
    SM_NM[t] = nm
    SM_AS[t] = SM_ARGN
    SM_AN[t] = n
    for (var j: u64 = 0; j < n; j += 1) {
        SM_ARGS[SM_ARGN + j] = SM_STK[st + j]
    }
    SM_ARGN += n
    SM_HG[slot] = SM_GEN
    SM_H[slot] = t + 1
    return t
}

fn sm_row1(o: u64, w: u64, a: u64, num: u64, nm: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    var r: u64 = sm_row(o, w, st, 1, num, nm)
    SM_SP = st
    return r
}

fn sm_row2(o: u64, w: u64, a: u64, b: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var r: u64 = sm_row(o, w, st, 2, 0, 0)
    SM_SP = st
    return r
}

fn sm_row3(o: u64, w: u64, a: u64, b: u64, c: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    sm_push(c)
    var r: u64 = sm_row(o, w, st, 3, 0, 0)
    SM_SP = st
    return r
}

// reset : chaque preuve recommence ses termes
fn sm_reset() {
    SM_GEN += 1
    SM_N = 0
    SM_ARGN = 0
    sm_clear()
}

// --- les noms ------------------------------------------------------------------------------------

fn sm_name(s: slice<u8>) -> u64 {
    if (s.len == 0) {
        return 0
    }
    var h: u64 = 0
    for (var j: u64 = 0; j < s.len; j += 1) {
        h = sm_hash(h, u64(s[j]))
    }
    var slot: u64 = h & (SM_NNH - 1)
    while (SM_NHT[slot] != 0) {
        var k: u64 = SM_NHT[slot]
        if (SM_NL[k] == s.len) {
            var same: u64 = 1
            for (var j: u64 = 0; j < s.len; j += 1) {
                if (SM_TX[SM_NS[k] + j] != s[j]) {
                    same = 0
                }
            }
            if (same == 1) {
                return k
            }
        }
        slot = (slot + 1) & (SM_NNH - 1)
    }
    if (SM_NNN * 2 >= SM_NNH || SM_TXN + s.len > SM_NTX) {
        if (sm_fail() == 1) {
            sm_say("trop de noms")
        }
        return 0
    }
    var id: u64 = SM_NNN
    SM_NNN += 1
    SM_NS[id] = SM_TXN
    SM_NL[id] = s.len
    for (var j: u64 = 0; j < s.len; j += 1) {
        SM_TX[SM_TXN + j] = s[j]
    }
    SM_TXN += s.len
    SM_NHT[slot] = id
    return id
}

fn sm_name_text(id: u64) -> slice<u8> {
    var start: u64 = SM_NS[id]
    var end: u64 = start + SM_NL[id]
    return SM_TX[start..end]
}

// --- les largeurs --------------------------------------------------------------------------------

// _bv : la largeur commune des bit-vecteurs SM_STK[st..st + n] ; une erreur sinon (0 rendu)
fn sm_bv(st: u64, n: u64) -> u64 {
    var w: u64 = SM_W[SM_STK[st]]
    var bad: u64 = 0
    if (w == 0 || w == SM_ARRAY) {
        bad = 1
    }
    for (var k: u64 = 0; k < n; k += 1) {
        if (SM_W[SM_STK[st + k]] != w) {
            bad = 1
        }
    }
    if (bad == 0) {
        return w
    }
    if (sm_fail() == 1) {
        sm_say("des largeurs différentes : ")
        for (var k: u64 = 0; k < n; k += 1) {
            if (k > 0) {
                sm_say(", ")
            }
            sm_say_w(SM_W[SM_STK[st + k]])
        }
    }
    return 0
}

fn sm_bv1(a: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    var w: u64 = sm_bv(st, 1)
    SM_SP = st
    return w
}

fn sm_bv2(a: u64, b: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var w: u64 = sm_bv(st, 2)
    SM_SP = st
    return w
}

// _truth : 1 si tous sont des valeurs de vérité
fn sm_truth(st: u64, n: u64) -> u64 {
    for (var k: u64 = 0; k < n; k += 1) {
        if (SM_W[SM_STK[st + k]] != SM_BOOL) {
            if (sm_fail() == 1) {
                sm_say("une valeur de vérité attendue")
            }
            return 0
        }
    }
    return 1
}

fn sm_truth1(a: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    var ok: u64 = sm_truth(st, 1)
    SM_SP = st
    return ok
}

// --- les feuilles --------------------------------------------------------------------------------

fn sm_const(v: u64, w: u64) -> u64 {
    if (w == SM_BOOL) {
        var b: u64 = 0
        if (v != 0) {
            b = 1
        }
        return sm_row(SM_CONST, SM_BOOL, 0, 0, b, 0)
    }
    if (w > 64 && w != SM_ARRAY) {                  // un nombre large : déjà écrit comme tel
        return sm_row(SM_CONST, w, 0, 0, v, 0)
    }
    return sm_row(SM_CONST, w, 0, 0, v & sm_mask(w), 0)
}

fn sm_true() -> u64 {
    return sm_const(1, SM_BOOL)
}

fn sm_false() -> u64 {
    return sm_const(0, SM_BOOL)
}

fn sm_var(nm: u64, w: u64) -> u64 {
    return sm_row(SM_VAR, w, 0, 0, 0, nm)
}

fn sm_memory(nm: u64) -> u64 {
    return sm_row(SM_MEM, SM_ARRAY, 0, 0, 0, nm)
}

fn sm_is_const(t: u64) -> u64 {
    if (SM_OP[t] == SM_CONST) {
        return 1
    }
    return 0
}

fn sm_is_true(t: u64) -> u64 {
    if (SM_OP[t] == SM_CONST && SM_W[t] == SM_BOOL && SM_NUM[t] == 1) {
        return 1
    }
    return 0
}

fn sm_is_false(t: u64) -> u64 {
    if (SM_OP[t] == SM_CONST && SM_W[t] == SM_BOOL && SM_NUM[t] == 0) {
        return 1
    }
    return 0
}

// --- les valeurs de vérité -----------------------------------------------------------------------

fn sm_not(a: u64) -> u64 {
    if (sm_truth1(a) == 0) {
        return 0
    }
    if (SM_OP[a] == SM_CONST) {
        return sm_const(1 - SM_NUM[a], SM_BOOL)
    }
    if (SM_OP[a] == SM_NOT) {
        return sm_arg(a, 0)
    }
    return sm_row1(SM_NOT, SM_BOOL, a, 0, 0)
}

// _junction : and (kind SM_AND) ou or (SM_OR) de SM_STK[st..st + n], aplati, sans doublons, trié
fn sm_junction(kind: u64, st: u64, n: u64) -> u64 {
    var absorbing: u64 = 1
    if (kind == SM_AND) {
        absorbing = 0
    }
    if (sm_truth(st, n) == 0) {
        return 0
    }
    var base: u64 = SM_SP
    for (var k: u64 = 0; k < n; k += 1) {
        sm_push(SM_STK[st + k])
    }
    SM_SGEN += 1
    SM_SLN = 0
    while (SM_SP > base && SM_ERR == 0) {
        SM_SP -= 1
        var x: u64 = SM_STK[SM_SP]
        if (SM_OP[x] == kind) {
            for (var j: u64 = 0; j < SM_AN[x]; j += 1) {
                sm_push(sm_arg(x, j))
            }
        } else if (SM_OP[x] == SM_CONST) {
            if (SM_NUM[x] == absorbing) {
                SM_SP = base
                return sm_const(absorbing, SM_BOOL)
            }
        } else if (SM_SG[x] != SM_SGEN) {
            SM_SG[x] = SM_SGEN
            SM_SL[SM_SLN] = x
            SM_SLN += 1
        }
    }
    SM_SP = base
    for (var k: u64 = 0; k < SM_SLN; k += 1) {
        var y: u64 = SM_SL[k]
        if (SM_OP[y] == SM_NOT && SM_SG[sm_arg(y, 0)] == SM_SGEN) {
            return sm_const(absorbing, SM_BOOL)
        }
    }
    if (SM_SLN == 0) {
        return sm_const(1 - absorbing, SM_BOOL)
    }
    if (SM_SLN == 1) {
        return SM_SL[0]
    }
    sm_sort(&SM_SL[0], SM_SLN)
    var m: u64 = SM_SLN
    for (var k: u64 = 0; k < m; k += 1) {
        sm_push(SM_SL[k])
    }
    var r: u64 = sm_row(kind, SM_BOOL, base, m, 0, 0)
    SM_SP = base
    return r
}

fn sm_and2(a: u64, b: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var r: u64 = sm_junction(SM_AND, st, 2)
    SM_SP = st
    return r
}

fn sm_or2(a: u64, b: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var r: u64 = sm_junction(SM_OR, st, 2)
    SM_SP = st
    return r
}

fn sm_ite(c: u64, a: u64, b: u64) -> u64 {
    if (sm_truth1(c) == 0) {
        return 0
    }
    if (SM_W[a] != SM_W[b]) {
        if (sm_fail() == 1) {
            sm_say("if : ")
            sm_say_w(SM_W[a])
            sm_say(" et ")
            sm_say_w(SM_W[b])
        }
        return 0
    }
    if (SM_OP[c] == SM_CONST) {
        if (SM_NUM[c] != 0) {
            return a
        }
        return b
    }
    if (a == b) {
        return a
    }
    if (SM_OP[c] == SM_NOT) {
        return sm_ite(sm_arg(c, 0), b, a)
    }
    if (SM_W[a] == SM_ARRAY) {
        return sm_row3(SM_ITE, SM_ARRAY, c, a, b)
    }
    if (SM_W[a] == SM_BOOL) {
        var yes: u64 = sm_and2(c, a)
        var no: u64 = sm_and2(sm_not(c), b)
        return sm_or2(yes, no)
    }
    return sm_row3(SM_ITE, SM_W[a], c, a, b)
}

fn sm_eq(a0: u64, b0: u64) -> u64 {
    var a: u64 = a0
    var b: u64 = b0
    if (a == b) {
        return sm_true()
    }
    var wa: u64 = SM_W[a]
    if (wa != SM_W[b]) {
        if (sm_fail() == 1) {
            sm_say("= : ")
            sm_say_w(wa)
            sm_say(" et ")
            sm_say_w(SM_W[b])
        }
        return 0
    }
    if (wa == SM_BOOL) {
        var both: u64 = sm_and2(a, b)
        var na: u64 = sm_not(a)
        var neither: u64 = sm_and2(na, sm_not(b))
        return sm_or2(both, neither)
    }
    if (wa == SM_ARRAY) {
        if (sm_fail() == 1) {
            sm_say("= sur des mémoires")
        }
        return 0
    }
    if (SM_OP[a] == SM_CONST && SM_OP[b] == SM_CONST) {
        return sm_const(sm_is_eq(SM_NUM[a], SM_NUM[b]), SM_BOOL)
    }
    if (SM_OP[a] == SM_CONST) {
        a = b0
        b = a0
    }
    if (SM_OP[b] == SM_CONST && SM_OP[a] == SM_ITE) {          // ite(c, x, y) = k, x et y constantes
        var x: u64 = sm_arg(a, 1)
        var y: u64 = sm_arg(a, 2)
        if (SM_OP[x] == SM_CONST && SM_OP[y] == SM_CONST) {
            var hit_x: u64 = sm_is_eq(SM_NUM[x], SM_NUM[b])
            var hit_y: u64 = sm_is_eq(SM_NUM[y], SM_NUM[b])
            if (hit_x == 1 && hit_y == 1) {
                return sm_const(1, SM_BOOL)
            }
            if (hit_x == 1) {
                return sm_arg(a, 0)
            }
            if (hit_y == 1) {
                return sm_not(sm_arg(a, 0))
            }
            return sm_false()
        }
    }
    var gap: u64 = sm_sub(a, b)
    if (SM_ERR != 0) {
        return 0
    }
    if (SM_OP[gap] == SM_CONST) {                           // a et b diffèrent d'une constante
        return sm_const(sm_is_eq(SM_NUM[gap], 0), SM_BOOL)
    }
    // a - b = termes + c : a = b quand les termes valent -c (a + 8 = a + 4n + 9 : 4n = -1)
    var c: u64 = 0
    if (SM_OP[gap] == SM_ADD && SM_OP[sm_arg(gap, 0)] == SM_CONST) {
        c = SM_NUM[sm_arg(gap, 0)]
    }
    var terms: u64 = gap
    if (c != 0) {
        terms = sm_add2(gap, sm_const(sm_nneg(c, wa), wa))
    }
    if (SM_OP[terms] == SM_MUL && SM_OP[sm_arg(terms, 0)] == SM_CONST && SM_NUM[sm_arg(terms, 0)] == sm_nmask(wa)) {
        return sm_eq(sm_arg(terms, 1), sm_const(c, wa))        // -x = -c : x = c
    }
    return sm_row2(SM_EQ, SM_BOOL, terms, sm_const(sm_nneg(c, wa), wa))
}

fn sm_ne(a: u64, b: u64) -> u64 {
    return sm_not(sm_eq(a, b))
}

// --- l'arithmétique ------------------------------------------------------------------------------

// _terms : t comme coef * (une somme) ; ses termes ajoutés à SM_CO, sa partie constante rendue
fn sm_terms(t: u64, coef: u64, w: u64) -> u64 {
    var o: u64 = SM_OP[t]
    if (o == SM_CONST) {
        return sm_nmul(coef, SM_NUM[t], w)
    }
    if (o == SM_ADD) {
        var s: u64 = 0
        for (var k: u64 = 0; k < SM_AN[t]; k += 1) {
            s = sm_nadd(s, sm_terms(sm_arg(t, k), coef, w), w)
        }
        return s
    }
    if (o == SM_MUL && SM_OP[sm_arg(t, 0)] == SM_CONST) {   // le produit d'une constante
        return sm_terms(sm_arg(t, 1), sm_nmul(coef, SM_NUM[sm_arg(t, 0)], w), w)
    }
    if (SM_CG[t] != SM_CGEN) {
        SM_CG[t] = SM_CGEN
        SM_CO[t] = 0
        SM_TL[SM_TLN] = t
        SM_TLN += 1
    }
    SM_CO[t] = sm_nadd(SM_CO[t], coef, w) & sm_nmask64(w)
    return 0
}

fn sm_scaled(c: u64, x: u64, w: u64) -> u64 {
    if (c == 1) {
        return x
    }
    return sm_row2(SM_MUL, w, sm_const(c, w), x)
}

// la somme de base et des termes de SM_TL : [base] + coef * terme, triés par ligne (add, mul)
fn sm_sum(base: u64, w: u64) -> u64 {
    sm_sort(&SM_TL[0], SM_TLN)
    var st: u64 = SM_SP
    sm_push(0)                                  // la place de la constante, devant
    var m: u64 = SM_TLN
    for (var k: u64 = 0; k < m; k += 1) {
        var x: u64 = SM_TL[k]
        if (SM_CO[x] != 0) {
            sm_push(sm_scaled(SM_CO[x], x, w))
        }
    }
    var first: u64 = st + 1
    if (base != 0) {
        first = st
        SM_STK[st] = sm_const(base, w)
    }
    var n: u64 = SM_SP - first
    var r: u64 = 0
    if (n == 0) {
        r = sm_const(0, w)
    } else if (n == 1) {
        r = SM_STK[first]
    } else {
        r = sm_row(SM_ADD, w, first, n, 0, 0)
    }
    SM_SP = st
    return r
}

fn sm_add(st: u64, n: u64) -> u64 {
    var w: u64 = sm_bv(st, n)
    if (SM_ERR != 0) {
        return 0
    }
    SM_CGEN += 1
    SM_TLN = 0
    var base: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        base = sm_nadd(base, sm_terms(SM_STK[st + k], 1, w), w)
    }
    return sm_sum(base & sm_nmask64(w), w)
}

fn sm_add2(a: u64, b: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var r: u64 = sm_add(st, 2)
    SM_SP = st
    return r
}

fn sm_neg(a: u64) -> u64 {
    var m1: u64 = sm_const(sm_nmask(SM_W[a]), SM_W[a])
    return sm_mul(m1, a)
}

fn sm_sub(a: u64, b: u64) -> u64 {
    var nb: u64 = sm_neg(b)
    return sm_add2(a, nb)
}

fn sm_mul(a0: u64, b0: u64) -> u64 {
    var w: u64 = sm_bv2(a0, b0)
    if (SM_ERR != 0) {
        return 0
    }
    var a: u64 = a0
    var b: u64 = b0
    if (SM_OP[b] == SM_CONST) {
        a = b0
        b = a0
    }
    if (SM_OP[a] == SM_CONST) {
        var k: u64 = SM_NUM[a]
        if (SM_OP[b] == SM_CONST) {
            return sm_const(sm_nmul(k, SM_NUM[b], w), w)
        }
        if (k == 0) {
            return sm_const(0, w)
        }
        if (k == 1) {
            return b
        }
        if (SM_OP[b] == SM_ADD || SM_OP[b] == SM_MUL) {      // distribué : une somme reste une somme
            SM_CGEN += 1
            SM_TLN = 0
            var base: u64 = sm_terms(b, k, w) & sm_nmask64(w)
            return sm_sum(base, w)
        }
        return sm_row2(SM_MUL, w, a, b)
    }
    if (a < b) {
        return sm_row2(SM_MUL, w, a, b)
    }
    return sm_row2(SM_MUL, w, b, a)
}

fn sm_fold(kind: u64, x: u64, y: u64) -> u64 {
    if (kind == SM_BAND) {
        return x & y
    }
    if (kind == SM_BOR) {
        return x | y
    }
    return x ^ y
}

// _bitwise : band, bor, bxor
fn sm_bitwise(kind: u64, a0: u64, b0: u64) -> u64 {
    var w: u64 = sm_bv2(a0, b0)
    if (SM_ERR != 0 || sm_wide_refused(w) == 1) {        // plus de 64 bits : pas encore
        return 0
    }
    var a: u64 = a0
    var b: u64 = b0
    if (SM_OP[a] == SM_CONST && SM_OP[b] == SM_CONST) {
        return sm_const(sm_fold(kind, SM_NUM[a], SM_NUM[b]), w)
    }
    if (SM_OP[a] == SM_CONST) {
        a = b0
        b = a0
    }
    if (SM_OP[b] == SM_CONST) {
        var k: u64 = SM_NUM[b]
        if (kind == SM_BAND && k == 0) {
            return b
        }
        if ((kind == SM_BAND && k == sm_mask(w)) || (kind != SM_BAND && k == 0)) {
            return a
        }
        if (kind == SM_BOR && k == sm_mask(w)) {
            return b
        }
    }
    if (a == b) {
        if (kind == SM_BXOR) {
            return sm_const(0, w)
        }
        return a
    }
    if (a < b) {
        return sm_row2(kind, w, a, b)
    }
    return sm_row2(kind, w, b, a)
}

fn sm_bnot(a: u64) -> u64 {
    var w: u64 = sm_bv1(a)
    if (SM_ERR != 0 || sm_wide_refused(w) == 1) {        // plus de 64 bits : pas encore
        return 0
    }
    if (SM_OP[a] == SM_CONST) {
        return sm_const(SM_NUM[a] ^ 0xFFFFFFFFFFFFFFFF, w)
    }
    if (SM_OP[a] == SM_BNOT) {
        return sm_arg(a, 0)
    }
    return sm_row1(SM_BNOT, w, a, 0, 0)
}

// v >> n, v signé sur 64 bits, n < 64
fn sm_sar(v: u64, n: u64) -> u64 {
    if ((v >> 63) == 1) {
        return ((v ^ 0xFFFFFFFFFFFFFFFF) >> n) ^ 0xFFFFFFFFFFFFFFFF
    }
    return v >> n
}

fn sm_shifted(kind: u64, v: u64, n: u64, w: u64) -> u64 {
    if (kind == SM_SHL) {
        if (n < w) {
            return (v << n) & sm_mask(w)
        }
        return 0
    }
    if (kind == SM_LSHR) {
        if (n < w) {
            return v >> n
        }
        return 0
    }
    var by: u64 = n
    if (by > w - 1) {
        by = w - 1
    }
    return sm_sar(sm_sx(v, w), by) & sm_mask(w)
}

// a << s, a >> s (SM_ASHR, signé) ou lshr ; un décalage de la largeur ou plus : 0, ou le signe
fn sm_shift(kind: u64, a: u64, s: u64) -> u64 {
    var w: u64 = sm_bv2(a, s)
    if (SM_ERR != 0 || sm_wide_refused(w) == 1) {        // plus de 64 bits : pas encore
        return 0
    }
    if (SM_OP[s] == SM_CONST) {
        var n: u64 = SM_NUM[s]
        if (SM_OP[a] == SM_CONST) {
            return sm_const(sm_shifted(kind, SM_NUM[a], n, w), w)
        }
        if (n == 0) {
            return a
        }
        if (kind == SM_SHL) {
            if (n >= w) {
                return sm_const(0, w)
            }
            return sm_mul(sm_const(1 << n, w), a)
        }
        if (kind == SM_LSHR) {
            if (n >= w) {
                return sm_const(0, w)
            }
            var zeros: u64 = sm_const(0, n)
            return sm_concat2(zeros, sm_extract(w - 1, n, a))
        }
        var by: u64 = n
        if (by > w - 1) {
            by = w - 1
        }
        return sm_sext(by, sm_extract(w - 1, by, a))
    }
    return sm_row2(kind, w, a, s)
}

// |x| d'un entier signé sur 64 bits
fn sm_abs(x: u64) -> u64 {
    if ((x >> 63) == 1) {
        return 0 - x
    }
    return x
}

fn sm_divided(kind: u64, x: u64, y: u64, w: u64) -> u64 {
    if (kind == SM_UDIV || kind == SM_UREM) {
        if (y == 0) {
            if (kind == SM_UDIV) {
                return sm_mask(w)
            }
            return x
        }
        if (kind == SM_UDIV) {
            var quotient: u64 = x / y
            return quotient
        }
        var remainder: u64 = x % y
        return remainder
    }
    var sx: u64 = sm_sx(x, w)
    var sy: u64 = sm_sx(y, w)
    if (sy == 0) {
        if (kind == SM_SDIV) {
            if ((sx >> 63) == 1) {
                return 1
            }
            return sm_mask(w)
        }
        return x
    }
    var mag_x: u64 = sm_abs(sx)
    var mag_y: u64 = sm_abs(sy)
    var q: u64 = mag_x / mag_y
    if (kind == SM_SDIV) {
        if ((sx >> 63) != (sy >> 63)) {
            return (0 - q) & sm_mask(w)
        }
        return q & sm_mask(w)
    }
    var r: u64 = sm_abs(sx) - q * sm_abs(sy)
    if ((sx >> 63) == 1) {
        return (0 - r) & sm_mask(w)
    }
    return r & sm_mask(w)
}

// udiv, urem, sdiv, srem ; par 0 comme SMT-LIB : udiv tout à 1, urem a, sdiv -1 ou 1, srem a
fn sm_division(kind: u64, a: u64, b: u64) -> u64 {
    var w: u64 = sm_bv2(a, b)
    if (SM_ERR != 0 || sm_wide_refused(w) == 1) {        // plus de 64 bits : pas encore
        return 0
    }
    if (SM_OP[a] == SM_CONST && SM_OP[b] == SM_CONST) {
        return sm_const(sm_divided(kind, SM_NUM[a], SM_NUM[b], w), w)
    }
    if (SM_OP[b] == SM_CONST && SM_NUM[b] == 1) {
        if (kind == SM_UDIV || kind == SM_SDIV) {
            return a
        }
        return sm_const(0, w)
    }
    return sm_row2(kind, w, a, b)
}

// x < y (ult, slt) ou x <= y (ule, sle) de deux constantes de w bits
fn sm_compared(kind: u64, x: u64, y: u64, w: u64) -> u64 {
    var p: u64 = x
    var q: u64 = y
    if (kind == SM_SLT || kind == SM_SLE) {
        p = sm_sx(x, w) ^ 0x8000000000000000
        q = sm_sx(y, w) ^ 0x8000000000000000
    }
    if (kind == SM_ULT || kind == SM_SLT) {
        return sm_is_lt(p, q)
    }
    return sm_is_le(p, q)
}

// _offset : a = r + c, c une constante : 1 (r fait : add des autres termes), 0 sinon
fn sm_has_offset(a: u64) -> u64 {
    if (SM_OP[a] != SM_ADD || SM_OP[sm_arg(a, 0)] != SM_CONST) {
        return 0
    }
    return 1
}

fn sm_offset_rest(a: u64) -> u64 {
    var st: u64 = SM_SP
    for (var k: u64 = 1; k < SM_AN[a]; k += 1) {
        sm_push(sm_arg(a, k))
    }
    var r: u64 = sm_add(st, SM_AN[a] - 1)
    SM_SP = st
    return r
}

// _within : r + c < k (modulo 2^w), a = r + c : r dans [-c, -c + k), un intervalle qui peut faire le tour
fn sm_within(a: u64, k: u64, w: u64) -> u64 {
    var r: u64 = sm_offset_rest(a)
    var c: u64 = SM_NUM[sm_arg(a, 0)]
    var lo: u64 = (0 - c) & sm_mask(w)
    var hi: u64 = lo + k                      // sur w + 1 bits : la retenue, à 64 bits
    var carry: u64 = 0
    if (w >= 64) {
        carry = sm_is_lt(hi, lo)
    }
    var fits: u64 = 0                         // hi <= 2^w
    var below: u64 = 0                        // hi < 2^w
    if (w >= 64) {
        if (carry == 0 || hi == 0) {
            fits = 1
        }
        below = sm_is_eq(carry, 0)
    } else {
        fits = sm_is_le(hi, (1 << w))
        below = sm_is_lt(hi, (1 << w))
    }
    if (fits == 1) {
        var above: u64 = 0
        if (lo != 0) {
            above = sm_not(sm_compare(SM_ULT, r, sm_const(lo, w)))
        } else {
            above = sm_true()
        }
        if (below == 1) {
            return sm_and2(above, sm_compare(SM_ULT, r, sm_const(hi, w)))
        }
        return above
    }
    var over: u64 = hi
    if (w < 64) {
        over = hi - (1 << w)
    }
    var first: u64 = sm_not(sm_compare(SM_ULT, r, sm_const(lo, w)))
    return sm_or2(first, sm_compare(SM_ULT, r, sm_const(over, w)))
}

// ult, ule, slt, sle
fn sm_compare(kind: u64, a: u64, b: u64) -> u64 {
    var w: u64 = sm_bv2(a, b)
    if (SM_ERR != 0 || sm_wide_refused(w) == 1) {        // plus de 64 bits : pas encore
        return 0
    }
    if (SM_OP[a] == SM_CONST && SM_OP[b] == SM_CONST) {
        return sm_const(sm_compared(kind, SM_NUM[a], SM_NUM[b], w), SM_BOOL)
    }
    if (a == b) {
        if (kind == SM_ULE || kind == SM_SLE) {
            return sm_true()
        }
        return sm_false()
    }
    var a_is: u64 = SM_NONE                            // la valeur d'une constante, SM_NONE sinon
    var b_is: u64 = SM_NONE
    if (SM_OP[a] == SM_CONST) {
        a_is = SM_NUM[a]
    }
    if (SM_OP[b] == SM_CONST) {
        b_is = SM_NUM[b]
    }
    var top: u64 = sm_mask(w)
    if (kind == SM_ULE && ((SM_OP[a] == SM_CONST && a_is == 0) || (SM_OP[b] == SM_CONST && b_is == top))) {
        return sm_true()                               // 0 <= b, a <= le plus grand
    }
    if (kind == SM_ULT && ((SM_OP[b] == SM_CONST && b_is == 0) || (SM_OP[a] == SM_CONST && a_is == top))) {
        return sm_false()                              // a < 0, le plus grand < b
    }
    if (kind == SM_ULE) {                              // a <= b : non b < a, une forme pour les deux
        return sm_not(sm_compare(SM_ULT, b, a))
    }
    if (kind == SM_ULT && SM_OP[b] == SM_CONST && sm_has_offset(a) == 1) {
        sm_offset_rest(a)                              // Python fait r en le demandant
        return sm_within(a, SM_NUM[b], w)
    }
    if (kind == SM_ULT && SM_OP[a] == SM_CONST && sm_has_offset(b) == 1) {   // k < r + c : non r + c < k + 1
        sm_offset_rest(b)
        return sm_not(sm_within(b, SM_NUM[a] + 1, w))
    }
    return sm_row2(kind, SM_BOOL, a, b)
}

// --- les bits ------------------------------------------------------------------------------------

fn sm_extract(hi: u64, lo: u64, a: u64) -> u64 {
    var w: u64 = sm_bv1(a)
    if (SM_ERR != 0) {
        return 0
    }
    if (lo > hi || hi >= w) {
        if (sm_fail() == 1) {
            sm_say("extract ")
            sm_say_u(hi)
            sm_say(" ")
            sm_say_u(lo)
            sm_say(" de ")
            sm_say_w(w)
            sm_say(" bits")
        }
        return 0
    }
    if (lo == 0 && hi == w - 1) {
        return a
    }
    var size: u64 = hi - lo + 1
    var o: u64 = SM_OP[a]
    if (o == SM_CONST) {
        return sm_const(sm_nshr(SM_NUM[a], lo, w, size), size)
    }
    if (o == SM_EXTRACT) {
        var inner: u64 = SM_NUM[a]
        return sm_extract(hi + inner, lo + inner, sm_arg(a, 0))
    }
    if (o == SM_CONCAT) {                              // les parties qu'il couvre
        var st: u64 = SM_SP
        var top: u64 = w
        for (var k: u64 = 0; k < SM_AN[a]; k += 1) {
            var x: u64 = sm_arg(a, k)
            var bottom: u64 = top - SM_W[x]
            if (bottom <= hi && top - 1 >= lo) {
                var h: u64 = top - 1
                if (hi < h) {
                    h = hi
                }
                var l: u64 = bottom
                if (lo > l) {
                    l = lo
                }
                sm_push(sm_extract(h - bottom, l - bottom, x))
            }
            top = bottom
        }
        var r: u64 = sm_concat(st, SM_SP - st)
        SM_SP = st
        return r
    }
    if (o == SM_SEXT) {
        var inner: u64 = sm_arg(a, 0)
        if (hi < SM_W[inner]) {
            return sm_extract(hi, lo, inner)
        }
    }
    if (o == SM_ITE) {                                 // l'ite de deux constantes
        var x: u64 = sm_arg(a, 1)
        var y: u64 = sm_arg(a, 2)
        if (SM_OP[x] == SM_CONST && SM_OP[y] == SM_CONST) {
            var ex: u64 = sm_extract(hi, lo, x)
            return sm_ite(sm_arg(a, 0), ex, sm_extract(hi, lo, y))
        }
    }
    return sm_row1(SM_EXTRACT, size, a, lo, 0)
}

// _joined : high et low en un terme, quand ils le sont (deux constantes, deux tranches voisines)
fn sm_joined(high: u64, low: u64) -> u64 {
    if (SM_OP[high] == SM_CONST && SM_OP[low] == SM_CONST) {
        var w: u64 = SM_W[high] + SM_W[low]
        return sm_const(sm_njoin(SM_NUM[high], SM_W[high], SM_NUM[low], SM_W[low]), w)
    }
    if (SM_OP[high] == SM_EXTRACT && SM_OP[low] == SM_EXTRACT && sm_arg(high, 0) == sm_arg(low, 0)) {
        if (SM_NUM[high] == SM_NUM[low] + SM_W[low]) {
            return sm_extract(SM_NUM[high] + SM_W[high] - 1, SM_NUM[low], sm_arg(low, 0))
        }
    }
    return SM_NONE
}

fn sm_concat_part(part: u64, first: u64) {
    if (SM_SP > first) {
        var joined: u64 = sm_joined(SM_STK[SM_SP - 1], part)
        if (joined != SM_NONE) {
            SM_STK[SM_SP - 1] = joined
            return
        }
    }
    sm_push(part)
}

// les termes côte à côte, le premier les bits hauts
fn sm_concat(st: u64, n: u64) -> u64 {
    var first: u64 = SM_SP
    for (var k: u64 = 0; k < n; k += 1) {
        var x: u64 = SM_STK[st + k]
        sm_bv1(x)
        if (SM_ERR != 0) {
            SM_SP = first
            return 0
        }
        if (SM_OP[x] == SM_CONCAT) {
            for (var j: u64 = 0; j < SM_AN[x]; j += 1) {
                sm_concat_part(sm_arg(x, j), first)
            }
        } else {
            sm_concat_part(x, first)
        }
    }
    var m: u64 = SM_SP - first
    if (m == 1) {
        var only: u64 = SM_STK[first]
        SM_SP = first
        return only
    }
    var w: u64 = 0
    for (var k: u64 = 0; k < m; k += 1) {
        w += SM_W[SM_STK[first + k]]
    }
    var r: u64 = sm_row(SM_CONCAT, w, first, m, 0, 0)
    SM_SP = first
    return r
}

fn sm_concat2(a: u64, b: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var r: u64 = sm_concat(st, 2)
    SM_SP = st
    return r
}

fn sm_zext(n: u64, a: u64) -> u64 {
    if (n == 0) {
        return a
    }
    return sm_concat2(sm_const(0, n), a)
}

fn sm_sext(n: u64, a: u64) -> u64 {
    var w: u64 = sm_bv1(a)
    if (SM_ERR != 0) {
        return 0
    }
    if (n == 0) {
        return a
    }
    if (sm_wide_refused(w + n) == 1) {
        return 0
    }
    if (SM_OP[a] == SM_CONST) {
        return sm_const(sm_sx(SM_NUM[a], w), w + n)
    }
    return sm_row1(SM_SEXT, w + n, a, n, 0)
}

// --- les mémoires et les fonctions inconnues -----------------------------------------------------

fn sm_store(m: u64, at: u64, value: u64) -> u64 {
    if (SM_W[m] != SM_ARRAY || SM_W[at] != 64 || SM_W[value] != 8) {
        if (sm_fail() == 1) {
            sm_say("store : une mémoire, une adresse de 64 bits, un octet")
        }
        return 0
    }
    return sm_row3(SM_STORE, SM_ARRAY, m, at, value)
}

// l'octet de m à `at`, à travers les stores et les if de m
fn sm_select(m0: u64, at: u64) -> u64 {
    if (SM_W[m0] != SM_ARRAY || SM_W[at] != 64) {
        if (sm_fail() == 1) {
            sm_say("select : une mémoire, une adresse de 64 bits")
        }
        return 0
    }
    var st: u64 = SM_SP                         // les chemins (l'adresse écrite est `at`, l'octet écrit)
    var value: u64 = SM_NONE
    var m: u64 = m0
    while (SM_OP[m] == SM_STORE && SM_ERR == 0) {
        var hit: u64 = sm_eq(sm_arg(m, 1), at)
        if (sm_is_true(hit) == 1) {
            value = sm_arg(m, 2)
            break
        }
        if (sm_is_false(hit) == 0) {
            sm_push(hit)
            sm_push(sm_arg(m, 2))
        }
        m = sm_arg(m, 0)
    }
    if (value == SM_NONE && SM_OP[m] == SM_ITE) {
        var yes: u64 = sm_select(sm_arg(m, 1), at)
        var no: u64 = sm_select(sm_arg(m, 2), at)
        value = sm_ite(sm_arg(m, 0), yes, no)
    } else if (value == SM_NONE) {
        value = sm_row2(SM_SELECT, 8, m, at)
    }
    while (SM_SP > st) {
        SM_SP -= 2
        value = sm_ite(SM_STK[SM_SP], SM_STK[SM_SP + 1], value)
    }
    SM_SP = st
    return value
}

// une opération laissée inconnue : les mêmes opérandes donnent le même résultat (w SM_BOOL : un test)
fn sm_app(nm: u64, st: u64, n: u64, w: u64) -> u64 {
    return sm_row(SM_APP, w, st, n, 0, nm)
}

// une mémoire que fait une fonction inconnue (un extern qui écrit)
fn sm_app_memory(nm: u64, st: u64, n: u64) -> u64 {
    return sm_row(SM_APPM, SM_ARRAY, st, n, 0, nm)
}

// rebuild : un terme comme t sur d'autres arguments, SM_STK[st..st + n]
fn sm_rebuild(t: u64, st: u64, n: u64) -> u64 {
    var o: u64 = SM_OP[t]
    var x: u64 = SM_STK[st]
    if (o == SM_NOT) {
        return sm_not(x)
    }
    if (o == SM_AND || o == SM_OR) {
        return sm_junction(o, st, n)
    }
    if (o == SM_ITE) {
        return sm_ite(x, SM_STK[st + 1], SM_STK[st + 2])
    }
    if (o == SM_EQ) {
        return sm_eq(x, SM_STK[st + 1])
    }
    if (o == SM_ADD) {
        return sm_add(st, n)
    }
    if (o == SM_MUL) {
        return sm_mul(x, SM_STK[st + 1])
    }
    if (o == SM_BAND || o == SM_BOR || o == SM_BXOR) {
        return sm_bitwise(o, x, SM_STK[st + 1])
    }
    if (o == SM_BNOT) {
        return sm_bnot(x)
    }
    if (o == SM_EXTRACT) {
        return sm_extract(SM_NUM[t] + SM_W[t] - 1, SM_NUM[t], x)
    }
    if (o == SM_CONCAT) {
        return sm_concat(st, n)
    }
    if (o == SM_SEXT) {
        return sm_sext(SM_NUM[t], x)
    }
    if (o == SM_SELECT) {
        return sm_select(x, SM_STK[st + 1])
    }
    if (o == SM_STORE) {
        return sm_store(x, SM_STK[st + 1], SM_STK[st + 2])
    }
    if (o == SM_APP) {
        return sm_app(SM_NM[t], st, n, SM_W[t])
    }
    if (o == SM_APPM) {
        return sm_app_memory(SM_NM[t], st, n)
    }
    if (o == SM_SHL || o == SM_LSHR || o == SM_ASHR) {
        return sm_shift(o, x, SM_STK[st + 1])
    }
    if (o >= SM_UDIV && o <= SM_SREM) {
        return sm_division(o, x, SM_STK[st + 1])
    }
    return sm_compare(o, x, SM_STK[st + 1])
}

fn sm_again(x: u64) -> u64 {
    if (SM_DG[x] == SM_DGEN) {
        return SM_DV[x]
    }
    var n: u64 = SM_AN[x]
    var made: u64 = x
    if (n > 0) {
        var st: u64 = SM_SP
        var changed: u64 = 0
        for (var k: u64 = 0; k < n; k += 1) {
            var y: u64 = sm_again(sm_arg(x, k))
            sm_push(y)
            if (y != sm_arg(x, k)) {
                changed = 1
            }
        }
        if (changed == 1) {
            made = sm_rebuild(x, st, n)
        }
        SM_SP = st
    }
    SM_DG[x] = SM_DGEN
    SM_DV[x] = made
    return made
}

// t avec `new` à la place de `old`, récrit
fn sm_substitute(t: u64, old: u64, new: u64) -> u64 {
    SM_DGEN += 1
    SM_DG[old] = SM_DGEN
    SM_DV[old] = new
    return sm_again(t)
}

// --- les valeurs ---------------------------------------------------------------------------------

// Values vide : les variables, les octets lus et les appels à 0
fn sm_values_reset() {
    SM_VGEN += 1
    SM_MHGEN += 1
    SM_MKN = 0
    SM_EN = 0
}

fn sm_values_var(x: u64, v: u64) {
    SM_VG[x] = SM_VGEN
    SM_VV[x] = v
}

// la case de la clé SM_STK[st..st + n] ; SM_MHG[case] != SM_MHGEN : absente
fn sm_map_slot(st: u64, n: u64) -> u64 {
    var h: u64 = n
    for (var k: u64 = 0; k < n; k += 1) {
        h = sm_hash(h, SM_STK[st + k])
    }
    var slot: u64 = h & (SM_NMH - 1)
    while (SM_MHG[slot] == SM_MHGEN) {
        var e: u64 = SM_MH[slot]
        if (SM_EL[e] == n) {
            var same: u64 = 1
            for (var k: u64 = 0; k < n; k += 1) {
                if (SM_MK[SM_ES[e] + k] != SM_STK[st + k]) {
                    same = 0
                }
            }
            if (same == 1) {
                return slot
            }
        }
        slot = (slot + 1) & (SM_NMH - 1)
    }
    return slot
}

fn sm_map_get(st: u64, n: u64) -> u64 {
    var slot: u64 = sm_map_slot(st, n)
    if (SM_MHG[slot] != SM_MHGEN) {
        return 0
    }
    return SM_EV[SM_MH[slot]]
}

fn sm_map_put(st: u64, n: u64, v: u64) {
    var slot: u64 = sm_map_slot(st, n)
    if (SM_MHG[slot] == SM_MHGEN) {
        SM_EV[SM_MH[slot]] = v
        return
    }
    if (SM_EN >= SM_NME || SM_MKN + n > SM_NMK || SM_EN * 2 >= SM_NMH) {
        if (sm_fail() == 1) {
            sm_say("trop de valeurs")
        }
        return
    }
    var e: u64 = SM_EN
    SM_EN += 1
    SM_ES[e] = SM_MKN
    SM_EL[e] = n
    SM_EV[e] = v
    for (var k: u64 = 0; k < n; k += 1) {
        SM_MK[SM_MKN + k] = SM_STK[st + k]
    }
    SM_MKN += n
    SM_MHG[slot] = SM_MHGEN
    SM_MH[slot] = e
}

// values.bytes[(m, at)] = v
fn sm_values_byte(m: u64, at: u64, v: u64) {
    var st: u64 = SM_SP
    sm_push(0)
    sm_push(m)
    sm_push(at)
    sm_map_put(st, 3, v)
    SM_SP = st
}

fn sm_byte_of(m: u64, at: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(0)
    sm_push(m)
    sm_push(at)
    var v: u64 = sm_map_get(st, 3)
    SM_SP = st
    return v
}

// values.calls[(nom, SM_STK[st..st + n])] = v
fn sm_values_call(nm: u64, st: u64, n: u64, v: u64) {
    var k0: u64 = SM_SP
    sm_push(1)
    sm_push(nm)
    for (var k: u64 = 0; k < n; k += 1) {
        sm_push(SM_STK[st + k])
    }
    sm_map_put(k0, n + 2, v)
    SM_SP = k0
}

// une nouvelle évaluation : rien n'est encore connu (le memo de Python)
fn sm_memo_reset() {
    SM_MGEN += 1
}

// _byte : l'octet à `at` de la mémoire m (ses stores, ses if), sous les valeurs
fn sm_byte(m0: u64, at: u64) -> u64 {
    var m: u64 = m0
    while (SM_ERR == 0) {
        var o: u64 = SM_OP[m]
        if (o == SM_STORE) {
            if (sm_evaluate(sm_arg(m, 1)) == at) {
                return sm_evaluate(sm_arg(m, 2))
            }
            m = sm_arg(m, 0)
        } else if (o == SM_ITE) {
            if (sm_evaluate(sm_arg(m, 0)) != 0) {
                m = sm_arg(m, 1)
            } else {
                m = sm_arg(m, 2)
            }
        } else {                                    // la mémoire de l'entrée, ou celle d'un extern
            return sm_byte_of(m, at)
        }
    }
    return 0
}

fn sm_mv(x: u64, k: u64) -> u64 {
    return SM_MV[sm_arg(x, k)]
}

fn sm_value(x: u64) -> u64 {
    var o: u64 = SM_OP[x]
    var w: u64 = SM_W[x]
    var n: u64 = SM_AN[x]
    if (o == SM_CONST) {
        return SM_NUM[x]
    }
    if (o == SM_VAR) {
        if (SM_VG[x] == SM_VGEN) {
            return SM_VV[x]
        }
        return 0
    }
    if (o == SM_MEM || o == SM_STORE || o == SM_APPM) {
        return x                                    // une mémoire : lue par sm_byte
    }
    if (o == SM_NOT) {
        return 1 - sm_mv(x, 0)
    }
    if (o == SM_AND || o == SM_OR) {
        var all: u64 = 1
        var any: u64 = 0
        for (var k: u64 = 0; k < n; k += 1) {
            if (sm_mv(x, k) != 0) {
                any = 1
            } else {
                all = 0
            }
        }
        if (o == SM_AND) {
            return all
        }
        return any
    }
    if (o == SM_ITE) {
        if (sm_mv(x, 0) != 0) {
            return sm_mv(x, 1)
        }
        return sm_mv(x, 2)
    }
    if (o == SM_EQ) {
        return sm_is_eq(sm_mv(x, 0), sm_mv(x, 1))
    }
    if (o == SM_ADD) {
        var s: u64 = 0
        for (var k: u64 = 0; k < n; k += 1) {
            s = sm_nadd(s, sm_mv(x, k), w)
        }
        return s & sm_nmask64(w)
    }
    if (o == SM_MUL) {
        return sm_nmul(sm_mv(x, 0), sm_mv(x, 1), w) & sm_nmask64(w)
    }
    if (o == SM_BAND || o == SM_BOR || o == SM_BXOR) {
        return sm_fold(o, sm_mv(x, 0), sm_mv(x, 1))
    }
    if (o == SM_BNOT) {
        return (sm_mv(x, 0) ^ 0xFFFFFFFFFFFFFFFF) & sm_mask(w)
    }
    if (o == SM_SHL || o == SM_LSHR || o == SM_ASHR) {
        return sm_shifted(o, sm_mv(x, 0), sm_mv(x, 1), w)
    }
    if (o >= SM_UDIV && o <= SM_SREM) {
        return sm_divided(o, sm_mv(x, 0), sm_mv(x, 1), w)
    }
    if (o >= SM_ULT && o <= SM_SLE) {
        return sm_compared(o, sm_mv(x, 0), sm_mv(x, 1), SM_W[sm_arg(x, 0)])
    }
    if (o == SM_EXTRACT) {
        return sm_nshr(sm_mv(x, 0), SM_NUM[x], SM_W[sm_arg(x, 0)], w)
    }
    if (o == SM_CONCAT) {
        var v: u64 = 0
        var vw: u64 = 0
        for (var k: u64 = 0; k < n; k += 1) {
            var pw: u64 = SM_W[sm_arg(x, k)]
            v = sm_njoin(v, vw, sm_mv(x, k), pw)
            vw += pw
        }
        return v
    }
    if (o == SM_SEXT) {
        return sm_sx(sm_mv(x, 0), w - SM_NUM[x]) & sm_mask(w)
    }
    if (o == SM_SELECT) {
        return sm_byte(sm_mv(x, 0), sm_mv(x, 1))
    }
    if (o == SM_APP) {
        var st: u64 = SM_SP
        sm_push(1)
        sm_push(SM_NM[x])
        for (var k: u64 = 0; k < n; k += 1) {
            sm_push(sm_mv(x, k))
        }
        var v: u64 = sm_map_get(st, n + 2)
        SM_SP = st
        return v
    }
    if (sm_fail() == 1) {
        sm_say("opération ")
        sm_say_u(o)
    }
    return 0
}

// la valeur de t (une valeur de vérité : 0 ou 1) ; ses arguments d'abord, sans récursion
fn sm_evaluate(t: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(t)
    while (SM_SP > st && SM_ERR == 0) {
        SM_SP -= 1
        var x: u64 = SM_STK[SM_SP]
        if (SM_MG[x] != SM_MGEN) {
            var mark: u64 = SM_SP
            sm_push(x)
            for (var k: u64 = 0; k < SM_AN[x]; k += 1) {
                var y: u64 = sm_arg(x, k)
                if (SM_MG[y] != SM_MGEN) {
                    sm_push(y)
                }
            }
            if (SM_SP == mark + 1) {
                SM_SP = mark
                var v: u64 = sm_value(x)
                SM_MG[x] = SM_MGEN
                SM_MV[x] = v
            }
        }
    }
    SM_SP = st
    return SM_MV[t]
}

// --- show : t en forme préfixe (la trace, les messages) ------------------------------------------

fn sm_op_name(o: u64) -> slice<u8> {
    var names: slice<u8> = "const  var    mem    not    and    or     ite    =      +      *      &      |      ^      ~      <<     lshr   >>     udiv   urem   sdiv   srem   ult    ule    slt    sle    extractconcat sext   select store  app    appm   "
    var k: u64 = o * 7
    var n: u64 = 7
    while (n > 0 && names[k + n - 1] == ' ') {
        n -= 1
    }
    return names[k..k + n]
}

fn sm_write_hex(w: ptr<Writer>, x: u64) {
    var d: [u8; 16]
    var n: u64 = 0
    var v: u64 = x
    if (v == 0) {
        write_byte(w, '0')
        return
    }
    while (v > 0) {
        var h: u64 = v & 15
        if (h < 10) {
            d[n] = u8(48 + h)
        } else {
            d[n] = u8(87 + h)
        }
        v = v >> 4
        n += 1
    }
    while (n > 0) {
        n -= 1
        write_byte(w, d[n])
    }
}

fn sm_show(w: ptr<Writer>, t: u64, depth: u64) {
    var o: u64 = SM_OP[t]
    if (o == SM_CONST) {
        if (SM_W[t] == SM_BOOL) {
            if (SM_NUM[t] != 0) {
                write_str(w, "true")
            } else {
                write_str(w, "false")
            }
            return
        }
        write_byte(w, '#')
        sm_write_hexnum(w, SM_NUM[t], SM_W[t])
        write_byte(w, ':')
        write_u64(w, SM_W[t])
        return
    }
    if (o == SM_VAR || o == SM_MEM) {
        write_str(w, sm_name_text(SM_NM[t]))
        return
    }
    if (depth == 0) {
        write_str(w, "…")
        return
    }
    write_byte(w, '(')
    if (o == SM_APP || o == SM_APPM) {
        write_str(w, sm_name_text(SM_NM[t]))
    } else {
        write_str(w, sm_op_name(o))
    }
    if (o == SM_EXTRACT || o == SM_SEXT) {
        write_byte(w, ' ')
        write_u64(w, SM_NUM[t])
    }
    write_byte(w, ' ')
    for (var k: u64 = 0; k < SM_AN[t]; k += 1) {
        if (k > 0) {
            write_byte(w, ' ')
        }
        sm_show(w, sm_arg(t, k), depth - 1)
    }
    write_byte(w, ')')
}
