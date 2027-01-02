// bootstrap/optproof.cl : la validation des passes de @opt, en cpu-lang 0 (#931, P4).
//
// Le portage ligne à ligne de src/cpu_lang/optproof.py : la fonction avant la passe et après elle
// exécutées sur des symboles (smt.cl), chaque chemin de l'ancienne seul, la nouvelle sous ses
// conditions, puis les questions au solveur (smtblast.cl) : un résultat qui change, un arrêt d'un
// seul côté. Les mêmes termes dans le même ordre que Python, donc les mêmes réponses, la même trace
// (CPU_LANG_PROOF_TRACE) et le même texte.
//
// P4 suit les scalaires : var, =, if, match, return, les appels des fonctions du module, les
// entiers de 64 bits au plus et bool. Ce qu'il ne suit pas encore (la mémoire, les boucles, les
// étiquettes, les flottants, les vecteurs, les externes) et ce que Python refuserait
// (UnknownFormError) : ir.cl s'arrête (code 3), jamais un autre verdict.
//
// Les dict de Python (les valeurs des variables, leurs types) sont des listes de paires dans
// l'ordre où les clés sont entrées ; les noms et les types sont des noms de smt.cl (sm_name).

import std.float
import std.io
import std.sys
import parser
import smt
import smtsat
import smtblast
import floatlit

const VD_TURNS = 3
const VD_QUESTION = 100000               // QUESTION_CONFLICTS
const VD_PATH = 2000                     // PATH_CONFLICTS
const VD_BUDGET = 10000                  // BUDGET_STATEMENTS
const VD_MAX_PATHS = 150
const VD_MAX_STATEMENTS = 20000
const VD_MAX_DEPTH = 8
const VD_MOST_TURNS = 100                // MOST_TURNS : une boucle qui ne décide rien sur les entrées
const VD_NONE = 0xFFFFFFFFFFFFFFFF

const VD_NP = 1048576                    // les paires des dict et des listes
const VD_ND = 131072                    // les dict et les listes
const VD_NS = 131072                    // les états
const VD_NR = 65536                      // les exécutions (_Run)
const VD_NF = 65536                      // les cadres (_Frame)
const VD_NTR = 4194304                  // la trace
const VD_NM = 1048576                   // les mémoires (_Memory)
const VD_HEAP = 0                       // la région des pointeurs qui peuvent se rencontrer : ""

global VD_DKA: u64 = 0                   // les clés et les valeurs des paires (mmap au premier appel)
global VD_DVA: u64 = 0
global VD_DTOP: u64 = 0
global VD_DS: [u64; VD_ND]
global VD_DN: [u64; VD_ND]
global VD_DC: [u64; VD_ND]
global VD_DCOUNT: u64 = 0

global VD_SNOW: [u64; VD_NS]             // un état : sa condition, ses variables, ce qu'il rend
global VD_SVAL: [u64; VD_NS]
global VD_SRET: [u64; VD_NS]
global VD_SCOUNT: u64 = 0
global VD_SMEM: [u64; VD_NS]             // sa mémoire : dict région -> _Memory

// une exécution (_Run)
global VD_RNOW: [u64; VD_NR]
global VD_RTRAP: [u64; VD_NR]
global VD_RSOLVER: [u64; VD_NR]
global VD_RCHOICES: [u64; VD_NR]         // une liste de 0/1, ou VD_NONE : tous les chemins
global VD_RCHOSEN: [u64; VD_NR]
global VD_RPATH: [u64; VD_NR]
global VD_RASSUMED: [u64; VD_NR]
global VD_RBEYOND: [u64; VD_NR]
global VD_RFORKS: [u64; VD_NR]
global VD_RABANDONED: [u64; VD_NR]
global VD_RCOUNT: [u64; VD_NR]
global VD_RDEPTH: [u64; VD_NR]
global VD_RKNOWN: [u64; VD_NR]           // la génération de son dict known
global VD_RCOUNTN: u64 = 0
global VD_R: u64 = 0                     // l'exécution en cours
// l'objet Python de self.now : `self.now is not reached` de cond compare des objets, pas des termes ;
// un terme neuf est un objet neuf, un état rendu garde le sien
global VD_RNOWO: [u64; VD_NR]
global VD_RLINE: [u64; VD_NR]            // self.line : la ligne de l'instruction en cours
global VD_RMEM: [u64; VD_NR]             // self.memory : dict région -> _Memory
global VD_RFIRST: [u64; VD_NR]           // self.first : chaque région telle que la fonction l'a trouvée
global VD_RLOADED: [u64; VD_NR]          // self.loaded : dict (mémoire, adresse, taille) -> terme
global VD_RREADS: [u64; VD_NR]           // self.reads : région, adresse, octets, condition (4 par lecture)
global VD_RLOCALS: [u64; VD_NR]          // self.locals
global VD_RTURNS: [u64; VD_NR]           // self.turns
global VD_MORE: u64 = 0                  // 1 : _MoreTurnsError, la passe fait tourner une boucle plus longtemps
global VD_MA: u64 = 0                    // les _Memory : 6 colonnes de VD_NM (mmap)
global VD_MCOUNT: u64 = 0
global VD_SEENA: u64 = 0                 // [SM_NR] : objects, les termes déjà vus (une génération)
global VD_SEENG: u64 = 0
global VD_LAYA: u64 = 0                  // les structs du programme (vd_module) : 5 mots par ligne
global VD_LAYN: u64 = 0
global VD_STOPPED: u64 = 0                // 1 : self.stop(...) levée ; VD_SAID dit « ligne L : pourquoi »
global VD_SNOWO: [u64; VD_NS]
global VD_OBJ: u64 = 0
global VD_NOO: u64 = 0                   // l'objet du second chemin de split
global VD_YESO: u64 = 0                  // celui du premier
global VD_PO: u64 = 0                    // celui que rend possible

// known : par ligne de terme, à la génération de l'exécution
global VD_KGA: u64 = 0                   // [SM_NR] : la génération
global VD_KVA: u64 = 0                   // [SM_NR] : la réponse
global VD_KGEN: u64 = 0

// un cadre (_Frame)
global VD_FF: [u64; VD_NF]               // la fonction (N_FUNCTION)
global VD_FK: [u64; VD_NF]               // ses types : dict nom -> type
global VD_FV: [u64; VD_NF]               // ses valeurs : dict nom -> terme
global VD_FL: [u64; VD_NF]               // les états de ses return
global VD_FR: [u64; VD_NF]               // regions : dict nom -> région (un tableau local)
global VD_FLAB: [u64; VD_NF]             // labels : dict étiquette -> les états des sauts vers elle (VD_NONE : ôtée)
global VD_FPASS: [u64; VD_NF]            // passed : dict étiquette -> 1, celles déjà derrière
global VD_FBRK: [u64; VD_NF]             // broken : pour chaque boucle autour, ce qui l'a quittée (liste de listes)
global VD_FCON: [u64; VD_NF]             // continued
global VD_FCOUNT: u64 = 0

global VD_FNA: u64 = 0                   // les fonctions du programme (vd_module)
global VD_FNN: u64 = 0
global VD_GLA: u64 = 0                   // ses globales
global VD_GLN: u64 = 0
global VD_TURNSV: u64 = 3                // --turns
global VD_STATEMENTS: u64 = 0            // _current.statements
global VD_TRA: u64 = 0                   // [VD_NTR] octets : la trace de la preuve en cours
global VD_TRN: u64 = 0
global VD_TB: [u8; 8192]                 // un texte en cours (un nom, une ligne de la trace)
global VD_TBN: u64 = 0
global VD_SAID: [u8; 8192]               // le texte du verdict
global VD_SAIDN: u64 = 0
global VD_HOLDS: u64 = 0                 // 1 prouvée, 0 fausse, 2 non vérifiée (None)

// --- les arrêts ---------------------------------------------------------------------------------

// ce que P4 ne suit pas, ou UnknownFormError de Python : ir.cl s'arrête (code 3)
fn vd_stop(what: slice<u8>) {
    eprint("ir : --validate : ")
    eprint(what)
    eprint(" (pas encore)\n")
    sys_exit_group(3)
}

// self.stop(why) : la preuve finit là, « non vérifiée » (UnknownFormError attrapée par check) ;
// why est dans VD_TB. La première gagne ; après elle, ni trace ni solveur, et chaque bloc, chaque
// appel rend aussitôt la main.
fn vd_halt() {
    if (VD_STOPPED == 1) {
        return
    }
    VD_STOPPED = 1
    vd_say_reset()
    vd_say("ligne ")
    var why: [u8; 512]
    var n: u64 = 0
    for (var k: u64 = 0; k < VD_TBN && n < 512; k += 1) {
        why[n] = VD_TB[k]
        n += 1
    }
    vd_tb_reset()
    vd_tb_u64(VD_RLINE[VD_R])
    vd_say_tb()
    vd_say(" : ")
    vd_say(why[0..n])
}

// ce qu'un appel arrêté rend : des zéros, jamais lus
fn vd_dummies(results: u64) -> u64 {
    var out: u64 = vd_new()
    for (var k: u64 = 0; k < vd_len(results); k += 1) {
        vd_push(out, sm_const(0, vd_bits(vd_at(results, k))))
    }
    return out
}

fn vd_checked() {
    if (SM_ERR != 0) {
        var m: slice<u8> = sm_message()
        eprint("ir : --validate : ")
        eprint(m)
        eprint("\n")
        sys_exit_group(3)
    }
    if (SB_FULL != 0) {
        vd_stop("une table du solveur pleine")
    }
}

// --- les grandes tables, hors de la mémoire statique (2 Gio au plus, #947) : projetées au premier
// --validate, jamais touchées sans lui

