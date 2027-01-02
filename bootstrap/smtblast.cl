// bootstrap/smtblast.cl : les questions de --validate, en cpu-lang 0 (#931, P3).
//
// Le portage ligne à ligne de src/cpu_lang/smtblast.py. Une question passe par trois étapes :
// la réécriture des termes (smt.cl) ; toutes les valeurs à 0, puis le dernier modèle ; les bits
// (chaque opération son circuit, une porte partagée quand elle revient) et le CDCL de smtsat.cl.
// Les mémoires et les fonctions inconnues passent aux bits par la réduction d'Ackermann.
//
// Les solveurs (Solver de Python) se numérotent ; chacun a son circuit (son _Blaster), gardé d'une
// question à l'autre. Leurs variables partagent une seule numérotation : dans un circuit, elles
// gardent l'ordre de Python, et seul cet ordre compte (le cône d'une question est trié, puis
// renuméroté pour son solveur SAT). Les clauses d'une porte se refont depuis sa sorte (et, ou
// exclusif) et ses entrées, dans l'ordre de Python.
//
// Les modèles (Values de Python) se gardent dans une réserve (sb_v*) : le modèle évalué est chargé
// dans les tables de smt.cl (sm_values_*).

import smt
import smtsat

const SB_NV = 1048576                   // variables de tous les circuits
const SB_NP = 4194304                   // les mots de littéraux
const SB_NO = 262144                    // les mots des termes (out) : table de hachage
const SB_NG = 2097152                   // les portes : table de hachage, pleine à moitié au plus
const SB_NS = 4096                      // solveurs
const SB_NE = 65536                    // groupes, lectures, variables, listes
const SB_NLP = 262144
const SB_NVP = 1048576                 // la réserve des modèles
const SB_NVAL = 65536

// --- les variables des circuits ---------------------------------------------------------------

global SB_N: u64 = 1                    // la variable 1 est vraie
global SB_GK: [u64; SB_NV]              // 0 libre, 1 et, 2 ou exclusif
global SB_GA: [u64; SB_NV]              // ses entrées (des littéraux)
global SB_GB: [u64; SB_NV]

// les portes déjà faites : (sorte, a, b) -> littéral
global SB_HK: [u64; SB_NG]
global SB_HA: [u64; SB_NG]
global SB_HB: [u64; SB_NG]
global SB_HG: [u64; SB_NG]
global SB_HGEN: [u64; SB_NG]

// les mots : SB_P[début..début + n]
global SB_P: [u64; SB_NP]
global SB_PTOP: u64 = 0

// out : (circuit, terme) -> mot
global SB_OB: [u64; SB_NO]
global SB_OT: [u64; SB_NO]
global SB_OS: [u64; SB_NO]
global SB_OL: [u64; SB_NO]
global SB_OGEN: [u64; SB_NO]

global SB_GEN: u64 = 1                  // la génération des tables (sb_reset)
global SB_FULL: u64 = 0

// les groupes de lectures (par mémoire) et d'appels (par nom et nombre d'opérandes) d'un circuit,
// dans l'ordre où Python les crée ; leurs éléments à la suite
global SB_GRK: [u64; SB_NE]             // 0 lectures, 1 appels
global SB_GR1: [u64; SB_NE]             // la mémoire ; le nom
global SB_GR2: [u64; SB_NE]             // ; le nombre d'opérandes
global SB_GRN: [u64; SB_NE]             // le groupe suivant du même circuit et de la même sorte
global SB_GRF: [u64; SB_NE]             // premier et dernier élément
global SB_GRL: [u64; SB_NE]
global SB_GRC: u64 = 1
global SB_EL: [u64; SB_NE]              // un élément : sa ligne, le suivant
global SB_ELN: [u64; SB_NE]
global SB_ELC: u64 = 1

// les listes qui grandissent (assertions, marques, variables d'un circuit)
global SB_LS: [u64; SB_NE]
global SB_LN: [u64; SB_NE]
global SB_LC: [u64; SB_NE]
global SB_LP: [u64; SB_NLP]
global SB_LTOP: u64 = 0
global SB_LCOUNT: u64 = 0

// un solveur (et son circuit)
global SB_SC: u64 = 0                   // solveurs
global SB_BUDGET: [u64; SB_NS]
global SB_ASSERT: [u64; SB_NS]          // liste des assertions
global SB_MARKS: [u64; SB_NS]
global SB_VARS: [u64; SB_NS]            // liste des variables du circuit
global SB_READS: [u64; SB_NS]           // premier groupe de lectures, dernier
global SB_READS_L: [u64; SB_NS]
global SB_CALLS: [u64; SB_NS]
global SB_CALLS_L: [u64; SB_NS]
global SB_LOOSE: [u64; SB_NS]           // 0, ou le nom de l'extern (loose de Python)
global SB_RKIND: [u64; SB_NS]           // pourquoi unknown : 0 rien, 1 le budget, 2 loose
global SB_RNAME: [u64; SB_NS]
global SB_CONFL: [u64; SB_NS]
global SB_MODEL: [u64; SB_NS]           // un modèle de la réserve, SM_NONE sans
global SB_LAST: [u64; SB_NS]

// --- la réserve des modèles : des enregistrements (0, x, v), (1, m, at, v), (2, nom, n, a..., v)

global SB_VP: [u64; SB_NVP]
global SB_VTOP: u64 = 0
global SB_VS: [u64; SB_NVAL]
global SB_VN: [u64; SB_NVAL]
global SB_VC: u64 = 0
global SB_VOPEN: u64 = 0                // le modèle en cours d'écriture

// --- le cône d'une question

global SB_SEEN: [u64; SB_NV]            // vue à la génération SB_SGEN (le cône, renuméroté)
global SB_CNUM: [u64; SB_NV]
global SB_SGEN: u64 = 0
global SB_ORD: [u64; SB_NV]
global SB_ORDN: u64 = 0
global SB_TODO: [u64; SB_NV]
global SB_TODON: u64 = 0
global SB_USED: [u64; SB_NE]            // (x, y, when) à la suite
global SB_USEDN: u64 = 0
global SB_PAIRX: [u64; SB_NO]           // les paires déjà tentées
global SB_PAIRY: [u64; SB_NO]
global SB_PAIRG: [u64; SB_NO]
global SB_PGEN: u64 = 0
global SB_GN: u64 = 0                   // les portes, les mots et les paires entrés : leurs tables
global SB_ON: u64 = 0                   // restent pleines à moitié au plus (sinon « trop de … »)
global SB_PN: u64 = 0
global SB_INSIDE: [u64; SB_NE]

fn sb_fail_full(what: slice<u8>) {
    if (SB_FULL == 0) {
        SB_FULL = 1
        if (sm_fail() == 1) {
            sm_say("trop de ")
            sm_say(what)
        }
    }
}

// tout oublier (avec les termes : chaque preuve recommence)
fn sb_reset() {
    SB_GEN += 1
    SB_GN = 0
    SB_ON = 0
    SB_N = 1
    SB_PTOP = 0
    SB_GRC = 1
    SB_ELC = 1
    SB_LTOP = 0
    SB_LCOUNT = 0
    SB_SC = 0
    SB_VTOP = 0
    SB_VC = 1                           // le modèle 0 : vide (Values())
    SB_VS[0] = 0
    SB_VN[0] = 0
    SB_FULL = 0
}

// --- les listes -------------------------------------------------------------------------------

fn sb_list() -> u64 {
    if (SB_LCOUNT >= SB_NE) {
        sb_fail_full("listes")
        return 0
    }
    var l: u64 = SB_LCOUNT
    SB_LCOUNT += 1
    SB_LS[l] = 0
    SB_LN[l] = 0
    SB_LC[l] = 0
    return l
}