fn vd_map(bytes: u64) -> u64 {
    var m: i64 = sys_mmap(ptr<u8>(0), bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (m < 0) {
        vd_stop("mémoire épuisée")
    }
    return u64(m)
}

fn vd_tables() {
    if (VD_DKA == 0) {
        VD_DKA = vd_map(8 * VD_NP)
        VD_DVA = vd_map(8 * VD_NP)
        VD_KGA = vd_map(8 * SM_NR)
        VD_KVA = vd_map(8 * SM_NR)
        VD_TRA = vd_map(VD_NTR)
        VD_MA = vd_map(8 * 6 * VD_NM)
        VD_SEENA = vd_map(8 * SM_NR)
    }
}

fn vd_dk(i: u64) -> u64 {
    var a: ptr<u64> = ptr<u64>(VD_DKA)
    return a[i]
}

fn vd_dk_set(i: u64, v: u64) {
    var a: ptr<u64> = ptr<u64>(VD_DKA)
    a[i] = v
}

fn vd_dv(i: u64) -> u64 {
    var a: ptr<u64> = ptr<u64>(VD_DVA)
    return a[i]
}

fn vd_dv_set(i: u64, v: u64) {
    var a: ptr<u64> = ptr<u64>(VD_DVA)
    a[i] = v
}

fn vd_kg(i: u64) -> u64 {
    var a: ptr<u64> = ptr<u64>(VD_KGA)
    return a[i]
}

fn vd_kg_set(i: u64, v: u64) {
    var a: ptr<u64> = ptr<u64>(VD_KGA)
    a[i] = v
}

fn vd_kv(i: u64) -> u64 {
    var a: ptr<u64> = ptr<u64>(VD_KVA)
    return a[i]
}

fn vd_kv_set(i: u64, v: u64) {
    var a: ptr<u64> = ptr<u64>(VD_KVA)
    a[i] = v
}

fn vd_tr(i: u64) -> u8 {
    var a: ptr<u8> = ptr<u8>(VD_TRA)
    return a[i]
}

fn vd_tr_set(i: u64, v: u8) {
    var a: ptr<u8> = ptr<u8>(VD_TRA)
    a[i] = v
}

// --- les textes ---------------------------------------------------------------------------------

fn vd_tb_reset() {
    VD_TBN = 0
}

fn vd_tb_str(s: slice<u8>) {
    for (var k: u64 = 0; k < s.len; k += 1) {
        if (VD_TBN < 8192) {
            VD_TB[VD_TBN] = s[k]
            VD_TBN += 1
        }
    }
}

fn vd_tb_byte(c: u8) {
    if (VD_TBN < 8192) {
        VD_TB[VD_TBN] = c
        VD_TBN += 1
    }
}

fn vd_tb_u64(x: u64) {
    var d: [u8; 24]
    var n: u64 = 0
    var v: u64 = x
    while (n == 0 || v > 0) {
        var q: u64 = v / 10
        d[n] = u8(v - 10 * q + 48)
        n += 1
        v = q
    }
    while (n > 0) {
        n -= 1
        vd_tb_byte(d[n])
    }
}

fn vd_tb_name(id: u64) {
    var s: slice<u8> = sm_name_text(id)
    vd_tb_str(s)
}

fn vd_tb_text(p: ptr<P>, r: u64) {
    var s: slice<u8> = text_of(p, r)
    vd_tb_str(s)
}

fn vd_is_bool(k: u64) -> bool {
    var s: slice<u8> = sm_name_text(k)
    return vd_same(s, "bool")
}

// le texte en cours, interné
fn vd_tb_intern() -> u64 {
    var b: [u8; 8192]
    var n: u64 = VD_TBN
    for (var k: u64 = 0; k < n; k += 1) {
        b[k] = VD_TB[k]
    }
    return sm_name(b[0..n])
}

fn vd_intern(s: slice<u8>) -> u64 {
    return sm_name(s)
}

fn vd_text(p: ptr<P>, r: u64) -> u64 {
    var t: slice<u8> = text_of(p, r)
    return sm_name(t)
}

fn vd_is(p: ptr<P>, r: u64, s: slice<u8>) -> bool {
    var t: slice<u8> = text_of(p, r)
    if (t.len != s.len) {
        return 0
    }
    for (var k: u64 = 0; k < s.len; k += 1) {
        if (t[k] != s[k]) {
            return 0
        }
    }
    return 1
}

fn vd_same(a: slice<u8>, b: slice<u8>) -> bool {
    if (a.len != b.len) {
        return 0
    }
    for (var k: u64 = 0; k < a.len; k += 1) {
        if (a[k] != b[k]) {
            return 0
        }
    }
    return 1
}

// la ligne en cours (VD_TB) ajoutée à la trace
fn vd_note() {
    if (VD_STOPPED == 1) {
        return
    }
    for (var k: u64 = 0; k < VD_TBN; k += 1) {
        if (VD_TRN < VD_NTR) {
            vd_tr_set(VD_TRN, VD_TB[k])
            VD_TRN += 1
        }
    }
    if (VD_TRN < VD_NTR) {
        vd_tr_set(VD_TRN, '\n')
        VD_TRN += 1
    }
}

fn vd_say_reset() {
    VD_SAIDN = 0
}

fn vd_say(s: slice<u8>) {
    for (var k: u64 = 0; k < s.len; k += 1) {
        if (VD_SAIDN < 8192) {
            VD_SAID[VD_SAIDN] = s[k]
            VD_SAIDN += 1
        }
    }
}

fn vd_say_tb() {
    for (var k: u64 = 0; k < VD_TBN; k += 1) {
        if (VD_SAIDN < 8192) {
            VD_SAID[VD_SAIDN] = VD_TB[k]
            VD_SAIDN += 1
        }
    }
}

// --- dict et listes -----------------------------------------------------------------------------

fn vd_new() -> u64 {
    if (VD_DCOUNT >= VD_ND) {
        vd_stop("trop de listes")
    }
    var d: u64 = VD_DCOUNT
    VD_DCOUNT += 1
    VD_DS[d] = 0
    VD_DN[d] = 0
    VD_DC[d] = 0
    return d
}

fn vd_grow(d: u64) {
    var cap: u64 = 2 * VD_DC[d]
    if (cap < 8) {
        cap = 8
    }
    if (VD_DTOP + cap > VD_NP) {
        vd_stop("trop de variables suivies")
    }
    var from: u64 = VD_DS[d]
    for (var k: u64 = 0; k < VD_DN[d]; k += 1) {
        vd_dk_set(VD_DTOP + k, vd_dk(from + k))
        vd_dv_set(VD_DTOP + k, vd_dv(from + k))
    }
    VD_DS[d] = VD_DTOP
    VD_DC[d] = cap
    VD_DTOP += cap
}

fn vd_copy(d: u64) -> u64 {
    var c: u64 = vd_new()
    for (var k: u64 = 0; k < VD_DN[d]; k += 1) {
        vd_put(c, vd_dk(VD_DS[d] + k), vd_dv(VD_DS[d] + k))
    }
    return c
}

fn vd_find(d: u64, key: u64) -> u64 {
    var at: u64 = VD_DS[d]
    for (var k: u64 = 0; k < VD_DN[d]; k += 1) {
        if (vd_dk(at + k) == key) {
            return k
        }
    }
    return VD_NONE
}

fn vd_get(d: u64, key: u64) -> u64 {
    var k: u64 = vd_find(d, key)
    if (k == VD_NONE) {
        return VD_NONE
    }
    return vd_dv(VD_DS[d] + k)
}

// d[key] = v : à sa place, ou à la fin
fn vd_put(d: u64, key: u64, v: u64) {
    var k: u64 = vd_find(d, key)
    if (k != VD_NONE) {
        vd_dv_set(VD_DS[d] + k, v)
        return
    }
    vd_push_kv(d, key, v)
}

fn vd_push_kv(d: u64, key: u64, v: u64) {
    if (VD_DN[d] == VD_DC[d]) {
        vd_grow(d)
    }
    vd_dk_set(VD_DS[d] + VD_DN[d], key)
    vd_dv_set(VD_DS[d] + VD_DN[d], v)
    VD_DN[d] += 1
}

fn vd_push(l: u64, v: u64) {
    vd_push_kv(l, 0, v)
}

fn vd_at(l: u64, k: u64) -> u64 {
    return vd_dv(VD_DS[l] + k)
}

fn vd_key(l: u64, k: u64) -> u64 {
    return vd_dk(VD_DS[l] + k)
}

fn vd_len(l: u64) -> u64 {
    return VD_DN[l]
}

// --- les types ------------------------------------------------------------------------------------

fn vd_digits(s: slice<u8>, from: u64) -> u64 {
    if (s.len <= from) {
        return VD_NONE
    }
    var v: u64 = 0
    for (var k: u64 = from; k < s.len; k += 1) {
        if (s[k] < '0' || s[k] > '9') {
            return VD_NONE
        }
        v = v * 10 + u64(s[k]) - 48
    }
    return v
}

fn vd_starts(s: slice<u8>, head: slice<u8>) -> bool {
    if (s.len < head.len) {
        return 0
    }
    for (var k: u64 = 0; k < head.len; k += 1) {
        if (s[k] != head[k]) {
            return 0
        }
    }
    return 1
}

// _integer : bool, iN, uN
fn vd_integer(k: u64) -> bool {
    if (k == VD_NONE) {
        return 0
    }
    var s: slice<u8> = sm_name_text(k)
    if (vd_same(s, "bool")) {
        return 1
    }
    if (s.len > 1 && (s[0] == 'i' || s[0] == 'u')) {
        if (vd_digits(s, 1) != VD_NONE) {
            return 1
        }
        return 0
    }
    return 0
}

fn vd_address(k: u64) -> bool {
    if (k == VD_NONE) {
        return 0
    }
    var s: slice<u8> = sm_name_text(k)
    if (vd_starts(s, "ptr") || vd_starts(s, "fn(")) {
        return 1
    }
    return 0
}

// _bits : 0 pour None ; les flottants et les vecteurs ne sont pas encore suivis
fn vd_bits(k: u64) -> u64 {
    if (k == VD_NONE) {
        return 0
    }
    var s: slice<u8> = sm_name_text(k)
    if (vd_same(s, "bool")) {
        return 8
    }
    if (vd_same(s, "ptr") || vd_starts(s, "ptr<")) {
        return 64
    }
    if (s.len > 1 && (s[0] == 'i' || s[0] == 'u')) {
        var n: u64 = vd_digits(s, 1)
        if (n == 8 || n == 16 || n == 32 || n == 64) {
            return n
        }
        if (n != VD_NONE) {
            return 0
        }
    }
    if (vd_same(s, "f32")) {                   // ELEM_SIZE × 8 ; f16, bf16 : None (type_of ne les connaît pas)
        return 32
    }
    if (vd_same(s, "f64")) {
        return 64
    }
    return vd_vector_bits(s)
}

// les vecteurs que type_of connaît : t.bits ; 0 pour un autre nom
fn vd_vector_bits(s: slice<u8>) -> u64 {
    if (vd_same(s, "f32x4") || vd_same(s, "f64x2") || vd_same(s, "i32x4") || vd_same(s, "i64x2") || vd_same(s, "u8x16")) {
        return 128
    }
    if (vd_same(s, "f32x8") || vd_same(s, "f64x4") || vd_same(s, "i32x8") || vd_same(s, "i64x4") || vd_same(s, "u8x32")) {
        return 256
    }
    return 0
}

// _vector
fn vd_vector(k: u64) -> bool {
    if (k == VD_NONE) {
        return 0
    }
    var s: slice<u8> = sm_name_text(k)
    if (vd_vector_bits(s) != 0) {
        return 1
    }
    return 0
}

// t.elem d'un vecteur (f32x8 : f32) ; le type lui-même sinon
fn vd_lane_kind(k: u64) -> u64 {
    if (!vd_vector(k)) {
        return k
    }
    var s: slice<u8> = sm_name_text(k)
    var j: u64 = 0
    while (j < s.len && s[j] != 'x') {
        j += 1
    }
    return sm_name(s[0..j])
}

fn vd_signed(k: u64) -> bool {
    if (k == VD_NONE || vd_bits(k) == 0 || vd_vector(k)) {   // un vecteur : t.signed faux
        return 0
    }
    var s: slice<u8> = sm_name_text(k)
    if (s[0] == 'i') {
        return 1
    }
    return 0
}

fn vd_rank(k: u64) -> u64 {
    var s: slice<u8> = sm_name_text(k)
    if (vd_same(s, "bool")) {
        return 1
    }
    return vd_digits(s, 1)
}

// _wider
fn vd_wider(a: u64, b: u64) -> u64 {
    if (vd_integer(a) && vd_integer(b)) {
        if (vd_rank(b) > vd_rank(a)) {
            return b
        }
        return a
    }
    if (vd_integer(a)) {
        return b
    }
    return a
}

fn vd_k(s: slice<u8>) -> u64 {
    return sm_name(s)
}

// ELEM_SIZE.get(_element(kind), 1) : ptr<T> seulement (un tableau est de la mémoire : pas encore)
fn vd_step(k: u64) -> u64 {
    var s: slice<u8> = sm_name_text(k)
    if (!vd_starts(s, "ptr<")) {
        return 1
    }
    var e: slice<u8> = s[4..s.len - 1]
    if (vd_same(e, "u8") || vd_same(e, "i8") || vd_same(e, "bool")) {
        return 1
    }
    if (vd_same(e, "u16") || vd_same(e, "i16") || vd_same(e, "f16") || vd_same(e, "bf16")) {
        return 2
    }
    if (vd_same(e, "u32") || vd_same(e, "i32") || vd_same(e, "f32")) {
        return 4
    }
    if (vd_same(e, "u64") || vd_same(e, "i64") || vd_same(e, "f64")) {
        return 8
    }
    vd_stop("un pas de pointeur sur autre chose qu'un scalaire")
    return 1
}

// --- l'exécution ---------------------------------------------------------------------------------

fn vd_now() -> u64 {
    return VD_RNOW[VD_R]
}

fn vd_fresh() -> u64 {
    VD_OBJ += 1
    return VD_OBJ
}

// self.now = un terme neuf
fn vd_set_now(t: u64) {
    VD_RNOW[VD_R] = t
    VD_RNOWO[VD_R] = vd_fresh()
}

// self.now = un objet déjà vu
fn vd_set_now_o(t: u64, o: u64) {
    VD_RNOW[VD_R] = t
    VD_RNOWO[VD_R] = o
}

// _Run(module, turns, choices) : une exécution neuve
fn vd_run_new(choices: u64) -> u64 {
    if (VD_RCOUNTN >= VD_NR) {
        vd_stop("trop d'exécutions")
    }
    var r: u64 = VD_RCOUNTN
    VD_RCOUNTN += 1
    VD_RNOW[r] = sm_true()
    VD_RNOWO[r] = vd_fresh()
    VD_RTRAP[r] = sm_false()
    VD_RSOLVER[r] = sb_new(VD_PATH)
    VD_RCHOICES[r] = choices
    VD_RCHOSEN[r] = vd_new()
    VD_RPATH[r] = vd_new()
    VD_RASSUMED[r] = vd_new()
    VD_RBEYOND[r] = vd_new()
    VD_RFORKS[r] = 0
    VD_RABANDONED[r] = 0
    VD_RCOUNT[r] = 0
    VD_RDEPTH[r] = 0
    VD_RLINE[r] = 0
    VD_RMEM[r] = vd_new()
    VD_RFIRST[r] = vd_new()
    VD_RLOADED[r] = vd_new()
    VD_RREADS[r] = vd_new()
    VD_RLOCALS[r] = 0
    VD_RTURNS[r] = VD_TURNSV
    VD_KGEN += 1
    VD_RKNOWN[r] = VD_KGEN
    return r
}

fn vd_state(fr: u64, ret: u64) -> u64 {
    if (VD_SCOUNT >= VD_NS) {
        vd_stop("trop d'états")
    }
    var s: u64 = VD_SCOUNT
    VD_SCOUNT += 1
    VD_SNOW[s] = vd_now()
    VD_SNOWO[s] = VD_RNOWO[VD_R]
    VD_SVAL[s] = vd_copy(VD_FV[fr])
    if (ret == VD_NONE) {
        VD_SRET[s] = vd_new()
    } else {
        VD_SRET[s] = ret
    }
    VD_SMEM[s] = vd_copy(VD_RMEM[VD_R])
    return s
}

fn vd_back(s: u64, fr: u64) {
    vd_set_now_o(VD_SNOW[s], VD_SNOWO[s])
    VD_FV[fr] = vd_copy(VD_SVAL[s])
    VD_RMEM[VD_R] = vd_copy(VD_SMEM[s])
}

// la fonction : son nom, en N_FUNCTION du module
fn vd_function(p: ptr<P>, name: u64) -> u64 {
    var fs: ptr<u64> = ptr<u64>(VD_FNA)
    var found: u64 = NIL
    for (var k: u64 = 0; k < VD_FNN; k += 1) {      // un dict : la dernière l'emporte
        if (vd_text(p, get(p, fs[k], 2)) == name) {
            found = fs[k]
        }
    }
    return found
}

fn vd_global(p: ptr<P>, name: u64) -> bool {
    var gs: ptr<u64> = ptr<u64>(VD_GLA)
    for (var k: u64 = 0; k < VD_GLN; k += 1) {
        if (vd_text(p, get(p, gs[k], 2)) == name) {
            return 1
        }
    }
    return 0
}

// les fonctions et les globales du programme (module.functions, module.globals) : celles de p pour
// proofcheck, celles de tous les modules (l.fns, l.gls) pour ir.cl
fn vd_module(fns: slice<u64>, gls: slice<u64>, lay: slice<u64>) {
    VD_LAYN = lay.len / 5
    if (lay.len > 0) {
        VD_LAYA = u64(&lay[0])
    }
    VD_FNN = fns.len
    VD_GLN = gls.len
    if (fns.len > 0) {
        VD_FNA = u64(&fns[0])
    }
    if (gls.len > 0) {
        VD_GLA = u64(&gls[0])
    }
}

// returned_kinds : la liste des types rendus
fn vd_returned(p: ptr<P>, f: u64) -> u64 {
    var out: u64 = vd_new()
    var r: u64 = get(p, f, 3)
    if (r == NONE) {
        return out
    }
    var s: slice<u8> = text_of(p, r)
    if (s.len > 0 && s[0] == '(') {
        var a: u64 = 1
        for (var k: u64 = 1; k < s.len; k += 1) {
            if (s[k] == ',' || k + 1 == s.len) {
                var lo: u64 = a
                var hi: u64 = k
                while (lo < hi && s[lo] == ' ') {
                    lo += 1
                }
                while (hi > lo && s[hi - 1] == ' ') {
                    hi -= 1
                }
                vd_push(out, sm_name(s[lo..hi]))
                a = k + 1
            }
        }
    } else {
        vd_push(out, sm_name(s))
    }
    for (var k: u64 = 0; k < vd_len(out); k += 1) {
        if (vd_bits(vd_at(out, k)) == 0) {
            vd_tb_reset()
            vd_tb_str("le résultat ")
            vd_tb_text(p, r)
            vd_tb_str(" de ")
            vd_tb_text(p, get(p, f, 2))
            vd_halt()
            return vd_new()
        }
    }
    return out
}

// join : les chemins qui se rejoignent ; ce qu'ils rendent
fn vd_join(p: ptr<P>, paths: u64, fr: u64) -> u64 {
    var kept: u64 = vd_new()
    for (var k: u64 = 0; k < vd_len(paths); k += 1) {
        if (sm_is_false(VD_SNOW[vd_at(paths, k)]) == 0) {
            vd_push(kept, vd_at(paths, k))
        }
    }
    var n: u64 = vd_len(kept)
    if (n == 0) {
        vd_set_now(sm_false())
        var zeros: u64 = vd_new()
        var kinds: u64 = vd_returned(p, VD_FF[fr])
        for (var k: u64 = 0; k < vd_len(kinds); k += 1) {
            var bits: u64 = vd_bits(vd_at(kinds, k))
            if (bits == 0) {
                bits = 64
            }
            vd_push(zeros, sm_const(0, bits))
        }
        return zeros
    }
    var last: u64 = vd_at(kept, n - 1)
    var values: u64 = vd_copy(VD_SVAL[last])
    var memory: u64 = vd_copy(VD_SMEM[last])
    var returned: u64 = vd_copy(VD_SRET[last])
    var now: u64 = VD_SNOW[last]
    var nowo: u64 = VD_SNOWO[last]
    if (n > 1) {
        nowo = vd_fresh()
    }
    var i: u64 = n - 1
    while (i > 0) {
        i -= 1
        var ps: u64 = vd_at(kept, i)
        var pv: u64 = VD_SVAL[ps]
        for (var k: u64 = 0; k < vd_len(pv); k += 1) {
            var name: u64 = vd_key(pv, k)
            var v: u64 = vd_at(pv, k)
            var old: u64 = vd_get(values, name)
            if (old == VD_NONE || SM_W[old] != SM_W[v] || v == old) {
                vd_put(values, name, v)
            } else {
                vd_put(values, name, sm_ite(VD_SNOW[ps], v, old))
            }
        }
        var pm: u64 = VD_SMEM[ps]               // {*p.memory, *memory} : chacune y est déjà (start)
        var regions: u64 = vd_new()
        for (var k: u64 = 0; k < vd_len(pm); k += 1) {
            vd_push(regions, vd_key(pm, k))
        }
        for (var k: u64 = 0; k < vd_len(memory); k += 1) {
            if (vd_get(pm, vd_key(memory, k)) == VD_NONE) {
                vd_push(regions, vd_key(memory, k))
            }
        }
        for (var k: u64 = 0; k < vd_len(regions); k += 1) {
            var region: u64 = vd_at(regions, k)
            var mine: u64 = vd_get(pm, region)
            if (mine == VD_NONE) {
                mine = vd_start(region)
            }
            var its: u64 = vd_get(memory, region)
            if (its == VD_NONE) {
                its = vd_start(region)
            }
            if (mine != its) {
                mine = vd_memory(mine, VD_NONE, VD_NONE, VD_SNOW[ps], its, VD_NONE)
            }
            vd_put(memory, region, mine)
        }
        var pr: u64 = VD_SRET[ps]
        var merged: u64 = vd_new()
        for (var k: u64 = 0; k < vd_len(pr); k += 1) {
            var v: u64 = vd_at(pr, k)
            var w: u64 = vd_at(returned, k)
            if (v == w) {
                vd_push(merged, v)
            } else {
                vd_push(merged, sm_ite(VD_SNOW[ps], v, w))
            }
        }
        returned = merged
        now = sm_or2(VD_SNOW[ps], now)
    }
    VD_FV[fr] = values
    VD_RMEM[VD_R] = memory
    vd_set_now_o(now, nowo)
    return returned
}

// possible : c, ou faux quand aucune entrée ne le rend vrai
fn vd_possible(c: u64, o: u64) -> u64 {
    VD_PO = o
    if (sm_is_true(c) == 1 || sm_is_false(c) == 1 || VD_STOPPED == 1) {
        return c
    }
    var r: u64 = VD_R
    if (vd_kg(c) != VD_RKNOWN[r]) {
        var st: u64 = SM_SP
        sm_push(c)
        var answer: u64 = sb_check(VD_RSOLVER[r], st, 1)
        SM_SP = st
        vd_checked()
        vd_tb_reset()
        vd_tb_str("possible : ")
        vd_tb_answer(answer)
        vd_note()
        vd_kg_set(c, VD_RKNOWN[r])
        vd_kv_set(c, 1)
        if (answer == ST_UNSAT) {
            vd_kv_set(c, 0)
        }
    }
    if (vd_kv(c) == 1) {
        return c
    }
    VD_PO = vd_fresh()
    return sm_false()
}

fn vd_tb_answer(answer: u64) {
    if (answer == ST_SAT) {
        vd_tb_str("sat")
    } else if (answer == ST_UNSAT) {
        vd_tb_str("unsat")
    } else {
        vd_tb_str("unknown")
    }
}

// split : les conditions des deux chemins d'ici ; le second dans VD_NO
global VD_NO: u64 = 0

fn vd_split(test: u64) -> u64 {
    var r: u64 = VD_R
    var yes: u64 = vd_possible(sm_and2(vd_now(), test), vd_fresh())
    var yeso: u64 = VD_PO
    var no: u64 = vd_possible(sm_and2(vd_now(), sm_not(test)), vd_fresh())
    var noo: u64 = VD_PO
    var forked: u64 = 0
    if (sm_is_false(yes) == 0 && sm_is_false(no) == 0) {
        forked = 1
    }
    VD_RFORKS[r] += forked
    if (VD_RCHOICES[r] == VD_NONE || sm_is_false(vd_now()) == 1) {
        VD_NO = no
        VD_NOO = noo
        VD_YESO = yeso
        return yes
    }
    if (forked == 1) {
        var k: u64 = vd_len(VD_RCHOSEN[r])
        var choice: u64 = 1
        if (k < vd_len(VD_RCHOICES[r])) {
            choice = vd_at(VD_RCHOICES[r], k)
        }
        vd_push(VD_RCHOSEN[r], choice)
        var taken: u64 = test
        if (choice == 0) {
            taken = sm_not(test)
        }
        vd_push(VD_RPATH[r], taken)
        sb_add(VD_RSOLVER[r], taken)
        VD_KGEN += 1
        VD_RKNOWN[r] = VD_KGEN
        if (choice == 1) {
            VD_YESO = VD_RNOWO[r]
            VD_NO = sm_false()
            VD_NOO = vd_fresh()
            return vd_now()
        }
        VD_YESO = vd_fresh()
        var f: u64 = sm_false()
        VD_NO = vd_now()
        VD_NOO = VD_RNOWO[r]
        return f
    }
    if (sm_is_false(yes) == 1) {
        VD_YESO = yeso
        VD_NO = vd_now()
        VD_NOO = VD_RNOWO[r]
        return yes
    }
    VD_NO = no
    VD_NOO = noo
    VD_YESO = VD_RNOWO[r]
    return vd_now()
}

fn vd_resize(v: u64, bits: u64, sgn: bool) -> u64 {
    var have: u64 = SM_W[v]
    if (bits < have) {
        return sm_extract(bits - 1, 0, v)
    }
    if (bits > have) {
        if (sgn) {
            return sm_sext(bits - have, v)
        }
        return sm_zext(bits - have, v)
    }
    return v
}

fn vd_truth(c: u64) -> u64 {
    var one: u64 = sm_const(1, 8)
    return sm_ite(c, one, sm_const(0, 8))
}

// `v != 0`, v de sa largeur
fn vd_nonzero(v: u64) -> u64 {
    return sm_ne(v, sm_const(0, SM_W[v]))
}

// --- la mémoire (P5) : _Memory, les régions, load et store ----------------------------------------

// un _Memory : six colonnes de VD_NM (projetées au premier --validate) ; VD_NONE : None
const VD_MB = 0                           // before : un store (value à at), ou la première de deux
const VD_MAT = 1
const VD_MV = 2
const VD_MT = 3                           // test : If(test, before, other)
const VD_MO = 4
const VD_MARR = 5                         // le tableau qu'elle est, fait quand une question le veut

fn vd_mg(c: u64, i: u64) -> u64 {
    var a: ptr<u64> = ptr<u64>(VD_MA)
    return a[c * VD_NM + i]
}

fn vd_ms(c: u64, i: u64, v: u64) {
    var a: ptr<u64> = ptr<u64>(VD_MA)
    a[c * VD_NM + i] = v
}

fn vd_memory(before: u64, at: u64, value: u64, test: u64, other: u64, array: u64) -> u64 {
    if (VD_MCOUNT >= VD_NM) {
        vd_stop("trop de mémoires")
    }
    var m: u64 = VD_MCOUNT
    VD_MCOUNT += 1
    vd_ms(VD_MB, m, before)
    vd_ms(VD_MAT, m, at)
    vd_ms(VD_MV, m, value)
    vd_ms(VD_MT, m, test)
    vd_ms(VD_MO, m, other)
    vd_ms(VD_MARR, m, array)
    return m
}

// une région « local N nom » : partie avec l'appel
fn vd_local(region: u64) -> bool {
    return vd_starts(sm_name_text(region), "local ")
}

// start : la région telle que la fonction l'a trouvée
fn vd_start(region: u64) -> u64 {
    var r: u64 = VD_R
    var m: u64 = vd_get(VD_RFIRST[r], region)
    if (m == VD_NONE) {
        vd_tb_reset()
        vd_tb_str("mémoire ")
        vd_tb_name(region)
        m = vd_memory(VD_NONE, VD_NONE, VD_NONE, VD_NONE, VD_NONE, sm_memory(vd_tb_intern()))
        vd_put(VD_RFIRST[r], region, m)
    }
    return m
}

// self.memory.get(region) or self.start(region)
fn vd_held(region: u64) -> u64 {
    var m: u64 = vd_get(VD_RMEM[VD_R], region)
    if (m == VD_NONE) {
        return vd_start(region)
    }
    return m
}

fn vd_content(region: u64) -> u64 {
    return vd_array(vd_held(region))
}

// array : les plus anciennes d'abord (une longue fonction est une longue chaîne)
fn vd_array(m0: u64) -> u64 {
    var todo: u64 = vd_new()
    vd_push(todo, m0)
    while (vd_len(todo) > 0) {
        var m: u64 = vd_at(todo, vd_len(todo) - 1)
        if (vd_mg(VD_MARR, m) != VD_NONE) {
            VD_DN[todo] -= 1
            continue
        }
        var b: u64 = vd_mg(VD_MB, m)
        var o: u64 = vd_mg(VD_MO, m)
        var missing: u64 = 0
        if (b != VD_NONE && vd_mg(VD_MARR, b) == VD_NONE) {
            vd_push(todo, b)
            missing = 1
        }
        if (o != VD_NONE && vd_mg(VD_MARR, o) == VD_NONE) {
            vd_push(todo, o)
            missing = 1
        }
        if (missing == 1) {
            continue
        }
        if (o != VD_NONE) {
            var x: u64 = vd_mg(VD_MARR, b)
            var y: u64 = vd_mg(VD_MARR, o)
            if (x == y) {
                vd_ms(VD_MARR, m, x)
            } else {
                vd_ms(VD_MARR, m, sm_ite(vd_mg(VD_MT, m), x, y))
            }
        } else {
            var arr: u64 = vd_mg(VD_MARR, b)
            var value: u64 = vd_mg(VD_MV, m)
            var at: u64 = vd_mg(VD_MAT, m)
            for (var k: u64 = 0; k < SM_W[value] / 8; k += 1) {
                var cell: u64 = sm_extract(8 * k + 7, 8 * k, value)
                var c: u64 = sm_const(k, 64)
                arr = sm_store(arr, sm_add2(at, c), cell)
            }
            vd_ms(VD_MARR, m, arr)
        }
        vd_checked()
    }
    return vd_mg(VD_MARR, m0)
}

// fetch : size octets de m, la valeur écrite là en dernier quand elle se voit
fn vd_fetch(m: u64, at: u64, size: u64) -> u64 {
    var key: u64 = (m << 40) | (at << 8) | size
    var loaded: u64 = VD_RLOADED[VD_R]
    var v: u64 = vd_get(loaded, key)
    if (v == VD_NONE) {
        v = vd_found(m, at, size)
        vd_put(loaded, key, v)
    }
    return v
}

fn vd_found(m0: u64, at: u64, size: u64) -> u64 {
    var m: u64 = m0
    while (vd_mg(VD_MV, m) != VD_NONE) {
        var away: u64 = sm_sub(at, vd_mg(VD_MAT, m))
        if (sm_is_const(away) == 0) {
            break
        }
        var d: i64 = i64(sm_sx(SM_NUM[away], SM_W[away]))
        var value: u64 = vd_mg(VD_MV, m)
        var written: i64 = i64(SM_W[value] / 8)
        if (d >= 0 && d + i64(size) <= written) {
            return sm_extract(8 * (u64(d) + size) - 1, 8 * u64(d), value)
        }
        if (d < written && d + i64(size) > 0) {
            break                               // une partie
        }
        m = vd_mg(VD_MB, m)
    }
    var b: u64 = vd_mg(VD_MB, m)
    var o: u64 = vd_mg(VD_MO, m)
    if (o != VD_NONE && b != VD_NONE) {
        var x: u64 = vd_fetch(b, at, size)
        var y: u64 = vd_fetch(o, at, size)
        if (x == y) {
            return x
        }
        return sm_ite(vd_mg(VD_MT, m), x, y)
    }
    var memory: u64 = vd_array(m)
    var cells: u64 = vd_new()
    var k: u64 = size
    while (k > 0) {
        k -= 1
        var c: u64 = sm_const(k, 64)
        vd_push(cells, sm_select(memory, sm_add2(at, c)))
    }
    if (size == 1) {
        return vd_at(cells, 0)
    }
    var st: u64 = SM_SP
    for (var j: u64 = 0; j < size; j += 1) {
        sm_push(vd_at(cells, j))
    }
    var out: u64 = sm_concat(st, size)
    SM_SP = st
    return out
}

// objects : les objets dont l'adresse est faite (@x), pas ceux où elle a été lue ; un dict nom -> terme
fn vd_objects(value: u64) -> u64 {
    var found: u64 = vd_new()
    VD_SEENG += 1
    var seen: ptr<u64> = ptr<u64>(VD_SEENA)
    var todo: u64 = vd_new()
    vd_push(todo, value)
    while (vd_len(todo) > 0) {
        VD_DN[todo] -= 1
        var e: u64 = vd_at(todo, vd_len(todo))
        if (seen[e] == VD_SEENG) {
            continue
        }
        seen[e] = VD_SEENG
        var o: u64 = SM_OP[e]
        if (o == SM_VAR) {
            var s: slice<u8> = sm_name_text(SM_NM[e])
            if (s.len > 0 && s[0] == '@') {
                vd_put(found, sm_name(s[1..s.len]), e)
            }
        } else if (o != SM_SELECT && o != SM_APP) {
            var from: u64 = 0
            if (o == SM_ITE) {
                from = 1
            }
            for (var k: u64 = from; k < SM_AN[e]; k += 1) {
                vd_push(todo, sm_arg(e, k))
            }
        }
    }
    return found
}

fn vd_text_less(a: u64, b: u64) -> bool {
    var x: slice<u8> = sm_name_text(a)
    var y: slice<u8> = sm_name_text(b)
    for (var k: u64 = 0; k < x.len && k < y.len; k += 1) {
        if (x[k] != y[k]) {
            if (x[k] < y[k]) {
                return 1
            }
            return 0
        }
    }
    if (x.len < y.len) {
        return 1
    }
    return 0
}

// les clés d'un dict, triées comme sorted() (octets UTF-8 : l'ordre des points de code)
fn vd_sorted_keys(d: u64) -> u64 {
    var out: u64 = vd_new()
    for (var k: u64 = 0; k < vd_len(d); k += 1) {
        vd_push(out, vd_key(d, k))
    }
    var n: u64 = vd_len(out)
    for (var i: u64 = 1; i < n; i += 1) {
        var j: u64 = i
        while (j > 0 && vd_text_less(vd_at(out, j), vd_at(out, j - 1))) {
            var t: u64 = vd_at(out, j)
            vd_dv_set(VD_DS[out] + j, vd_at(out, j - 1))
            vd_dv_set(VD_DS[out] + j - 1, t)
            j -= 1
        }
    }
    return out
}

// region : la mémoire où est l'adresse, et où (VD_AT) : par le symbole de l'objet d'où elle vient
global VD_AT: u64 = 0

fn vd_region(address: u64) -> u64 {
    var found: u64 = vd_objects(address)
    if (vd_len(found) == 0) {
        VD_AT = address
        return VD_HEAP
    }
    if (vd_len(found) > 1) {
        var names: u64 = vd_sorted_keys(found)
        vd_tb_reset()
        vd_tb_str("un pointeur vers ")
        for (var k: u64 = 0; k < vd_len(names); k += 1) {
            if (k > 0) {
                vd_tb_str(" ou ")
            }
            vd_tb_name(vd_at(names, k))
        }
        vd_halt()
        VD_AT = address
        return VD_HEAP
    }
    var zero: u64 = sm_const(0, 64)
    VD_AT = sm_substitute(address, vd_at(found, 0), zero)
    return vd_key(found, 0)
}

fn vd_load(address: u64, size: u64) -> u64 {
    var region: u64 = vd_region(address)
    var at: u64 = VD_AT
    var r: u64 = VD_R
    if (!vd_local(region)) {
        vd_push(VD_RREADS[r], region)
        vd_push(VD_RREADS[r], at)
        vd_push(VD_RREADS[r], size)
        vd_push(VD_RREADS[r], vd_now())
    }
    return vd_fetch(vd_held(region), at, size)
}

fn vd_store(address: u64, value: u64) {
    vd_store_only(address, value, VD_NONE)
}

// store(address, value, only=on) : on, pour chaque octet, s'il est écrit (VD_NONE : tous)
fn vd_store_only(address: u64, value0: u64, on: u64) {
    var value: u64 = value0
    var region: u64 = vd_region(address)
    var at: u64 = VD_AT
    if (!vd_local(region)) {
        var objs: u64 = vd_objects(value)
        for (var k: u64 = 0; k < vd_len(objs); k += 1) {
            if (vd_local(vd_key(objs, k))) {
                vd_tb_reset()
                vd_tb_str("l'adresse d'une variable locale est gardée en mémoire")
                vd_halt()
                return
            }
        }
    }
    var memory: u64 = vd_held(region)
    if (on != VD_NONE) {
        var old: u64 = vd_fetch(memory, at, SM_W[value] / 8)
        var cells: u64 = vd_new()
        for (var k: u64 = 0; k < vd_len(on); k += 1) {
            var x: u64 = sm_extract(8 * k + 7, 8 * k, value)
            vd_push(cells, sm_ite(vd_at(on, k), x, sm_extract(8 * k + 7, 8 * k, old)))
        }
        var st: u64 = SM_SP
        var j: u64 = vd_len(cells)
        while (j > 0) {
            j -= 1
            sm_push(vd_at(cells, j))
        }
        value = sm_concat(st, vd_len(cells))
        SM_SP = st
    }
    vd_put(VD_RMEM[VD_R], region, vd_memory(memory, at, value, VD_NONE, VD_NONE, VD_NONE))
}

// --- les structs (exprs.STRUCTS, SUBSTRUCTS, ELEM_SIZE) : la table donnée par vd_module -------------

// _element : T de ptr<T> et de [T; n] ; VD_NONE sinon
fn vd_element(k: u64) -> u64 {
    if (k == VD_NONE) {
        return VD_NONE
    }
    var s: slice<u8> = sm_name_text(k)
    if (s.len > 0 && s[0] == '[') {
        var cut: u64 = VD_NONE
        for (var j: u64 = 1; j + 1 < s.len; j += 1) {
            if (s[j] == ';' && s[j + 1] == ' ') {
                cut = j
            }
        }
        if (cut == VD_NONE) {
            return sm_name("")
        }
        return sm_name(s[1..cut])
    }
    if (vd_starts(s, "ptr<") && s.len > 4) {
        return sm_name(s[4..s.len - 1])
    }
    return VD_NONE
}

fn vd_ptr_to(elem: u64) -> u64 {
    vd_tb_reset()
    vd_tb_str("ptr<")
    vd_tb_name(elem)
    vd_tb_str(">")
    return vd_tb_intern()
}

// une ligne de la table : (genre, struct, champ, type ou taille, décalage) ; genre 0 STRUCTS,
// 1 ELEM_SIZE (struct : son nom ; champ : VD_NONE ; type : la taille), 2 SUBSTRUCTS
fn vd_lay(p: ptr<P>, tag: u64, st: u64, field: u64) -> u64 {
    var rows: ptr<u64> = ptr<u64>(VD_LAYA)
    for (var k: u64 = 0; k < VD_LAYN; k += 1) {
        var row: u64 = 5 * k
        if (rows[row] == tag && vd_text(p, rows[row + 1]) == st && (tag == 1 || vd_text(p, rows[row + 2]) == field)) {
            return row
        }
    }
    return VD_NONE
}

// ELEM_SIZE.get(kind, default)
fn vd_elem_size(p: ptr<P>, k: u64, default: u64) -> u64 {
    if (k == VD_NONE) {
        return default
    }
    var s: slice<u8> = sm_name_text(k)
    if (vd_same(s, "u8") || vd_same(s, "i8") || vd_same(s, "bool")) {
        return 1
    }
    if (vd_same(s, "u16") || vd_same(s, "i16")) {
        return 2
    }
    if (vd_same(s, "u32") || vd_same(s, "i32") || vd_same(s, "f32")) {
        return 4
    }
    if (vd_same(s, "u64") || vd_same(s, "i64") || vd_same(s, "f64")) {
        return 8
    }
    var row: u64 = vd_lay(p, 1, k, VD_NONE)
    if (row == VD_NONE) {
        return default
    }
    var rows: ptr<u64> = ptr<u64>(VD_LAYA)
    return rows[row + 3]
}

// field_at : (type, décalage) d'un champ, d'une struct tenue (pos), d'un élément d'un tableau tenu
// (data[]) ; VD_FTYPE, VD_FOFF ; 0 : aucun
global VD_FTYPE: u64 = 0
global VD_FOFF: u64 = 0

fn vd_field_at(p: ptr<P>, st: u64, field: u64) -> bool {
    var rows: ptr<u64> = ptr<u64>(VD_LAYA)
    var s: slice<u8> = sm_name_text(field)
    var inside: u64 = VD_NONE
    for (var j: u64 = 0; j + 1 < s.len && inside == VD_NONE; j += 1) {
        if (s[j] == '[' && s[j + 1] == ']') {
            inside = j
        }
    }
    if (inside != VD_NONE) {                   // array_field
        var arow: u64 = vd_lay(p, 0, st, sm_name(s[0..inside]))
        if (arow == VD_NONE) {
            return 0
        }
        var held: u64 = vd_text(p, rows[arow + 3])
        var hs: slice<u8> = sm_name_text(held)
        if (hs.len == 0 || hs[0] != '[') {
            return 0
        }
        var elem: u64 = vd_element(held)
        var off: u64 = rows[arow + 4]
        var rest: slice<u8> = s[inside + 2..s.len]
        if (rest.len == 0) {
            VD_FTYPE = elem
            VD_FOFF = off
            return 1
        }
        if (rest[0] == '.') {
            rest = rest[1..rest.len]
        }
        if (!vd_field_at(p, elem, sm_name(rest))) {
            return 0
        }
        VD_FOFF = off + VD_FOFF
        return 1
    }
    var row: u64 = vd_lay(p, 0, st, field)
    if (row == VD_NONE) {
        row = vd_lay(p, 2, st, field)
    }
    if (row == VD_NONE) {
        return 0
    }
    VD_FTYPE = vd_text(p, rows[row + 3])
    VD_FOFF = rows[row + 4]
    return 1
}

// la struct d'un champ tableau (STRUCTS[elem][inner][0]) : son élément ; VD_NONE sinon
fn vd_inner_elem(p: ptr<P>, st: u64, inner: u64) -> u64 {
    var row: u64 = vd_lay(p, 0, st, inner)
    if (row == VD_NONE) {
        vd_stop("un champ tableau hors de STRUCTS")
    }
    var rows: ptr<u64> = ptr<u64>(VD_LAYA)
    return vd_element(vd_text(p, rows[row + 3]))
}

// --- les lieux ---------------------------------------------------------------------------------

fn vd_global_kind(p: ptr<P>, name: u64) -> u64 {
    var gs: ptr<u64> = ptr<u64>(VD_GLA)
    for (var k: u64 = 0; k < VD_GLN; k += 1) {
        if (vd_text(p, get(p, gs[k], 2)) == name) {
            return vd_text(p, get(p, gs[k], 3))
        }
    }
    return VD_NONE
}

// place : l'adresse d'un élément ; son type dans VD_ELEM
global VD_ELEM: u64 = 0

fn vd_place(p: ptr<P>, e: u64, fr: u64) -> u64 {
    var base: u64 = vd_text(p, get(p, e, 2))
    var kind: u64 = VD_NONE
    var bv: u64 = vd_get(VD_FV[fr], base)
    if (bv != VD_NONE) {
        kind = vd_get(VD_FK[fr], base)
    } else if (vd_global(p, base)) {
        kind = vd_ptr_to(vd_global_kind(p, base))
        vd_tb_reset()
        vd_tb_byte('@')
        vd_tb_name(base)
        bv = sm_var(vd_tb_intern(), 64)
    } else {
        vd_tb_reset()
        vd_tb_name(base)
        vd_tb_str(" n'est pas une variable connue")
        vd_halt()
        VD_ELEM = vd_k("u64")
        return sm_const(0, 64)
    }
    var elem: u64 = vd_element(kind)
    if (elem == VD_NONE) {
        vd_stop("un élément d'autre chose qu'un pointeur ou un tableau")
    }
    var stride: u64 = vd_elem_size(p, elem, 8)
    var offset: u64 = 0
    var field: u64 = get(p, e, 3)
    if (field != NONE) {
        var fname: u64 = vd_text(p, field)
        var fs: slice<u8> = sm_name_text(fname)
        if ((fs.len > 0 && fs[0] == '@') || !vd_field_at(p, elem, fname)) {
            vd_stop("le champ d'un élément")
        }
        var held: u64 = VD_FTYPE
        var hoff: u64 = VD_FOFF
        for (var j: u64 = 0; j + 1 < fs.len; j += 1) {
            if (fs[j] == '[' && fs[j + 1] == ']') {
                var inner: u64 = vd_inner_elem(p, elem, sm_name(fs[0..j]))
                stride = vd_elem_size(p, inner, 8)
                break
            }
        }
        elem = held
        offset = hoff
    }
    var index: u64 = vd_value(p, get(p, e, 4), vd_k("u64"), fr)
    var scaled: u64 = sm_mul(index, sm_const(stride, 64))
    var sum: u64 = sm_add2(bv, scaled)
    VD_ELEM = elem
    return sm_add2(sum, sm_const(offset, 64))
}

// read : un élément
fn vd_read(p: ptr<P>, e: u64, fr: u64) -> u64 {
    return vd_read_as(p, e, fr, VD_NONE)
}

// read(e, frame, kind) : un élément, ou un vecteur d'éléments depuis lui quand kind en est un
fn vd_read_as(p: ptr<P>, e: u64, fr: u64, kind: u64) -> u64 {
    var address: u64 = vd_place(p, e, fr)
    var elem: u64 = VD_ELEM
    var bits: u64 = 0
    if (vd_vector(kind)) {
        bits = vd_bits(kind)
    } else {
        bits = vd_bits(elem)
    }
    if (bits == 0) {
        vd_stop("un élément qui n'est pas un entier")
    }
    return vd_load(address, bits / 8)
}

// lanes : pour chaque octet du masque, si sa voie est allumée (le bit haut de la voie)
fn vd_lanes(p: ptr<P>, mask: u64, fr: u64) -> u64 {
    var held: u64 = vd_get(VD_FV[fr], mask)
    var mk: u64 = vd_get(VD_FK[fr], mask)
    if (held == VD_NONE || mk == VD_NONE) {
        vd_stop("le masque d'une lecture")
    }
    var size: u64 = vd_elem_size(p, vd_lane_kind(mk), 0)
    if (size == 0 || size == VD_NONE || vd_bits(mk) == 0) {
        vd_stop("le masque d'une lecture")
    }
    var on: u64 = vd_new()
    for (var k: u64 = 0; k < SM_W[held] / 8; k += 1) {
        var top: u64 = 8 * size * (k / size + 1) - 1
        vd_push(on, sm_eq(sm_extract(top, top, held), sm_const(1, 1)))
    }
    return on
}

// masked : les octets des voies éteintes à 0
fn vd_masked(v: u64, on: u64) -> u64 {
    var st: u64 = SM_SP
    var n: u64 = vd_len(on)
    var cells: u64 = vd_new()
    for (var k: u64 = 0; k < n; k += 1) {
        var byte: u64 = sm_extract(8 * k + 7, 8 * k, v)
        vd_push(cells, sm_ite(vd_at(on, k), byte, sm_const(0, 8)))
    }
    var j: u64 = n
    while (j > 0) {
        j -= 1
        sm_push(vd_at(cells, j))
    }
    var r: u64 = sm_concat(st, n)
    SM_SP = st
    return r
}

// unknown_call : un extern lit et écrit la mémoire des pointeurs donnés, et la mémoire commune
fn vd_unknown_call(p: ptr<P>, e: u64, fr: u64, results: u64) -> u64 {
    if (results != 0 && results != VD_NONE) {
        vd_stop("le résultat d'une fonction externe")
    }
    var args: u64 = vd_new()
    for (var a: u64 = get(p, e, 4); a != NIL; a = get(p, a, 7)) {
        var ak: u64 = vd_kind(p, a, fr)
        if (ak == VD_NONE) {
            ak = vd_k("u64")
        }
        vd_push(args, vd_value(p, a, ak, fr))
    }
    var reached: u64 = vd_new()               // un ensemble : région -> 1
    vd_put(reached, VD_HEAP, 1)
    for (var k: u64 = 0; k < vd_len(args); k += 1) {
        if (SM_W[vd_at(args, k)] == 64) {
            vd_put(reached, vd_region(vd_at(args, k)), 1)
        }
    }
    var order: u64 = vd_sorted_keys(reached)
    var before: u64 = vd_new()
    for (var k: u64 = 0; k < vd_len(order); k += 1) {
        vd_push(before, vd_content(vd_at(order, k)))
    }
    for (var k: u64 = 0; k < vd_len(order); k += 1) {
        var region: u64 = vd_at(order, k)
        vd_tb_reset()
        vd_tb_text(p, get(p, e, 2))
        vd_tb_str(" écrit ")
        vd_tb_name(region)
        var nm: u64 = vd_tb_intern()
        var st: u64 = SM_SP
        for (var j: u64 = 0; j < vd_len(args); j += 1) {
            sm_push(vd_at(args, j))
        }
        for (var j: u64 = 0; j < vd_len(before); j += 1) {
            sm_push(vd_at(before, j))
        }
        var app: u64 = sm_app_memory(nm, st, vd_len(args) + vd_len(before))
        SM_SP = st
        vd_checked()
        vd_put(VD_RMEM[VD_R], region, vd_memory(VD_NONE, VD_NONE, VD_NONE, VD_NONE, VD_NONE, app))
    }
    return vd_new()
}

// --- les expressions -------------------------------------------------------------------------------

fn vd_kind_of_name(p: ptr<P>, fr: u64, n: u64) -> u64 {
    var k: u64 = vd_get(VD_FK[fr], n)
    if (k != VD_NONE) {
        var s: slice<u8> = sm_name_text(k)
        if (s.len > 0 && s[0] == '[') {
            return vd_ptr_to(vd_element(k))
        }
    }
    return k
}

// kind : le type où l'expression se calcule ; VD_NONE : des littéraux seulement
fn vd_kind(p: ptr<P>, e: u64, fr: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        return vd_kind_of_name(p, fr, vd_text(p, get(p, e, 2)))
    }
    if (kd == N_INDEX) {
        var base: u64 = vd_text(p, get(p, e, 2))
        var kind: u64 = vd_get(VD_FK[fr], base)
        if (kind == VD_NONE && vd_global(p, base)) {
            kind = vd_ptr_to(vd_global_kind(p, base))
        }
        var elem: u64 = vd_element(kind)
        if (elem == VD_NONE || get(p, e, 3) == NONE) {
            return elem
        }
        if (vd_field_at(p, elem, vd_text(p, get(p, e, 3)))) {
            return VD_FTYPE
        }
        return VD_NONE
    }
    if (kd == N_CHAINED) {
        vd_stop("la mémoire")
    }
    if (kd == N_MASKED) {
        return VD_NONE
    }
    if (kd == N_CONVERT) {
        return vd_text(p, get(p, e, 2))
    }
    if (kd == N_FLOAT) {                       // FloatLit.kind : celui d'un comptime K: f32, None sinon
        if (get(p, e, 3) == 0 || get(p, e, 3) == NONE) {
            return VD_NONE
        }
        return vd_text(p, get(p, e, 3))
    }
    if (kd == N_FNCALL) {
        var f: u64 = vd_function(p, vd_text(p, get(p, e, 2)))
        if (f != NIL) {
            if (get(p, f, 3) == NONE) {
                return VD_NONE
            }
            return vd_text(p, get(p, f, 3))
        }
        return VD_NONE
    }
    if (kd == N_BUILTIN) {
        if (vd_is(p, get(p, e, 2), "popcount")) {
            return vd_k("u64")
        }
        return VD_NONE
    }
    if (kd == N_REF || kd == N_ADDROF || kd == N_STR) {
        return vd_k("ptr")
    }
    if (kd == N_BINOP) {
        var op: u64 = get(p, e, 2)
        var lhs: u64 = get(p, e, 4)
        var rhs: u64 = get(p, e, 5)
        if (vd_is(p, op, "mulhi")) {
            return vd_k("u64")
        }
        if (vd_is(p, op, "<<") || vd_is(p, op, ">>")) {
            return vd_kind(p, lhs, fr)
        }
        if (vd_is(p, op, "select") && get(p, rhs, 0) == N_BINOP) {
            lhs = get(p, rhs, 4)
            rhs = get(p, rhs, 5)
        }
        if (vd_comparison(p, op)) {
            return vd_k("bool")
        }
        if (vd_is(p, op, "keep")) {
            return vd_kind(p, rhs, fr)
        }
        var a: u64 = vd_kind(p, lhs, fr)
        var b: u64 = vd_kind(p, rhs, fr)
        if (a != VD_NONE && b != VD_NONE) {
            return vd_wider(a, b)
        }
        if (a != VD_NONE) {
            return a
        }
        return b
    }
    return VD_NONE
}

fn vd_comparison(p: ptr<P>, op: u64) -> bool {
    if (vd_is(p, op, "==") || vd_is(p, op, "!=") || vd_is(p, op, "<") || vd_is(p, op, "<=") || vd_is(p, op, ">") || vd_is(p, op, ">=")) {
        return 1
    }
    return 0
}

// value : e dans le type de ce qui la reçoit
fn vd_value(p: ptr<P>, e: u64, want: u64, fr: u64) -> u64 {
    var own: u64 = vd_kind(p, e, fr)
    var kind: u64 = want
    var kd: u64 = get(p, e, 0)
    if (own != VD_NONE && vd_integer(own) && vd_integer(want)) {
        kind = vd_wider(own, want)
    } else if (own != VD_NONE && own != want && kd != N_IMM && kd != N_FLOAT) {
        if (vd_integer(own) != vd_integer(want) && !(vd_address(own) || vd_address(want))) {
            vd_stop("une valeur d'un autre type")
        }
        if (vd_address(own) || vd_address(want) || vd_vector(want)) {
            kind = want
        } else {
            kind = own
        }
    }
    var v: u64 = vd_computed(p, e, kind, fr)
    var bits: u64 = vd_bits(want)
    if (bits == 0) {
        vd_stop("une valeur d'un type sans largeur")
    }
    if (vd_is_bool(want) && !vd_is_bool(kind)) {
        return vd_truth(vd_nonzero(v))
    }
    if (vd_integer(want) || vd_address(want)) {
        return vd_resize(v, bits, vd_signed(kind))
    }
    return v
}