fn sb_append(l: u64, x: u64) {
    if (SB_LN[l] == SB_LC[l]) {
        var cap: u64 = 2 * SB_LC[l]
        if (cap < 8) {
            cap = 8
        }
        if (SB_LTOP + cap > SB_NLP) {
            sb_fail_full("listes")
            return
        }
        var from: u64 = SB_LS[l]
        for (var k: u64 = 0; k < SB_LN[l]; k += 1) {
            SB_LP[SB_LTOP + k] = SB_LP[from + k]
        }
        SB_LS[l] = SB_LTOP
        SB_LC[l] = cap
        SB_LTOP += cap
    }
    SB_LP[SB_LS[l] + SB_LN[l]] = x
    SB_LN[l] += 1
}

fn sb_item(l: u64, k: u64) -> u64 {
    return SB_LP[SB_LS[l] + k]
}

// --- les modèles ------------------------------------------------------------------------------

fn sb_vput(x: u64) {
    if (SB_VTOP >= SB_NVP) {
        sb_fail_full("valeurs")
        return
    }
    SB_VP[SB_VTOP] = x
    SB_VTOP += 1
}

// un modèle neuf, écrit à la suite jusqu'à sb_vclose
fn sb_vopen() -> u64 {
    if (SB_VC >= SB_NVAL) {
        sb_fail_full("modèles")
        return 0
    }
    var v: u64 = SB_VC
    SB_VC += 1
    SB_VS[v] = SB_VTOP
    SB_VOPEN = v
    return v
}

fn sb_vclose() {
    SB_VN[SB_VOPEN] = SB_VTOP - SB_VS[SB_VOPEN]
}

// les enregistrements du modèle v recopiés dans celui qui s'écrit
fn sb_vcopy(v: u64) {
    var at: u64 = SB_VS[v]
    for (var k: u64 = 0; k < SB_VN[v]; k += 1) {
        sb_vput(SB_VP[at + k])
    }
}

// le modèle v dans les tables de smt.cl : l'évaluation le lit (le dernier enregistrement l'emporte)
fn sb_vload(v: u64) {
    sm_values_reset()
    var k: u64 = SB_VS[v]
    var end: u64 = k + SB_VN[v]
    while (k < end) {
        var kind: u64 = SB_VP[k]
        if (kind == 0) {
            sm_values_var(SB_VP[k + 1], SB_VP[k + 2])
            k += 3
        } else if (kind == 1) {
            sm_values_byte(SB_VP[k + 1], SB_VP[k + 2], SB_VP[k + 3])
            k += 4
        } else {
            var n: u64 = SB_VP[k + 2]
            var st: u64 = SM_SP
            for (var j: u64 = 0; j < n; j += 1) {
                sm_push(SB_VP[k + 3 + j])
            }
            sm_values_call(SB_VP[k + 1], st, n, SB_VP[k + 3 + n])
            SM_SP = st
            k += 4 + n
        }
    }
}

// t.evaluate(t, v) : la valeur de t sous le modèle v (un memo neuf)
fn sb_eval(t: u64, v: u64) -> u64 {
    sb_vload(v)
    sm_memo_reset()
    return sm_evaluate(t)
}

// --- les mots ---------------------------------------------------------------------------------

fn sb_alloc(n: u64) -> u64 {
    if (SB_PTOP + n > SB_NP) {
        sb_fail_full("bits")
        return 0
    }
    var at: u64 = SB_PTOP
    SB_PTOP += n
    return at
}

fn sb_const_word(lit: u64, n: u64) -> u64 {
    var at: u64 = sb_alloc(n)
    for (var k: u64 = 0; k < n; k += 1) {
        SB_P[at + k] = lit
    }
    return at
}

fn sb_copy_word(from: u64, n: u64) -> u64 {
    var at: u64 = sb_alloc(n)
    for (var k: u64 = 0; k < n; k += 1) {
        SB_P[at + k] = SB_P[from + k]
    }
    return at
}

// --- les portes -------------------------------------------------------------------------------

// fresh : un littéral neuf ; sa sorte de porte et ses entrées (ses dépendances)
fn sb_fresh(kind: u64, a: u64, b: u64) -> u64 {
    if (SB_N + 1 >= SB_NV) {
        sb_fail_full("variables")
        return ST_FALSE
    }
    SB_N += 1
    SB_GK[SB_N] = kind
    SB_GA[SB_N] = a
    SB_GB[SB_N] = b
    return 2 * SB_N
}

fn sb_gate(kind: u64, a: u64, b: u64) -> u64 {
    var lo: u64 = a
    var hi: u64 = b
    if (b < a) {
        lo = b
        hi = a
    }
    var h: u64 = sm_hash(sm_hash(kind, lo), hi)
    var slot: u64 = h & (SB_NG - 1)
    while (SB_HGEN[slot] == SB_GEN) {
        if (SB_HK[slot] == kind && SB_HA[slot] == lo && SB_HB[slot] == hi) {
            return SB_HG[slot]
        }
        slot = (slot + 1) & (SB_NG - 1)
    }
    if (2 * (SB_GN + 1) >= SB_NG) {
        sb_fail_full("portes")
        return ST_FALSE
    }
    SB_GN += 1
    var g: u64 = sb_fresh(kind, a, b)
    SB_HGEN[slot] = SB_GEN
    SB_HK[slot] = kind
    SB_HA[slot] = lo
    SB_HB[slot] = hi
    SB_HG[slot] = g
    return g
}

fn sb_and2(a: u64, b: u64) -> u64 {
    if (a == ST_FALSE || b == ST_FALSE || a == (b ^ 1)) {
        return ST_FALSE
    }
    if (a == ST_TRUE || a == b) {
        return b
    }
    if (b == ST_TRUE) {
        return a
    }
    return sb_gate(1, a, b)
}

fn sb_or2(a: u64, b: u64) -> u64 {
    return sb_and2(a ^ 1, b ^ 1) ^ 1
}

fn sb_xor2(a0: u64, b0: u64) -> u64 {
    var sign: u64 = (a0 & 1) ^ (b0 & 1)
    var a: u64 = a0 & 0xFFFFFFFFFFFFFFFE
    var b: u64 = b0 & 0xFFFFFFFFFFFFFFFE
    if (a == ST_TRUE) {
        return b ^ sign ^ 1
    }
    if (b == ST_TRUE) {
        return a ^ sign ^ 1
    }
    if (a == b) {
        return ST_FALSE ^ sign
    }
    return sb_gate(2, a, b) ^ sign
}

fn sb_mux(c: u64, x: u64, y: u64) -> u64 {
    if (c == ST_TRUE || x == y) {
        return x
    }
    if (c == ST_FALSE) {
        return y
    }
    var yes: u64 = sb_and2(c, x)
    return sb_or2(yes, sb_and2(c ^ 1, y))
}

fn sb_all_of(at: u64, n: u64) -> u64 {
    var g: u64 = ST_TRUE
    for (var k: u64 = 0; k < n; k += 1) {
        g = sb_and2(g, SB_P[at + k])
    }
    return g
}

fn sb_any_of(at: u64, n: u64) -> u64 {
    var g: u64 = ST_FALSE
    for (var k: u64 = 0; k < n; k += 1) {
        g = sb_or2(g, SB_P[at + k])
    }
    return g
}

// --- les mots (le bit bas d'abord) ------------------------------------------------------------

// a + b + carry, sur n bits : un mot neuf
fn sb_added(a: u64, b: u64, n: u64, carry0: u64) -> u64 {
    var out: u64 = sb_alloc(n)
    var carry: u64 = carry0
    for (var k: u64 = 0; k < n; k += 1) {
        var x: u64 = SB_P[a + k]
        var y: u64 = SB_P[b + k]
        var half: u64 = sb_xor2(x, y)
        SB_P[out + k] = sb_xor2(half, carry)
        var both: u64 = sb_and2(x, y)
        carry = sb_or2(both, sb_and2(carry, half))
    }
    return out
}