fn vd_computed(p: ptr<P>, e: u64, kind: u64, fr: u64) -> u64 {
    var bits: u64 = vd_bits(kind)
    if (bits == 0) {
        vd_stop("un calcul d'un type sans largeur")
    }
    var whole: bool = 0
    if (vd_integer(kind) || vd_address(kind)) {
        whole = 1
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM && whole) {
        return sm_const(get(p, e, 2), bits)
    }
    if (kd == N_IMM || kd == N_FLOAT) {
        return vd_literal(p, e, kind, bits)
    }
    if (kd == N_NAME) {
        var n: u64 = vd_text(p, get(p, e, 2))
        var v: u64 = vd_get(VD_FV[fr], n)
        if (v == VD_NONE) {
            if (vd_global(p, n)) {
                vd_tb_reset()
                vd_tb_byte('@')
                vd_tb_name(n)
                return sm_var(vd_tb_intern(), 64)
            }
            vd_stop("un nom qui n'est pas une variable connue")
        }
        if (whole) {
            return vd_resize(v, bits, vd_signed(vd_get(VD_FK[fr], n)))
        }
        if (SM_W[v] != bits) {
            vd_tb_reset()
            vd_tb_name(n)
            vd_tb_str(": ")
            vd_tb_name(vd_get(VD_FK[fr], n))
            vd_tb_str(" pour ")
            vd_tb_name(kind)
            vd_halt()
            return sm_const(0, bits)
        }
        return v
    }
    if (kd == N_ADDROF) {
        vd_tb_reset()
        vd_tb_byte('@')
        vd_tb_text(p, get(p, e, 2))
        return sm_var(vd_tb_intern(), 64)
    }
    if (kd == N_INDEX) {
        var held: u64 = vd_read_as(p, e, fr, kind)
        if (!whole) {
            return held
        }
        return vd_resize(held, bits, vd_signed(vd_kind(p, e, fr)))
    }
    if (kd == N_REF) {
        var at: u64 = get(p, e, 4)
        if (get(p, at, 0) == N_INDEX) {
            return vd_place(p, at, fr)
        }
        if (get(p, at, 0) == N_NAME) {
            var rn: u64 = vd_text(p, get(p, at, 2))
            if (vd_get(VD_FR[fr], rn) != VD_NONE) {
                return vd_get(VD_FV[fr], rn)
            }
            vd_tb_reset()                      // `&k` n'est pas suivi : le texte de Python, sans imprimer l'arbre
            vd_tb_str("`&")
            vd_tb_name(rn)
            vd_tb_str("` n'est pas suivi")
            vd_halt()
            return sm_const(0, bits)
        }
        vd_stop("une adresse prise")
    }
    if (kd == N_CONVERT) {
        var to: u64 = vd_text(p, get(p, e, 2))
        if (!whole) {
            return vd_convert(p, to, get(p, e, 4), fr)
        }
        return vd_resize(vd_convert(p, to, get(p, e, 4), fr), bits, vd_signed(to))
    }
    if (kd == N_MASKED) {                      // masked(a[i], on) : les voies éteintes lues 0
        var at: u64 = get(p, e, 4)
        if (get(p, at, 0) != N_INDEX) {
            vd_stop("la mémoire")
        }
        var v: u64 = vd_read_as(p, at, fr, kind)
        return vd_masked(v, vd_lanes(p, vd_text(p, get(p, e, 2)), fr))
    }
    if (kd == N_BUILTIN) {                     // Call : fn:inner:kind, une opération inconnue
        var inner: u64 = vd_kind(p, get(p, e, 4), fr)
        if (inner == VD_NONE) {
            inner = kind
        }
        var arg: u64 = vd_value(p, get(p, e, 4), inner, fr)
        vd_tb_reset()
        vd_tb_text(p, get(p, e, 2))
        vd_tb_byte(':')
        vd_tb_name(inner)
        vd_tb_byte(':')
        vd_tb_name(kind)
        return vd_symbol1(vd_tb_intern(), arg, bits)
    }
    if (kd == N_FNCALL) {
        var got: u64 = vd_call(p, e, fr, 1)
        if (vd_len(got) != 1) {
            vd_stop("un appel sans un résultat")
        }
        if (!whole) {
            return vd_at(got, 0)
        }
        return vd_resize(vd_at(got, 0), bits, vd_signed(vd_kind(p, e, fr)))
    }
    if (kd == N_BINOP) {
        var op: u64 = get(p, e, 2)
        var lhs: u64 = get(p, e, 4)
        var rhs: u64 = get(p, e, 5)
        if (vd_is(p, op, "select") && get(p, lhs, 0) == N_BINOP && get(p, rhs, 0) == N_BINOP) {
            var c: u64 = vd_compared(p, lhs, fr)
            var x: u64 = vd_value(p, get(p, rhs, 4), kind, fr)
            return sm_ite(c, x, vd_value(p, get(p, rhs, 5), kind, fr))
        }
        if (vd_is(p, op, "keep") && get(p, lhs, 0) == N_BINOP) {
            var c: u64 = vd_compared(p, lhs, fr)
            var x: u64 = vd_value(p, rhs, kind, fr)
            return sm_ite(c, x, sm_const(0, bits))
        }
        if (vd_comparison(p, op) && whole) {
            return vd_resize(vd_truth(vd_compared(p, e, fr)), bits, 0)
        }
        if (!whole) {                          // op:kind, une opération inconnue des deux valeurs
            var fa: u64 = vd_value(p, lhs, kind, fr)
            var fb: u64 = vd_value(p, rhs, kind, fr)
            vd_tb_reset()
            vd_tb_text(p, op)
            vd_tb_byte(':')
            vd_tb_name(kind)
            return vd_symbol2(vd_tb_intern(), fa, fb, bits)
        }
        if (vd_is(p, op, "<<") || vd_is(p, op, ">>")) {
            var ck: u64 = vd_kind(p, rhs, fr)
            if (ck == VD_NONE) {
                ck = vd_k("u64")
            }
            var count: u64 = vd_value(p, rhs, ck, fr)
            var wide: u64 = vd_resize(count, 64, 0)
            count = vd_resize(sm_bitwise(SM_BAND, wide, sm_const(63, 64)), bits, 0)
            return vd_shifted(p, op, kind, vd_value(p, lhs, kind, fr), count)
        }
        var a: u64 = vd_value(p, lhs, kind, fr)
        return vd_applied(p, op, kind, a, vd_value(p, rhs, kind, fr))
    }
    vd_stop("une expression")
    return 0
}

fn vd_shifted(p: ptr<P>, op: u64, kind: u64, a: u64, count: u64) -> u64 {
    if (vd_is(p, op, "<<")) {
        return sm_shift(SM_SHL, a, count)
    }
    if (vd_signed(kind)) {
        return sm_shift(SM_ASHR, a, count)
    }
    return sm_shift(SM_LSHR, a, count)
}

fn vd_applied(p: ptr<P>, op: u64, kind: u64, a: u64, b: u64) -> u64 {
    var sgn: bool = vd_signed(kind)
    if (vd_is(p, op, "+")) {
        return sm_add2(a, b)
    }
    if (vd_is(p, op, "-")) {
        return sm_sub(a, b)
    }
    if (vd_is(p, op, "*")) {
        return sm_mul(a, b)
    }
    if (vd_is(p, op, "&")) {
        return sm_bitwise(SM_BAND, a, b)
    }
    if (vd_is(p, op, "|")) {
        return sm_bitwise(SM_BOR, a, b)
    }
    if (vd_is(p, op, "^")) {
        return sm_bitwise(SM_BXOR, a, b)
    }
    if (vd_is(p, op, "<<") || vd_is(p, op, ">>")) {
        return vd_shifted(p, op, kind, a, sm_bitwise(SM_BAND, b, sm_const(63, SM_W[b])))
    }
    if (vd_is(p, op, "/") || vd_is(p, op, "%")) {
        var r: u64 = VD_R
        var zero: u64 = sm_eq(b, sm_const(0, SM_W[b]))
        var stops: u64 = sm_and2(vd_now(), zero)
        VD_RTRAP[r] = sm_or2(VD_RTRAP[r], stops)
        var nz: u64 = sm_ne(b, sm_const(0, SM_W[b]))
        vd_set_now(sm_and2(vd_now(), nz))
        if (vd_is(p, op, "/")) {
            if (sgn) {
                return sm_division(SM_SDIV, a, b)
            }
            return sm_division(SM_UDIV, a, b)
        }
        if (sgn) {
            return sm_division(SM_SREM, a, b)
        }
        return sm_division(SM_UREM, a, b)
    }
    if (vd_is(p, op, "min") || vd_is(p, op, "max")) {
        var less: u64 = 0
        if (sgn) {
            less = sm_compare(SM_SLT, a, b)
        } else {
            less = sm_compare(SM_ULT, a, b)
        }
        if (vd_is(p, op, "min")) {
            return sm_ite(less, a, b)
        }
        return sm_ite(less, b, a)
    }
    if (vd_is(p, op, "mulhi")) {               // sur 128 bits, la moitié haute
        var wide: u64 = sm_mul(vd_resize(a, 128, sgn), vd_resize(b, 128, sgn))
        return sm_extract(127, 64, wide)
    }
    vd_stop("une opération")
    return 0
}

fn vd_convert(p: ptr<P>, to: u64, arg: u64, fr: u64) -> u64 {
    var own: u64 = vd_kind(p, arg, fr)
    if (own == VD_NONE) {
        own = to
    }
    var v: u64 = vd_value(p, arg, own, fr)
    var bits: u64 = vd_bits(to)
    if (bits == 0) {
        vd_stop("une conversion")
    }
    if ((vd_integer(own) || vd_address(own)) && (vd_integer(to) || vd_address(to))) {
        if (vd_is_bool(to) && !vd_is_bool(own)) {
            return vd_truth(vd_nonzero(v))
        }
        return vd_resize(v, bits, vd_signed(own))
    }
    if (own == to) {
        return v
    }
    vd_tb_reset()                              // own -> to, une opération inconnue
    vd_tb_name(own)
    vd_tb_str(" -> ")
    vd_tb_name(to)
    return vd_symbol1(vd_tb_intern(), v, bits)
}

// symbol : une opération laissée inconnue, les mêmes opérandes donnent le même résultat
fn vd_symbol1(nm: u64, a: u64, bits: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    var r: u64 = sm_app(nm, st, 1, bits)
    SM_SP = st
    return r
}

fn vd_symbol2b(nm: u64, a: u64, b: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var r: u64 = sm_app(nm, st, 2, SM_BOOL)
    SM_SP = st
    return r
}

fn vd_symbol2(nm: u64, a: u64, b: u64, bits: u64) -> u64 {
    var st: u64 = SM_SP
    sm_push(a)
    sm_push(b)
    var r: u64 = sm_app(nm, st, 2, bits)
    SM_SP = st
    return r
}