fn sb_flipped(a: u64, n: u64) -> u64 {
    var out: u64 = sb_alloc(n)
    for (var k: u64 = 0; k < n; k += 1) {
        SB_P[out + k] = SB_P[a + k] ^ 1
    }
    return out
}

fn sb_negated(a: u64, n: u64) -> u64 {
    var inv: u64 = sb_flipped(a, n)
    return sb_added(inv, sb_const_word(ST_FALSE, n), n, ST_TRUE)
}

fn sb_subtracted(a: u64, b: u64, n: u64) -> u64 {
    return sb_added(a, sb_flipped(b, n), n, ST_TRUE)
}

fn sb_multiplied(a: u64, b: u64, w: u64) -> u64 {
    var out: u64 = sb_const_word(ST_FALSE, w)
    for (var i: u64 = 0; i < w; i += 1) {
        var y: u64 = SB_P[b + i]
        if (y != ST_FALSE) {
            var row: u64 = sb_const_word(ST_FALSE, w)
            for (var k: u64 = 0; k < w - i; k += 1) {
                SB_P[row + i + k] = sb_and2(SB_P[a + k], y)
            }
            out = sb_added(out, row, w, ST_FALSE)
        }
    }
    return out
}

// a < b, non signés
fn sb_below(a: u64, b: u64, n: u64) -> u64 {
    var less: u64 = ST_FALSE
    for (var k: u64 = 0; k < n; k += 1) {
        var x: u64 = SB_P[a + k]
        var y: u64 = SB_P[b + k]
        var lt: u64 = sb_and2(x ^ 1, y)
        var eqb: u64 = sb_xor2(x, y) ^ 1
        less = sb_or2(lt, sb_and2(eqb, less))
    }
    return less
}

fn sb_same(a: u64, b: u64, n: u64) -> u64 {
    var d: u64 = sb_alloc(n)
    for (var k: u64 = 0; k < n; k += 1) {
        SB_P[d + k] = sb_xor2(SB_P[a + k], SB_P[b + k]) ^ 1
    }
    return sb_all_of(d, n)
}

fn sb_shifted(kind: u64, a: u64, s: u64, w: u64) -> u64 {
    var fill: u64 = ST_FALSE
    if (kind == SM_ASHR) {
        fill = SB_P[a + w - 1]
    }
    var now: u64 = a
    var over: u64 = sb_alloc(w)
    var on: u64 = 0
    for (var k: u64 = 0; k < w; k += 1) {
        var bit: u64 = SB_P[s + k]
        if (k >= 63 || (1 << k) >= w) {
            SB_P[over + on] = bit
            on += 1
        } else {
            var step: u64 = 1 << k
            var moved: u64 = sb_alloc(w)
            for (var j: u64 = 0; j < w; j += 1) {
                if (kind == SM_SHL) {
                    if (j < step) {
                        SB_P[moved + j] = ST_FALSE
                    } else {
                        SB_P[moved + j] = SB_P[now + j - step]
                    }
                } else if (j + step < w) {
                    SB_P[moved + j] = SB_P[now + j + step]
                } else {
                    SB_P[moved + j] = fill
                }
            }
            var next: u64 = sb_alloc(w)
            for (var j: u64 = 0; j < w; j += 1) {
                SB_P[next + j] = sb_mux(bit, SB_P[moved + j], SB_P[now + j])
            }
            now = next
        }
    }
    var beyond: u64 = sb_any_of(over, on)
    var out: u64 = sb_alloc(w)
    for (var j: u64 = 0; j < w; j += 1) {
        SB_P[out + j] = sb_mux(beyond, fill, SB_P[now + j])
    }
    return out
}

// quotient et reste non signés (par restauration) ; par 0 : tout à 1 et a. Le quotient rendu, le
// reste dans SB_REST
global SB_REST: u64 = 0

fn sb_divided(a: u64, b: u64, w: u64) -> u64 {
    var r: u64 = sb_const_word(ST_FALSE, w)
    var q: u64 = sb_const_word(ST_FALSE, w)
    var wide: u64 = sb_alloc(w + 1)
    for (var k: u64 = 0; k < w; k += 1) {
        SB_P[wide + k] = SB_P[b + k]
    }
    SB_P[wide + w] = ST_FALSE
    var i: u64 = w
    while (i > 0) {
        i -= 1
        var longer: u64 = sb_alloc(w + 1)
        SB_P[longer] = SB_P[a + i]
        for (var k: u64 = 0; k < w; k += 1) {
            SB_P[longer + 1 + k] = SB_P[r + k]
        }
        var fits: u64 = sb_below(longer, wide, w + 1) ^ 1
        var less: u64 = sb_subtracted(longer, wide, w + 1)
        var next: u64 = sb_alloc(w)
        for (var k: u64 = 0; k < w; k += 1) {
            SB_P[next + k] = sb_mux(fits, SB_P[less + k], SB_P[longer + k])
        }
        r = next
        SB_P[q + i] = fits
    }
    SB_REST = r
    return q
}

fn sb_absolute(a: u64, w: u64) -> u64 {
    var neg: u64 = sb_negated(a, w)
    var out: u64 = sb_alloc(w)
    var sign: u64 = SB_P[a + w - 1]
    for (var k: u64 = 0; k < w; k += 1) {
        SB_P[out + k] = sb_mux(sign, SB_P[neg + k], SB_P[a + k])
    }
    return out
}

fn sb_signed_divided(kind: u64, a: u64, b: u64, w: u64) -> u64 {
    var sa: u64 = SB_P[a + w - 1]
    var sgb: u64 = SB_P[b + w - 1]
    var aa: u64 = sb_absolute(a, w)
    var q: u64 = sb_divided(aa, sb_absolute(b, w), w)
    var r: u64 = SB_REST
    var flip: u64 = sa
    var x: u64 = r
    if (kind == SM_SDIV) {
        flip = sb_xor2(sa, sgb)
        x = q
    }
    var neg: u64 = sb_negated(x, w)
    var out: u64 = sb_alloc(w)
    for (var k: u64 = 0; k < w; k += 1) {
        SB_P[out + k] = sb_mux(flip, SB_P[neg + k], SB_P[x + k])
    }
    return out
}

fn sb_popcount(x: u64) -> u64 {
    var n: u64 = 0
    var v: u64 = x
    while (v != 0) {
        n += v & 1
        v = v >> 1
    }
    return n
}

// --- les termes -------------------------------------------------------------------------------

// la case de (circuit, terme) dans out ; SB_OGEN[case] != SB_GEN : absent
fn sb_oslot(sv: u64, x: u64) -> u64 {
    var slot: u64 = sm_hash(sv, x) & (SB_NO - 1)
    while (SB_OGEN[slot] == SB_GEN) {
        if (SB_OB[slot] == sv && SB_OT[slot] == x) {
            return slot
        }
        slot = (slot + 1) & (SB_NO - 1)
    }
    return slot
}

fn sb_has(sv: u64, x: u64) -> u64 {
    if (SB_OGEN[sb_oslot(sv, x)] == SB_GEN) {
        return 1
    }
    return 0
}

// le mot de x (déjà fait) ; sa longueur dans SB_OL[sb_oslot(...)]
fn sb_out(sv: u64, x: u64) -> u64 {
    return SB_OS[sb_oslot(sv, x)]
}

fn sb_outn(sv: u64, x: u64) -> u64 {
    return SB_OL[sb_oslot(sv, x)]
}