// literal : les bits d'un flottant (struct.pack), répétés sur un vecteur ; 0 seulement pour un autre type
fn vd_literal(p: ptr<P>, e: u64, kind: u64, bits: u64) -> u64 {
    var s: slice<u8> = sm_name_text(vd_lane_kind(kind))
    var neg: u64 = 0
    var mag: u64 = 0
    var zero: bool = 0
    if (get(p, e, 0) == N_IMM) {
        mag = get(p, e, 2)
        if (get(p, e, 3) != 0) {
            neg = 1
            mag = 0 - mag
        }
        if (mag == 0) {
            zero = 1
        }
    } else {
        var ft: slice<u8> = text_of(p, get(p, e, 2))
        zero = 1
        for (var k: u64 = 0; k < ft.len; k += 1) {
            if (ft[k] >= '1' && ft[k] <= '9') {
                zero = 0
            }
            if (ft[k] == 'e' || ft[k] == 'E') {
                k = ft.len
            }
        }
    }
    if (!vd_same(s, "f32") && !vd_same(s, "f64")) {
        if (!zero) {
            vd_stop("un littéral pour un type qui n'est pas flottant")
        }
        return sm_const(0, bits)
    }
    FL_ERR = 0
    var b64: u64 = 0
    if (get(p, e, 0) == N_IMM) {
        b64 = fl_f64_of(mag, 0, neg)
    } else {
        b64 = fl_f64_bits_of(text_of(p, get(p, e, 2)))
    }
    if (vd_same(s, "f32")) {
        b64 = fl_f32_bits_of(b64)
    }
    if (FL_ERR != 0) {
        FL_ERR = 0
        vd_stop("un littéral flottant")
    }
    if (bits <= 64) {
        return sm_const(b64, bits)
    }
    var one: u64 = 64                          // répété sur les voies d'un vecteur
    if (vd_same(s, "f32")) {
        one = 32
    }
    var v: u64 = b64
    var vw: u64 = one
    while (vw < bits) {
        v = sm_njoin(v, vw, b64, one)
        vw += one
    }
    return sm_const(v, bits)
}

fn vd_negative_imm(p: ptr<P>, e: u64) -> bool {
    if (get(p, e, 0) == N_IMM && get(p, e, 3) != 0) {
        return 1
    }
    return 0
}

// compared : un BinOp de comparaison ou un Cond
fn vd_compared(p: ptr<P>, c: u64, fr: u64) -> u64 {
    var lhs: u64 = get(p, c, 4)
    var rhs: u64 = get(p, c, 5)
    var op: u64 = get(p, c, 2)
    var ka: u64 = vd_kind(p, lhs, fr)
    var kb: u64 = vd_kind(p, rhs, fr)
    var kind: u64 = VD_NONE
    if (ka != VD_NONE && kb != VD_NONE) {
        kind = vd_wider(ka, kb)
    } else if (ka != VD_NONE) {
        kind = ka
    } else if (kb != VD_NONE) {
        kind = kb
    } else if (vd_negative_imm(p, lhs) || vd_negative_imm(p, rhs)) {
        kind = vd_k("i64")
    } else {
        kind = vd_k("u64")
    }
    var a: u64 = vd_value(p, lhs, kind, fr)
    var b: u64 = vd_value(p, rhs, kind, fr)
    if (!(vd_integer(kind) || vd_address(kind))) {
        vd_tb_reset()                          // op:kind, un test inconnu
        vd_tb_text(p, op)
        vd_tb_byte(':')
        vd_tb_name(kind)
        return vd_symbol2b(vd_tb_intern(), a, b)
    }
    if (vd_is(p, op, "==")) {
        return sm_eq(a, b)
    }
    if (vd_is(p, op, "!=")) {
        return sm_ne(a, b)
    }
    var sgn: bool = vd_signed(kind)
    if (get(p, c, 0) == N_COND && get(p, c, 6) != 0) {
        sgn = 1
    }
    if (sgn) {                              // le dict de Python : les quatre faits, un rendu
        var lt: u64 = sm_compare(SM_SLT, a, b)
        var le: u64 = sm_compare(SM_SLE, a, b)
        var gt: u64 = sm_compare(SM_SLT, b, a)
        var ge: u64 = sm_compare(SM_SLE, b, a)
        if (vd_is(p, op, "<")) {
            return lt
        }
        if (vd_is(p, op, "<=")) {
            return le
        }
        if (vd_is(p, op, ">")) {
            return gt
        }
        return ge
    }
    if (vd_is(p, op, "<")) {
        return sm_compare(SM_ULT, a, b)
    }
    if (vd_is(p, op, "<=")) {
        return sm_compare(SM_ULE, a, b)
    }
    if (vd_is(p, op, ">")) {
        return sm_compare(SM_ULT, b, a)
    }
    return sm_compare(SM_ULE, b, a)
}

// cond : le test ; ce que fait son côté droit n'arrive que s'il est atteint
fn vd_cond(p: ptr<P>, c: u64, fr: u64) -> u64 {
    var kd: u64 = get(p, c, 0)
    if (kd == N_COND) {
        return vd_compared(p, c, fr)
    }
    if (kd == N_NOT) {
        return sm_not(vd_cond(p, get(p, c, 4), fr))
    }
    if (kd == N_BOOLOP) {
        var both: bool = vd_is(p, get(p, c, 2), "&&")
        var left: u64 = vd_cond(p, get(p, c, 4), fr)
        var entered: u64 = vd_now()
        var enteredo: u64 = VD_RNOWO[VD_R]
        var side: u64 = left
        if (!both) {
            side = sm_not(left)
        }
        vd_set_now(sm_and2(entered, side))
        var reached: u64 = VD_RNOWO[VD_R]
        var right: u64 = vd_cond(p, get(p, c, 5), fr)
        if (VD_RNOWO[VD_R] != reached) {
            vd_stop("un test qui peut arrêter le programme")
        }
        vd_set_now_o(entered, enteredo)
        if (both) {
            return sm_and2(left, right)
        }
        return sm_or2(left, right)
    }
    vd_stop("un test")
    return 0
}

// --- les appels ----------------------------------------------------------------------------------

fn vd_call(p: ptr<P>, e: u64, fr: u64, results: u64) -> u64 {
    var name: u64 = vd_text(p, get(p, e, 2))
    var f: u64 = vd_function(p, name)
    if (f == NIL || (get(p, get(p, f, 6), 5) & F_EXTERN) != 0 || vd_get(VD_FV[fr], name) != VD_NONE) {
        return vd_unknown_call(p, e, fr, results)
    }
    var given: u64 = vd_new()
    var ps: u64 = get(p, f, 4)
    var args: u64 = get(p, e, 4)
    while (ps != NIL && args != NIL) {
        vd_push(given, vd_value(p, args, vd_text(p, get(p, ps, 3)), fr))
        ps = get(p, ps, 7)
        args = get(p, args, 7)
    }
    if (ps != NIL || args != NIL) {
        vd_stop("un appel sans le bon nombre d'arguments")
    }
    return vd_run(p, f, given)
}

fn vd_frame(f: u64) -> u64 {
    if (VD_FCOUNT >= VD_NF) {
        vd_stop("trop de cadres")
    }
    var fr: u64 = VD_FCOUNT
    VD_FCOUNT += 1
    VD_FF[fr] = f
    VD_FK[fr] = vd_new()
    VD_FV[fr] = vd_new()
    VD_FL[fr] = vd_new()
    VD_FR[fr] = vd_new()
    VD_FLAB[fr] = vd_new()
    VD_FPASS[fr] = vd_new()
    VD_FBRK[fr] = vd_new()
    VD_FCON[fr] = vd_new()
    return fr
}

// run : f appelée avec ces valeurs ; ses résultats
fn vd_run(p: ptr<P>, f: u64, given: u64) -> u64 {
    var fr: u64 = vd_frame(f)
    var k: u64 = 0
    for (var ps: u64 = get(p, f, 4); ps != NIL; ps = get(p, ps, 7)) {
        var name: u64 = vd_text(p, get(p, ps, 2))
        vd_put(VD_FK[fr], name, vd_text(p, get(p, ps, 3)))
        vd_put(VD_FV[fr], name, vd_at(given, k))
        k += 1
    }
    var results: u64 = vd_returned(p, f)
    if (VD_STOPPED == 1) {
        return vd_dummies(results)
    }
    var r: u64 = VD_R
    VD_RDEPTH[r] += 1
    if (VD_RDEPTH[r] > VD_MAX_DEPTH) {
        vd_tb_reset()
        vd_tb_str("plus de ")
        vd_tb_u64(VD_MAX_DEPTH)
        vd_tb_str(" appels imbriqués (")
        vd_tb_text(p, get(p, f, 2))
        vd_tb_str(")")
        vd_halt()
        return vd_dummies(results)
    }
    vd_block(p, get(p, f, 5), fr)
    VD_RDEPTH[r] -= 1
    if (VD_STOPPED == 1) {
        return vd_dummies(results)
    }
    if (sm_is_false(vd_now()) == 0) {
        if (vd_len(results) > 0) {
            vd_tb_reset()
            vd_tb_text(p, get(p, f, 2))
            vd_tb_str(" se termine sans return")
            vd_halt()
            return vd_dummies(results)
        }
        vd_push(VD_FL[fr], vd_state(fr, VD_NONE))
    }
    return vd_join(p, VD_FL[fr], fr)
}

// function : f appelée avec un symbole par paramètre
fn vd_function_run(p: ptr<P>, f: u64) -> u64 {
    var given: u64 = vd_new()
    for (var ps: u64 = get(p, f, 4); ps != NIL; ps = get(p, ps, 7)) {
        var kind: u64 = vd_text(p, get(p, ps, 3))
        var bits: u64 = vd_bits(kind)
        if (bits == 0) {
            vd_tb_reset()
            vd_tb_str("le paramètre ")
            vd_tb_text(p, get(p, ps, 2))
            vd_tb_str(": ")
            vd_tb_text(p, get(p, ps, 3))
            vd_halt()
            return vd_new()
        }
        vd_tb_reset()
        if ((get(p, ps, 4) == 2 || get(p, ps, 5) == 1) && vd_address(kind)) {
            vd_tb_byte('@')
        }
        vd_tb_text(p, get(p, ps, 2))
        var value: u64 = sm_var(vd_tb_intern(), bits)
        if (vd_is_bool(kind)) {
            vd_push(VD_RASSUMED[VD_R], sm_compare(SM_ULE, value, sm_const(1, bits)))
        }
        vd_push(given, value)
    }
    return vd_run(p, f, given)
}

// --- les instructions ------------------------------------------------------------------------------

fn vd_block(p: ptr<P>, head: u64, fr: u64) {
    for (var st: u64 = head; st != NIL; st = get(p, st, 7)) {
        var kd: u64 = get(p, st, 0)
        if (VD_STOPPED == 1) {
            return
        }
        if (kd == N_LABEL) {
            var name: u64 = vd_text(p, get(p, st, 2))
            var came: u64 = vd_get(VD_FLAB[fr], name)
            if (came != VD_NONE) {
                vd_put(VD_FLAB[fr], name, VD_NONE)
            }
            vd_put(VD_FPASS[fr], name, 1)
            if (came != VD_NONE && vd_len(came) > 0) {
                vd_push(came, vd_state(fr, VD_NONE))
                vd_join(p, came, fr)
            }
            continue
        }
        if (sm_is_false(vd_now()) == 1) {
            continue
        }
        var r: u64 = VD_R
        if (get(p, st, 1) != 0) {
            VD_RLINE[r] = get(p, st, 1)
        }
        VD_RCOUNT[r] += 1
        VD_STATEMENTS += 1
        if (VD_RCOUNT[r] > VD_MAX_STATEMENTS) {
            vd_tb_reset()
            vd_tb_str("plus de ")
            vd_tb_u64(VD_MAX_STATEMENTS)
            vd_tb_str(" instructions à suivre")
            vd_halt()
            return
        }
        vd_statement(p, st, fr)
        vd_checked()
    }
}

fn vd_statement(p: ptr<P>, st: u64, fr: u64) {
    var kd: u64 = get(p, st, 0)
    if (kd == N_OPTMODE || kd == N_EXPECT || kd == N_EXPECT2) {
        return
    }
    if (kd == N_VARDECL) {
        vd_declare(p, st, fr)
        return
    }
    if (kd == N_ASSIGN) {
        vd_assign(p, st, fr)
        return
    }
    if (kd == N_CALLSTMT && get(p, get(p, st, 4), 0) == N_FNCALL) {
        vd_call(p, get(p, st, 4), fr, VD_NONE)
        return
    }
    if (kd == N_IF) {
        var test: u64 = vd_cond(p, get(p, st, 4), fr)
        var yes: u64 = vd_split(test)
        var yeso: u64 = VD_YESO
        var no: u64 = VD_NO
        var noo: u64 = VD_NOO
        var start: u64 = vd_state(fr, VD_NONE)
        vd_set_now_o(yes, yeso)
        vd_block(p, get(p, st, 5), fr)
        var after: u64 = vd_state(fr, VD_NONE)
        vd_back(start, fr)
        vd_set_now_o(no, noo)
        vd_block(p, get(p, st, 6), fr)
        var both: u64 = vd_new()
        vd_push(both, after)
        vd_push(both, vd_state(fr, VD_NONE))
        vd_join(p, both, fr)
        return
    }
    if (kd == N_MATCH) {
        vd_match(p, st, fr)
        return
    }
    if (kd == N_RETURN) {
        vd_leave(p, get(p, st, 4), fr)
        return
    }
    if (kd == N_INSTR && (vd_is(p, get(p, st, 2), "ud2") || vd_is(p, get(p, st, 2), "brk"))) {
        var r: u64 = VD_R
        VD_RTRAP[r] = sm_or2(VD_RTRAP[r], vd_now())
        vd_set_now(sm_false())
        return
    }
    if (kd == N_MODE && vd_is(p, get(p, st, 2), "OverflowMode") && !vd_is(p, get(p, st, 3), "check")) {
        return
    }
    if (kd == N_MODE && vd_is(p, get(p, st, 2), "OverflowMode")) {
        vd_tb_reset()
        vd_tb_str("overflow(check)")
        vd_halt()
        return
    }
    if (kd == N_LOOP) {
        vd_loop(p, st, fr)
        return
    }
    if (kd == N_BREAK && vd_len(VD_FBRK[fr]) > 0) {
        vd_leave_to(vd_at(VD_FBRK[fr], vd_len(VD_FBRK[fr]) - 1), fr)
        return
    }
    if (kd == N_CONTINUE && vd_len(VD_FCON[fr]) > 0) {
        vd_leave_to(vd_at(VD_FCON[fr], vd_len(VD_FCON[fr]) - 1), fr)
        return
    }
    if (kd == N_INSTR && vd_is(p, get(p, st, 2), "jmp")) {
        var op: u64 = get(p, st, 4)
        if (op != NIL && get(p, op, 0) == N_NAME && get(p, op, 7) == NIL) {
            vd_jump(p, vd_text(p, get(p, op, 2)), fr)
            return
        }
    }
    if (kd == N_BREAK || kd == N_CONTINUE) {
        vd_tb_reset()
        vd_tb_byte('`')
        if (kd == N_BREAK) {
            vd_tb_str("break")
        } else {
            vd_tb_str("continue")
        }
        vd_tb_str("` n'est pas suivi")
        vd_halt()
        return
    }
    vd_stop("une instruction")
}

// leave_to : ce chemin reprend ailleurs
fn vd_leave_to(waiting: u64, fr: u64) {
    if (sm_is_false(vd_now()) == 0) {
        vd_push(waiting, vd_state(fr, VD_NONE))
    }
    vd_set_now(sm_false())
}

// jmp L : en avant seulement (un saut en arrière serait une boucle)
fn vd_jump(p: ptr<P>, name: u64, fr: u64) {
    if (vd_get(VD_FPASS[fr], name) != VD_NONE) {
        vd_tb_reset()
        vd_tb_str("un saut en arrière, jmp ")
        vd_tb_name(name)
        vd_halt()
        return
    }
    var waiting: u64 = vd_get(VD_FLAB[fr], name)
    if (waiting == VD_NONE) {
        waiting = vd_new()
        vd_put(VD_FLAB[fr], name, waiting)
    }
    vd_leave_to(waiting, fr)
}

// la dernière liste de l (une pile de listes), ôtée
fn vd_pop(l: u64) -> u64 {
    VD_DN[l] -= 1
    return vd_at(l, vd_len(l))
}

// loop : do { corps ; latch } while (c), `turns` tours au plus dont le test va des deux côtés
fn vd_loop(p: ptr<P>, st: u64, fr: u64) {
    var r: u64 = VD_R
    vd_push(VD_FBRK[fr], vd_new())
    var open: u64 = 0
    for (var turn: u64 = 0; turn < VD_MOST_TURNS; turn += 1) {
        var passed: u64 = vd_copy(VD_FPASS[fr])
        var forks: u64 = VD_RFORKS[r]
        vd_push(VD_FCON[fr], vd_new())
        vd_block(p, get(p, st, 5), fr)
        var came: u64 = vd_pop(VD_FCON[fr])
        if (VD_STOPPED == 1) {
            return
        }
        if (vd_len(came) > 0) {
            vd_push(came, vd_state(fr, VD_NONE))
            vd_join(p, came, fr)
        }
        VD_FPASS[fr] = vd_copy(passed)
        vd_block(p, get(p, st, 6), fr)
        VD_FPASS[fr] = vd_copy(passed)
        if (VD_STOPPED == 1) {
            return
        }
        if (sm_is_false(vd_now()) == 1) {
            break
        }
        var more: u64 = vd_split(vd_cond(p, get(p, st, 4), fr))
        var moreo: u64 = VD_YESO
        var done: u64 = VD_NO
        var doneo: u64 = VD_NOO
        if (VD_RFORKS[r] > forks) {
            open += 1
        }
        vd_set_now_o(done, doneo)
        var broken: u64 = vd_at(VD_FBRK[fr], vd_len(VD_FBRK[fr]) - 1)
        vd_push(broken, vd_state(fr, VD_NONE))
        vd_set_now_o(more, moreo)
        if (open >= VD_RTURNS[r]) {
            break
        }
        if (sm_is_false(vd_now()) == 1) {
            break
        }
    }
    if (sm_is_false(vd_now()) == 0) {
        vd_push(VD_RBEYOND[r], vd_now())
        if (VD_RCHOICES[r] != VD_NONE) {
            VD_RABANDONED[r] = 1
        } else {
            VD_RABANDONED[r] = 0
        }
        vd_set_now(sm_false())
    }
    vd_join(p, vd_pop(VD_FBRK[fr]), fr)
}

fn vd_declare(p: ptr<P>, st: u64, fr: u64) {
    var name: u64 = vd_text(p, get(p, st, 2))
    var kind: u64 = vd_text(p, get(p, st, 3))
    var ks: slice<u8> = sm_name_text(kind)
    if (ks.len > 0 && ks[0] == '[') {
        if (vd_get(VD_FR[fr], name) == VD_NONE) {
            var r: u64 = VD_R
            VD_RLOCALS[r] += 1
            vd_tb_reset()
            vd_tb_str("local ")
            vd_tb_u64(VD_RLOCALS[r])
            vd_tb_byte(' ')
            vd_tb_name(name)
            var region: u64 = vd_tb_intern()
            vd_put(VD_FR[fr], name, region)
            vd_tb_reset()
            vd_tb_byte('@')
            vd_tb_name(region)
            vd_put(VD_FV[fr], name, sm_var(vd_tb_intern(), 64))
            vd_put(VD_FK[fr], name, kind)
        }
        if (get(p, st, 4) != NIL) {
            vd_stop("un tableau local donné à sa déclaration")
        }
        return
    }
    var bits: u64 = vd_bits(kind)
    if (bits == 0 || get(p, st, 6) != 0) {
        vd_stop("une déclaration")
    }
    vd_put(VD_FK[fr], name, kind)
    var old: u64 = vd_get(VD_FV[fr], name)
    if (old != VD_NONE && SM_W[old] != bits) {
        old = VD_NONE
    }
    var init: u64 = get(p, st, 4)
    if (init != NIL) {
        vd_put(VD_FV[fr], name, vd_value(p, init, kind, fr))
    } else if (old == VD_NONE) {
        vd_tb_reset()
        vd_tb_name(name)
        vd_tb_str(" sans valeur")
        vd_put(VD_FV[fr], name, sm_var(vd_tb_intern(), bits))
    }
}

fn vd_assign(p: ptr<P>, st: u64, fr: u64) {
    var target: u64 = get(p, st, 4)
    var value: u64 = get(p, st, 5)
    var op: u64 = get(p, st, 2)
    var tk: u64 = get(p, target, 0)
    if (tk == N_VALUES) {
        vd_several(p, st, fr)
        return
    }
    if (tk == N_INDEX) {
        vd_written(p, st, fr)
        return
    }
    var plain: slice<u8> = text_of(p, op)
    if (tk == N_MASKED && plain.len == 0 && get(p, get(p, target, 4), 0) == N_INDEX) {
        var place: u64 = get(p, target, 4)       // masked(a[i], on) = v : seules les voies allumées
        var address: u64 = vd_place(p, place, fr)
        var mask: u64 = vd_text(p, get(p, target, 2))
        var mk: u64 = vd_get(VD_FK[fr], mask)
        if (mk == VD_NONE) {
            vd_stop("le masque d'une écriture")
        }
        var v: u64 = vd_value(p, value, mk, fr)
        vd_store_only(address, v, vd_lanes(p, mask, fr))
        return
    }
    if (tk != N_NAME) {
        vd_stop("une écriture en mémoire")
    }
    var n: u64 = vd_text(p, get(p, target, 2))
    if (vd_get(VD_FV[fr], n) == VD_NONE || vd_get(VD_FR[fr], n) != VD_NONE) {
        vd_stop("une variable inconnue")
    }
    var kind: u64 = vd_get(VD_FK[fr], n)
    var compound: bool = 0
    var optext: slice<u8> = text_of(p, op)
    if (optext.len > 0) {
        compound = 1
    }
    var new: u64 = 0
    if (compound && vd_address(kind)) {          // p += 2 : des éléments
        var v: u64 = vd_value(p, value, vd_k("u64"), fr)
        var step: u64 = sm_mul(v, sm_const(vd_step(kind), 64))
        if (!vd_is(p, op, "+") && !vd_is(p, op, "-")) {
            vd_stop("une opération sur un pointeur")
        }
        if (vd_is(p, op, "+")) {
            new = sm_add2(vd_get(VD_FV[fr], n), step)
        } else {
            new = sm_sub(vd_get(VD_FV[fr], n), step)
        }
    } else if (compound) {
        var e: u64 = node(p, N_BINOP, get(p, st, 1), op, 0, target, value, 0)
        new = vd_value(p, e, kind, fr)
    } else {
        new = vd_value(p, value, kind, fr)
    }
    vd_put(VD_FV[fr], n, new)
}

// assign : p[i] = v, p[i] += v, @copy p[i] = q[j]
fn vd_written(p: ptr<P>, st: u64, fr: u64) {
    var at: u64 = get(p, st, 4)
    var value: u64 = get(p, st, 5)
    var op: u64 = get(p, st, 2)
    if (vd_is(p, op, "copy") && get(p, value, 0) == N_INDEX) {
        var source: u64 = vd_place(p, value, fr)
        var size: u64 = vd_elem_size(p, VD_ELEM, VD_NONE)
        if (size == VD_NONE) {
            vd_stop("une copie d'un élément sans taille")
        }
        var dest: u64 = vd_place(p, at, fr)
        vd_store(dest, vd_load(source, size))
        return
    }
    var address: u64 = vd_place(p, at, fr)
    var elem: u64 = VD_ELEM
    var own: u64 = vd_kind(p, value, fr)
    if (vd_vector(own)) {                       // un vecteur écrit depuis cet élément
        elem = own
    }
    var e: u64 = value
    var optext: slice<u8> = text_of(p, op)
    if (optext.len > 0) {
        e = node(p, N_BINOP, get(p, st, 1), op, 0, at, value, 0)
    }
    vd_store(address, vd_value(p, e, elem, fr))
}

fn vd_several(p: ptr<P>, st: u64, fr: u64) {
    var value: u64 = get(p, st, 5)
    if (get(p, value, 0) != N_FNCALL) {
        vd_stop("une affectation multiple")
    }
    var f: u64 = vd_function(p, vd_text(p, get(p, value, 2)))
    var count: u64 = 0
    for (var t: u64 = get(p, get(p, st, 4), 4); t != NIL; t = get(p, t, 7)) {
        count += 1
    }
    var got: u64 = vd_call(p, value, fr, count)
    if (f == NIL) {
        vd_stop("une affectation multiple")
    }
    var kinds: u64 = vd_returned(p, f)
    var k: u64 = 0
    for (var t: u64 = get(p, get(p, st, 4), 4); t != NIL && k < vd_len(kinds) && k < vd_len(got); t = get(p, t, 7)) {
        if (get(p, t, 0) != N_NAME) {
            vd_stop("une affectation multiple")
        }
        var n: u64 = vd_text(p, get(p, t, 2))
        if (vd_get(VD_FV[fr], n) == VD_NONE) {
            vd_stop("une affectation multiple")
        }
        var to: u64 = vd_get(VD_FK[fr], n)
        var v: u64 = vd_at(got, k)
        if (vd_integer(to)) {
            var bits: u64 = vd_bits(to)
            if (bits == 0) {
                bits = 64
            }
            v = vd_resize(v, bits, vd_signed(vd_at(kinds, k)))
        }
        vd_put(VD_FV[fr], n, v)
        k += 1
    }
}

fn vd_leave(p: ptr<P>, value: u64, fr: u64) {
    var new: u64 = vd_new()
    if (value != NIL) {
        var kinds: u64 = vd_returned(p, VD_FF[fr])
        var items: u64 = value
        var single: bool = 1
        if (get(p, value, 0) == N_VALUES) {
            items = get(p, value, 4)
            single = 0
        }
        if (single && vd_len(kinds) > 1 && get(p, value, 0) == N_FNCALL) {
            new = vd_call(p, value, fr, vd_len(kinds))
        } else {
            var k: u64 = 0
            var e: u64 = items
            while (e != NIL && k < vd_len(kinds)) {
                vd_push(new, vd_value(p, e, vd_at(kinds, k), fr))
                k += 1
                if (single) {
                    e = NIL
                } else {
                    e = get(p, e, 7)
                }
            }
            if (e != NIL || k != vd_len(kinds)) {
                vd_stop("un return sans le bon nombre de valeurs")
            }
        }
    }
    if (sm_is_false(vd_now()) == 0) {
        vd_push(VD_FL[fr], vd_state(fr, new))
    }
    vd_set_now(sm_false())
}

fn vd_match(p: ptr<P>, st: u64, fr: u64) {
    var value: u64 = get(p, st, 4)
    var kind: u64 = vd_kind(p, value, fr)
    if (kind == VD_NONE) {
        kind = vd_k("u64")
    }
    var v: u64 = vd_value(p, value, kind, fr)
    var start: u64 = vd_state(fr, VD_NONE)
    var rest: u64 = VD_SNOW[start]
    var resto: u64 = VD_SNOWO[start]
    var ends: u64 = vd_new()
    for (var arm: u64 = get(p, st, 5); arm != NIL; arm = get(p, arm, 7)) {
        var hit: u64 = 0
        if (get(p, arm, 4) != NIL) {
            var sp: u64 = SM_SP
            for (var x: u64 = get(p, arm, 4); x != NIL; x = get(p, x, 7)) {
                var xv: u64 = vd_value(p, x, kind, fr)
                sm_push(sm_eq(v, xv))
            }
            hit = sm_junction(SM_OR, sp, SM_SP - sp)
            SM_SP = sp
        } else {
            hit = sm_true()
        }
        vd_back(start, fr)
        vd_set_now_o(rest, resto)
        var now: u64 = vd_split(hit)
        rest = VD_NO
        resto = VD_NOO
        vd_set_now_o(now, VD_YESO)
        vd_block(p, get(p, arm, 5), fr)
        vd_push(ends, vd_state(fr, VD_NONE))
    }
    vd_back(start, fr)
    vd_set_now_o(rest, resto)
    vd_push(ends, vd_state(fr, VD_NONE))
    vd_join(p, ends, fr)
}

// --- la preuve -----------------------------------------------------------------------------------

// _shown : les paramètres d'un contre-exemple, chacun avec son symbole, dans VD_SHOWN (nom -> terme)
fn vd_shown(p: ptr<P>, f: u64) -> u64 {
    var shown: u64 = vd_new()
    for (var ps: u64 = get(p, f, 4); ps != NIL; ps = get(p, ps, 7)) {
        var kind: u64 = vd_text(p, get(p, ps, 3))
        var bits: u64 = vd_bits(kind)
        var s: slice<u8> = sm_name_text(kind)
        if (bits > 0 && bits <= 64 && !vd_starts(s, "fn(")) {
            var name: u64 = vd_text(p, get(p, ps, 2))
            vd_push_kv(shown, name, sm_var(name, bits))
        }
    }
    return shown
}

// _example : ` avec a = 1, b = -2`, dans VD_TB
fn vd_example(p: ptr<P>, f: u64, model: u64, shown: u64) {
    var k: u64 = 0
    for (var ps: u64 = get(p, f, 4); ps != NIL; ps = get(p, ps, 7)) {
        var kind: u64 = vd_text(p, get(p, ps, 3))
        var bits: u64 = vd_bits(kind)
        var s: slice<u8> = sm_name_text(kind)
        if (bits > 0 && bits <= 64 && !vd_starts(s, "fn(")) {
            if (k == 0) {
                vd_tb_str(" avec ")
            } else {
                vd_tb_str(", ")
            }
            var symbol: u64 = vd_at(shown, k)
            var v: u64 = sb_eval(symbol, model)
            vd_tb_text(p, get(p, ps, 2))
            vd_tb_str(" = ")
            if (vd_same(s, "f32") || vd_same(s, "f64")) {
                vd_tb_float(v, bits)
            } else if (vd_starts(s, "ptr")) {
                vd_tb_hex(v)
            } else if (vd_signed(kind) && ((v >> (bits - 1)) & 1) == 1) {
                vd_tb_byte('-')
                vd_tb_u64((0 - v) & sm_mask(bits))
            } else {
                vd_tb_u64(v)
            }
            k += 1
        }
    }
}