// l'élément suivant d'un groupe (reads.setdefault(base, []).append(x)) : son groupe cherché ou fait
fn sb_group_add(sv: u64, kind: u64, k1: u64, k2: u64, x: u64) {
    var g: u64 = SB_READS[sv]
    if (kind == 1) {
        g = SB_CALLS[sv]
    }
    while (g != 0 && (SB_GR1[g] != k1 || SB_GR2[g] != k2)) {
        g = SB_GRN[g]
    }
    if (g == 0) {
        if (SB_GRC >= SB_NE) {
            sb_fail_full("groupes")
            return
        }
        g = SB_GRC
        SB_GRC += 1
        SB_GRK[g] = kind
        SB_GR1[g] = k1
        SB_GR2[g] = k2
        SB_GRN[g] = 0
        SB_GRF[g] = 0
        SB_GRL[g] = 0
        if (kind == 0) {
            if (SB_READS[sv] == 0) {
                SB_READS[sv] = g
            } else {
                SB_GRN[SB_READS_L[sv]] = g
            }
            SB_READS_L[sv] = g
        } else {
            if (SB_CALLS[sv] == 0) {
                SB_CALLS[sv] = g
            } else {
                SB_GRN[SB_CALLS_L[sv]] = g
            }
            SB_CALLS_L[sv] = g
        }
    }
    if (SB_ELC >= SB_NE) {
        sb_fail_full("lectures")
        return
    }
    var e: u64 = SB_ELC
    SB_ELC += 1
    SB_EL[e] = x
    SB_ELN[e] = 0
    if (SB_GRF[g] == 0) {
        SB_GRF[g] = e
    } else {
        SB_ELN[SB_GRL[g]] = e
    }
    SB_GRL[g] = e
}

// made : les bits de x, ses arguments déjà faits ; le mot rendu, sa longueur dans SB_MADEN
global SB_MADEN: u64 = 0

fn sb_fresh_word(n: u64) -> u64 {
    var at: u64 = sb_alloc(n)
    for (var k: u64 = 0; k < n; k += 1) {
        SB_P[at + k] = sb_fresh(0, 0, 0)
    }
    return at
}

fn sb_arg_word(sv: u64, x: u64, k: u64) -> u64 {
    return sb_out(sv, sm_arg(x, k))
}

fn sb_made(sv: u64, x: u64) -> u64 {
    var o: u64 = SM_OP[x]
    var w: u64 = SM_W[x]
    if (w == 0 || w == SM_ARRAY) {
        w = 1
    }
    SB_MADEN = w
    if (o == SM_CONST) {
        var at: u64 = sb_alloc(w)
        for (var k: u64 = 0; k < w; k += 1) {
            if (sm_nbit(SM_NUM[x], w, k) == 1) {
                SB_P[at + k] = ST_TRUE
            } else {
                SB_P[at + k] = ST_FALSE
            }
        }
        return at
    }
    if (o == SM_VAR) {
        sb_append(SB_VARS[sv], x)
        return sb_fresh_word(w)
    }
    if (o == SM_NOT) {
        var one: u64 = sb_alloc(1)
        SB_P[one] = SB_P[sb_arg_word(sv, x, 0)] ^ 1
        return one
    }
    if (o == SM_AND || o == SM_OR) {
        var firsts: u64 = sb_alloc(SM_AN[x])
        for (var k: u64 = 0; k < SM_AN[x]; k += 1) {
            SB_P[firsts + k] = SB_P[sb_arg_word(sv, x, k)]
        }
        var g: u64 = sb_alloc(1)
        if (o == SM_AND) {
            SB_P[g] = sb_all_of(firsts, SM_AN[x])
        } else {
            SB_P[g] = sb_any_of(firsts, SM_AN[x])
        }
        return g
    }
    var a0: u64 = 0
    var a1: u64 = 0
    if (SM_AN[x] > 0 && o != SM_SELECT && o != SM_APP) {
        a0 = sb_arg_word(sv, x, 0)
    }
    if (SM_AN[x] > 1 && o != SM_SELECT && o != SM_APP) {
        a1 = sb_arg_word(sv, x, 1)
    }
    if (o == SM_ITE) {
        var c: u64 = SB_P[a0]
        var p: u64 = a1
        var q: u64 = sb_arg_word(sv, x, 2)
        var out: u64 = sb_alloc(w)
        for (var k: u64 = 0; k < w; k += 1) {
            SB_P[out + k] = sb_mux(c, SB_P[p + k], SB_P[q + k])
        }
        return out
    }
    if (o == SM_EQ) {
        var g: u64 = sb_alloc(1)
        SB_P[g] = sb_same(a0, a1, sb_outn(sv, sm_arg(x, 0)))
        return g
    }
    if (o == SM_ADD) {
        var total: u64 = a0
        for (var k: u64 = 1; k < SM_AN[x]; k += 1) {
            total = sb_added(total, sb_arg_word(sv, x, k), w, ST_FALSE)
        }
        return total
    }
    if (o == SM_MUL && SM_OP[sm_arg(x, 0)] == SM_CONST) {     // une constante : ses bits, ou ceux de son opposé
        var k: u64 = SM_NUM[sm_arg(x, 0)]
        var minus: u64 = sm_nneg(k, w) & sm_nmask64(w)
        if (sb_npopcount(minus, w) < sb_npopcount(k, w)) {
            var bits: u64 = sb_alloc(w)
            for (var i: u64 = 0; i < w; i += 1) {
                if (sm_nbit(minus, w, i) == 1) {
                    SB_P[bits + i] = ST_TRUE
                } else {
                    SB_P[bits + i] = ST_FALSE
                }
            }
            return sb_negated(sb_multiplied(a1, bits, w), w)
        }
        return sb_multiplied(a1, a0, w)
    }
    if (o == SM_MUL) {
        return sb_multiplied(a0, a1, w)
    }
    if (o == SM_BAND || o == SM_BOR || o == SM_BXOR) {
        var out: u64 = sb_alloc(w)
        for (var k: u64 = 0; k < w; k += 1) {
            var p: u64 = SB_P[a0 + k]
            var q: u64 = SB_P[a1 + k]
            if (o == SM_BAND) {
                SB_P[out + k] = sb_and2(p, q)
            } else if (o == SM_BOR) {
                SB_P[out + k] = sb_or2(p, q)
            } else {
                SB_P[out + k] = sb_xor2(p, q)
            }
        }
        return out
    }
    if (o == SM_BNOT) {
        return sb_flipped(a0, w)
    }
    if (o == SM_SHL || o == SM_LSHR || o == SM_ASHR) {
        return sb_shifted(o, a0, a1, w)
    }
    if (o == SM_UDIV || o == SM_UREM) {
        var q: u64 = sb_divided(a0, a1, w)
        if (o == SM_UDIV) {
            return q
        }
        return SB_REST
    }
    if (o == SM_SDIV || o == SM_SREM) {
        return sb_signed_divided(o, a0, a1, w)
    }
    if (o >= SM_ULT && o <= SM_SLE) {
        var n: u64 = sb_outn(sv, sm_arg(x, 0))
        var p: u64 = a0
        var q: u64 = a1
        if (o == SM_SLT || o == SM_SLE) {                   // le bit de signe retourné
            p = sb_copy_word(a0, n)
            SB_P[p + n - 1] = SB_P[p + n - 1] ^ 1
            q = sb_copy_word(a1, n)
            SB_P[q + n - 1] = SB_P[q + n - 1] ^ 1
        }
        var g: u64 = sb_alloc(1)
        if (o == SM_ULT || o == SM_SLT) {
            SB_P[g] = sb_below(p, q, n)
        } else {
            SB_P[g] = sb_below(q, p, n) ^ 1
        }
        return g
    }
    if (o == SM_EXTRACT) {
        return a0 + SM_NUM[x]
    }
    if (o == SM_CONCAT) {
        var out: u64 = sb_alloc(w)
        var at: u64 = 0
        var k: u64 = SM_AN[x]
        while (k > 0) {
            k -= 1
            var y: u64 = sm_arg(x, k)
            var yw: u64 = sb_out(sv, y)
            for (var j: u64 = 0; j < SM_W[y]; j += 1) {
                SB_P[out + at] = SB_P[yw + j]
                at += 1
            }
        }
        return out
    }
    if (o == SM_SEXT) {
        var inner: u64 = w - SM_NUM[x]
        var out: u64 = sb_alloc(w)
        for (var k: u64 = 0; k < w; k += 1) {
            if (k < inner) {
                SB_P[out + k] = SB_P[a0 + k]
            } else {
                SB_P[out + k] = SB_P[a0 + inner - 1]
            }
        }
        return out
    }
    if (o == SM_SELECT) {
        sb_group_add(sv, 0, sm_arg(x, 0), 0, x)
        SB_MADEN = 8
        return sb_fresh_word(8)
    }
    if (o == SM_APP) {
        sb_group_add(sv, 1, SM_NM[x], SM_AN[x], x)
        return sb_fresh_word(w)
    }
    if (sm_fail() == 1) {
        sm_say("pas de bits pour ")
        sm_say(sm_op_name(o))
    }
    return sb_const_word(ST_FALSE, w)
}