// repr du flottant de ces bits (struct.unpack) : un f32 devient le f64 de même valeur, comme en Python
fn vd_tb_float(v: u64, bits: u64) {
    var x: u64 = v
    if (bits == 32) {
        var sign: u64 = (v >> 31) & 1
        var e: u64 = (v >> 23) & 255
        var m: u64 = v & 0x7FFFFF
        x = 0
        if (e == 255) {
            x = (2047 << 52) | (m << 29)
        } else if (e != 0) {
            x = ((e + 896) << 52) | (m << 29)
        } else if (m != 0) {                   // sous-normal : normal en f64
            var s: u64 = 0
            while (((m << s) & 0x800000) == 0) {
                s += 1
            }
            x = ((897 - s) << 52) | (((m << s) & 0x7FFFFF) << 29)
        }
        x |= sign << 63
    }
    var out: [u8; 40]
    var n: u64 = float_write_repr_bits(&out[0], x)
    for (var k: u64 = 0; k < n; k += 1) {
        vd_tb_byte(out[k])
    }
}

fn vd_tb_hex(x: u64) {
    vd_tb_str("0x")
    var digits: slice<u8> = "0123456789abcdef"
    var d: [u8; 20]
    var n: u64 = 0
    var v: u64 = x
    while (n == 0 || v > 0) {
        d[n] = digits[v & 15]
        n += 1
        v = v >> 4
    }
    while (n > 0) {
        n -= 1
        vd_tb_byte(d[n])
    }
}

// _asked : la réponse, notée
fn vd_asked(s: u64, what: u64) -> u64 {
    var st: u64 = SM_SP
    var answer: u64 = sb_check(s, st, 0)
    vd_checked()
    vd_tb_reset()
    vd_tb_str("question ")
    vd_tb_name(what)
    vd_tb_str(" : ")
    vd_tb_answer(answer)
    vd_note()
    return answer
}

// _compare : VD_HOLDS et VD_SAID
fn vd_compare(p: ptr<P>, f: u64, a: u64, b: u64, was: u64, now: u64) {
    var whats: u64 = vd_new()                 // (ce qui change, la question)
    var n: u64 = vd_len(was)
    for (var k: u64 = 0; k < n; k += 1) {
        var x: u64 = vd_at(was, k)
        var y: u64 = vd_at(now, k)
        if (x != y) {
            vd_tb_reset()
            vd_tb_str("le résultat")
            if (n > 1) {
                vd_tb_byte(' ')
                vd_tb_u64(k + 1)
            }
            var label: u64 = vd_tb_intern()
            var nt: u64 = sm_not(VD_RTRAP[a])
            vd_push_kv(whats, label, sm_and2(nt, sm_ne(x, y)))
        }
    }
    if (VD_RTRAP[a] != VD_RTRAP[b]) {
        vd_push_kv(whats, vd_k("un arrêt du programme"), sm_ne(VD_RTRAP[a], VD_RTRAP[b]))
    }
    var anywhere: u64 = sm_var(vd_k("adresse"), 64)
    var regions: u64 = vd_new()               // sorted({*a.memory, *b.memory})
    for (var k: u64 = 0; k < vd_len(VD_RMEM[a]); k += 1) {
        vd_put(regions, vd_key(VD_RMEM[a], k), 1)
    }
    for (var k: u64 = 0; k < vd_len(VD_RMEM[b]); k += 1) {
        vd_put(regions, vd_key(VD_RMEM[b], k), 1)
    }
    var order: u64 = vd_sorted_keys(regions)
    for (var k: u64 = 0; k < vd_len(order); k += 1) {
        var region: u64 = vd_at(order, k)
        if (vd_local(region)) {
            continue                           // partie avec l'appel
        }
        VD_R = a
        var x: u64 = vd_content(region)
        VD_R = b
        var y: u64 = vd_content(region)
        if (x != y) {
            vd_tb_reset()
            vd_tb_str("la mémoire")
            if (region != VD_HEAP) {
                vd_tb_str(" de ")
                vd_tb_name(region)
            }
            var label: u64 = vd_tb_intern()
            var sx: u64 = sm_select(x, anywhere)
            var other: u64 = sm_ne(sx, sm_select(y, anywhere))
            var nt: u64 = sm_not(VD_RTRAP[a])
            vd_push_kv(whats, label, sm_and2(nt, other))
        }
    }
    var ra: u64 = VD_RREADS[a]
    var rb: u64 = VD_RREADS[b]
    for (var k: u64 = 0; k + 3 < vd_len(rb); k += 4) {
        var r: u64 = vd_at(rb, k)
        var where: u64 = vd_at(rb, k + 1)
        var rn: u64 = vd_at(rb, k + 2)
        var g: u64 = vd_at(rb, k + 3)
        var seen: u64 = 0
        for (var j: u64 = 0; j + 3 < vd_len(ra); j += 4) {
            if (vd_at(ra, j) == r && vd_at(ra, j + 1) == where && vd_at(ra, j + 2) == rn && vd_at(ra, j + 3) == g) {
                seen = 1
            }
        }
        if (seen == 1) {
            continue
        }
        var same: u64 = vd_new()
        for (var j: u64 = 0; j + 3 < vd_len(ra); j += 4) {
            if (vd_at(ra, j) == r && vd_at(ra, j + 2) >= rn) {
                var eq: u64 = sm_eq(where, vd_at(ra, j + 1))
                vd_push(same, sm_and2(vd_at(ra, j + 3), eq))
            }
        }
        var st: u64 = SM_SP
        for (var j: u64 = 0; j < vd_len(same); j += 1) {
            sm_push(vd_at(same, j))
        }
        var some: u64 = sm_junction(SM_OR, st, vd_len(same))
        SM_SP = st
        var nothing: u64 = sm_not(some)
        vd_push_kv(whats, vd_k("une lecture que la fonction ne faisait pas"), sm_and2(g, nothing))
    }
    VD_R = a
    var solver: u64 = sb_new(VD_QUESTION)
    for (var k: u64 = 0; k < vd_len(VD_RBEYOND[a]); k += 1) {
        sb_add(solver, sm_not(vd_at(VD_RBEYOND[a], k)))
    }
    for (var k: u64 = 0; k < vd_len(VD_RASSUMED[a]); k += 1) {
        sb_add(solver, vd_at(VD_RASSUMED[a], k))
    }
    for (var k: u64 = 0; k < vd_len(VD_RPATH[a]); k += 1) {
        sb_add(solver, vd_at(VD_RPATH[a], k))
    }
    if (vd_len(VD_RBEYOND[a]) > 0 && vd_asked(solver, vd_k("des entrées dans les tours suivis")) != ST_SAT) {
        VD_HOLDS = 2
        vd_say_reset()
        vd_say("aucune entrée ne tient dans les tours suivis")
        return
    }
    if (vd_len(VD_RBEYOND[b]) > 0) {
        sb_push(solver)
        var bst: u64 = SM_SP
        for (var k: u64 = 0; k < vd_len(VD_RBEYOND[b]); k += 1) {
            sm_push(vd_at(VD_RBEYOND[b], k))
        }
        var longer: u64 = sm_junction(SM_OR, bst, vd_len(VD_RBEYOND[b]))
        SM_SP = bst
        sb_add(solver, longer)
        var more: u64 = vd_asked(solver, vd_k("plus de tours après la passe"))
        sb_pop(solver)
        if (more != ST_UNSAT) {
            VD_MORE = 1
            return
        }
    }
    vd_checked()
    for (var k: u64 = 0; k < vd_len(whats); k += 1) {
        var what: u64 = vd_key(whats, k)
        sb_push(solver)
        sb_add(solver, vd_at(whats, k))
        var answer: u64 = vd_asked(solver, what)
        if (answer == ST_SAT) {
            var shown: u64 = vd_shown(p, f)
            var st: u64 = SM_SP
            for (var j: u64 = 0; j < vd_len(shown); j += 1) {
                sm_push(vd_at(shown, j))
            }
            var model: u64 = sb_smallest(solver, st, vd_len(shown))
            SM_SP = st
            vd_checked()
            shown = vd_shown(p, f)
            vd_tb_reset()
            vd_tb_name(what)
            vd_tb_str(" change")
            vd_example(p, f, model, shown)
            vd_checked()
            vd_say_reset()
            vd_say_tb()
            VD_HOLDS = 0
            return
        }
        if (answer == ST_UNKNOWN) {
            vd_say_reset()
            vd_reason(solver)
            vd_say(" : ")
            var ws: slice<u8> = sm_name_text(what)
            vd_say(ws)
            VD_HOLDS = 2
            return
        }
        sb_pop(solver)
    }
    VD_HOLDS = 1
    vd_say_reset()
}

// la raison d'un unknown de smtblast.Solver
fn vd_reason(s: u64) {
    vd_tb_reset()
    if (SB_RKIND[s] == 1) {
        vd_tb_str("pas de conclusion en ")
        vd_tb_u64(SB_BUDGET[s])
        vd_tb_str(" conflits")
    } else if (SB_RKIND[s] == 2) {              // bits.loose
        vd_tb_str("deux appels de ")
        var nm: slice<u8> = sm_name_text(SB_RNAME[s])
        var cut: u64 = nm.len
        for (var k: u64 = 0; k < nm.len && cut == nm.len; k += 1) {
            if (nm[k] == ' ') {
                cut = k
            }
        }
        vd_tb_str(nm[0..cut])
        vd_tb_str(" aux opérandes écrits autrement")
    }
    vd_say_tb()
}

// _against : a suit l'ancienne, b la nouvelle sous les conditions du chemin de a
fn vd_against(p: ptr<P>, a: u64, old: u64, new: u64) {
    VD_R = a
    var was: u64 = vd_function_run(p, old)
    if (VD_STOPPED == 1) {
        return
    }
    if (VD_RABANDONED[a] == 1) {
        VD_HOLDS = 1
        vd_say_reset()
        return
    }
    for (var t: u64 = 0; t < 3; t += 1) {     // (0, 1, a.turns) : un tour de plus, puis le double
        var more: u64 = t
        if (t == 2) {
            more = VD_RTURNS[a]
        }
        var b: u64 = vd_run_new(VD_NONE)
        VD_RTURNS[b] = VD_RTURNS[a] + more
        for (var k: u64 = 0; k < vd_len(VD_RPATH[a]); k += 1) {
            sb_add(VD_RSOLVER[b], vd_at(VD_RPATH[a], k))
        }
        VD_R = b
        var now: u64 = vd_function_run(p, new)
        if (VD_STOPPED == 1) {
            return
        }
        VD_MORE = 0
        vd_compare(p, old, a, b, was, now)
        if (VD_MORE == 0) {
            return
        }
        VD_MORE = 0
        VD_R = a
    }
    VD_HOLDS = 2
    vd_say_reset()
    vd_say("après la passe, une boucle fait plus de ")
    vd_tb_reset()
    vd_tb_u64(2 * VD_RTURNS[a])
    vd_say_tb()
    vd_say(" tours")
}

// _by_paths : chaque chemin de l'ancienne seul
fn vd_by_paths(p: ptr<P>, old: u64, new: u64) {
    var todo: u64 = vd_new()                  // une liste de listes de choix
    vd_push(todo, vd_new())
    var count: u64 = 0
    var followed: u64 = 0
    while (vd_len(todo) > 0) {
        VD_DN[todo] -= 1
        var choices: u64 = vd_at(todo, vd_len(todo))
        count += 1
        if (count > VD_MAX_PATHS) {
            vd_tb_reset()
            vd_tb_str("tous les chemins à la fois")
            vd_note()
            vd_against(p, vd_run_new(VD_NONE), old, new)
            return
        }
        if (VD_STATEMENTS > VD_BUDGET) {
            VD_HOLDS = 2
            vd_say_reset()
            vd_say("pas de conclusion en ")
            vd_tb_reset()
            vd_tb_u64(VD_BUDGET)
            vd_say_tb()
            vd_say(" instructions suivies")
            return
        }
        vd_tb_reset()
        vd_tb_str("chemin ")
        if (vd_len(choices) == 0) {
            vd_tb_byte('-')
        }
        for (var k: u64 = 0; k < vd_len(choices); k += 1) {
            vd_tb_byte(u8(48 + vd_at(choices, k)))
        }
        vd_note()
        var a: u64 = vd_run_new(choices)
        vd_against(p, a, old, new)
        if (VD_STOPPED == 1 || VD_HOLDS != 1) {
            return
        }
        if (VD_RABANDONED[a] == 0) {
            followed += 1
        }
        var chosen: u64 = VD_RCHOSEN[a]
        for (var k: u64 = vd_len(choices); k < vd_len(chosen); k += 1) {
            var more: u64 = vd_new()
            for (var j: u64 = 0; j < k; j += 1) {
                vd_push(more, vd_at(chosen, j))
            }
            vd_push(more, 0)
            vd_push(todo, more)
        }
    }
    if (followed == 0) {
        VD_HOLDS = 2
        vd_say_reset()
        vd_say("aucune entrée ne tient dans les tours suivis")
        return
    }
    VD_HOLDS = 1
    vd_say_reset()
}

// check : f avec le corps `before` (avant la passe) contre f avec `after` ; VD_HOLDS, VD_SAID, la
// trace ajoutée à vd_tr. `line` : celle de la portée.
fn vd_check(p: ptr<P>, f: u64, before: u64, after: u64, line: u64) {
    var old: u64 = node(p, N_FUNCTION, get(p, f, 1), get(p, f, 2), get(p, f, 3), get(p, f, 4), before, get(p, f, 6))
    var new: u64 = node(p, N_FUNCTION, get(p, f, 1), get(p, f, 2), get(p, f, 3), get(p, f, 4), after, get(p, f, 6))
    vd_tables()
    VD_STOPPED = 0
    sm_reset()
    sb_reset()
    VD_DTOP = 0
    VD_DCOUNT = 0
    VD_MCOUNT = 0
    VD_SCOUNT = 0
    VD_RCOUNTN = 0
    VD_FCOUNT = 0
    VD_STATEMENTS = 0
    vd_tb_reset()
    vd_tb_str("preuve ")
    vd_tb_text(p, get(p, old, 2))
    vd_tb_str(" ligne ")
    vd_tb_u64(line)
    vd_note()
    vd_by_paths(p, old, new)
    if (VD_STOPPED == 1) {                     // UnknownFormError : (None, str(e)), puis la trace reprend
        VD_HOLDS = 2
        VD_STOPPED = 0
    }
    if (VD_HOLDS == 1) {
        vd_say_reset()
        vd_say("prouvée pour toutes les entrées, jusqu'à ")
        vd_tb_reset()
        vd_tb_u64(VD_TURNSV)
        vd_say_tb()
        vd_say(" tours par boucle")
    }
    vd_tb_reset()
    vd_tb_str("verdict ")
    if (VD_HOLDS == 1) {
        vd_tb_str("True")
    } else if (VD_HOLDS == 0) {
        vd_tb_str("False")
    } else {
        vd_tb_str("None")
    }
    vd_tb_str(" : ")
    for (var k: u64 = 0; k < VD_SAIDN; k += 1) {
        vd_tb_byte(VD_SAID[k])
    }
    vd_note()
}