// word : les bits de term, ses arguments d'abord (sans récursion : de longues chaînes de if)
fn sb_word(sv: u64, term: u64) -> u64 {
    var base: u64 = SB_TODON
    SB_TODO[SB_TODON] = term
    SB_TODON += 1
    while (SB_TODON > base && SM_ERR == 0) {
        var x: u64 = SB_TODO[SB_TODON - 1]
        if (sb_has(sv, x) == 1) {
            SB_TODON -= 1
        } else {
            var pending: u64 = 0
            if (SM_OP[x] != SM_SELECT && SM_OP[x] != SM_APP) {     // une adresse : seulement comparée
                for (var k: u64 = 0; k < SM_AN[x]; k += 1) {
                    var y: u64 = sm_arg(x, k)
                    if (sb_has(sv, y) == 0) {
                        if (SB_TODON >= SB_NV) {
                            sb_fail_full("termes en attente")
                            SB_TODON = base
                            return 0
                        }
                        SB_TODO[SB_TODON] = y
                        SB_TODON += 1
                        pending = 1
                    }
                }
            }
            if (pending == 0) {
                SB_TODON -= 1
                var made: u64 = sb_made(sv, x)
                var slot: u64 = sb_oslot(sv, x)
                if (2 * (SB_ON + 1) >= SB_NO) {
                    sb_fail_full("mots")
                    SB_TODON = base
                    return 0
                }
                SB_ON += 1
                SB_OGEN[slot] = SB_GEN
                SB_OB[slot] = sv
                SB_OT[slot] = x
                SB_OS[slot] = made
                SB_OL[slot] = SB_MADEN
            }
        }
    }
    SB_TODON = base
    if (SM_ERR != 0) {
        return 0
    }
    return sb_out(sv, term)
}

fn sb_truth(sv: u64, term: u64) -> u64 {
    return SB_P[sb_word(sv, term)]
}

// tied : le littéral de `même adresse` (mêmes opérandes) de deux lectures (appels)
fn sb_tied(sv: u64, x: u64, y: u64) -> u64 {
    var sameness: u64 = 0
    if (SM_OP[x] == SM_SELECT) {
        sameness = sm_eq(sm_arg(x, 1), sm_arg(y, 1))
    } else {
        var st: u64 = SM_SP
        for (var k: u64 = 0; k < SM_AN[x]; k += 1) {
            sm_push(sm_eq(sm_arg(x, k), sm_arg(y, k)))
        }
        sameness = sm_junction(SM_AND, st, SM_AN[x])
        SM_SP = st
    }
    if (sm_is_false(sameness) == 1) {
        return ST_FALSE
    }
    return sb_truth(sv, sameness)
}

// --- le cône : le solveur SAT d'une question ----------------------------------------------------

fn sb_seen(v: u64) -> u64 {
    if (v == 1 || SB_SEEN[v] == SB_SGEN) {
        return 1
    }
    return 0
}

// reach : les variables SB_TODO[from..SB_TODON] (triées, sans doublons), puis ce dont elles dépendent
fn sb_reach(from: u64) {
    var k: u64 = SB_ORDN
    for (var j: u64 = from; j < SB_TODON; j += 1) {
        var v: u64 = SB_TODO[j]
        if (sb_seen(v) == 0) {
            SB_SEEN[v] = SB_SGEN
            SB_ORD[SB_ORDN] = v
            SB_ORDN += 1
        }
    }
    SB_TODON = from
    while (k < SB_ORDN) {
        var v: u64 = SB_ORD[k]
        if (SB_GK[v] != 0) {
            var a: u64 = SB_GA[v] >> 1
            if (sb_seen(a) == 0) {
                SB_SEEN[a] = SB_SGEN
                SB_ORD[SB_ORDN] = a
                SB_ORDN += 1
            }
            var b: u64 = SB_GB[v] >> 1
            if (sb_seen(b) == 0) {
                SB_SEEN[b] = SB_SGEN
                SB_ORD[SB_ORDN] = b
                SB_ORDN += 1
            }
        }
        k += 1
    }
}

// les variables à atteindre : triées, sans doublons
fn sb_todo_sorted(from: u64) {
    var n: u64 = SB_TODON - from
    sm_sort(&SB_TODO[from], n)
    var m: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        if (k == 0 || SB_TODO[from + k] != SB_TODO[from + k - 1]) {
            SB_TODO[from + m] = SB_TODO[from + k]
            m += 1
        }
    }
    SB_TODON = from + m
}

fn sb_todo_push(v: u64) {
    SB_TODO[SB_TODON] = v
    SB_TODON += 1
}

fn sb_touches(sv: u64, x: u64) -> u64 {
    var at: u64 = sb_out(sv, x)
    var n: u64 = sb_outn(sv, x)
    for (var k: u64 = 0; k < n; k += 1) {
        if (sb_seen(SB_P[at + k] >> 1) == 1) {
            return 1
        }
    }
    return 0
}

// la paire (x, y) déjà tentée ? sinon marquée
fn sb_paired(x: u64, y: u64) -> u64 {
    var slot: u64 = sm_hash(x, y) & (SB_NO - 1)
    while (SB_PAIRG[slot] == SB_PGEN) {
        if (SB_PAIRX[slot] == x && SB_PAIRY[slot] == y) {
            return 1
        }
        slot = (slot + 1) & (SB_NO - 1)
    }
    if (2 * (SB_PN + 1) >= SB_NO) {
        sb_fail_full("paires")
        return 1
    }
    SB_PN += 1
    SB_PAIRG[slot] = SB_PGEN
    SB_PAIRX[slot] = x
    SB_PAIRY[slot] = y
    return 0
}

// les paires d'un groupe (ses éléments dans le cône) : 1 si le cône a grandi
fn sb_pairs(sv: u64, g: u64) -> u64 {
    var n: u64 = 0
    var e: u64 = SB_GRF[g]
    while (e != 0) {
        if (sb_touches(sv, SB_EL[e]) == 1) {
            SB_INSIDE[n] = SB_EL[e]
            n += 1
        }
        e = SB_ELN[e]
    }
    var grown: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        var y: u64 = SB_INSIDE[j]
        for (var i: u64 = 0; i < j; i += 1) {
            var x: u64 = SB_INSIDE[i]
            if (sb_paired(x, y) == 0) {
                var when: u64 = sb_tied(sv, x, y)
                if (when != ST_FALSE && SM_ERR == 0 && SB_USEDN + 3 > SB_NE) {
                    sb_fail_full("paires")
                } else if (when != ST_FALSE && SM_ERR == 0) {
                    SB_USED[SB_USEDN] = x
                    SB_USED[SB_USEDN + 1] = y
                    SB_USED[SB_USEDN + 2] = when
                    SB_USEDN += 3
                    var from: u64 = SB_TODON
                    sb_todo_push(when >> 1)
                    var xa: u64 = sb_out(sv, x)
                    for (var k: u64 = 0; k < sb_outn(sv, x); k += 1) {
                        sb_todo_push(SB_P[xa + k] >> 1)
                    }
                    var ya: u64 = sb_out(sv, y)
                    for (var k: u64 = 0; k < sb_outn(sv, y); k += 1) {
                        sb_todo_push(SB_P[ya + k] >> 1)
                    }
                    sb_todo_sorted(from)
                    sb_reach(from)
                    grown = 1
                }
            }
        }
    }
    return grown
}

fn sb_lit(lit: u64) -> u64 {
    var v: u64 = lit >> 1
    if (v == 1) {
        return lit
    }
    return 2 * SB_CNUM[v] | (lit & 1)
}

fn sb_in_cone(lit: u64) -> u64 {
    return sb_seen(lit >> 1)
}

// la clause k de la porte v, dans ST_LRN (littéraux du cône) : sa longueur (0 : plus de clause)
fn sb_gate_clause(v: u64, k: u64) -> u64 {
    var g: u64 = 2 * v
    var a: u64 = SB_GA[v]
    var b: u64 = SB_GB[v]
    if (SB_GK[v] == 1) {
        if (k == 0) {
            ST_LRN[0] = sb_lit(g ^ 1)
            ST_LRN[1] = sb_lit(a)
            return 2
        }
        if (k == 1) {
            ST_LRN[0] = sb_lit(g ^ 1)
            ST_LRN[1] = sb_lit(b)
            return 2
        }
        if (k == 2) {
            ST_LRN[0] = sb_lit(g)
            ST_LRN[1] = sb_lit(a ^ 1)
            ST_LRN[2] = sb_lit(b ^ 1)
            return 3
        }
        return 0
    }
    if (SB_GK[v] == 2 && k < 4) {
        var first: u64 = g ^ 1
        var sa: u64 = 0
        var sbit: u64 = 0
        if (k == 1) {
            sa = 1
            sbit = 1
        }
        if (k >= 2) {
            first = g
            if (k == 2) {
                sa = 1
            } else {
                sbit = 1
            }
        }
        ST_LRN[0] = sb_lit(first)
        ST_LRN[1] = sb_lit(a ^ sa)
        ST_LRN[2] = sb_lit(b ^ sbit)
        return 3
    }
    return 0
}

// solver : le solveur SAT de la question (smtsat.cl, neuf), ses littéraux SB_TODO[from..SB_TODON] ;
// le cône dans SB_ORD, SB_CNUM ; loose du circuit
fn sb_solver(sv: u64, from: u64) {
    SB_SGEN += 1
    SB_PGEN += 1
    SB_PN = 0
    SB_ORDN = 0
    SB_USEDN = 0
    for (var k: u64 = from; k < SB_TODON; k += 1) {
        SB_TODO[k] = SB_TODO[k] >> 1
    }
    sb_todo_sorted(from)
    sb_reach(from)
    var grown: u64 = 1
    while (grown == 1 && SM_ERR == 0) {
        grown = 0
        var lastr: u64 = SB_READS_L[sv]                // les groupes du début du tour seulement
        var lastc: u64 = SB_CALLS_L[sv]
        var g: u64 = 0
        if (lastr != 0) {
            g = SB_READS[sv]
        }
        while (g != 0) {
            if (sb_pairs(sv, g) == 1) {
                grown = 1
            }
            if (g == lastr) {
                g = 0
            } else {
                g = SB_GRN[g]
            }
        }
        g = 0
        if (lastc != 0) {
            g = SB_CALLS[sv]
        }
        while (g != 0) {
            if (sb_pairs(sv, g) == 1) {
                grown = 1
            }
            if (g == lastc) {
                g = 0
            } else {
                g = SB_GRN[g]
            }
        }
    }
    SB_LOOSE[sv] = 0                                  // deux mémoires d'un même extern
    var g: u64 = SB_READS[sv]
    while (g != 0) {
        var base: u64 = SB_GR1[g]
        var reached: u64 = 0
        if (SM_OP[base] == SM_APPM) {
            var e: u64 = SB_GRF[g]
            while (e != 0) {
                if (sb_touches(sv, SB_EL[e]) == 1) {
                    reached = 1
                }
                e = SB_ELN[e]
            }
        }
        if (reached == 1) {
            var h: u64 = SB_READS[sv]                 // made.setdefault(nom, base) : la première base du nom
            var first: u64 = base
            var found: u64 = 0
            while (h != g && found == 0) {
                var hb: u64 = SB_GR1[h]
                if (SM_OP[hb] == SM_APPM && SM_NM[hb] == SM_NM[base] && sb_reached(sv, h) == 1) {
                    first = hb
                    found = 1
                }
                h = SB_GRN[h]
            }
            if (first != base) {
                SB_LOOSE[sv] = SM_NM[base]
            }
        }
        g = SB_GRN[g]
    }
    for (var k: u64 = 0; k < SB_ORDN; k += 1) {
        SB_CNUM[SB_ORD[k]] = k + 2
    }
    st_init()
    st_vars(SB_ORDN)
    for (var k: u64 = 0; k < SB_ORDN; k += 1) {
        var v: u64 = SB_ORD[k]
        var c: u64 = 0
        var n: u64 = sb_gate_clause(v, c)
        while (n > 0) {
            st_load(n)
            c += 1
            n = sb_gate_clause(v, c)
        }
    }
    for (var u: u64 = 0; u < SB_USEDN; u += 3) {
        var x: u64 = SB_USED[u]
        var y: u64 = SB_USED[u + 1]
        var when: u64 = SB_USED[u + 2]
        var xa: u64 = sb_out(sv, x)
        var ya: u64 = sb_out(sv, y)
        for (var k: u64 = 0; k < sb_outn(sv, x); k += 1) {
            var p: u64 = SB_P[xa + k]
            var q: u64 = SB_P[ya + k]
            ST_LRN[0] = sb_lit(when ^ 1)
            ST_LRN[1] = sb_lit(p ^ 1)
            ST_LRN[2] = sb_lit(q)
            st_load(3)
            ST_LRN[0] = sb_lit(when ^ 1)
            ST_LRN[1] = sb_lit(p)
            ST_LRN[2] = sb_lit(q ^ 1)
            st_load(3)
        }
    }
}

fn sb_reached(sv: u64, g: u64) -> u64 {
    var e: u64 = SB_GRF[g]
    while (e != 0) {
        if (sb_touches(sv, SB_EL[e]) == 1) {
            return 1
        }
        e = SB_ELN[e]
    }
    return 0
}

// --- le modèle des bits -----------------------------------------------------------------------

fn sb_number(sv: u64, x: u64) -> u64 {
    var at: u64 = sb_out(sv, x)
    var n: u64 = sb_outn(sv, x)
    var a: [u64; 4]
    for (var j: u64 = 0; j < 4; j += 1) {
        a[j] = 0
    }
    for (var k: u64 = 0; k < n; k += 1) {
        var lit: u64 = SB_P[at + k]
        if (sb_in_cone(lit) == 1 && st_true(sb_lit(lit)) == 1) {
            a[k / 64] = a[k / 64] | (1 << (k % 64))
        }
    }
    if (n <= 64) {
        return a[0]
    }
    return sm_wput(&a[0], n)                    // un nombre large
}

// les bits à 1 du nombre x de w bits
fn sb_npopcount(x: u64, w: u64) -> u64 {
    if (w <= 64) {
        return sb_popcount(x)
    }
    var n: u64 = 0
    for (var k: u64 = 0; k < w; k += 1) {
        n += sm_nbit(x, w, k)
    }
    return n
}

fn sb_decided(sv: u64, x: u64) -> u64 {
    return sb_touches(sv, x)
}

// les lectures et les appels du modèle en cours (SB_VS[v]..) : dans before (vieux) ou now
global SB_ATOMS: [u64; SB_NE]

// values : le modèle des bits, un modèle neuf de la réserve
fn sb_values(sv: u64) -> u64 {
    var vars: u64 = SB_VARS[sv]
    var natoms: u64 = 0
    var g: u64 = SB_READS[sv]
    while (g != 0) {
        var e: u64 = SB_GRF[g]
        while (e != 0) {
            if (sb_decided(sv, SB_EL[e]) == 1) {
                SB_ATOMS[natoms] = SB_EL[e]
                natoms += 1
            }
            e = SB_ELN[e]
        }
        g = SB_GRN[g]
    }
    g = SB_CALLS[sv]
    while (g != 0) {
        var e: u64 = SB_GRF[g]
        while (e != 0) {
            if (sb_decided(sv, SB_EL[e]) == 1) {
                SB_ATOMS[natoms] = SB_EL[e]
                natoms += 1
            }
            e = SB_ELN[e]
        }
        g = SB_GRN[g]
    }
    // before : un modèle des variables et des octets du tour d'avant (vide au premier)
    var before: u64 = sb_vopen()
    for (var k: u64 = 0; k < SB_LN[vars]; k += 1) {
        var x: u64 = sb_item(vars, k)
        if (sb_decided(sv, x) == 1) {
            sb_vput(0)
            sb_vput(x)
            sb_vput(sb_number(sv, x))
        }
    }
    sb_vclose()
    var nvars: u64 = SB_VN[before]
    for (var round: u64 = 0; round <= natoms; round += 1) {
        var now: u64 = sb_vopen()
        sb_vcopy_part(before, 0, nvars)
        sb_vload(before)
        for (var k: u64 = 0; k < natoms; k += 1) {
            var x: u64 = SB_ATOMS[k]
            sm_memo_reset()
            var num: u64 = sb_number(sv, x)
            if (SM_OP[x] == SM_SELECT) {
                var at: u64 = sm_evaluate(sm_arg(x, 1))
                sb_vset(now, nvars, sm_arg(x, 0), at, num)
            } else {
                var st: u64 = SM_SP
                for (var j: u64 = 0; j < SM_AN[x]; j += 1) {
                    sm_push(sm_evaluate(sm_arg(x, j)))
                }
                sb_vset_call(now, nvars, SM_NM[x], st, SM_AN[x], num)
                SM_SP = st
            }
        }
        sb_vclose()
        if (sb_vsame(now, before, nvars) == 1) {
            return now
        }
        before = now
    }
    return before
}

fn sb_vcopy_part(v: u64, from: u64, n: u64) {
    var at: u64 = SB_VS[v] + from
    for (var k: u64 = 0; k < n; k += 1) {
        sb_vput(SB_VP[at + k])
    }
}

// found.bytes[(m, at)] = num dans le modèle qui s'écrit (après ses nvars mots de variables)
fn sb_vset(v: u64, nvars: u64, m: u64, at: u64, num: u64) {
    var k: u64 = SB_VS[v] + nvars
    while (k < SB_VTOP) {
        if (SB_VP[k] == 1) {
            if (SB_VP[k + 1] == m && SB_VP[k + 2] == at) {
                SB_VP[k + 3] = num
                return
            }
            k += 4
        } else {
            k += 4 + SB_VP[k + 2]
        }
    }
    sb_vput(1)
    sb_vput(m)
    sb_vput(at)
    sb_vput(num)
}

fn sb_vset_call(v: u64, nvars: u64, nm: u64, st: u64, n: u64, num: u64) {
    var k: u64 = SB_VS[v] + nvars
    while (k < SB_VTOP) {
        if (SB_VP[k] == 2) {
            var same: u64 = 0
            if (SB_VP[k + 1] == nm && SB_VP[k + 2] == n) {
                same = 1
                for (var j: u64 = 0; j < n; j += 1) {
                    if (SB_VP[k + 3 + j] != SM_STK[st + j]) {
                        same = 0
                    }
                }
            }
            if (same == 1) {
                SB_VP[k + 3 + n] = num
                return
            }
            k += 4 + SB_VP[k + 2]
        } else {
            k += 4
        }
    }
    sb_vput(2)
    sb_vput(nm)
    sb_vput(n)
    for (var j: u64 = 0; j < n; j += 1) {
        sb_vput(SM_STK[st + j])
    }
    sb_vput(num)
}

// le même dict d'octets et d'appels (les variables sont les mêmes) : chaque clé de l'un dans
// l'autre, avec la même valeur, autant de clés des deux côtés
fn sb_vsame(a: u64, b: u64, nvars: u64) -> u64 {
    if (sb_vcount(a, nvars) != sb_vcount(b, nvars)) {
        return 0
    }
    var k: u64 = SB_VS[a] + nvars
    var end: u64 = SB_VS[a] + SB_VN[a]
    while (k < end) {
        if (sb_vfind(b, nvars, k) == 0) {
            return 0
        }
        if (SB_VP[k] == 1) {
            k += 4
        } else {
            k += 4 + SB_VP[k + 2]
        }
    }
    return 1
}

fn sb_vcount(v: u64, nvars: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = SB_VS[v] + nvars
    var end: u64 = SB_VS[v] + SB_VN[v]
    while (k < end) {
        n += 1
        if (SB_VP[k] == 1) {
            k += 4
        } else {
            k += 4 + SB_VP[k + 2]
        }
    }
    return n
}

// l'enregistrement SB_VP[r..] est-il dans le modèle v, avec la même valeur ?
fn sb_vfind(v: u64, nvars: u64, r: u64) -> u64 {
    var size: u64 = 4
    if (SB_VP[r] == 2) {
        size = 4 + SB_VP[r + 2]
    }
    var k: u64 = SB_VS[v] + nvars
    var end: u64 = SB_VS[v] + SB_VN[v]
    while (k < end) {
        var ks: u64 = 4
        if (SB_VP[k] == 2) {
            ks = 4 + SB_VP[k + 2]
        }
        if (ks == size) {
            var same: u64 = 1
            for (var j: u64 = 0; j < size; j += 1) {
                if (SB_VP[k + j] != SB_VP[r + j]) {
                    same = 0
                }
            }
            if (same == 1) {
                return 1
            }
        }
        k += ks
    }
    return 0
}

// --- les solveurs -----------------------------------------------------------------------------

fn sb_new(budget: u64) -> u64 {
    if (SB_SC >= SB_NS) {
        sb_fail_full("solveurs")
        return 0
    }
    var s: u64 = SB_SC
    SB_SC += 1
    SB_BUDGET[s] = budget
    SB_ASSERT[s] = sb_list()
    SB_MARKS[s] = sb_list()
    SB_VARS[s] = sb_list()
    SB_READS[s] = 0
    SB_READS_L[s] = 0
    SB_CALLS[s] = 0
    SB_CALLS_L[s] = 0
    SB_LOOSE[s] = 0
    SB_RKIND[s] = 0
    SB_RNAME[s] = 0
    SB_CONFL[s] = 0
    SB_MODEL[s] = SM_NONE
    SB_LAST[s] = SM_NONE
    return s
}

fn sb_add(s: u64, t: u64) {
    sb_append(SB_ASSERT[s], t)
}

fn sb_push(s: u64) {
    sb_append(SB_MARKS[s], SB_LN[SB_ASSERT[s]])
}

fn sb_pop(s: u64) {
    var m: u64 = SB_MARKS[s]
    SB_LN[m] -= 1
    SB_LN[SB_ASSERT[s]] = sb_item(m, SB_LN[m])
}

// check : ST_SAT, ST_UNSAT ou ST_UNKNOWN, sous les termes supposés SM_STK[st..st + n]
fn sb_check(s: u64, st: u64, n: u64) -> u64 {
    var list: u64 = SB_ASSERT[s]
    var qbase: u64 = SM_SP
    for (var k: u64 = 0; k < SB_LN[list]; k += 1) {
        sm_push(sb_item(list, k))
    }
    for (var k: u64 = 0; k < n; k += 1) {
        sm_push(SM_STK[st + k])
    }
    var count: u64 = SM_SP - qbase
    var question: u64 = sm_junction(SM_AND, qbase, count)
    SB_RKIND[s] = 0
    SB_CONFL[s] = 0
    SB_MODEL[s] = SM_NONE
    if (SM_ERR != 0) {
        SM_SP = qbase
        return ST_UNKNOWN
    }
    if (sm_is_false(question) == 1) {
        SM_SP = qbase
        return ST_UNSAT
    }
    if (sb_eval(question, 0) == 1) {                  // tout à 0
        SB_MODEL[s] = 0
        SM_SP = qbase
        return ST_SAT
    }
    if (SB_LAST[s] != SM_NONE && sb_eval(question, SB_LAST[s]) == 1) {
        SB_MODEL[s] = SB_LAST[s]
        SM_SP = qbase
        return ST_SAT
    }
    var from: u64 = SB_TODON                          // les littéraux, au-dessus de la pile de word
    var lits: u64 = sb_alloc(count)
    for (var k: u64 = 0; k < count; k += 1) {
        SB_P[lits + k] = sb_truth(s, SM_STK[qbase + k])
    }
    SM_SP = qbase
    if (SM_ERR != 0) {
        return ST_UNKNOWN
    }
    for (var k: u64 = 0; k < count; k += 1) {
        sb_todo_push(SB_P[lits + k])
    }
    sb_solver(s, from)
    SB_TODON = from
    for (var k: u64 = 0; k < count; k += 1) {
        ST_ASSUMED[k] = sb_lit(SB_P[lits + k])
    }
    var answer: u64 = st_solve(SB_BUDGET[s], count)
    SB_CONFL[s] = ST_CONFLICTS
    if (ST_FULL == 1) {
        sb_fail_full("clauses")
        return ST_UNKNOWN
    }
    if (answer == ST_UNKNOWN) {
        SB_RKIND[s] = 1
    } else if (answer == ST_SAT) {
        var model: u64 = sb_values(s)
        SB_MODEL[s] = model
        SB_LAST[s] = model
        if (sb_eval(question, model) != 1 && sm_fail() == 1) {
            sm_say("un modèle qui ne tient pas")
        }
        if (SB_LOOSE[s] != 0) {
            SB_RKIND[s] = 2
            SB_RNAME[s] = SB_LOOSE[s]
            return ST_UNKNOWN
        }
    }
    return answer
}

// _cleared : un modèle où le bit k de la variable x vaut 0 (et ceux d'en dessous s'il le peut),
// le reste comme now ; SM_NONE sinon
fn sb_cleared(question: u64, x: u64, k: u64, value: u64, now: u64) -> u64 {
    if (SM_OP[x] != SM_VAR) {
        return SM_NONE
    }
    var below: u64 = 0xFFFFFFFFFFFFFFFF
    if (k < 63) {
        below = (2 << k) - 1
    }
    for (var step: u64 = 0; step < 2; step += 1) {
        var made: u64 = value & (below ^ 0xFFFFFFFFFFFFFFFF)
        if (step == 1) {
            made = value & ((1 << k) ^ 0xFFFFFFFFFFFFFFFF)
        }
        var tried: u64 = sb_vopen()
        sb_vcopy(now)
        sb_vput(0)
        sb_vput(x)
        sb_vput(made)
        sb_vclose()
        if (sb_eval(question, tried) == 1) {
            return tried
        }
    }
    return SM_NONE
}

// smallest : le plus petit modèle des assertions (sat), symboles SM_STK[st..st + n] dans l'ordre,
// leurs bits du plus haut mis à 0 quand ils le peuvent
fn sb_smallest(s: u64, st: u64, n: u64) -> u64 {
    for (var k: u64 = 0; k < n; k += 1) {             // des symboles de plus de 64 bits : pas encore
        if (sm_wide_refused(SM_W[SM_STK[st + k]]) == 1) {
            return 0
        }
    }
    var list: u64 = SB_ASSERT[s]
    var qbase: u64 = SM_SP
    for (var k: u64 = 0; k < SB_LN[list]; k += 1) {
        sm_push(sb_item(list, k))
    }
    var question: u64 = sm_junction(SM_AND, qbase, SM_SP - qbase)
    SM_SP = qbase
    if (sb_eval(question, 0) == 1) {
        return 0
    }
    var root: u64 = sb_truth(s, question)
    var words: u64 = sb_alloc(n)                     // le mot de chaque symbole
    var widths: u64 = sb_alloc(n)
    for (var k: u64 = 0; k < n; k += 1) {
        SB_P[words + k] = sb_word(s, SM_STK[st + k])
        SB_P[widths + k] = sb_outn(s, SM_STK[st + k])
    }
    if (SM_ERR != 0) {
        return 0
    }
    var from: u64 = SB_TODON
    sb_todo_push(root)
    for (var k: u64 = 0; k < n; k += 1) {
        for (var j: u64 = 0; j < SB_P[widths + k]; j += 1) {
            sb_todo_push(SB_P[SB_P[words + k] + j])
        }
    }
    sb_solver(s, from)
    SB_TODON = from
    ST_LRN[0] = sb_lit(root)
    st_add(1)
    var now: u64 = SB_MODEL[s]
    if (now == SM_NONE || sb_eval(question, now) != 1) {
        if (st_solve(SB_BUDGET[s], 0) != ST_SAT) {
            if (now == SM_NONE) {
                return 0
            }
            return now
        }
        now = sb_values(s)
    }
    for (var w: u64 = 0; w < n; w += 1) {
        var x: u64 = SM_STK[st + w]
        var word: u64 = SB_P[words + w]
        var k: u64 = SB_P[widths + w]
        while (k > 0) {
            k -= 1
            var lit: u64 = sb_lit(SB_P[word + k])
            var value: u64 = sb_eval(x, now)
            if (((value >> k) & 1) == 1) {            // 1 dans le modèle : peut-il valoir 0 ?
                var found: u64 = sb_cleared(question, x, k, value, now)
                if (found == SM_NONE) {
                    ST_ASSUMED[0] = lit ^ 1
                    var answer: u64 = st_solve(SB_BUDGET[s], 1)
                    if (answer == ST_UNKNOWN) {
                        return now
                    }
                    if (answer == ST_SAT) {
                        found = sb_values(s)
                    }
                }
                if (found != SM_NONE) {
                    now = found
                }
            }
            if (((sb_eval(x, now) >> k) & 1) == 1) {   // 0 dans un modèle : 0 il reste
                ST_LRN[0] = lit
            } else {
                ST_LRN[0] = lit ^ 1
            }
            st_add(1)
        }
    }
    return now
}
