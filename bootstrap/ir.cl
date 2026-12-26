// bootstrap/ir.cl : l'analyse sémantique et l'IR de cpu-lang, écrits en cpu-lang 0 (#251, épique #246).
//
//   cpu-lang build bootstrap/ir.cl -o ir
//   ./ir f.cl                      // l'IR, une ligne par fonction : le texte de `cpu-lang ir`
//   ./ir f.cl --target aarch64     // celui d'aarch64 (ou la ligne `target aarch64` du fichier)
//   ./ir f.cl --lib src/cpu_lang/lib   // où trouver std.* (un import se lit d'abord à côté du fichier)
//
// Le fichier est lu par parser.cl ; les passes communes (sema.prepared) le récrivent, puis chaque
// fonction a ses durées de vie (exprs.live_ranges), ses registres (exprs.allocate) et ses
// instructions (sema._lower_block, exprs.Lowerer), comme le compilateur Python, octet pour
// octet (tests/test_bootstrap_ir.py). Ce qu'il ne sait pas encore abaisser est une erreur :
// `ir : <ce qui manque>` et le code 3, jamais un IR différent.
//
// Premier jalon : des fonctions sur des u64 : paramètres, variables, + - * / % & | ^ << >>,
// if / else, while, for, break, continue, return (@expect, @data), les const entières, les
// globales u64 / i64 ([rip + nom], adrp + :lo12:), les imports (modules.resolve, reached), les
// champs p[i].f d'un ptr<S> (struct de champs entiers ou pointeurs), les appels aux fonctions du module ; sur x86-64
// (sema, exprs.Lowerer) et sur aarch64 (aarch64.lower, homes.assign) ; tous les entiers
// (u8..u64, i8..i64) et leurs conversions, et les pointeurs p[i], sur les deux cibles
// (exprs.Lowerer.index_mem : indices affines, éléments étroits, comparés en place ; aarch64.address).

import std.alloc
import std.array
import std.file
import std.io
import std.sys
import parser

// --- les nœuds de l'IR (dans le même Vec que l'arbre) ------------------------------------------

const I_INSTR = 200     // a mnémonique, b texte source, c opérandes, d origine ou NONE, e pos (P_NONE : sans)
const I_BR0 = 201       // un saut conditionnel : BranchInfo(None, False) ; les champs d'I_INSTR
const I_BR1 = 202       // ... BranchInfo(None, True)
const I_LABEL = 203     // a nom
const I_LOOP = 204      // a étiquette, c corps
const O_REG = 210       // a registre (son numéro), b sa vue : 64, 32, 16, 8 ou 9 (ah)
const O_IMM = 211       // a valeur (complément à deux), b négative
const O_LABEL = 212     // a étiquette
const O_MEM = 213       // [base + disp] : a base, b déplacement (complément à deux), c taille (0 aucune,
                        // 1 qword, 3 dword, 4 word, 5 byte) ; d indice ou NONE, e échelle (0 : une case)
const O_READS = 214     // invisible dans les opérandes : reads=[...] (syscall : ses arguments), a premier, b fin
                        // (dans l'ordre des registres du noyau, sys_reg)
const I_MEM = 206        // dans une expression : a[i] abaissé, a base, b indice ou NONE, c échelle,
                         // d déplacement, e élément étroit ou NONE (exprs.index_mem) ; base et indice :
                         // une variable, ou TEMPREG | un registre temporaire
const TEMPREG = 0x10000
const A_SYM = 6            // la taille d'un O_MEM aarch64 sur une globale : [xN, :lo12:nom], le déplacement est le nom
const G_RIP = 0xFFFE       // la base d'un O_MEM sur une globale : [rip + nom], le déplacement est le nom
const I_SLOT = 205       // dans une expression : une variable en mémoire, sa case (a variable)
const N_ADDROF = 220     // l'adresse d'un symbole (comptime : AddrOf) : a son nom ; lea [rip + nom], adrp + :lo12:
const I_TABLE = 207      // la table de sauts d'un match (JumpTable) : a étiquette, c cibles (O_LABEL), d registre de l'indice
// dispatch_part (un match : son aiguillage, ses sauts de fin de bras) : dans e, la pos, ce bit en
// plus ; P_NONE_D, P_LOOP_D : sans pos ou -1, marqués
const D_BIT = 0x4000000000000000
const P_NONE_D = 0xFFFFFFFFFFFFFFFD
const P_LOOP_D = 0xFFFFFFFFFFFFFFFC
const P_NONE = 0xFFFFFFFFFFFFFFFF
const P_LOOP = 0xFFFFFFFFFFFFFFFE  // -1 : le test d'une boucle
const SELF = 0xFFFFFFFFFFFFFFFE    // owner : le registre se montre lui-même (rax après un return)

// les registres entiers, par numéro (celui du codage x86) : 64 et 32 bits
fn reg64(r: u64) -> slice<u8> {
    if (r >= AR) {
        var a64: slice<u8> = a64_reg(r, 64)
        return a64
    }
    var names: slice<u8> = "raxrcxrdxrbxrsprbprsirdir8 r9 r10r11r12r13r14r15"
    var k: u64 = r * 3
    if (names[k + 2] == ' ') {
        return names[k..k + 2]
    }
    return names[k..k + 3]
}

fn reg32(r: u64) -> slice<u8> {
    var names: slice<u8> = "eax ecx edx ebx esp ebp esi edi r8d r9d r10dr11dr12dr13dr14dr15d"
    var k: u64 = r * 4
    var n: u64 = 4
    while (names[k + n - 1] == ' ') {
        n -= 1
    }
    return names[k..k + n]
}

fn reg16(r: u64) -> slice<u8> {
    var names: slice<u8> = "ax  cx  dx  bx  sp  bp  si  di  r8w r9w r10wr11wr12wr13wr14wr15w"
    var k: u64 = r * 4
    var n: u64 = 4
    while (names[k + n - 1] == ' ') {
        n -= 1
    }
    return names[k..k + n]
}

fn reg8(r: u64) -> slice<u8> {
    var names: slice<u8> = "al  cl  dl  bl  spl bpl sil dil r8b r9b r10br11br12br13br14br15b"
    var k: u64 = r * 4
    var n: u64 = 4
    while (names[k + n - 1] == ' ') {
        n -= 1
    }
    return names[k..k + n]
}

fn reg_name(r: u64, bits: u64) -> slice<u8> {
    if (r >= AR) {
        var a64: slice<u8> = a64_reg(r, bits)
        return a64
    }
    if (bits == 32) {
        var xreg32: slice<u8> = reg32(r)
        return xreg32
    }
    if (bits == 16) {
        var xreg16: slice<u8> = reg16(r)
        return xreg16
    }
    if (bits == 8) {
        var xreg8: slice<u8> = reg8(r)
        return xreg8
    }
    if (bits == 9) {
        var high: slice<u8> = "ahchdhbh"
        return high[r * 2..r * 2 + 2]
    }
    var xreg64: slice<u8> = reg64(r)
    return xreg64
}

const R_AX = 0
const R_SP = 4
const R_CX = 1
const R_DX = 2
const R_SI = 6
const R_DI = 7
const NREG = 16

// les registres des arguments (System V), puis ceux de l'allocateur (X86_64.pool_gpr), dans l'ordre
// syscall(n, a1..a6) : rax, rdi, rsi, rdx, r10, r8, r9 (X86_64.syscall_regs)
fn sys_reg(k: u64) -> u64 {
    var order: slice<u8> = "0762a89"
    return hex_digit(order[k])
}

const SYS_WRITES = 0xFC7        // rax rcx rdx rsi rdi r8 r9 r10 r11 (syscall_writes, syscall_regs)

// aarch64 : x8, puis x0..x5 (AARCH64.syscall_regs, svc #0)
fn a64_sys_reg(k: u64) -> u64 {
    var order: slice<u8> = "8012345"
    return AR + hex_digit(order[k])
}

fn abi_reg(k: u64) -> u64 {
    var order: slice<u8> = "762189"
    return hex_digit(order[k])
}

// les callee-saved, dans l'ordre de l'ABI : rbx rbp r12 r13 r14 r15
fn callee_reg(k: u64) -> u64 {
    var order: slice<u8> = "35cdef"
    return hex_digit(order[k])
}

fn pool_reg(k: u64) -> u64 {
    var order: slice<u8> = "0126789ab"
    return hex_digit(order[k])
}

const NPOOL = 9

// --- l'état d'une fonction ---------------------------------------------------------------------

const MAXV = 64         // variables par fonction (un mot de bits par position)

// le module : ses fonctions, dans l'ordre où sema les abaisse (les appelées d'abord) et ce
// qu'un appel à chacune écrit, connu une fois qu'elle est abaissée (sema : writes, written)
// la suite de M (chaque fonction) : à part, M dépasserait 32 Kio
struct MX {
    sown: [u64; 256]        // stacks.own_bytes : la pile que la fonction prend elle-même
    sloop: [u64; 256]       // 1 : une boucle dans son IR
    scalls: [u64; 256]      // les fonctions qu'elle appelle (N_PAIR a nom, c suivant) ; NONE : par un registre
    sneed: [u64; 256]       // stacks.needs : NONE pas encore, NONE - 1 en cours
    alias: [u64; 256]       // aarch64 : views.aliases de la fonction (N_PAIR a nom, b racine, c suivant), NIL
    sraw: [u64; 256]        // 1 : écrite en instructions (prepare s'arrête là)
    finst: [u64; 256]       // instance="sum(T = u32)" (generics), ou NONE
}

struct M {
    n: u64                  // les fonctions du module ; de n à ne, ses externs (pas de corps)
    sysg: u64               // syscall(n, ...) : le builtin (exprs.SYSCALL), le dernier de ne ; NONE sinon
    cloneg: u64             // cl_clone3 : le builtin (exprs.CL_CLONE3) ; NONE sinon
    i64_kind: u64           // le texte i64 (le type d'une constante passée à syscall)
    ne: u64
    fnode: [u64; 256]       // la fonction (N_FUNCTION)
    fmod: [u64; 256]        // le module d'où elle vient (import), NONE pour le fichier
    body: [u64; 256]        // son corps, récrit (while, conditions finies par ||)
    nparams: [u64; 256]
    has_ret: [u64; 256]
    rank: [u64; 256]        // sa place dans l'ordre d'abaissement
    writes: [u64; 256]      // les registres qu'un appel écrit (bits), une fois abaissée
    state: [u64; 256]
    nsort: u64              // les avertissements triés (sema : diags.sort) ; stacks.check vient après
    x: ptr<MX>              // la suite, à part : un champ de M au-delà de 32 Kio (ldr aarch64, #794)
    a64: u64                // 1 : la cible aarch64 (--target aarch64, ou la ligne `target aarch64`)
    nmw: u64                // les avertissements du module : ligne, message, fonction (rendus avant l'IR)
    mwl: [u64; 512]
    mwm: [u64; 512]
    mwf: [u64; 512]
}

// les arguments d'un appel, chargés comme une copie parallèle (exprs._load_register_args)
// les bras d'un match : ses valeurs triées, le bras de chacune, les labels, le défaut (moins de
// 8 paramètres par fonction : aarch64 ne passe pas encore d'arguments sur la pile)
struct Arms {
    vals: ptr<u64>
    varm: ptr<u64>
    nv: u64
    labels: ptr<u64>
    default: u64
    what: u64               // 0 : match, 1 : goto
    jump: u64               // 1 : le saut indirect d'un goto dans une boucle (dispatch)
}

struct A {
    np: u64
    pd: [u64; 7]            // le registre de chaque argument
    pr: [u64; 7]            // les registres qu'il lit
    done: [u64; 7]          // 1 : chargé ou différé
    dt: [u64; 7]            // différés : le temporaire
    dd: [u64; 7]            // ... et le registre où il va
                            // 7 : syscall, le numéro et six arguments
    nd: u64
    loaded: u64             // les registres déjà chargés (bits)
}

struct C {
    p: ptr<P>
    m: ptr<M>
    me: u64                 // la fonction abaissée (son indice dans M)
    f: u64                  // la fonction (N_FUNCTION)
    nv: u64                 // ses variables : paramètres puis déclarations, dans l'ordre
    vname: [u64; 64]        // leur nom (texte)
    vreg: [u64; 64]         // leur registre, ou NONE
    vparam: [u64; 64]       // 1 : un paramètre
    vflag: [u64; 64]        // 1 : un u8, le drapeau d'une condition (conditions.flagged)
    vkind: [u64; 64]        // leur type (texte)
    valias: [u64; 64]       // var i: rax, p: rdi : son registre (x86_reg) | 1 << 24, 0 pour une variable typée
    profile: u64            // le @branch du if abaissé (N_PROFILE), NIL sinon : dans le BranchInfo de son saut
    raw: u64                // 1 : une fonction écrite en registres et en instructions (sema, sans allocation)
    defined: u64            // track : les registres qui ont reçu une valeur (bits, 48 : les drapeaux)
    pushed: u64
    warned: u64             // ... ceux dont la lecture avant écriture est déjà signalée
    warned_cs: u64          // ... les callee-saved déjà signalés
    uses_ymm: u64
    whole: u64              // 1 : l'adresse d'une struct entière (@copy a[i] = b[j]), sans champ ni taille
    ndg: u64                // les avertissements de la fonction : ligne, message (texte)
    dgl: [u64; 64]
    dgm: [u64; 64]
    pos: Vec<u64>           // par nœud : sa position (NONE : aucune)
    npos: u64               // positions données : 0 (les paramètres) .. npos - 1
    loop_end: Vec<u64>      // par nœud : la position du test d'une boucle
    use: Vec<u64>           // par position : les variables lues (bits)
    defs: Vec<u64>          // ... écrites
    succ: Vec<u64>          // par position : ses successeurs, en liste (N_PAIR a = position)
    taken: Vec<u64>         // par position : les variables qui y occupent leur registre
    came: Vec<u64>          // ... qui y arrivent vivantes
    goes: Vec<u64>          // ... qui en repartent vivantes
    seg: [u64; 64]          // par variable : ses morceaux, en liste (N_PAIR a début, b fin)
    declared: [u64; 64]     // par variable : la position de sa déclaration sans valeur, ou NONE
    owner: [u64; 16]        // par registre : la variable qui l'occupe (pour le texte), ou NONE
    temps: u64              // registres de temporaires pris (bits)
    lent: u64               // ... dans le registre d'une variable morte ici
    at: u64                 // la position de l'instruction abaissée (NONE : aucune)
    returned: u64           // à un return : les variables qu'il lit (bits), NONE sinon
    if_count: u64
    tables: u64             // les tables de sauts des match (des N_NAME dont a est l'I_TABLE)
    thr_match: u64          // @threaded : le match qui finit la boucle (NONE sinon), sa boucle, son numéro, sa profondeur
    thr_loop: u64
    thr_k: u64
    thr_d: u64
    loop_count: u64
    line: u64               // la ligne de l'instruction abaissée
    origin: u64             // son texte (str(stmt)), ou NONE
    out: u64                // les instructions produites (liste)
    fname: u64              // le nom de la fonction (texte)
    reserved: u64           // les registres des variables (bits) : jamais pris pour un temporaire
    has_ret: u64            // -> u64
    nrets: u64              // -> (u64, u64) : 2 (exprs.ret_kinds), 0 sinon
    hdx: u64                // les variables que _return_hints met dans rdx (la 2e place d'un a, b = f(x))
    hax: u64                // ... dans rax (la 1re place)
    depth: u64              // les boucles ouvertes : leur numéro, break et continue utilisés
    lk: [u64; 32]
    lend: [u64; 32]
    lnext: [u64; 32]
    weight: [u64; 64]       // par variable : son usage, 8 ** (profondeur de boucle) par lecture ou écriture
    held: u64               // les registres gardés libres pour les calculs (sema : la reprise)
    hungry_on: u64          // 1 : ceux au-delà du premier, seulement là où il le faut (regional)
    hl: [u64; 64]           // hungry : ligne -> registres qu'elle a manqués
    hn: [u64; 64]
    nh: u64
    greedy: Vec<u64>        // (position, besoin) des instructions qui veulent plus d'un temporaire
    short: u64              // 1 : l'instruction abaissée a manqué d'un registre (abandonnée)
    xty: u64                // x86 : le type dans lequel l'instruction calcule (exprs.Lowerer.type)
    w32: u64                // 1 : calculé sur les registres 32 bits (eax...), un entier étroit
    xcmps: u64              // 1 : la comparaison vérifiée est signée (exprs.Lowerer.cmp_signed)
    cvt_at: u64             // le type retenu de la conversion en cours (0 : à calculer)
    itemps: u64             // les temporaires des adresses de l'instruction (index_temps), libérés à sa fin
    nsc: u64                // ... calculés une fois par instruction (scaled) : clé, échelle, terme
    mixed: u64              // 1 : des variables typées et des instructions écrites (tzcnt k, x)
    nmem: u64               // exprs.Lowerer.narrow : les accès étroits de l'instruction, une adresse
    mems: [u64; 32]         // un seul type (le dernier écrit gagne, comme un dict clé s.Mem)
    sck: [u64; 16]
    scs: [u64; 16]
    scr: [u64; 16]
    sct: [u64; 16]
    sl: [u64; 256]          // les lignes qui en ont manqué, à cette tentative
    nsl: u64
    slot: [u64; 64]         // par variable en mémoire (spill) : son déplacement depuis rsp, NONE sinon
    vglob: [u64; 64]        // une globale scalaire modifiable (sema._declare_globals) : son N_GLOBAL, NONE sinon
    saved: u64              // les registres callee-saved pris par des variables (bits)
    frame: u64              // sub rsp, frame (0 : les variables en mémoire sous rsp, la red zone)
    abi: [u64; 64]          // par paramètre : son registre d'arrivée (System V)
    vmoved: [u64; 64]       // 1 : un paramètre copié hors de ce registre à l'entrée, placé comme une variable
    vaddr: [u64; 64]        // 1 : &x quelque part (exprs.address_taken) : x vit dans sa case
    nla: u64                // les tableaux locaux (var t: [T; N]) : dans le cadre, après les cases
    lname: [u64; 8]
    lelem: [u64; 8]         // T (texte)
    lcount: [u64; 8]
    lesz: [u64; 8]          // les octets d'un élément (ELEM_SIZE : une struct, sa taille)
    lkind: [u64; 8]         // [T; N] tel qu'écrit
    lat: [u64; 8]           // x86 : [rsp + lat] ; aarch64 : [x29 + lat]
    moves: [u64; 6]         // ces paramètres, dans l'ordre de leurs copies (entry_moves)
    nmoves: u64
    debug: u64              // ir FICHIER -v : chaque allocation, sur stderr
    kept: u64               // allocate : les registres gardés libres partout (bits)
    regional: [u64; 9]      // ... là où il le faut : le k-ième refusé là où plus de k temporaires
    nregional: u64
    calls: Vec<u64>         // (position, fonction appelée) de chaque appel
    divs: Vec<u64>          // les positions des divisions (rax et rdx y sont pris) ; d'un cas : bit 62, rax seul
    turns: Vec<u64>         // (position, comptes) des rotations par une variable (rcx y compte)
    calling: u64            // 1 : la fonction appelle (les variables vivantes à un appel le traversent)
    tails: u64              // ses return tail g(x) : pas des appels de notre cadre (ni strict ni aligned)
    atail: u64              // aarch64 : 1 pendant a_call d'un return tail (b g, sans oublier les adresses)
    aligned: u64            // 1 : un appel qui n'est pas un syscall (rsp aligné sur 16 : un cadre)
    kernel: u64             // 1 : la fonction fait un syscall (aarch64 : x8 en dernier, il y va)
    nolive: u64             // 1 : un goto, pas de durées de vie (live_ranges None) : toutes vivantes partout
    clobbered: u64          // les registres que ses appels écrivent (bits)
    caller: [u64; 9]        // les registres caller-saved, ceux qu'aucun appel n'écrit d'abord
    spare: u64              // le registre de la variable qui reçoit le résultat, prêtable pendant les arguments
    a64: u64                // 1 : la cible aarch64 (aarch64.lower)
    afree: [u64; 8]         // aarch64 : les temporaires libres (x9..x15), le premier pris d'abord
    nafree: u64
    akb: [u64; 8]           // les adresses gardées (base + i << k) : base, indice, pas, registre
    aki: [u64; 8]
    aks: [u64; 8]
    akr: [u64; 8]
    nak: u64
    asaved: [u64; 10]       // les callee-saved pris (x19...), dans l'ordre
    nasaved: u64
    aslots: u64             // les cases du cadre
    acount: u64             // le compteur des étiquettes (_Fn.count)
    aframe: u64             // la taille du cadre (0 : aucun)
    aend: [u64; 32]         // par boucle ouverte : ses étiquettes done et next
    astep: [u64; 32]
    acopy: [u64; 64]        // par variable : la source de sa dernière copie, ou NONE (exprs._copies)
    aarr: [u64; 64]         // par paramètre : son registre d'arrivée (x0...)
    aints: [u64; 16]        // homes.Pools.ints, dans l'ordre
    naints: u64
}

const POOL_BITS = 0xFC7          // rax rcx rdx rsi rdi r8 r9 r10 r11

fn fn_index(m: ptr<M>, p: ptr<P>, name: u64) -> u64 {
    for (var j: u64 = 0; j < m[0].ne; j += 1) {
        if (same_text(p, get(p, m[0].fnode[j], 2), name)) {
            return j
        }
    }
    return NONE
}

// ce qu'un appel à g écrit : connu si g est abaissée avant la fonction, sinon tous les caller-saved
fn written(c: ptr<C>, g: u64) -> u64 {
    var m: ptr<M> = c[0].m
    if (g < m[0].n && m[0].rank[g] < m[0].rank[c[0].me]) {
        return m[0].writes[g]
    }
    return POOL_BITS
}

// les registres qu'un appel à g écrit : les siens, rax, ses arguments (sema : call_writes)
fn call_writes(c: ptr<C>, g: u64) -> u64 {
    if (g == c[0].m[0].sysg) {                 // le noyau garde tout sauf rax, rcx, r11 ; ses registres
        return SYS_WRITES
    }
    var out: u64 = written(c, g) | 1
    if (g < c[0].m[0].n && ret_count(c[0].p, get(c[0].p, c[0].m[0].fnode[g], 3)) == 2) {
        out = out | (1 << R_DX)                // results_of : rax, rdx
    }
    for (var k: u64 = 0; k < c[0].m[0].nparams[g]; k += 1) {
        out = out | (1 << abi_reg(k))
    }
    return out
}

fn unsupported(what: slice<u8>) {
    eprint("ir : ")
    eprint(what)
    eprint("\n")
    sys_exit_group(3)
}

fn vindex(c: ptr<C>, name: u64) -> u64 {
    var p: ptr<P> = c[0].p
    for (var k: u64 = 0; k < c[0].nv; k += 1) {
        if (same_text(p, c[0].vname[k], name)) {
            return k
        }
    }
    var a: u64 = c[0].m[0].x[0].alias[c[0].me]     // aarch64 : un alias (views.aliases) est sa racine
    while (a != NIL) {
        if (same_text(p, get(p, a, 2), name)) {
            return vindex(c, get(p, a, 3))
        }
        a = get(p, a, 4)
    }
    return NONE
}

// le type déclaré d'un alias (views.aliases : d -> (racine, type de d)), NONE si name n'en est pas un
fn alias_kind(c: ptr<C>, name: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var a: u64 = c[0].m[0].x[0].alias[c[0].me]
    while (a != NIL) {
        if (same_text(p, get(p, a, 2), name)) {
            return get(p, a, 5)
        }
        a = get(p, a, 4)
    }
    return NONE
}

// le tableau local nommé name, NONE
fn arr_index(c: ptr<C>, name: u64) -> u64 {
    for (var k: u64 = 0; k < c[0].nla; k += 1) {
        if (same_text(c[0].p, c[0].lname[k], name)) {
            return k
        }
    }
    return NONE
}

// var t: [T; N] : un tableau local d'entiers, dans le cadre (exprs.allocate : sizes, aarch64.declare)
fn add_local_array(c: ptr<C>, name: u64, kind: u64) {
    var p: ptr<P> = c[0].p
    var kt: slice<u8> = text_of(p, kind)
    var semi: u64 = NONE
    for (var j: u64 = 1; j + 1 < kt.len; j += 1) {
        if (kt[j] == ';' && semi == NONE) {
            semi = j
        }
    }
    if (kt[kt.len - 1] != ']' || semi == NONE || semi + 2 >= kt.len - 1 || kt[semi + 1] != ' ') {
        unsupported("un tableau local d'une autre forme que [T; N]")
    }
    var elem: u64 = word_ref(p, kt[1..semi])
    var esz: u64 = int_bits(p, elem) >> 3
    var est: u64 = struct_named(p, elem)
    if (esz == 0 && est != NONE) {             // var s: S devenu [S; 1] (structvars.by_value) : ses champs
        esz = struct_size(p, est)
    } else if (esz == 0 || ptr_elem(p, elem) != NONE) {
        unsupported("un tableau local d'autre chose que des entiers ou des structs")
    }
    var count: u64 = 0
    for (var j: u64 = semi + 2; j < kt.len - 1; j += 1) {
        if (kt[j] < '0' || kt[j] > '9') {
            unsupported("un tableau local dont la taille n'est pas un nombre")
        }
        count = count * 10 + u64(kt[j] - '0')
    }
    if (vindex(c, name) != NONE || arr_index(c, name) != NONE) {
        unsupported("une variable déclarée deux fois")
    }
    if (c[0].nla == 8) {
        unsupported("plus de 8 tableaux locaux")
    }
    c[0].lname[c[0].nla] = name
    c[0].lelem[c[0].nla] = elem
    c[0].lcount[c[0].nla] = count
    c[0].lesz[c[0].nla] = esz
    c[0].lkind[c[0].nla] = kind
    c[0].lat[c[0].nla] = 0
    c[0].nla += 1
}

fn add_var(c: ptr<C>, name: u64, kind: u64, param: u64) {
    var p: ptr<P> = c[0].p
    var kt: slice<u8> = text_of(p, kind)
    if (kt.len > 0 && kt[0] == '[' && param == 0) {
        add_local_array(c, name, kind)
        return
    }
    if (x86_reg(kt) != NONE) {
        add_alias(c, name, x86_reg(kt), param)
        return
    }
    var flag: u64 = 0
    if (word_is(kt, "u8") && is_flag_name(p, name)) {
        flag = 1
    } else if (int_bits(p, kind) == 0) {
        unsupported("une variable qui n'est pas un entier")
    }
    if (vindex(c, name) != NONE) {
        unsupported("une variable déclarée deux fois")
    }
    if (global_named(p, name) != NONE && get(p, global_named(p, name), 4) == NONE) {
        unsupported("une variable qui porte le nom d'une globale")   // un tableau : son pointeur, ou caché
    }
    if (c[0].nv == MAXV) {
        unsupported("plus de 64 variables")
    }
    c[0].vname[c[0].nv] = name
    c[0].vreg[c[0].nv] = NONE
    c[0].vparam[c[0].nv] = param
    c[0].vflag[c[0].nv] = flag
    c[0].vkind[c[0].nv] = kind
    c[0].valias[c[0].nv] = 0
    c[0].seg[c[0].nv] = NIL
    c[0].declared[c[0].nv] = NONE
    c[0].vglob[c[0].nv] = NONE
    c[0].vaddr[c[0].nv] = 0
    if (vw_addressed(p, get(p, c[0].f, 5), name, 1)) {
        c[0].vaddr[c[0].nv] = 1
    }
    c[0].nv += 1
}

// var i: rax, p: rdi (sema.bind) : un nom du registre, sans type (une comparaison est non signée)
fn add_alias(c: ptr<C>, name: u64, rc: u64, param: u64) {
    var p: ptr<P> = c[0].p
    var nt: slice<u8> = text_of(p, name)
    if (x86_reg(nt) != NONE) {
        unsupported("une variable qui porte le nom d'un registre")
    }
    if (vindex(c, name) != NONE) {
        unsupported("une variable déclarée deux fois")
    }
    if ((rc & 0xFF) >= 48 || ((rc >> 8) & 0xFFF) == 512) {
        unsupported("un registre zmm (AVX-512)")
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].valias[v] != 0 && c[0].vreg[v] == (rc & 0xFF)) {
            unsupported("deux noms sur le même registre")
        }
    }
    if (c[0].nv == MAXV) {
        unsupported("plus de 64 variables")
    }
    c[0].vname[c[0].nv] = name
    c[0].vreg[c[0].nv] = rc & 0xFF
    c[0].vparam[c[0].nv] = param
    c[0].vflag[c[0].nv] = 0
    c[0].vkind[c[0].nv] = word_ref(p, "u64")
    c[0].valias[c[0].nv] = rc | (1 << 24)
    c[0].slot[c[0].nv] = NONE
    c[0].vmoved[c[0].nv] = 0
    c[0].seg[c[0].nv] = NIL
    c[0].declared[c[0].nv] = NONE
    c[0].vglob[c[0].nv] = NONE
    c[0].vaddr[c[0].nv] = 0
    c[0].nv += 1
}

// une globale scalaire modifiable (u64, i64) : lue et écrite en place, [rip + nom], comme une
// variable en mémoire ; après les variables de la fonction, jamais dans un registre
fn mutable_global(p: ptr<P>, g: u64) -> bool {
    return g != NONE && (get(p, g, 6) & 1) == 0 && global_count(p, g) == NONE
}

fn add_global_var(c: ptr<C>, g: u64) {
    var p: ptr<P> = c[0].p
    if (vindex(c, get(p, g, 2)) != NONE) {
        return
    }
    if (c[0].nv == MAXV) {
        unsupported("plus de 64 variables")
    }
    var v: u64 = c[0].nv
    c[0].vname[v] = get(p, g, 2)
    c[0].vreg[v] = NONE
    c[0].vparam[v] = 0
    c[0].vflag[v] = 0
    c[0].vkind[v] = get(p, g, 3)
    c[0].valias[v] = 0
    c[0].seg[v] = NIL
    c[0].declared[v] = NONE
    c[0].vglob[v] = g
    c[0].nv += 1
}

fn globals_in(c: ptr<C>, e: u64) {
    var p: ptr<P> = c[0].p
    if (e == NIL || e == NONE) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        if (vindex(c, get(p, e, 2)) == NONE) {
            var g: u64 = global_named(p, get(p, e, 2))
            if (mutable_global(p, g)) {
                add_global_var(c, g)
            }
        }
    } else if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP) {
        globals_in(c, get(p, e, 4))
        globals_in(c, get(p, e, 5))
    } else if (kd == N_CONVERT || kd == N_NOT || kd == N_INDEX) {
        globals_in(c, get(p, e, 4))
    } else if (kd == N_FNCALL || kd == N_ATOMIC) {
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            globals_in(c, a)
            a = get(p, a, 7)
        }
    }
}

fn globals_used(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL || kd == N_RETURN || kd == N_CALLSTMT || kd == N_GOTO) {
            globals_in(c, get(p, k, 4))
        } else if (kd == N_ASSIGN) {
            globals_in(c, get(p, k, 4))
            globals_in(c, get(p, k, 5))
        } else if (kd == N_IF) {
            globals_in(c, get(p, k, 4))
            globals_used(c, get(p, k, 5))
            globals_used(c, get(p, k, 6))
        } else if (kd == N_LOOP) {
            globals_in(c, get(p, k, 4))
            globals_used(c, get(p, k, 5))
            globals_used(c, get(p, k, 6))
        } else if (kd == N_MATCH) {
            globals_in(c, get(p, k, 4))
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                globals_used(c, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

fn is_flag_name(p: ptr<P>, name: u64) -> bool {
    var n: slice<u8> = text_of(p, name)
    return n.len > 3 && n[0] == '_' && n[1] == '_' && n[2] == 'c'
}

fn vget(v: ptr<Vec<u64>>, k: u64) -> u64 {
    var s: slice<u64> = vec_slice(u64, v)
    return s[k]
}

fn vput(v: ptr<Vec<u64>>, k: u64, x: u64) {
    var s: slice<u64> = vec_slice(u64, v)
    s[k] = x
}

// --- les constantes repliées (comptime._expr) ---------------------------------------------------
//
// Un entier comme Python le tient : v en complément à deux, neg s'il est négatif ; repli exact,
// puis ramené sur 64 bits seulement hors de [-2^63, 2^64) (comptime._wrap64).

fn imm_node(p: ptr<P>, v: u64, neg: u64) -> u64 {
    return node(p, N_IMM, 0, v, neg, 0, 0, 0)
}

// low + h * 2^64 : gardé s'il tient (h = 0, ou h = -1 et low >= 2^63), sinon low
fn ranged(p: ptr<P>, low: u64, h: u64) -> u64 {
    if (h == 0xFFFFFFFFFFFFFFFF && (low >> 63) == 1) {
        return imm_node(p, low, 1)
    }
    return imm_node(p, low, 0)
}

fn fold_op(p: ptr<P>, op: slice<u8>, a: u64, b: u64) -> u64 {
    var va: u64 = get(p, a, 2)
    var na: u64 = get(p, a, 3)
    var vb: u64 = get(p, b, 2)
    var nb: u64 = get(p, b, 3)
    if (word_is(op, "+")) {
        var low: u64 = va + vb
        var carry: u64 = 0
        if (low < va) {
            carry = 1
        }
        return ranged(p, low, carry - na - nb)
    }
    if (word_is(op, "-")) {
        var dif: u64 = va - vb
        var borrow: u64 = 0
        if (va < vb) {
            borrow = 1
        }
        return ranged(p, dif, nb - borrow - na)
    }
    if (word_is(op, "*")) {
        var ua: u64 = va
        if (na != 0) {
            ua = 0 - va
        }
        var ub: u64 = vb
        if (nb != 0) {
            ub = 0 - vb
        }
        var hi: u64 = mulhi(ua, ub)
        var lo: u64 = ua * ub
        if ((na ^ nb) == 0) {
            return imm_node(p, lo, 0)          // hors limites : ramené, les mêmes 64 bits bas
        }
        if (hi == 0 && lo != 0 && lo <= 0x8000000000000000) {
            return imm_node(p, 0 - lo, 1)
        }
        return imm_node(p, 0 - lo, 0)
    }
    if (word_is(op, "&") || word_is(op, "|") || word_is(op, "^")) {
        var bits: u64 = va & vb
        var sign: u64 = na & nb
        if (word_is(op, "|")) {
            bits = va | vb
            sign = na | nb
        } else if (word_is(op, "^")) {
            bits = va ^ vb
            sign = na ^ nb
        }
        if (sign == 1 && (bits >> 63) == 1) {
            return imm_node(p, bits, 1)
        }
        return imm_node(p, bits, 0)
    }
    var k: u64 = vb & 63
    if (word_is(op, "<<")) {
        var shifted: u64 = va << k
        if (na == 0) {
            return imm_node(p, shifted, 0)
        }
        var top: u64 = va >> (63 - k)          // les k + 1 bits du haut, tous à 1 : il tient
        var ones: u64 = 0xFFFFFFFFFFFFFFFF
        if (k < 63) {
            ones = (1 << (k + 1)) - 1
        }
        if (top == ones) {
            return imm_node(p, shifted, 1)
        }
        return imm_node(p, shifted, 0)
    }
    if (word_is(op, ">>")) {
        return imm_node(p, va >> k, 0)
    }
    var q: u64 = va / vb
    if (word_is(op, "/")) {
        return imm_node(p, q, 0)
    }
    return imm_node(p, va - q * vb, 0)
}

// --- les globales : les const entières remplacées par leur nombre, les autres écrites --------------

// la globale de ce nom, NONE sans
fn global_named(p: ptr<P>, name: u64) -> u64 {
    var gs: slice<u64> = vec_slice(u64, &p[0].globals)
    for (var k: u64 = 0; k < gs.len; k += 1) {
        if (same_text(p, get(p, gs[k], 2), name)) {
            return gs[k]
        }
    }
    return NONE
}

// une const entière, sans taille (comptime.constants) : son nœud N_IMM, NIL sinon
fn const_value(p: ptr<P>, g: u64) -> u64 {
    var v: u64 = get(p, g, 5)
    if ((get(p, g, 6) & 1) == 0 || get(p, g, 4) != NONE || v == NIL || expects_of(p, g) != NIL) {
        return NIL
    }
    if (get(p, v, 0) != N_IMM || get(p, v, 7) != NIL) {
        return NIL
    }
    return v
}

// [T; N] : N, le nombre d'une const (comptime._sized) ; le nombre écrit sinon
fn global_count(p: ptr<P>, g: u64) -> u64 {
    var size: u64 = expects_of(p, g)
    if (size == NIL) {
        return get(p, g, 4)
    }
    var c: u64 = global_named(p, get(p, size, 2))
    if (c == NONE || const_value(p, c) == NIL || get(p, const_value(p, c), 3) != 0) {
        unsupported("une taille de tableau global hors du premier jalon")
    }
    return get(p, const_value(p, c), 2)
}

fn values_count(p: ptr<P>, head: u64) -> u64 {
    var n: u64 = 0
    var v: u64 = head
    while (v != NIL) {
        n += 1
        v = get(p, v, 7)
    }
    return n
}

// ce que sema refuse d'une globale (une scalaire modifiable : u64 ou i64 ; autant de valeurs que
// d'éléments), et ce qui n'est pas encore porté (align, tls, shared, une table remplie |i|)
fn check_global(p: ptr<P>, g: u64) {
    if (get(p, g, 6) > 1) {
        unsupported("une globale alignée, tls ou partagée")
    }
    var v: u64 = get(p, g, 5)
    while (v != NIL) {
        if (get(p, v, 0) != N_IMM && get(p, v, 0) != N_FLOAT) {
            unsupported("une globale hors du premier jalon")
        }
        v = get(p, v, 7)
    }
    var n: u64 = global_count(p, g)
    var vals: u64 = values_count(p, get(p, g, 5))
    if (n == NONE) {
        var kt: slice<u8> = text_of(p, get(p, g, 3))
        if ((get(p, g, 6) & 1) == 0 && !(word_is(kt, "u64") || word_is(kt, "i64"))) {
            unsupported("une globale modifiable qui n'est pas un u64 ou un i64")
        }
        if (vals > 1) {
            unsupported("une globale hors du premier jalon")
        }
    } else if (vals != 0 && vals != n) {
        unsupported("une globale hors du premier jalon")
    }
}

// (Global nom type nombre [valeurs] const ligne "texte") (astdump, la taille déjà comptée)
// module="std.mem" : une fonction importée (irdump.FUNCTION_FIELDS, après body)
fn fn_module(p: ptr<P>, w: ptr<Writer>, module: u64) {
    if (module != NONE) {
        write_str(w, " module=")
        quoted_ref(p, w, module)
    }
}

fn fn_instance(p: ptr<P>, w: ptr<Writer>, shown: u64) {
    if (shown != NONE) {
        write_str(w, " instance=")
        quoted_ref(p, w, shown)
    }
}

fn dump_global(p: ptr<P>, w: ptr<Writer>, g: u64, module: u64) {
    write_str(w, "(Global ")
    quoted_ref(p, w, get(p, g, 2))
    write_byte(w, ' ')
    quoted_ref(p, w, get(p, g, 3))
    write_byte(w, ' ')
    var n: u64 = global_count(p, g)
    if (n == NONE) {
        write_str(w, "nil")
    } else {
        write_u64(w, n)
    }
    write_str(w, " [")
    var text: u64 = 0
    var v: u64 = get(p, g, 5)
    while (v != NIL) {
        if (v != get(p, g, 5)) {
            write_byte(w, ' ')
        }
        if (get(p, v, 0) == N_FLOAT) {
            quoted_ref(p, w, get(p, v, 2))
        } else {
            if (get(p, v, 3) != 0) {
                write_byte(w, '-')
                write_u64(w, 0 - get(p, v, 2))
            } else {
                write_u64(w, get(p, v, 2))
            }
            if (get(p, v, 4) != 0) {
                text = get(p, v, 4)
            }
        }
        v = get(p, v, 7)
    }
    write_str(w, "] ")
    write_u64(w, get(p, g, 6) & 1)
    write_byte(w, ' ')
    write_u64(w, get(p, g, 1))
    if (text != 0) {
        write_byte(w, ' ')
        quoted_ref(p, w, text - 1)
    }
    if (module != NONE) {                      // module="std.mem" : une globale importée
        write_str(w, " module=")
        quoted_ref(p, w, module)
    }
    write_str(w, ")\n")
}

// size_of(T), align_of(T) (exprs.size_and_align) : un entier, un pointeur, f32, f64 ou une struct
fn size_align(p: ptr<P>, kind: u64, want_align: bool) -> u64 {
    var st: u64 = struct_named(p, kind)
    if (st != NONE) {
        if (!want_align) {
            return struct_size(p, st)
        }
        var align: u64 = 1
        var fl: u64 = get(p, st, 4)
        while (fl != NIL) {
            var sz: u64 = field_size(p, get(p, fl, 3))
            if (sz > align) {
                align = sz
            }
            fl = get(p, fl, 7)
        }
        return align
    }
    var b: u64 = int_bits(p, kind)
    if (b != 0) {
        return b >> 3
    }
    var k: slice<u8> = text_of(p, kind)
    if (word_is(k, "f32")) {
        return 4
    }
    if (word_is(k, "f64") || word_is(k, "ptr")) {
        return 8
    }
    if (word_is(k, "bool")) {
        return 1
    }
    unsupported("size_of d'un type hors des entiers, des pointeurs et des structs")
    return 0
}

fn is_size_call(p: ptr<P>, e: u64) -> bool {
    if (get(p, e, 0) != N_FNCALL) {
        return 0
    }
    var nm: slice<u8> = text_of(p, get(p, e, 2))
    return word_is(nm, "size_of") || word_is(nm, "align_of")
}

// un size_of(T) ou align_of(T) dans cette expression
fn size_in(p: ptr<P>, e: u64) -> bool {
    if (e == NIL) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (is_size_call(p, e)) {
        return 1
    }
    if (kd == N_FNCALL || kd == N_VALUES) {
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            if (size_in(p, a)) {
                return 1
            }
            a = get(p, a, 7)
        }
        return 0
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP || kd == N_RANGE) {
        return size_in(p, get(p, e, 4)) || size_in(p, get(p, e, 5))
    }
    if (kd == N_NOT || kd == N_CONVERT || kd == N_INDEX || kd == N_REF) {
        return size_in(p, get(p, e, 4))
    }
    if (kd == N_CHAINED) {
        return size_in(p, get(p, e, 4)) || size_in(p, get(p, e, 5))
    }
    return 0
}

// un test que exprs._known_test décide : deux nombres comparés
fn known_test(p: ptr<P>, e: u64) -> bool {
    var kd: u64 = get(p, e, 0)
    if (kd == N_COND) {
        return get(p, get(p, e, 4), 0) == N_IMM && get(p, e, 5) != NIL && get(p, get(p, e, 5), 0) == N_IMM
    }
    if (kd == N_NOT) {
        return known_test(p, get(p, e, 4))
    }
    if (kd == N_BOOLOP) {
        return known_test(p, get(p, e, 4)) || known_test(p, get(p, e, 5))
    }
    return 0
}

// exprs.fold_constant sur deux nombres dont l'un vient d'un size_of : + - * / % << >> & |, les
// opérandes et le résultat de 0 à 2^63 ; sinon l'opération reste
fn sized_op(p: ptr<P>, e: u64, op: slice<u8>, lhs: u64, rhs: u64) -> u64 {
    var a: u64 = get(p, lhs, 2)
    var b: u64 = get(p, rhs, 2)
    var r: u64 = 0
    var ok: bool = 0
    if (get(p, lhs, 3) == 0 && get(p, rhs, 3) == 0 && (a >> 63) == 0 && (b >> 63) == 0) {
        ok = 1
    }
    if (ok) {
        if (word_is(op, "+")) {
            r = a + b
        } else if (word_is(op, "-")) {
            ok = 0
            if (a >= b) {
                ok = 1
            }
            r = a - b
        } else if (word_is(op, "*")) {
            ok = 1
            if (b != 0 && a > (0x7FFFFFFFFFFFFFFF / b)) {
                ok = 0
            }
            r = a * b
        } else if (word_is(op, "/")) {
            ok = 0
            if (b != 0) {
                ok = 1
                r = a / b
            }
        } else if (word_is(op, "%")) {
            ok = 0
            if (b != 0) {
                ok = 1
                r = a % b
            }
        } else if (word_is(op, "<<")) {
            ok = 0
            if (b < 64 && (a == 0 || (b < 63 && (a >> (63 - b)) == 0))) {
                ok = 1
                r = a << b
            }
        } else if (word_is(op, ">>")) {
            r = 0
            if (b < 64) {
                r = a >> b
            }
        } else if (word_is(op, "&")) {
            r = a & b
        } else if (word_is(op, "|")) {
            r = a | b
        } else {
            ok = 0
        }
    }
    if (ok && (r >> 63) == 0) {
        var out: u64 = imm_node(p, r, 0)
        set(p, out, 6, 1)
        return out
    }
    return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), 0, lhs, rhs, 0)
}

fn fold_consts(p: ptr<P>, e: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {                        // une const entière : son nombre (comptime._operand)
        var lc: u64 = p[0].clets               // comptime N = v du bloc, avant les const du module
        while (lc != NIL) {
            if (same_text(p, get(p, lc, 2), get(p, e, 2))) {
                var lv: u64 = get(p, lc, 3)
                return imm_node(p, get(p, lv, 2), get(p, lv, 3))
            }
            lc = get(p, lc, 7)
        }
        var g: u64 = global_named(p, get(p, e, 2))
        if (g != NONE && const_value(p, g) != NIL) {
            var cv: u64 = const_value(p, g)
            return imm_node(p, get(p, cv, 2), get(p, cv, 3))
        }
        return e
    }
    if (kd == N_COND || kd == N_BOOLOP) {
        var fl: u64 = fold_consts(p, get(p, e, 4))
        var fr: u64 = fold_consts(p, get(p, e, 5))
        return node(p, kd, get(p, e, 1), get(p, e, 2), 0, fl, fr, get(p, e, 6))
    }
    if (kd == N_NOT) {
        return node(p, N_NOT, get(p, e, 1), 0, 0, fold_consts(p, get(p, e, 4)), 0, 0)
    }
    if (kd == N_CONVERT) {                     // la conversion reste : sa valeur seulement
        return node(p, N_CONVERT, get(p, e, 1), get(p, e, 2), 0, fold_consts(p, get(p, e, 4)), 0, 0)
    }
    if (kd == N_INDEX) {
        return node(p, N_INDEX, get(p, e, 1), get(p, e, 2), get(p, e, 3), fold_consts(p, get(p, e, 4)), 0, 0)
    }
    if (is_size_call(p, e)) {                  // exprs.fold_sizes : un nombre
        var ty: u64 = get(p, e, 4)
        if (ty == NIL || get(p, ty, 7) != NIL || get(p, ty, 0) != N_NAME) {
            unsupported("size_of d'autre chose qu'un nom de type")
        }
        if (p[0].sized == 0) {
            unsupported("size_of dans une instruction hors du premier jalon")
        }
        p[0].fn_sized += 1
        var sname: slice<u8> = text_of(p, get(p, e, 2))
        var sv: u64 = imm_node(p, size_align(p, get(p, ty, 2), word_is(sname, "align_of")), 0)
        set(p, sv, 6, 1)                       // venu d'un size_of : exprs.fold_constant seulement
        return sv
    }
    if (kd == N_FNCALL || kd == N_ATOMIC || kd == N_VALUES) {    // comptime : les arguments, (a, b)
        var args: u64 = NIL
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            var nxt: u64 = get(p, a, 7)
            set(p, a, 7, NIL)
            args = append(p, args, fold_consts(p, a))
            a = nxt
        }
        set(p, e, 4, args)
        return e
    }
    if (kd != N_BINOP) {
        return e
    }
    var lhs: u64 = fold_consts(p, get(p, e, 4))
    var rhs: u64 = fold_consts(p, get(p, e, 5))
    var op: slice<u8> = text_of(p, get(p, e, 2))
    if (p[0].sized > 0 && get(p, rhs, 0) == N_IMM && get(p, rhs, 3) == 0) {
        // exprs.fold_constant : n * 1, x << 0, x - 0, x + 0 : la gauche seule
        var rv: u64 = get(p, rhs, 2)
        if ((word_is(op, "*") && rv == 1) || (rv == 0 && (word_is(op, "<<") || word_is(op, ">>") || word_is(op, "-") || word_is(op, "+")))) {
            if (get(p, lhs, 0) == N_IMM) {     // fait après le parseur : plus replié comme une constante
                set(p, lhs, 6, 1)
            }
            return lhs
        }
    }
    if (get(p, lhs, 0) == N_IMM && get(p, rhs, 0) == N_IMM && (get(p, lhs, 6) == 1 || get(p, rhs, 6) == 1)) {
        return sized_op(p, e, op, lhs, rhs)
    }
    if (get(p, lhs, 0) == N_IMM && get(p, rhs, 0) == N_IMM && plain_op(op)) {
        var neg: u64 = get(p, lhs, 3) | get(p, rhs, 3)
        var by_zero: u64 = 0
        if ((word_is(op, "/") || word_is(op, "%")) && get(p, rhs, 2) == 0) {
            by_zero = 1
        }
        var signed_dependent: u64 = 0
        if ((word_is(op, ">>") || word_is(op, "/") || word_is(op, "%")) && neg != 0) {
            signed_dependent = 1
        }
        if (by_zero == 0 && signed_dependent == 0) {
            return fold_op(p, op, lhs, rhs)
        }
    }
    return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), 0, lhs, rhs, 0)
}

// --- les passes communes (sema.prepared) : while (c) { b } -> if (c) { do { b } while (c) } ----

// les @expect d'une boucle (parser.attach : des paires nœud, liste), NIL sans
fn loop_expects(p: ptr<P>, st: u64) -> u64 {
    var k: u64 = p[0].expects
    while (k != NIL) {
        if (get(p, k, 2) == st) {
            return get(p, k, 3)
        }
        k = get(p, k, 7)
    }
    return NIL
}

fn in_words(list: slice<u8>, w: slice<u8>) -> bool {
    for (var k: u64 = 0; k + w.len + 2 <= list.len; k += 1) {
        if (list[k] == ' ' && list[k + w.len + 1] == ' ') {
            var same: bool = 1
            for (var j: u64 = 0; j < w.len; j += 1) {
                if (list[k + 1 + j] != w[j]) {
                    same = 0
                    break
                }
            }
            if (same) {
                return 1
            }
        }
    }
    return 0
}

// un @expect de boucle que sema._check_expect accepte sûrement ; les autres sont refusés (code 3)
fn check_expect(p: ptr<P>, e: u64) {
    var x: u64 = get(p, e, 6)
    if (get(p, x, 2) != NONE) {
        var ua: slice<u8> = text_of(p, get(p, x, 2))
        if (!in_words(" golden_cove gracemont neoverse_n2 ", ua)) {
            unsupported("un @expect hors des métriques connues")
        }
    }
    if (get(p, x, 4) != NONE || get(p, x, 5) != 0 || get(p, e, 3) == NONE) {
        unsupported("un @expect hors des métriques connues")
    }
    var metric: slice<u8> = text_of(p, get(p, e, 2))
    var op: slice<u8> = text_of(p, get(p, e, 3))
    var word: u64 = get(p, e, 5)
    if (word_is(metric, "bottleneck")) {
        if (word == NONE || !(word_is(op, "==") || word_is(op, "!="))) {
            unsupported("un @expect hors des métriques connues")
        }
        var wd: slice<u8> = text_of(p, word)
        if (!in_words(" ports frontend dependances memoire branchements atomiques bus smt ", wd)) {
            unsupported("un @expect hors des métriques connues")
        }
        return
    }
    if (word != NONE) {
        unsupported("un @expect hors des métriques connues")
    }
    if (word_is(metric, "carried")) {
        if (get(p, x, 3) == NONE) {
            unsupported("un @expect hors des métriques connues")
        }
        return
    }
    // les métriques comparées à un nombre (sema.METRICS, sans scaling ni cycles_per_element :
    // elles demandent @data ou une boucle générée)
    var known: slice<u8> = " aliasing_4k_per_iter atomics_per_iter barrier_cycles branch_sites branches_per_iter calls_per_iter checks_cycles_per_iter checks_per_iter code_lines code_uops contended_per_iter copies_cycles_per_iter copies_per_iter cycles_per_iter dispatch_instrs dtlb_misses_per_iter eliminated_per_iter false_deps_per_iter false_sharing_per_iter footprint_kib forward_fails_per_iter fused_per_iter held in_flight indirect_calls_per_iter l1_misses_per_iter l1i_misses_per_iter line_splits_per_iter lock_shared_lines merges_per_iter mispredicts_per_iter mlp overflow_cycles_per_iter packed_ops_per_iter page_walks_per_iter races_per_iter rc_ops_per_iter rob_full_per_iter scalar_fp_per_iter sharing_per_iter spills_per_iter store_forwards_per_iter uops_per_iter useful_bytes_ratio vector_bits "
    if (get(p, x, 3) != NONE || !in_words(known, metric)) {
        unsupported("un @expect hors des métriques connues")
    }
}

fn check_expects(p: ptr<P>, st: u64) {
    var e: u64 = loop_expects(p, st)
    while (e != NIL) {
        check_expect(p, e)
        e = get(p, e, 7)
    }
}

// la boucle récrite en un autre nœud garde ses @expect
fn move_expects(p: ptr<P>, from: u64, to: u64) {
    var k: u64 = p[0].expects
    while (k != NIL) {
        if (get(p, k, 2) == from) {
            set(p, k, 2, to)
        }
        k = get(p, k, 7)
    }
}

// les expressions propres d'une instruction (sans ses blocs) ont un size_of : exprs.fold_sizes
// replie alors les constantes de toute l'instruction, ses blocs compris
fn own_size(p: ptr<P>, k: u64) -> bool {
    var kd: u64 = get(p, k, 0)
    if (kd == N_ASSIGN) {
        return size_in(p, get(p, k, 4)) || size_in(p, get(p, k, 5))
    }
    if (kd == N_IF || kd == N_WHILE || kd == N_LOOP || kd == N_VARDECL || kd == N_RETURN) {
        return size_in(p, get(p, k, 4))
    }
    if (kd == N_CALLSTMT || kd == N_GOTO) {
        return size_in(p, get(p, k, 4))
    }
    if (kd == N_MATCH) {
        if (size_in(p, get(p, k, 4))) {
            return 1
        }
        var am: u64 = get(p, k, 5)
        while (am != NIL) {
            var x: u64 = get(p, am, 4)
            while (x != NIL) {
                if (size_in(p, x)) {
                    return 1
                }
                x = get(p, x, 7)
            }
            am = get(p, am, 7)
        }
    }
    if (kd == N_FOR) {
        var init: u64 = get(p, k, 2)
        var step: u64 = get(p, k, 5)
        if (size_in(p, get(p, k, 4)) || (init != NIL && own_size(p, init)) || (step != NIL && own_size(p, step))) {
            unsupported("size_of dans l'en-tête d'un for")
        }
    }
    return 0
}

// --- defer { ... } (defer.py) : le corps copié avant chaque sortie de son bloc, avant les autres passes

// les champs fils d'un nœud : bit f, un nœud seul au champ f ; bit f + 8, une liste ; NONE : pas encore
fn child_roles(kd: u64) -> u64 {
    if (kd == N_NAME || kd == N_IMM || kd == N_STR || kd == N_ADDROF || kd == N_FLOAT || kd == N_BREAK || kd == N_CONTINUE) {
        return 0
    }
    if (kd == N_MTERM) {
        return 0
    }
    if (kd == N_INSTR || kd == N_MEM) {
        return 1 << 12
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP || kd == N_CHAINED || kd == N_RANGE || kd == N_ASSIGN) {
        return (1 << 4) | (1 << 5)
    }
    if (kd == N_CONVERT || kd == N_REF || kd == N_INDEX || kd == N_NOT || kd == N_BUILTIN || kd == N_RETURN) {
        return 1 << 4
    }
    if (kd == N_CALLSTMT || kd == N_VARDECL || kd == N_ASSERT) {
        return 1 << 4
    }
    if (kd == N_FNCALL || kd == N_VALUES || kd == N_ATOMIC) {
        return 1 << 12
    }
    if (kd == N_IF) {
        return (1 << 4) | (1 << 13) | (1 << 14)
    }
    if (kd == N_WHILE || kd == N_LOOP || kd == N_MATCH) {
        return (1 << 4) | (1 << 13)
    }
    if (kd == N_FOR) {
        return (1 << 2) | (1 << 4) | (1 << 5) | (1 << 14)
    }
    if (kd == N_ARM) {
        return (1 << 12) | (1 << 13)
    }
    return NONE
}

// une copie neuve de e et de tout ce qu'il porte : chaque sortie reçoit la sienne (les passes écrivent dedans)
fn dcopy(p: ptr<P>, e: u64) -> u64 {
    if (e == NIL || e == NONE) {
        return e
    }
    var kd: u64 = get(p, e, 0)
    var rr: u64 = child_roles(kd)
    if (rr == NONE) {
        unsupported("un defer dont le corps a une instruction pas encore copiée")
    }
    var n: u64 = node(p, kd, get(p, e, 1), get(p, e, 2), get(p, e, 3), get(p, e, 4), get(p, e, 5), get(p, e, 6))
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0) {
            set(p, n, fd, dcopy(p, get(p, e, fd)))
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            set(p, n, fd, dcopy_list(p, get(p, e, fd)))
        }
    }
    return n
}

fn dcopy_list(p: ptr<P>, head: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        out = append(p, out, dcopy(p, k))
        k = get(p, k, 7)
    }
    return out
}

// e (et ce qu'il porte, la suite de la liste si chain) lit-il le nom t (Name, base d'un Index, registre
// d'un terme mémoire : check_later_names) ?
fn dreads(p: ptr<P>, e: u64, t: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_NAME || kd == N_INDEX) {
            if (same_text(p, get(p, k, 2), t)) {
                return 1
            }
        }
        if (kd == N_MTERM && get(p, k, 2) != NONE) {
            if (same_text(p, get(p, k, 2), t)) {
                return 1
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            return 0                           // pas encore : dcopy le refusera
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (dreads(p, get(p, k, fd), t, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (dreads(p, get(p, k, fd), t, 1)) {
                    return 1
                }
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// un N_NAME t dans ces opérandes (et leurs termes) ?
fn dnamed(p: ptr<P>, head: u64, t: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        if (get(p, k, 0) == N_NAME && same_text(p, get(p, k, 2), t)) {
            return 1
        }
        if (get(p, k, 0) == N_MEM && dnamed(p, get(p, k, 4), t)) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

fn instr_is(p: ptr<P>, st: u64, w: slice<u8>) -> bool {
    if (get(p, st, 0) != N_INSTR) {
        return 0
    }
    var mt: slice<u8> = text_of(p, get(p, st, 2))
    return word_is(mt, w)
}

// une affectation de ces instructions (et de leurs blocs) écrit-elle le nom t ?
fn dwrites(p: ptr<P>, e: u64, t: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_ASSIGN) {
            var tg: u64 = get(p, k, 4)
            if (get(p, tg, 0) == N_NAME && same_text(p, get(p, tg, 2), t)) {
                return 1
            }
            if (get(p, tg, 0) == N_VALUES) {
                var it: u64 = get(p, tg, 4)
                while (it != NIL) {
                    if (get(p, it, 0) == N_NAME && same_text(p, get(p, it, 2), t)) {
                        return 1
                    }
                    it = get(p, it, 7)
                }
            }
        }
        if (kd == N_INSTR && dnamed(p, get(p, k, 4), t)) {
            return 1                           // le code écrit : tout registre qu'il nomme (_unchanged)
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (dwrites(p, get(p, k, fd), t, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (dwrites(p, get(p, k, fd), t, 1)) {
                    return 1
                }
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// une erreur de defer.py (DeferError, montrée comme une erreur du parseur) : FICHIER:L:1: erreur: defer : why
fn defer_error(p: ptr<P>, ln: u64, why: slice<u8>) {
    var m: u64 = mark(p)
    put_str(p, "defer : ")
    put_str(p, why)
    var msg: slice<u8> = text_of(p, since(p, m))
    refuse_line(p, ln, msg)
}

// defer._check_body : ni return, ni goto ou label, ni break / continue qui en sort, ni déclaration, ni defer
fn defer_check(p: ptr<P>, head: u64, loops: u64) {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var ln: u64 = get(p, k, 1)
        if (kd == N_RETURN || instr_is(p, k, "ret")) {
            defer_error(p, ln, "un return (le defer est déjà sur le chemin de la sortie)")
        }
        if (kd == N_GOTO || kd == N_LABEL) {
            defer_error(p, ln, "un goto ou un label (un saut sortirait du defer)")
        }
        if ((kd == N_BREAK || kd == N_CONTINUE) && loops == 0) {
            defer_error(p, ln, "un break / continue qui sortirait du defer")
        }
        if (kd == N_VARDECL) {
            var m: u64 = mark(p)
            put_str(p, "une déclaration (var ")
            put_str(p, text_of(p, get(p, k, 2)))
            put_str(p, " : chaque copie la redéclarerait ; déclare-la avant le defer)")
            var why: slice<u8> = text_of(p, since(p, m))
            defer_error(p, ln, why)
        }
        if (kd == N_DEFER) {
            defer_error(p, ln, "un autre defer")
        }
        if (kd == N_IF) {
            defer_check(p, get(p, k, 5), loops)
            defer_check(p, get(p, k, 6), loops)
        } else if (kd == N_WHILE || kd == N_LOOP) {
            defer_check(p, get(p, k, 5), loops + 1)
        } else if (kd == N_FOR || kd == N_FOREACH) {
            defer_check(p, get(p, k, 6), loops + 1)
        } else if (kd == N_CFOR) {
            defer_check(p, get(p, k, 6), loops)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                defer_check(p, get(p, am, 5), loops)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// 1 : un defer dans ces instructions ; 2 : un goto ou un label ; first : le premier defer (ordre du programme)
fn defer_scan(p: ptr<P>, head: u64, first: ptr<u64>) -> u64 {
    var found: u64 = 0
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_DEFER) {
            found = found | 1
            if (first[0] == NIL) {
                first[0] = k
            }
        }
        if (kd == N_GOTO || kd == N_LABEL) {
            found = found | 2
        }
        if (kd == N_IF) {
            found = found | defer_scan(p, get(p, k, 5), first)
            found = found | defer_scan(p, get(p, k, 6), first)
        } else if (kd == N_WHILE || kd == N_LOOP) {
            found = found | defer_scan(p, get(p, k, 5), first)
        } else if (kd == N_FOR || kd == N_FOREACH || kd == N_CFOR) {
            found = found | defer_scan(p, get(p, k, 6), first)
        } else if (kd == N_SCOPE || kd == N_DEFER) {
            found = found | defer_scan(p, get(p, k, 4), first)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                found = found | defer_scan(p, get(p, am, 5), first)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return found
}

fn in_names(p: ptr<P>, chain: u64, t: u64) -> bool {
    var k: u64 = chain
    while (k != NIL) {
        if (same_text(p, get(p, k, 2), t)) {
            return 1
        }
        k = get(p, k, 4)
    }
    return 0
}

// a avant b, octet par octet (sorted de Python sur des textes UTF-8)
// le texte b dans le texte a
fn text_has(p: ptr<P>, a: u64, b: u64) -> bool {
    var x: slice<u8> = text_of(p, a)
    var y: slice<u8> = text_of(p, b)
    if (y.len > x.len) {
        return 0
    }
    for (var i: u64 = 0; i + y.len <= x.len; i += 1) {
        var same: u64 = 1
        for (var j: u64 = 0; j < y.len && same == 1; j += 1) {
            if (x[i + j] != y[j]) {
                same = 0
            }
        }
        if (same == 1) {
            return 1
        }
    }
    return 0
}

fn text_before(p: ptr<P>, a: u64, b: u64) -> bool {
    var x: slice<u8> = text_of(p, a)
    var y: slice<u8> = text_of(p, b)
    var j: u64 = 0
    while (j < x.len && j < y.len) {
        if (x[j] != y[j]) {
            return x[j] < y[j]
        }
        j += 1
    }
    return x.len < y.len
}

// le nom t déclaré ici : noté pour chaque defer actif qui le lit sans l'avoir vu déclaré avant lui
// (une entrée : N_PAIR a defer, b les noms vus avant, c suivante, d les noms trouvés, triés)
fn later_one(p: ptr<P>, t: u64, active: u64) {
    var a: u64 = active
    while (a != NIL) {
        if (!in_names(p, get(p, a, 3), t) && !in_names(p, get(p, a, 5), t)) {
            if (dreads(p, get(p, get(p, a, 2), 4), t, 1)) {
                var prev: u64 = NIL
                var at: u64 = get(p, a, 5)
                while (at != NIL && text_before(p, get(p, at, 2), t)) {
                    prev = at
                    at = get(p, at, 4)
                }
                var cell: u64 = node(p, N_PAIR, 0, t, 0, at, 0, 0)
                if (prev == NIL) {
                    set(p, a, 5, cell)
                } else {
                    set(p, prev, 4, cell)
                }
            }
        }
        a = get(p, a, 4)
    }
}

// defer.check_later_names, dans l'ordre du programme : seen, les noms déclarés jusque-là ; active,
// les defers vus, le dernier en tête
fn defer_later(p: ptr<P>, head: u64, seen: ptr<u64>, active: ptr<u64>) {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_DEFER) {
            active[0] = node(p, N_PAIR, 0, k, seen[0], active[0], NIL, 0)
        }
        var decl: u64 = NIL
        if (kd == N_VARDECL) {
            decl = k
        }
        if (kd == N_FOR && get(p, k, 2) != NIL && get(p, get(p, k, 2), 0) == N_VARDECL) {
            decl = get(p, k, 2)
        }
        if (decl != NIL) {
            later_one(p, get(p, decl, 2), active[0])
            seen[0] = node(p, N_PAIR, 0, get(p, decl, 2), 0, seen[0], 0, 0)
        }
        if (kd == N_IF) {
            defer_later(p, get(p, k, 5), seen, active)
            defer_later(p, get(p, k, 6), seen, active)
        } else if (kd == N_WHILE || kd == N_LOOP) {
            defer_later(p, get(p, k, 5), seen, active)
        } else if (kd == N_FOR || kd == N_FOREACH || kd == N_CFOR) {
            defer_later(p, get(p, k, 6), seen, active)
        } else if (kd == N_SCOPE) {
            defer_later(p, get(p, k, 4), seen, active)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                defer_later(p, get(p, am, 5), seen, active)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// le premier defer (ordre du programme) qui lit des noms déclarés après lui : l'erreur, noms triés
fn later_report(p: ptr<P>, active: u64) {
    if (active == NIL) {
        return
    }
    later_report(p, get(p, active, 4))         // les plus anciens d'abord
    var names: u64 = get(p, active, 5)
    if (names == NIL) {
        return
    }
    var m: u64 = mark(p)
    var nm: u64 = names
    while (nm != NIL) {
        put_str(p, text_of(p, get(p, nm, 2)))
        nm = get(p, nm, 4)
        if (nm != NIL) {
            put_str(p, ", ")
        }
    }
    put_str(p, " est déclaré après le defer (il serait lu avant sa valeur)")
    var why: slice<u8> = text_of(p, since(p, m))
    defer_error(p, get(p, get(p, active, 2), 1), why)
}

// les corps des defers des blocs de profondeur >= stop, le plus intérieur d'abord, le dernier écrit
// d'abord (defer._unwind) ; un bloc : N_PAIR a ses defers (N_PAIR a defer, c suivant), b sa profondeur, c l'extérieur
fn defer_unwind(p: ptr<P>, scopes: u64, stop: u64) -> u64 {
    var out: u64 = NIL
    var sc: u64 = scopes
    while (sc != NIL) {
        if (get(p, sc, 3) < stop) {
            return out
        }
        var de: u64 = get(p, sc, 2)
        while (de != NIL) {
            out = append(p, out, dcopy_list(p, get(p, get(p, de, 2), 4)))
            de = get(p, de, 4)
        }
        sc = get(p, sc, 4)
    }
    return out
}

// defer._unchanged : des noms et des nombres, aucun écrit par les defers
fn defer_same(p: ptr<P>, e: u64, exits: u64) -> bool {
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM) {
        return 1
    }
    if (kd == N_NAME) {
        return !dwrites(p, exits, get(p, e, 2), 1)
    }
    if (kd == N_BINOP) {
        if (!defer_same(p, get(p, e, 4), exits)) {
            return 0
        }
        return defer_same(p, get(p, e, 5), exits)
    }
    return 0
}

// return tail f(x) : le mode tail (pas inline ni noinline, au même champ)
fn tail_call(p: ptr<P>, e: u64) -> bool {
    if (get(p, e, 0) != N_FNCALL || get(p, e, 3) == 0) {
        return 0
    }
    var mt: slice<u8> = text_of(p, get(p, e, 3))
    return word_is(mt, "tail")
}

fn defer_ret(p: ptr<P>, fnode: u64, st: u64, scopes: u64) -> u64 {
    var exits: u64 = defer_unwind(p, scopes, 0)
    if (exits == NIL) {
        return st
    }
    var v: u64 = get(p, st, 4)
    if (v != NIL && tail_call(p, v)) {
        refuse_line(p, get(p, st, 1), "return tail sous un defer : le defer devrait passer après l'appel, qui ne revient pas")
    }
    if (v == NIL) {
        return append(p, exits, st)
    }
    if (defer_same(p, v, exits)) {
        return append(p, exits, st)
    }
    var kind: u64 = get(p, fnode, 3)
    if (kind == NONE) {
        refuse_line(p, get(p, st, 1), "return de une valeur sans type de résultat déclaré sous un defer : pas encore")
    }
    var kt: slice<u8> = text_of(p, kind)
    if (kt.len > 0 && kt[0] == '(') {
        refuse_line(p, get(p, st, 1), "return de plusieurs valeurs sous un defer : pas encore")
    }
    var line: u64 = get(p, st, 1)
    var m: u64 = mark(p)
    put_str(p, "defer.r")
    put_number(p, line)
    var nm: u64 = since(p, m)
    var decl: u64 = node(p, N_VARDECL, line, nm, kind, v, 0, 0)
    set(p, st, 4, node(p, N_NAME, 0, nm, 0, 0, 0, 0))
    return append(p, append(p, decl, exits), st)
}

fn defer_leaves(p: ptr<P>, st: u64) -> bool {
    var kd: u64 = get(p, st, 0)
    if (kd == N_RETURN || kd == N_BREAK || kd == N_CONTINUE) {
        return 1
    }
    if (instr_is(p, st, "ret") || instr_is(p, st, "jmp")) {
        return 1
    }
    return 0
}

fn defer_stmt(p: ptr<P>, fnode: u64, st: u64, scopes: u64, loop: u64) -> u64 {
    var kd: u64 = get(p, st, 0)
    var inside: u64 = get(p, scopes, 3) + 1    // la profondeur du premier bloc d'une boucle ici
    if (kd == N_RETURN) {
        return defer_ret(p, fnode, st, scopes)
    }
    if (instr_is(p, st, "ret")) {             // ret écrit : les defers de tous les blocs avant
        return append(p, defer_unwind(p, scopes, 0), st)
    }
    if (kd == N_BREAK || kd == N_CONTINUE) {
        return append(p, defer_unwind(p, scopes, loop), st)
    }
    if (kd == N_IF) {
        set(p, st, 5, defer_block(p, fnode, get(p, st, 5), scopes, loop))
        set(p, st, 6, defer_block(p, fnode, get(p, st, 6), scopes, loop))
    } else if (kd == N_WHILE || kd == N_LOOP) {
        set(p, st, 5, defer_block(p, fnode, get(p, st, 5), scopes, inside))
    } else if (kd == N_FOR || kd == N_FOREACH) {
        set(p, st, 6, defer_block(p, fnode, get(p, st, 6), scopes, inside))
    } else if (kd == N_CFOR) {
        set(p, st, 6, defer_block(p, fnode, get(p, st, 6), scopes, loop))
    } else if (kd == N_MATCH) {
        var am: u64 = get(p, st, 5)
        while (am != NIL) {
            set(p, am, 5, defer_block(p, fnode, get(p, am, 5), scopes, loop))
            am = get(p, am, 7)
        }
    }
    return st
}

// defer._Function.block : loop, la profondeur du premier bloc dans la boucle la plus intérieure
fn defer_block(p: ptr<P>, fnode: u64, head: u64, outer: u64, loop: u64) -> u64 {
    var depth: u64 = 0
    if (outer != NIL) {
        depth = get(p, outer, 3) + 1
    }
    var mine: u64 = node(p, N_PAIR, 0, NIL, depth, outer, 0, 0)
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var next: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        if (get(p, k, 0) == N_DEFER) {
            defer_check(p, get(p, k, 4), 0)
            set(p, mine, 2, node(p, N_PAIR, 0, k, 0, get(p, mine, 2), 0, 0))
        } else {
            out = append(p, out, defer_stmt(p, fnode, k, mine, loop))
        }
        k = next
    }
    if (get(p, mine, 2) != NIL) {
        var ends: u64 = 0
        if (out != NIL) {
            if (defer_leaves(p, last_of(p, out))) {
                ends = 1
            }
        }
        if (ends == 0) {
            out = append(p, out, defer_unwind(p, mine, depth))
        }
    }
    return out
}

// --- les bool (0 ou 1, un octet) : les formes où Python fait comme pour un u8 --------------------
//
// une constante 0 ou 1, un bool, l'appel d'une fonction qui rend un bool ; lus par if (b), b == 0,
// b != 1, passés à un paramètre bool, rendus ; b = x < y (setcc, cset, puis bool_flags). Le reste
// est refusé (un calcul sur un bool : les règles de exprs.py).

fn bl_kind(p: ptr<P>, k: u64) -> bool {
    if (k == NONE || k == NIL) {
        return 0
    }
    var s: slice<u8> = text_of(p, k)
    return word_is(s, "bool")
}

// un type qui contient bool sans l'être (ptr<bool>, [bool; 4], ?bool)
fn bl_inside(p: ptr<P>, k: u64) -> bool {
    if (k == NONE || k == NIL || bl_kind(p, k)) {
        return 0
    }
    var s: slice<u8> = text_of(p, k)
    for (var j: u64 = 0; j + 4 <= s.len; j += 1) {
        if (s[j] == 'b' && s[j + 1] == 'o' && s[j + 2] == 'o' && s[j + 3] == 'l') {
            return 1
        }
    }
    return 0
}

// la fonction (ou l'extern) de ce nom, NIL sinon
fn bl_fn(p: ptr<P>, l: ptr<L>, name: u64) -> u64 {
    var fs: slice<u64> = vec_slice(u64, &l[0].fns)       // tous les modules : p n'a que le dernier lu
    for (var j: u64 = 0; j < fs.len; j += 1) {
        if (same_text(p, get(p, fs[j], 2), name)) {
            return fs[j]
        }
    }
    for (var i: u64 = 0; i < l[0].exs.len; i += 1) {
        var e: u64 = vget(&l[0].exs, i)
        if (same_text(p, get(p, e, 2), name)) {
            return e
        }
    }
    return NIL
}

fn bl_name(p: ptr<P>, names: u64, e: u64) -> bool {
    if (e == NIL || get(p, e, 0) != N_NAME) {
        return 0
    }
    return in_names(p, names, get(p, e, 2))
}

fn bl_unit(p: ptr<P>, e: u64) -> bool {
    return e != NIL && get(p, e, 0) == N_IMM && get(p, e, 3) == 0 && get(p, e, 2) <= 1
}

// e : une valeur bool permise (0, 1, un bool, l'appel d'une fonction bool aux arguments permis)
fn bl_value(p: ptr<P>, l: ptr<L>, names: u64, e: u64) -> bool {
    if (bl_unit(p, e) || bl_name(p, names, e)) {
        return 1
    }
    if (e != NIL && get(p, e, 0) == N_BINOP && (op_is(p, e, "&") || op_is(p, e, "|") || op_is(p, e, "^"))) {
        var x: u64 = get(p, e, 4)              // lo & hi : deux bool, le résultat 0 ou 1 (canonical)
        var y: u64 = get(p, e, 5)
        if ((bl_unit(p, x) || bl_name(p, names, x)) && (bl_unit(p, y) || bl_name(p, names, y))) {
            return 1
        }
    }
    if (e != NIL && get(p, e, 0) == N_CONVERT && bl_kind(p, get(p, e, 2))) {
        bl_none(p, l, names, get(p, e, 4))     // bool(x & 1) : x & 1 tel quel (normalize ne touche pas un bool)
        return 1
    }
    if (e != NIL && get(p, e, 0) == N_FNCALL) {
        var g: u64 = bl_fn(p, l, get(p, e, 2))
        if (g != NIL && bl_kind(p, get(p, g, 3))) {
            bl_args(p, l, names, e)
            return 1
        }
    }
    return 0
}

// ok = cas(c[i], attendu, neuf) : lock cmpxchg + sete, casal + cmp + cset ; ses arguments sans bool
fn bl_cas(p: ptr<P>, l: ptr<L>, names: u64, e: u64) -> bool {
    if (e == NIL || get(p, e, 0) != N_ATOMIC) {
        return 0
    }
    var fname: slice<u8> = text_of(p, get(p, e, 2))
    if (!word_is(fname, "cas")) {
        return 0
    }
    var a: u64 = get(p, e, 4)
    while (a != NIL) {
        bl_none(p, l, names, a)
        a = get(p, a, 7)
    }
    return 1
}

// l'appel d'une fonction qui rend un bool
fn bl_call(p: ptr<P>, l: ptr<L>, e: u64) -> bool {
    if (e == NIL || get(p, e, 0) != N_FNCALL) {
        return 0
    }
    var g: u64 = bl_fn(p, l, get(p, e, 2))
    return g != NIL && bl_kind(p, get(p, g, 3))
}

// b = x < y : une comparaison d'entiers sans bool (setcc, cset ; boolflags.py après)
fn bl_compare(p: ptr<P>, l: ptr<L>, names: u64, e: u64) -> bool {
    if (e == NIL || get(p, e, 0) != N_BINOP || !is_cmp(p, e)) {
        return 0
    }
    bl_none(p, l, names, get(p, e, 4))
    bl_none(p, l, names, get(p, e, 5))
    return 1
}

fn is_cmp(p: ptr<P>, e: u64) -> bool {
    var op: slice<u8> = text_of(p, get(p, e, 2))
    return is_cmp_text(op)
}

fn is_cmp_text(op: slice<u8>) -> bool {
    return word_is(op, "<") || word_is(op, "<=") || word_is(op, ">") || word_is(op, ">=") || word_is(op, "==") || word_is(op, "!=")
}

// les arguments d'un appel : bool pour un paramètre bool, sans bool ailleurs
fn bl_args(p: ptr<P>, l: ptr<L>, names: u64, call: u64) {
    var g: u64 = bl_fn(p, l, get(p, call, 2))
    var prm: u64 = NIL
    if (g != NIL) {
        prm = get(p, g, 4)
    }
    var a: u64 = get(p, call, 4)
    while (a != NIL) {
        if (prm != NIL && bl_kind(p, get(p, prm, 3))) {
            if (!bl_value(p, l, names, a)) {
                unsupported("un paramètre bool qui reçoit autre chose qu'un bool")
            }
        } else {
            bl_none(p, l, names, a)
        }
        if (prm != NIL) {
            prm = get(p, prm, 7)
        }
        a = get(p, a, 7)
    }
}

// aucun bool dans e (sauf dans les arguments bool d'un appel)
fn bl_none(p: ptr<P>, l: ptr<L>, names: u64, e: u64) {
    if (e == NIL || e == NONE) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        if (in_names(p, names, get(p, e, 2))) {
            unsupported("un bool dans un calcul (exprs.py : ses règles, pas encore)")
        }
        return
    }
    if (kd == N_IMM || kd == N_STR || kd == N_ADDROF || kd == N_FLOAT) {
        return
    }
    if (kd == N_FNCALL) {
        var g: u64 = bl_fn(p, l, get(p, e, 2))
        if (g != NIL && bl_kind(p, get(p, g, 3))) {
            unsupported("le résultat d'une fonction bool hors d'un bool")
        }
        bl_args(p, l, names, e)
        return
    }
    if (kd == N_INDEX || kd == N_RANGE) {
        if (in_names(p, names, get(p, e, 2))) {
            unsupported("un bool indexé")
        }
        bl_none(p, l, names, get(p, e, 4))
        if (kd == N_RANGE) {
            bl_none(p, l, names, get(p, e, 5))
        }
        return
    }
    if (kd == N_BINOP || kd == N_BOOLOP) {
        bl_none(p, l, names, get(p, e, 4))
        bl_none(p, l, names, get(p, e, 5))
        return
    }
    if (kd == N_COND) {
        bl_cond(p, l, names, e)
        return
    }
    if (kd == N_CONVERT && int_bits(p, get(p, e, 2)) != 0 && bl_name(p, names, get(p, e, 4))) {
        return                                 // u64(c), c un bool : son octet, 0 ou 1, étendu
    }
    if (kd == N_CONVERT || kd == N_NOT || kd == N_REF) {
        bl_none(p, l, names, get(p, e, 4))
        return
    }
    if (kd == N_ATOMIC || kd == N_VALUES || kd == N_BUILTIN) {   // popcount(x), ctz(x) : leurs arguments
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            bl_none(p, l, names, a)
            a = get(p, a, 7)
        }
        return
    }
    if (kd == N_CHAINED) {                     // p[i].next[j] : l'intérieur et l'indice
        bl_none(p, l, names, get(p, e, 4))
        bl_none(p, l, names, get(p, e, 5))
        return
    }
    unsupported("une expression d'une autre forme dans une fonction qui a des bool")
}

// une condition : b (b != 0), b == 0, b != 1... ; sans bool ailleurs
fn bl_cond(p: ptr<P>, l: ptr<L>, names: u64, c: u64) {
    var kd: u64 = get(p, c, 0)
    if (kd == N_NOT) {
        bl_cond(p, l, names, get(p, c, 4))
        return
    }
    if (kd == N_BOOLOP) {
        bl_cond(p, l, names, get(p, c, 4))
        bl_cond(p, l, names, get(p, c, 5))
        return
    }
    if (kd != N_COND) {
        bl_none(p, l, names, c)
        return
    }
    var lhs: u64 = get(p, c, 4)
    var rhs: u64 = get(p, c, 5)
    if (bl_call(p, l, lhs) || bl_call(p, l, rhs)) {    // if (f(x)) : var __c: bool = f(x) (conditions)
        var cop: slice<u8> = text_of(p, get(p, c, 2))
        var cother: u64 = rhs
        var call: u64 = lhs
        if (bl_call(p, l, rhs)) {
            cother = lhs
            call = rhs
        }
        if (!(word_is(cop, "==") || word_is(cop, "!=")) || !bl_unit(p, cother)) {
            unsupported("le résultat d'une fonction bool comparé à autre chose que 0 ou 1")
        }
        bl_args(p, l, names, call)
        return
    }
    if (bl_name(p, names, lhs) || bl_name(p, names, rhs)) {
        var op: slice<u8> = text_of(p, get(p, c, 2))
        var other: u64 = rhs
        if (bl_name(p, names, rhs)) {
            other = lhs
        }
        if (!(word_is(op, "==") || word_is(op, "!=")) || !bl_unit(p, other)) {
            unsupported("un bool comparé à autre chose que 0 ou 1")
        }
        return
    }
    bl_none(p, l, names, lhs)
    bl_none(p, l, names, rhs)
}

fn bl_block(p: ptr<P>, l: ptr<L>, names: u64, ret: u64, head: u64) {
    var k: u64 = head
    while (k != NIL) {
        bl_stmt(p, l, names, ret, k)
        k = get(p, k, 7)
    }
}

fn bl_stmt(p: ptr<P>, l: ptr<L>, names: u64, ret: u64, st: u64) {
    var kd: u64 = get(p, st, 0)
    if (kd == N_VARDECL) {
        if (bl_inside(p, get(p, st, 3))) {
            unsupported("un type qui contient un bool (ptr<bool>, [bool; n])")
        }
        if (bl_kind(p, get(p, st, 3))) {
            if (get(p, st, 4) != NIL && !bl_value(p, l, names, get(p, st, 4)) && !bl_compare(p, l, names, get(p, st, 4))) {
                unsupported("un bool écrit d'autre chose que 0, 1, un bool ou un appel (setcc : pas encore)")
            }
        } else {
            bl_none(p, l, names, get(p, st, 4))
        }
        return
    }
    if (kd == N_ASSIGN) {
        var target: u64 = get(p, st, 4)
        if (bl_name(p, names, target)) {
            var op: slice<u8> = text_of(p, get(p, st, 2))
            if (op.len == 0 && bl_cas(p, l, names, get(p, st, 5))) {
                return
            }
            if (op.len != 0 || (!bl_value(p, l, names, get(p, st, 5)) && !bl_compare(p, l, names, get(p, st, 5)))) {
                unsupported("un bool écrit d'autre chose que 0, 1, un bool ou un appel (setcc : pas encore)")
            }
            return
        }
        bl_none(p, l, names, target)
        bl_none(p, l, names, get(p, st, 5))
        return
    }
    if (kd == N_RETURN) {
        if (bl_kind(p, ret)) {
            if (l[0].bclosure == 1 && get(p, st, 4) != NIL && bl_compare(p, l, names, get(p, st, 4))) {
                return                         // |x, y| x < y : recopiée dans une affectation (setcc)
            }
            if (get(p, st, 4) == NIL || !bl_value(p, l, names, get(p, st, 4))) {
                unsupported("un bool rendu d'autre chose que 0, 1, un bool ou un appel")
            }
            return
        }
        bl_none(p, l, names, get(p, st, 4))
        return
    }
    if (kd == N_CALLSTMT) {
        var call: u64 = get(p, st, 4)
        if (call != NIL && get(p, call, 0) == N_FNCALL) {
            bl_args(p, l, names, call)
        } else {
            bl_none(p, l, names, call)
        }
        return
    }
    if (kd == N_IF) {
        bl_cond(p, l, names, get(p, st, 4))
        bl_block(p, l, names, ret, get(p, st, 5))
        bl_block(p, l, names, ret, get(p, st, 6))
        return
    }
    if (kd == N_WHILE || kd == N_LOOP) {
        bl_cond(p, l, names, get(p, st, 4))
        bl_block(p, l, names, ret, get(p, st, 5))
        return
    }
    if (kd == N_FOR) {
        bl_block(p, l, names, ret, get(p, st, 2))
        bl_cond(p, l, names, get(p, st, 4))
        bl_block(p, l, names, ret, get(p, st, 5))
        bl_block(p, l, names, ret, get(p, st, 6))
        return
    }
    if (kd == N_SCOPE) {
        bl_block(p, l, names, ret, get(p, st, 4))
        return
    }
    if (kd == N_BREAK || kd == N_CONTINUE || kd == N_MODE || kd == N_OPTMODE) {
        return
    }
    unsupported("une instruction d'une autre forme dans une fonction qui a des bool")
}

// les bool de la fonction (variables, dans tous ses blocs) ajoutés à names (chaînés par le champ 4,
// comme in_names) ; *any : un type qui contient bool, ou un bloc que bl_stmt ne connaît pas
fn bl_names(p: ptr<P>, head: u64, names: u64, any: ptr<u64>) -> u64 {
    var out: u64 = names
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            if (bl_inside(p, get(p, k, 3))) {
                any[0] = 1
            }
            if (bl_kind(p, get(p, k, 3))) {
                out = node(p, N_PAIR, 0, get(p, k, 2), 0, out, 0, 0)
            }
        } else if (kd == N_IF) {
            out = bl_names(p, get(p, k, 5), out, any)
            out = bl_names(p, get(p, k, 6), out, any)
        } else if (kd == N_WHILE || kd == N_LOOP) {
            out = bl_names(p, get(p, k, 5), out, any)
        } else if (kd == N_SCOPE) {
            out = bl_names(p, get(p, k, 4), out, any)
        } else if (kd == N_FOR) {
            out = bl_names(p, get(p, k, 2), out, any)
            out = bl_names(p, get(p, k, 6), out, any)
        }
        k = get(p, k, 7)
    }
    return out
}

// sur l.fns, l.gls, l.sts : après gather_module, p ne tient que le dernier module lu (un import relit p)
fn bool_all(p: ptr<P>, l: ptr<L>, km: u64) {
    // les fonctions qu'on n'atteint pas (modules.reached) ne sont pas abaissées : leurs bool non plus ;
    // un scope ou un spawn appellera std.thread plus tard (threads.rewrite) : alors toutes
    var seen: [u64; 1024]
    var all: Vec<u64>
    vec_init(u64, &all)
    reach_marks(p, l, km, &seen[0], &all)
    var f0: u64 = l[0].f0[km]
    var f1: u64 = l[0].f1[km]
    var fs0: slice<u64> = vec_slice(u64, &l[0].fns)
    for (var j: u64 = 0; j < fs0.len; j += 1) {
        if (th_has(p, get(p, fs0[j], 5), N_SCOPE) || th_has(p, get(p, fs0[j], 5), N_SPAWN)) {
            f1 = f0
        }
    }
    var gs: slice<u64> = vec_slice(u64, &l[0].gls)
    for (var g: u64 = 0; g < gs.len; g += 1) {
        if (bl_kind(p, get(p, gs[g], 3)) || bl_inside(p, get(p, gs[g], 3))) {
            unsupported("une globale bool")
        }
    }
    var ss: slice<u64> = vec_slice(u64, &l[0].sts)
    for (var s: u64 = 0; s < ss.len; s += 1) {
        var fd: u64 = get(p, ss[s], 4)
        while (fd != NIL) {
            if (bl_kind(p, get(p, fd, 3)) || bl_inside(p, get(p, fd, 3))) {
                unsupported("un champ bool")
            }
            fd = get(p, fd, 7)
        }
    }
    var fs: slice<u64> = vec_slice(u64, &l[0].fns)
    for (var j: u64 = 0; j < fs.len; j += 1) {
        var f: u64 = fs[j]
        if (j >= f0 && j < f1 && seen[j - f0] == 0) {
            continue
        }
        var any: u64 = 0
        l[0].bclosure = 0
        if ((il_flags(p, f) & F_CLOSURE) != 0) {
            l[0].bclosure = 1
        }
        if (bl_kind(p, get(p, f, 3))) {
            any = 1
        }
        if (bl_inside(p, get(p, f, 3))) {
            unsupported("un type qui contient un bool (ptr<bool>, [bool; n])")
        }
        var names: u64 = NIL
        var prm: u64 = get(p, f, 4)
        while (prm != NIL) {
            if (bl_inside(p, get(p, prm, 3))) {
                unsupported("un type qui contient un bool (ptr<bool>, [bool; n])")
            }
            if (bl_kind(p, get(p, prm, 3))) {
                names = node(p, N_PAIR, 0, get(p, prm, 2), 0, names, 0, 0)
            }
            prm = get(p, prm, 7)
        }
        names = bl_names(p, get(p, f, 5), names, &any)
        if (any == 1 || names != NIL) {
            bl_block(p, l, names, get(p, f, 3), get(p, f, 5))
        }
    }
}

// --- comptime.decide : comptime if (c) { } décidé par les const, sa branche seule reste ----------

// les noms de const de e remplacés par leur nombre, cherchés dans tous les modules (l.gls : p ne
// tient que le dernier lu)
fn ct_subst(p: ptr<P>, l: ptr<L>, e: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var gs: slice<u64> = vec_slice(u64, &l[0].gls)
        for (var j: u64 = 0; j < gs.len; j += 1) {
            if (same_text(p, get(p, gs[j], 2), get(p, e, 2)) && const_value(p, gs[j]) != NIL) {
                var cv: u64 = const_value(p, gs[j])
                return imm_node(p, get(p, cv, 2), get(p, cv, 3))
            }
        }
        return e
    }
    if (kd == N_BINOP) {
        return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), ct_subst(p, l, get(p, e, 4)), ct_subst(p, l, get(p, e, 5)), get(p, e, 6))
    }
    return e
}

// un côté d'une condition comptime : son nombre (valeur, négatif) ; sinon refusé (un type aussi)
fn ct_number(p: ptr<P>, l: ptr<L>, e: u64, neg: ptr<u64>) -> u64 {
    var sub: u64 = ct_subst(p, l, e)
    p[0].sized += 1                            // comptime if (size_of(T) == 8) : un nombre (comptime.holds)
    var v: u64 = fold_consts(p, sub)
    p[0].sized -= 1
    if (get(p, v, 0) != N_IMM) {
        unsupported("comptime if : une condition que les const ne décident pas")
    }
    neg[0] = get(p, v, 3)
    return get(p, v, 2)
}

// a < b sur des nombres signés ou non (comptime : des entiers Python)
fn ct_less(a: u64, an: u64, b: u64, bn: u64) -> bool {
    if (an != bn) {
        return an == 1
    }
    if (an == 1) {
        return i64(a) < i64(b)
    }
    return a < b
}

fn ct_holds(p: ptr<P>, l: ptr<L>, c: u64) -> bool {
    var kd: u64 = get(p, c, 0)
    if (kd == N_NOT) {
        return !ct_holds(p, l, get(p, c, 4))
    }
    if (kd == N_BOOLOP) {
        var op: slice<u8> = text_of(p, get(p, c, 2))
        var left: bool = ct_holds(p, l, get(p, c, 4))
        if (word_is(op, "&&")) {
            if (!left) {
                return 0
            }
            return ct_holds(p, l, get(p, c, 5))
        }
        if (left) {
            return 1
        }
        return ct_holds(p, l, get(p, c, 5))
    }
    if (kd != N_COND) {
        unsupported("comptime if : une condition d'une autre forme")
    }
    var lhs: u64 = get(p, c, 4)
    var rhs: u64 = get(p, c, 5)
    var an: u64 = 0
    var bn: u64 = 0
    var a: u64 = ct_number(p, l, lhs, &an)
    var b: u64 = ct_number(p, l, rhs, &bn)
    var op: slice<u8> = text_of(p, get(p, c, 2))
    var eq: bool = 0
    if (a == b && an == bn) {
        eq = 1
    }
    if (word_is(op, "==")) {
        return eq
    }
    if (word_is(op, "!=")) {
        return !eq
    }
    if (word_is(op, "<")) {
        return ct_less(a, an, b, bn)
    }
    if (word_is(op, ">")) {
        return ct_less(b, bn, a, an)
    }
    if (word_is(op, "<=")) {
        return !ct_less(b, bn, a, an)
    }
    return !ct_less(a, an, b, bn)
}

// une instruction qui finit la branche : ce qui suit n'est pas compilé (comptime._leaves)
fn ct_leaves(p: ptr<P>, st: u64) -> bool {
    var kd: u64 = get(p, st, 0)
    return kd == N_RETURN || kd == N_BREAK || kd == N_CONTINUE
}

fn ct_block(p: ptr<P>, l: ptr<L>, head: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var next: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        var kd: u64 = get(p, k, 0)
        if (kd == N_IF && get(p, k, 3) == 2) {
            var branch: u64 = get(p, k, 6)
            if (ct_holds(p, l, get(p, k, 4))) {
                branch = get(p, k, 5)
            }
            branch = ct_block(p, l, branch)
            var b: u64 = branch
            var last: u64 = NIL
            while (b != NIL) {
                if (get(p, b, 0) == N_CLET || get(p, b, 0) == N_DEFER) {
                    unsupported("comptime if : un comptime local ou un defer dans la branche")
                }
                last = b
                b = get(p, b, 7)
            }
            out = append(p, out, branch)
            if (last != NIL && ct_leaves(p, last)) {
                var r: u64 = next
                while (r != NIL) {
                    if (get(p, r, 0) == N_MODE || get(p, r, 0) == N_OPTMODE) {
                        unsupported("comptime if : une branche qui sort avant la fin d'un mode")
                    }
                    r = get(p, r, 7)
                }
                return out
            }
            k = next
            continue
        }
        if (kd == N_IF) {
            set(p, k, 5, ct_block(p, l, get(p, k, 5)))
            set(p, k, 6, ct_block(p, l, get(p, k, 6)))
        } else if (kd == N_WHILE || kd == N_LOOP) {
            set(p, k, 5, ct_block(p, l, get(p, k, 5)))
        } else if (kd == N_FOR || kd == N_FOREACH || kd == N_CFOR) {
            set(p, k, 6, ct_block(p, l, get(p, k, 6)))
        } else if (kd == N_SCOPE || kd == N_DEFER) {
            set(p, k, 4, ct_block(p, l, get(p, k, 4)))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                set(p, am, 5, ct_block(p, l, get(p, am, 5)))
                am = get(p, am, 7)
            }
        }
        out = append(p, out, k)
        k = next
    }
    return out
}

fn ct_scan(p: ptr<P>, head: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_IF && (get(p, k, 3) == 2 || ct_scan(p, get(p, k, 5)) || ct_scan(p, get(p, k, 6)))) {
            return 1
        }
        if ((kd == N_WHILE || kd == N_LOOP) && ct_scan(p, get(p, k, 5))) {
            return 1
        }
        if ((kd == N_FOR || kd == N_FOREACH || kd == N_CFOR) && ct_scan(p, get(p, k, 6))) {
            return 1
        }
        if ((kd == N_SCOPE || kd == N_DEFER) && ct_scan(p, get(p, k, 4))) {
            return 1
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (ct_scan(p, get(p, am, 5))) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return 0
}

// une fonction à paramètre comptime (generics : seules ses instances sont abaissées) ; noalias : 2
fn generic_fn(p: ptr<P>, f: u64) -> bool {
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        if (get(p, prm, 4) == 1) {
            return 1
        }
        prm = get(p, prm, 7)
    }
    return 0
}

// comptime.decide : avant toute autre passe (parser.expand_module) ; sur l.fns, tous les modules
fn comptime_all(p: ptr<P>, l: ptr<L>) {
    var fs: slice<u64> = vec_slice(u64, &l[0].fns)
    for (var j: u64 = 0; j < fs.len; j += 1) {
        if (ct_scan(p, get(p, fs[j], 5)) && !generic_fn(p, fs[j])) {   // une générique : à l'instance
            set(p, fs[j], 5, ct_block(p, l, get(p, fs[j], 5)))              // (refusée si atteinte)
        }
    }
}

// --- generics.instantiate : sum(u32, a, n) appelle l'instance sum__u32, le corps de sum où T est u32 ---
//
// Seuls les paramètres `comptime T: type` sont faits ici. Une instance qu'on ne sait pas faire (une
// interface, un nombre, une fonction comptime, une instruction pas encore copiée), ou un appel qu'on
// ne sait pas récrire, marque la fonction qui l'appelle (l.gpoison) : refusée si elle est atteinte.
// Les génériques quittent l.fns ; les instances viennent au bout de la vue du fichier, dans l'ordre
// où Python les crée (les fonctions, les tests, puis chaque instance à son tour).

// les champs fils (child_roles), et ceux des instructions que copy et récriture traversent en plus
fn gen_roles(kd: u64) -> u64 {
    var rr: u64 = child_roles(kd)
    if (rr != NONE) {
        return rr
    }
    if (kd == N_FOREACH || kd == N_CFOR) {
        return (1 << 4) | (1 << 5) | (1 << 14)
    }
    if (kd == N_GOTO || kd == N_MASKED || kd == N_TRY || kd == N_YIELD || kd == N_BIND || kd == N_SPAWN || kd == N_CLET) {
        return 1 << 4
    }
    if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
        return 1 << 12
    }
    if (kd == N_GENFOR) {
        return (1 << 4) | (1 << 13)
    }
    if (kd == N_AWAIT) {
        return (1 << 4) | (1 << 5)
    }
    if (kd == N_RED) {                         // Reduction : lo, hi, puis N_RED2 et son corps
        return (1 << 4) | (1 << 5) | (1 << 6)
    }
    if (kd == N_RED2) {
        return 1 << 3
    }
    if (kd == N_PARALLEL) {                    // ses options : des nombres et des noms ; sa boucle
        return 1 << 5
    }
    if (kd == N_LABEL || kd == N_MODE || kd == N_ADDROF) {
        return 0
    }
    return NONE
}

// les champs à parcourir de tout nœud (map_nodes) : ceux de gen_roles, et le corps d'une closure
fn walk_roles(kd: u64) -> u64 {
    if (kd == N_CLOSURE) {                     // |x| [k] e : ses paramètres et captures sont des noms
        return 1 << 5
    }
    return gen_roles(kd)
}

// la générique nommée r (de la vue du fichier), ou NONE
fn gen_named(p: ptr<P>, l: ptr<L>, r: u64) -> u64 {
    for (var j: u64 = 0; j < l[0].gfns.len; j += 1) {
        var g: u64 = vget(&l[0].gfns, j)
        if (same_text(p, get(p, g, 2), r)) {
            return g
        }
    }
    return NONE
}

// une copie neuve de e (et de la suite de sa liste si chain) ; l.gbad = 1 sur un nœud pas encore copié
fn gen_copy(p: ptr<P>, l: ptr<L>, e: u64, chain: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var rr: u64 = gen_roles(kd)
        var n: u64 = node(p, kd, get(p, k, 1), get(p, k, 2), get(p, k, 3), get(p, k, 4), get(p, k, 5), get(p, k, 6))
        if (rr == NONE) {
            l[0].gbad = 1
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                set(p, n, fd, gen_copy(p, l, get(p, k, fd), 0))
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                set(p, n, fd, gen_copy(p, l, get(p, k, fd), 1))
            }
        }
        out = append(p, out, n)
        if (chain == 0) {
            return out
        }
        k = get(p, k, 7)
    }
    return out
}

// le texte k où chaque mot names[i] (ni précédé de [\w.] ni suivi de \w) devient args[i]
fn gen_kind(p: ptr<P>, names: ptr<u64>, args: ptr<u64>, na: u64, k: u64) -> u64 {
    if (k == NONE || na == 0) {
        return k
    }
    var s: slice<u8> = text_of(p, k)
    var m: u64 = mark(p)
    var i: u64 = 0
    var changed: u64 = 0
    while (i < s.len) {
        var hit: u64 = NONE
        var hlen: u64 = 0
        if (i == 0 || !(word_char(s[i - 1]) || s[i - 1] == '.')) {
            for (var r: u64 = 0; r < na; r += 1) {
                var nm: slice<u8> = text_of(p, names[r])
                var end: u64 = i + nm.len
                if (hit == NONE && end <= s.len && bytes_same(s[i..end], nm) && (end == s.len || !word_char(s[end]))) {
                    hit = r
                    hlen = nm.len
                }
            }
        }
        if (hit != NONE) {
            put_ref(p, args[hit])
            i += hlen
            changed = 1
        } else {
            put_byte(p, s[i])
            i += 1
        }
    }
    var out: u64 = since(p, m)
    if (changed == 0) {
        return k
    }
    return out
}

fn gen_index(p: ptr<P>, names: ptr<u64>, na: u64, r: u64) -> u64 {
    for (var i: u64 = 0; i < na; i += 1) {
        if (same_text(p, names[i], r)) {
            return i
        }
    }
    return NONE
}

// comptime.asked : min_of, max_of, is_signed, is_float d'un type de nombre (T remplacé) : 1 et
// out[0] la valeur, out[1] 1 si elle est négative ; 0 sinon (la question reste)
fn gen_asked(p: ptr<P>, call: u64, names: ptr<u64>, args: ptr<u64>, na: u64, out: ptr<u64>) -> bool {
    var fname: slice<u8> = text_of(p, get(p, call, 2))
    var which: u64 = 0
    if (word_is(fname, "min_of")) {
        which = 1
    } else if (word_is(fname, "max_of")) {
        which = 2
    } else if (word_is(fname, "is_signed")) {
        which = 3
    } else if (word_is(fname, "is_float")) {
        which = 4
    }
    var a: u64 = get(p, call, 4)
    if (which == 0 || a == NIL || get(p, a, 7) != NIL || get(p, a, 0) != N_NAME) {
        return 0
    }
    var kind: u64 = get(p, a, 2)
    var at: u64 = gen_index(p, names, na, kind)
    if (at != NONE) {
        kind = args[at]
    }
    var ks: slice<u8> = text_of(p, kind)
    var fl: bool = 0
    if (word_is(ks, "f32") || word_is(ks, "f64")) {
        fl = 1
    }
    var bits: u64 = 0
    if (ks.len >= 2 && (ks[0] == 'u' || ks[0] == 'i')) {
        var rest: slice<u8> = ks[1..ks.len]
        if (word_is(rest, "8")) {
            bits = 8
        } else if (word_is(rest, "16")) {
            bits = 16
        } else if (word_is(rest, "32")) {
            bits = 32
        } else if (word_is(rest, "64")) {
            bits = 64
        }
    }
    out[1] = 0
    if (which >= 3) {
        if (bits == 0 && !fl) {
            return 0
        }
        out[0] = 0
        if (fl || (which == 3 && ks[0] == 'i')) {
            out[0] = 1
        }
        return 1
    }
    if (bits == 0) {
        return 0
    }
    var one: u64 = 1
    if (ks[0] == 'i') {
        bits -= 1
    }
    out[0] = 0
    if (which == 2) {
        out[0] = 0xFFFFFFFFFFFFFFFF
        if (bits < 64) {
            out[0] = (one << bits) - 1
        }
    } else if (ks[0] == 'i') {
        out[0] = 0 - (one << bits)
        out[1] = 1
    }
    return 1
}

// le type que la générique d'origine donne au nom x : ses paramètres, puis sa première déclaration
// (generics._decls, hors des closures), ou NONE
fn gen_decl_kind(p: ptr<P>, g: u64, x: u64) -> u64 {
    var pr: u64 = get(p, g, 4)
    while (pr != NIL) {
        if (same_text(p, get(p, pr, 2), x)) {
            return get(p, pr, 3)
        }
        pr = get(p, pr, 7)
    }
    return gen_first_decl(p, get(p, g, 5), x, 1)
}

fn gen_first_decl(p: ptr<P>, e: u64, x: u64, chain: u64) -> u64 {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), x)) {
            return get(p, k, 3)
        }
        var rr: u64 = gen_roles(kd)            // une closure : NONE, pas parcourue
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            var got: u64 = NONE
            if (((rr >> fd) & 1) != 0) {
                got = gen_first_decl(p, get(p, k, fd), x, 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                got = gen_first_decl(p, get(p, k, fd), x, 1)
            }
            if (got != NONE) {
                return got
            }
        }
        if (chain == 0) {
            return NONE
        }
        k = get(p, k, 7)
    }
    return NONE
}

// t sans un ptr< devant ni un > derrière (removeprefix, removesuffix)
fn gen_unptr(p: ptr<P>, t: u64) -> slice<u8> {
    var s: slice<u8> = text_of(p, t)
    if (s.len >= 4 && s[0] == 'p' && s[1] == 't' && s[2] == 'r' && s[3] == '<') {
        s = s[4..s.len]
    }
    if (s.len > 0 && s[s.len - 1] == '>') {
        s = s[0..s.len - 1]
    }
    return s
}

// generics.one_value : la cible d'un @copy tient dans un registre ; d[i] d'un ptr<T>, d[i].key d'un
// ptr<Slot<T, V>>, ou une variable de type T, T donné un scalaire (exprs.TYPES, une enum) ou un ptr
fn gen_one_value(p: ptr<P>, l: ptr<L>, target: u64, names: ptr<u64>, args: ptr<u64>, nt: u64) -> bool {
    var g: u64 = l[0].gorig
    var kd: u64 = get(p, target, 0)
    var base: u64 = NONE
    if (kd == N_INDEX || kd == N_NAME) {
        base = get(p, target, 2)
    }
    if (base == NONE) {
        return 0
    }
    var dk: u64 = gen_decl_kind(p, g, base)
    if (dk == NONE) {
        return 0
    }
    var held: slice<u8> = text_of(p, dk)
    if (kd == N_INDEX) {
        held = gen_unptr(p, dk)
    }
    if (kd == N_INDEX && get(p, target, 3) != NONE) {   // d[i].key : le champ de la struct générique
        var lt: u64 = 0
        while (lt < held.len && held[lt] != '<') {
            lt += 1
        }
        var sname: slice<u8> = held[0..lt]
        var st: u64 = NONE
        var ss: slice<u64> = vec_slice(u64, &l[0].gen)   // les structs génériques de tous les modules
        for (var j: u64 = 0; j < ss.len; j += 1) {
            var sn: slice<u8> = text_of(p, get(p, ss[j], 2))
            if (get(p, ss[j], 5) != NIL && word_is(sn, sname)) {
                st = ss[j]
            }
        }
        if (st == NONE) {
            return 0
        }
        var fk: u64 = NONE                     // le type écrit du champ
        var fl: u64 = get(p, st, 4)
        while (fl != NIL) {
            if (same_text(p, get(p, fl, 2), get(p, target, 3))) {
                fk = get(p, fl, 3)
            }
            fl = get(p, fl, 7)
        }
        if (fk == NONE || lt >= held.len) {
            return 0
        }
        var rest: slice<u8> = held[lt + 1..held.len]   // "K, V>" : les arguments, dans l'ordre
        if (rest.len > 0 && rest[rest.len - 1] == '>') {
            rest = rest[0..rest.len - 1]
        }
        var fks: slice<u8> = text_of(p, fk)
        var tp: u64 = get(p, st, 5)
        var at: u64 = 0
        var found: bool = 0
        while (tp != NIL) {
            var e0: u64 = at
            while (e0 < rest.len && rest[e0] != ',') {
                e0 += 1
            }
            var tps: slice<u8> = text_of(p, get(p, tp, 2))
            if (!found && word_is(fks, tps)) {
                held = rest[at..e0]
                found = 1
            }
            at = e0 + 2                        // ", "
            if (at > rest.len) {
                at = rest.len
            }
            tp = get(p, tp, 7)
        }
        if (!found) {
            return 0
        }
    }
    for (var j: u64 = 0; j < nt; j += 1) {     // given = mapping.get(held)
        var tn: slice<u8> = text_of(p, names[j])
        if (word_is(held, tn)) {
            return gen_scalar(p, l, args[j])
        }
    }
    return 0
}

// exprs.TYPES (entiers, bool, flottants, vecteurs), une enum, ou un ptr<...>
fn gen_scalar(p: ptr<P>, l: ptr<L>, t: u64) -> bool {
    var s: slice<u8> = text_of(p, t)
    if (ptr_elem(p, t) != NONE) {
        return 1
    }
    if (s.len > 3 && s[0] == 'f' && s[1] == 'n' && s[2] == '(') {
        return 0
    }
    if (int_bits(p, t) != 0 || word_is(s, "f32") || word_is(s, "f64")) {
        return 1
    }
    var xs: u64 = 0                            // f32x8, u8x16 : un vecteur
    for (var j: u64 = 1; j < s.len; j += 1) {
        if (s[j] == 'x') {
            xs = j
        }
    }
    if (xs > 1 && xs + 1 < s.len && (s[0] == 'f' || s[0] == 'u' || s[0] == 'i')) {
        var digits: bool = 1
        for (var j: u64 = 1; j < s.len; j += 1) {
            if (j != xs && (s[j] < '0' || s[j] > '9')) {
                digits = 0
            }
        }
        if (digits) {
            return 1
        }
    }
    for (var j: u64 = 0; j < l[0].ens.len; j += 1) {
        if (same_text(p, get(p, vget(&l[0].ens, j), 2), t)) {
            return 1
        }
    }
    return 0
}

// generics._substituted sur la copie e (en place) : les types, T(x), size_of(T) ; l.gbad sur ce
// qu'on ne fait pas encore (T.f(...) d'une interface, @copy)
fn gen_sub(p: ptr<P>, l: ptr<L>, e: u64, names: ptr<u64>, args: ptr<u64>, na: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var nt: u64 = l[0].gtypes
        if (kd == N_VARDECL) {
            set(p, k, 3, gen_kind(p, names, args, nt, get(p, k, 3)))
        } else if (kd == N_CONVERT) {
            set(p, k, 2, gen_kind(p, names, args, nt, get(p, k, 2)))
        } else if (kd == N_CLET) {
            set(p, k, 5, gen_kind(p, names, args, nt, get(p, k, 5)))
        } else if (kd == N_ASSIGN) {
            var aop: slice<u8> = text_of(p, get(p, k, 2))
            if (word_is(aop, "copy") && gen_one_value(p, l, get(p, k, 4), names, args, nt)) {
                set(p, k, 2, word_ref(p, ""))  // @copy d[i] = x, T un scalaire : une affectation simple
            }                                  // sinon une struct entière : la copie reste (x_struct_copy)
        } else if (kd == N_NAME) {
            var at: u64 = gen_index(p, names, na, get(p, k, 2))
            if (at != NONE && at >= nt && l[0].gfcl[at - nt] != NONE) {
                var am: u64 = mark(p)          // _Passed : ses captures g__k chez qui la reçoit
                put_ref(p, names[at])
                put_str(p, "__")
                put_ref(p, l[0].gfpre[at - nt])
                var apre: u64 = since(p, am)
                vec_push_or_exit(u64, &l[0].alnode, &p[0].heap, k)
                vec_push_or_exit(u64, &l[0].alpre, &p[0].heap, apre)
            }
            if (at != NONE) {                  // un type, ou une fonction comptime passée à son tour
                set(p, k, 2, args[at])
            } else if (has_angle(p, get(p, k, 2))) {
                set(p, k, 2, gen_kind(p, names, args, nt, get(p, k, 2)))
            }
        } else if (kd == N_FNCALL) {
            var fname: slice<u8> = text_of(p, get(p, k, 2))
            for (var q: u64 = 0; q < fname.len; q += 1) {
                if (fname[q] == '.') {
                    var head: u64 = text_ref((get(p, k, 2) >> 24), q)
                    var hi: u64 = gen_index(p, names, nt, head)
                    if (hi != NONE) {          // K.hash(k), K = u64 : u64__hash
                        var km3: u64 = mark(p)
                        var tail_of: slice<u8> = fname[q..fname.len]
                        put_ref(p, args[hi])
                        put_str(p, tail_of)
                        var key: u64 = since(p, km3)
                        var meth: u64 = gen_method(p, l, key)
                        if (meth == NONE) {
                            l[0].gbad = 1
                        } else {
                            set(p, k, 2, meth)
                            fname = text_of(p, meth)
                        }
                    }
                }
            }
            var qv: [u64; 2]
            if (gen_asked(p, k, names, args, nt, &qv[0])) {   // max_of(T) : un nombre (comptime.asked)
                set(p, k, 0, N_IMM)
                set(p, k, 2, qv[0])
                set(p, k, 3, qv[1])
                set(p, k, 4, NIL)
                kd = N_IMM
            }
            var at2: u64 = gen_index(p, names, na, get(p, k, 2))
            if (at2 != NONE && at2 >= nt) {    // free(ctx, x), free une fonction comptime : son nom
                var ci: u64 = l[0].gfcl[at2 - nt]
                if (ci != NONE) {              // une closure : inline f(x, f__k), ses captures après
                    var cf: u64 = vget(&l[0].cls, ci)
                    var cp: u64 = get(p, cf, 4)
                    var skip: u64 = count(p, cp) - vget(&l[0].clcaps, ci)
                    var extra: u64 = get(p, k, 4)
                    while (cp != NIL) {
                        if (skip > 0) {
                            skip -= 1
                        } else {
                            var pm: u64 = mark(p)
                            put_ref(p, names[at2])
                            put_str(p, "__")
                            put_ref(p, l[0].gfpre[at2 - nt])
                            put_ref(p, get(p, cp, 2))
                            var pn: u64 = since(p, pm)
                            extra = append(p, extra, node(p, N_NAME, get(p, k, 1), pn, 0, 0, 0, 0))
                        }
                        cp = get(p, cp, 7)
                    }
                    set(p, k, 4, extra)
                    set(p, k, 3, word_ref(p, "inline"))
                    vput(&l[0].clused, ci, 1)
                }
                set(p, k, 2, args[at2])
            } else if (at2 != NONE) {          // T(x) : une conversion
                var a0: u64 = get(p, k, 4)
                if (a0 == NIL || get(p, a0, 7) != NIL) {
                    l[0].gbad = 1
                } else {
                    set(p, k, 0, N_CONVERT)
                    set(p, k, 2, args[at2])
                    kd = N_CONVERT
                }
            }
        }
        var rr: u64 = gen_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                gen_sub(p, l, get(p, k, fd), names, args, na)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                var c: u64 = get(p, k, fd)
                while (c != NIL) {
                    gen_sub(p, l, c, names, args, na)
                    c = get(p, c, 7)
                }
            }
        }
        return
    }
}

// generics._mangled : Take<Upto> -> Take_Upto (les autres mots tels quels)
fn gen_mangle(p: ptr<P>, a: u64) {
    var s: slice<u8> = text_of(p, a)
    if (!has_angle(p, a)) {
        put_ref(p, a)
        return
    }
    var lo: u64 = 0
    var hi: u64 = s.len
    while (lo < hi && (!word_char(s[lo]) || s[lo] == '_')) {
        lo += 1
    }
    while (hi > lo && (!word_char(s[hi - 1]) || s[hi - 1] == '_')) {
        hi -= 1
    }
    var gap: bool = 0
    for (var q: u64 = lo; q < hi; q += 1) {
        if (word_char(s[q])) {
            if (gap) {
                put_byte(p, '_')
            }
            gap = 0
            put_byte(p, s[q])
        } else {
            gap = 1
        }
    }
}

// l'instance de g pour ces types (faite une fois) : son nom ; NONE si on ne sait pas la faire
fn gen_instance(p: ptr<P>, l: ptr<L>, g: u64, args: ptr<u64>, nt: u64, nfn: u64, gmod: u64) -> u64 {
    var na: u64 = nt + nfn
    var m: u64 = mark(p)
    put_ref(p, get(p, g, 2))
    put_str(p, "__")
    for (var j: u64 = 0; j < na; j += 1) {
        if (j > 0) {
            put_byte(p, '_')
        }
        if (j < nt) {
            gen_mangle(p, args[j])
        } else {
            put_ref(p, l[0].gfpart[j - nt])   // closure13, ou le nom de la fonction
        }
    }
    var name: u64 = since(p, m)
    for (var j: u64 = 0; j < l[0].insts.len; j += 1) {
        if (same_text(p, get(p, vget(&l[0].insts, j), 2), name)) {
            return name
        }
    }
    if (l[0].insts.len >= 256) {
        unsupported("plus de 256 instances de fonctions génériques (une erreur pour generics)")
    }
    var names: [u64; 8]                        // les types, puis les fonctions comptime
    var nn: u64 = 0
    var params: u64 = NIL
    l[0].gbad = 0
    l[0].gtypes = nt
    var pr: u64 = get(p, g, 4)
    while (pr != NIL) {
        if (get(p, pr, 4) == 1 && !gen_fn_param(p, get(p, pr, 3))) {
            names[nn] = get(p, pr, 2)
            nn += 1
        }
        pr = get(p, pr, 7)
    }
    pr = get(p, g, 4)
    while (pr != NIL) {
        if (get(p, pr, 4) == 1 && gen_fn_param(p, get(p, pr, 3))) {
            names[nn] = get(p, pr, 2)
            nn += 1
        }
        pr = get(p, pr, 7)
    }
    pr = get(p, g, 4)
    while (pr != NIL) {
        if (get(p, pr, 4) != 1) {
            var kd2: u64 = gen_kind(p, &names[0], args, nt, get(p, pr, 3))
            params = append(p, params, node(p, N_PARAM, get(p, pr, 1), get(p, pr, 2), kd2, get(p, pr, 4), get(p, pr, 5), get(p, pr, 6)))
        }
        pr = get(p, pr, 7)
    }
    for (var j: u64 = 0; j < nfn; j += 1) {    // les captures d'une closure : f__k, après les paramètres
        if (l[0].gfcl[j] != NONE) {
            var cf: u64 = vget(&l[0].cls, l[0].gfcl[j])
            var cp: u64 = get(p, cf, 4)
            var skip: u64 = count(p, cp) - vget(&l[0].clcaps, l[0].gfcl[j])
            while (cp != NIL) {
                if (skip > 0) {
                    skip -= 1
                } else {
                    var pm: u64 = mark(p)
                    put_ref(p, names[nt + j])
                    put_str(p, "__")
                    put_ref(p, l[0].gfpre[j])
                    put_ref(p, get(p, cp, 2))
                    var pn: u64 = since(p, pm)
                    params = append(p, params, node(p, N_PARAM, get(p, g, 1), pn, get(p, cp, 3), 0, 0, 0))
                }
                cp = get(p, cp, 7)
            }
        }
    }
    var body: u64 = gen_copy(p, l, get(p, g, 5), 1)
    l[0].gorig = g
    var c: u64 = body
    while (c != NIL) {
        gen_sub(p, l, c, &names[0], args, nn)
        c = get(p, c, 7)
    }
    var ret: u64 = gen_kind(p, &names[0], args, nt, get(p, g, 3))
    var f: u64 = node(p, N_FUNCTION, get(p, g, 1), name, ret, params, body, get(p, g, 6))
    if (l[0].gbad == 1) {
        set(p, f, 5, NIL)
        gen_poison(p, l, f, 4)
    } else if (ct_scan(p, body)) {
        set(p, f, 5, ct_block(p, l, body))     // generics._chosen : le comptime if que ses types décident
    }
    vec_push_or_exit(u64, &l[0].insts, &p[0].heap, f)
    vec_push_or_exit(u64, &l[0].imods, &p[0].heap, gmod)
    var sm: u64 = mark(p)                      // instance="sum(T = u32)"
    put_ref(p, get(p, g, 2))
    put_byte(p, '(')
    for (var j: u64 = 0; j < nn; j += 1) {
        if (j > 0) {
            put_str(p, ", ")
        }
        put_ref(p, names[j])
        put_str(p, " = ")
        if (j < nt) {
            put_ref(p, args[j])
        } else {
            put_ref(p, l[0].gfshow[j - nt])
        }
    }
    put_byte(p, ')')
    var shown: u64 = since(p, sm)
    vec_push_or_exit(u64, &l[0].ishown, &p[0].heap, shown)
    return name
}

// why : 1 une instruction pas encore parcourue, 2 max/min d'une générique, 3 un appel d'une autre
// forme (une interface, un nombre, une fonction comptime, une slice pour ptr<T>, u64), 4 une instance
// dont le corps a ce qu'on ne copie pas encore
fn gen_poison(p: ptr<P>, l: ptr<L>, f: u64, why: u64) {
    vec_push_or_exit(u64, &l[0].gpoison, &p[0].heap, f)
    vec_push_or_exit(u64, &l[0].gpwhy, &p[0].heap, why)
}

// un appel de générique g : ses types (des noms de types), puis l'instance ; NONE si on ne sait pas
// comptime f: fn(u64, T) -> T : un paramètre fonction
fn gen_fn_param(p: ptr<P>, k: u64) -> bool {
    var t: slice<u8> = text_of(p, k)
    return t.len >= 3 && t[0] == 'f' && t[1] == 'n' && t[2] == '('
}

// le nombre d'arguments de fn(a, b) -> r
fn gen_arity(p: ptr<P>, k: u64) -> u64 {
    var t: slice<u8> = text_of(p, k)
    var n: u64 = 0
    var words: u64 = 0
    var depth: u64 = 0
    for (var i: u64 = 3; i < t.len; i += 1) {
        if (t[i] == '(' || t[i] == '<') {
            depth += 1
        } else if ((t[i] == ')' || t[i] == '>') && depth > 0) {
            depth -= 1
        } else if (t[i] == ')') {
            return n + words
        } else if (t[i] == ',' && depth == 0) {
            n += 1
            words = 0
        } else if (t[i] != ' ') {
            words = 1
        }
    }
    return NONE
}

// une fonction (ni générique) de la vue du fichier, ou un extern : son nœud ; NONE sinon (generics : plain)
fn gen_plain(p: ptr<P>, l: ptr<L>, r: u64) -> u64 {
    for (var j: u64 = l[0].f0[l[0].gkm]; j < l[0].f1[l[0].gkm]; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        if (same_text(p, get(p, f, 2), r) && !generic_fn(p, f)) {
            return f
        }
    }
    for (var j: u64 = 0; j < l[0].exs.len; j += 1) {
        var e: u64 = vget(&l[0].exs, j)
        if (same_text(p, get(p, e, 2), r)) {
            return e
        }
    }
    return NONE
}

// la closure nommée r (une fonction comptime repassée), son indice dans l.cls ; NONE sinon
// le préfixe des captures de la closure repassée en a ("" sinon)
fn gen_alias_pre(p: ptr<P>, l: ptr<L>, a: u64) -> u64 {
    for (var j: u64 = 0; j < l[0].alnode.len; j += 1) {
        if (vget(&l[0].alnode, j) == a) {
            return vget(&l[0].alpre, j)
        }
    }
    var m: u64 = mark(p)
    return since(p, m)
}

fn gen_closure_named(p: ptr<P>, l: ptr<L>, r: u64) -> u64 {
    if (r == NONE) {
        return NONE
    }
    for (var j: u64 = 0; j < l[0].cls.len; j += 1) {
        if (same_text(p, get(p, vget(&l[0].cls, j), 2), r)) {
            return j
        }
    }
    return NONE
}

// le type de la variable r déclarée dans e (une liste si chain) : son N_VARDECL, ou NONE
fn gen_decl_in(p: ptr<P>, e: u64, chain: u64, r: u64) -> u64 {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), r)) {
            return get(p, k, 3)
        }
        var rr: u64 = gen_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            var got: u64 = NONE
            if (((rr >> fd) & 1) != 0) {
                got = gen_decl_in(p, get(p, k, fd), 0, r)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                got = gen_decl_in(p, get(p, k, fd), 1, r)
            }
            if (got != NONE) {
                return got
            }
        }
        if (chain == 0) {
            return NONE
        }
        k = get(p, k, 7)
    }
    return NONE
}

// le type de r dans la fonction (ou le test) cur : un paramètre, une variable ; NONE sinon (scope)
fn gen_scope_kind(p: ptr<P>, cur: u64, r: u64) -> u64 {
    if (get(p, cur, 0) == N_FUNCTION) {
        var pr: u64 = get(p, cur, 4)
        while (pr != NIL) {
            if (same_text(p, get(p, pr, 2), r)) {
                return get(p, pr, 3)
            }
            pr = get(p, pr, 7)
        }
    }
    return gen_decl_in(p, get(p, cur, 5), 1, r)
}

// le texte s[lo..hi] sans ses espaces autour, une référence
fn gen_trimmed(p: ptr<P>, s: slice<u8>, lo: u64, hi: u64) -> u64 {
    var a: u64 = lo
    var b: u64 = hi
    while (a < b && s[a] == ' ') {
        a += 1
    }
    while (b > a && s[b - 1] == ' ') {
        b -= 1
    }
    var m: u64 = mark(p)
    for (var i: u64 = a; i < b; i += 1) {
        put_byte(p, s[i])
    }
    return since(p, m)
}

// generics.function_arg : la closure a donnée au paramètre pr de g, une fonction g__closureN__f
// (ses paramètres typés par la signature, ses captures après), son corps récrit ; l'indice dans
// l.cls, NONE si on ne sait pas la faire. packed : le nombre de types | (la fonction en cours << 8)
fn gen_closure(p: ptr<P>, l: ptr<L>, g: u64, pr: u64, a: u64, tnames: ptr<u64>, args: ptr<u64>, packed: u64) -> u64 {
    var na: u64 = packed & 255
    var cur: u64 = packed >> 8
    var sig: u64 = gen_kind(p, tnames, args, na, get(p, pr, 3))
    var t: slice<u8> = text_of(p, sig)
    var kinds: [u64; 8]
    var nk: u64 = 0
    var depth: u64 = 0
    var start: u64 = 3
    var close: u64 = NONE
    for (var i: u64 = 3; i < t.len && close == NONE; i += 1) {
        if (t[i] == '(' || t[i] == '<') {
            depth += 1
        } else if ((t[i] == ')' || t[i] == '>') && depth > 0) {
            depth -= 1
        } else if ((t[i] == ',' || t[i] == ')') && depth == 0) {
            if (nk == 8) {
                return NONE
            }
            if (t[i] == ')' && i == start) {
                close = i                      // fn() : sans paramètre
            } else {
                kinds[nk] = gen_trimmed(p, t, start, i)
                nk += 1
                start = i + 1
                if (t[i] == ')') {
                    close = i
                }
            }
        }
    }
    if (close == NONE) {
        return NONE
    }
    var q: u64 = close + 1
    while (q < t.len && t[q] == ' ') {
        q += 1
    }
    if (q + 2 > t.len || t[q] != '-' || t[q + 1] != '>') {
        return NONE                            // une closure rend une valeur (l'erreur de generics)
    }
    var ret: u64 = gen_trimmed(p, t, q + 2, t.len)
    if (count(p, get(p, a, 4)) != nk) {
        return NONE
    }
    var ln: u64 = get(p, a, 1)
    var params: u64 = NIL
    var c: u64 = get(p, a, 4)
    for (var i: u64 = 0; i < nk; i += 1) {
        params = append(p, params, node(p, N_PARAM, ln, get(p, c, 2), kinds[i], 0, 0, 0))
        c = get(p, c, 7)
    }
    c = get(p, a, 6)
    while (c != NIL) {                         // [k] : son type chez qui appelle, des registres seulement
        var ck: u64 = gen_scope_kind(p, cur, get(p, c, 2))
        if (ck == NONE) {
            return NONE
        }
        var cs: slice<u8> = text_of(p, ck)
        var held: bool = int_bits(p, ck) != 0
        if (cs.len > 4 && cs[0] == 'p' && cs[1] == 't' && cs[2] == 'r' && cs[3] == '<') {
            held = 1
        }
        if (!held) {
            return NONE
        }
        params = append(p, params, node(p, N_PARAM, ln, get(p, c, 2), ck, 0, 0, 0))
        c = get(p, c, 7)
    }
    var sm: u64 = mark(p)                      // str(Closure) : |x, y| [k] body
    put_byte(p, '|')
    c = get(p, a, 4)
    while (c != NIL) {
        put_ref(p, get(p, c, 2))
        if (get(p, c, 7) != NIL) {
            put_str(p, ", ")
        }
        c = get(p, c, 7)
    }
    put_str(p, "| ")
    if (get(p, a, 6) != NIL) {
        put_byte(p, '[')
        c = get(p, a, 6)
        while (c != NIL) {
            put_ref(p, get(p, c, 2))
            if (get(p, c, 7) != NIL) {
                put_str(p, ", ")
            }
            c = get(p, c, 7)
        }
        put_str(p, "] ")
    }
    put_expr(p, get(p, a, 5))
    var shown: u64 = since(p, sm)
    var nm: u64 = mark(p)
    put_ref(p, get(p, g, 2))
    put_str(p, "__closure")
    put_number(p, l[0].cls.len + 1)
    put_str(p, "__")
    put_ref(p, get(p, pr, 2))
    var name: u64 = since(p, nm)
    l[0].gbad = 0
    var body: u64 = gen_copy(p, l, get(p, a, 5), 0)
    if (l[0].gbad == 1) {
        return NONE
    }
    var rn: u64 = node(p, N_RETURN, ln, 0, 0, body, 0, 0)
    var at2: u64 = node(p, N_FATTR, 0, NIL, NIL, NIL, F_CLOSURE, node(p, N_FATTR2, 0, NONE, NONE, NONE, NIL, NIL))
    var f: u64 = node(p, N_FUNCTION, ln, name, ret, params, rn, at2)
    var idx: u64 = l[0].cls.len
    vec_push_or_exit(u64, &l[0].cls, &p[0].heap, f)
    vec_push_or_exit(u64, &l[0].clshown, &p[0].heap, shown)
    vec_push_or_exit(u64, &l[0].clused, &p[0].heap, 0)
    vec_push_or_exit(u64, &l[0].clcaps, &p[0].heap, count(p, get(p, a, 6)))
    gen_walk(p, l, f, rn, 0)                   // rewrite(a.body) : ses appels de génériques, maintenant
    return idx
}

// first : seulement les closures de l'appel, faites avant ses autres arguments (function_arg puis
// rest) et remplacées par leur nom ; sinon l'instance (NONE si on ne sait pas la faire)
fn gen_call(p: ptr<P>, l: ptr<L>, g: u64, call: u64, cur: u64, first: u64) -> u64 {
    var np: u64 = 0
    var tnames: [u64; 8]                       // les paramètres type, pour les signatures des closures
    var cargs: [u64; 4]                        // la closure (ou NONE) de chaque fonction comptime
    var cprm: [u64; 4]
    var pr: u64 = get(p, g, 4)
    var a: u64 = get(p, call, 4)
    var args: [u64; 8]
    var na: u64 = 0
    var fns: [u64; 4]                          // comptime f: fn(...) : le nom d'une fonction donné
    var nfn: u64 = 0
    while (pr != NIL) {
        if (a == NIL) {
            return NONE                        // une slice pour ptr<T>, u64 (aligned), ou trop peu
        }
        if (get(p, pr, 4) == 1) {
            var pk: slice<u8> = text_of(p, get(p, pr, 3))
            if (gen_fn_param(p, get(p, pr, 3)) && nfn < 4 && get(p, a, 0) == N_CLOSURE) {
                if (first == 0) {
                    return NONE                // une closure qu'on n'a pas su faire
                }
                cargs[nfn] = a                 // faite plus bas, ses types connus
                cprm[nfn] = pr
                fns[nfn] = NONE
                nfn += 1
            } else if (get(p, a, 0) != N_NAME) {
                return NONE                    // un nombre
            } else if (gen_fn_param(p, get(p, pr, 3))) {
                var callee: u64 = gen_plain(p, l, get(p, a, 2))
                var ci: u64 = gen_closure_named(p, l, get(p, a, 2))
                if (nfn == 4) {
                    return NONE
                }
                if (ci != NONE) {              // une closure faite plus haut, ou repassée (_Passed)
                    if (count(p, get(p, vget(&l[0].cls, ci), 4)) - vget(&l[0].clcaps, ci) != gen_arity(p, get(p, pr, 3))) {
                        return NONE
                    }
                } else if (callee == NONE || gen_arity(p, get(p, pr, 3)) != count(p, get(p, callee, 4))) {
                    return NONE
                }
                cargs[nfn] = a                 // le nœud : son préfixe s'il est repassé
                cprm[nfn] = pr
                fns[nfn] = get(p, a, 2)
                nfn += 1
            } else {
                if (na == 8 || !type_arg(p, l, get(p, a, 2))) {
                    return NONE
                }
                if (!word_is(pk, "type") && (has_angle(p, get(p, pr, 3)) || gen_iface(p, l, get(p, pr, 3)) == NONE)) {
                    return NONE                // un nombre, une interface à paramètres (Iterator<T>)
                }
                if (!word_is(pk, "type") && !gen_implements(p, l, get(p, pr, 3), get(p, a, 2))) {
                    return NONE                // l'erreur de generics : T n'implémente pas l'interface
                }
                tnames[na] = get(p, pr, 2)
                args[na] = get(p, a, 2)
                na += 1
            }
        }
        np += 1
        pr = get(p, pr, 7)
        a = get(p, a, 7)
    }
    if (a != NIL || na + nfn > 8) {
        return NONE
    }
    if (first == 1) {                          // function_arg : chaque closure faite, dans l'ordre
        for (var j: u64 = 0; j < nfn; j += 1) {
            if (cargs[j] != NONE && get(p, cargs[j], 0) == N_CLOSURE) {
                var ci: u64 = gen_closure(p, l, g, cprm[j], cargs[j], &tnames[0], &args[0], na | (cur << 8))
                if (ci != NONE) {              // l'argument devient son nom
                    var a2: u64 = cargs[j]
                    set(p, a2, 0, N_NAME)
                    set(p, a2, 2, get(p, vget(&l[0].cls, ci), 2))
                    set(p, a2, 3, 0)
                    set(p, a2, 4, 0)
                    set(p, a2, 5, 0)
                    set(p, a2, 6, 0)
                }
            }
        }
        return NONE
    }
    var caps: u64 = NIL                        // les captures d'une closure faite ici, ajoutées à l'appel
    var made_cl: [u64; 4]
    var pres: [u64; 4]
    for (var j: u64 = 0; j < nfn; j += 1) {
        made_cl[j] = gen_closure_named(p, l, fns[j])
        pres[j] = gen_alias_pre(p, l, cargs[j])
        if (made_cl[j] != NONE && vget(&l[0].clcaps, made_cl[j]) != 0) {
            var cf: u64 = vget(&l[0].cls, made_cl[j])
            var cp: u64 = get(p, cf, 4)
            var skip: u64 = count(p, cp) - vget(&l[0].clcaps, made_cl[j])
            while (cp != NIL) {
                if (skip > 0) {
                    skip -= 1
                } else {
                    var cm: u64 = mark(p)      // k, ou g__k pour une closure repassée
                    put_ref(p, pres[j])
                    put_ref(p, get(p, cp, 2))
                    var cn: u64 = since(p, cm)
                    caps = append(p, caps, node(p, N_NAME, get(p, call, 1), cn, 0, 0, 0, 0))
                }
                cp = get(p, cp, 7)
            }
        }
    }
    for (var j: u64 = 0; j < nfn; j += 1) {    // generics.instance : les types d'abord, puis les fonctions
        args[na + j] = fns[j]
        l[0].gfcl[j] = made_cl[j]
        l[0].gfpre[j] = pres[j]
        if (made_cl[j] == NONE) {
            l[0].gfpart[j] = fns[j]
            l[0].gfshow[j] = fns[j]
        } else {
            var pm: u64 = mark(p)              // closure13 : le nom sans g__ ni __f
            put_str(p, "closure")
            put_number(p, made_cl[j] + 1)
            l[0].gfpart[j] = since(p, pm)
            l[0].gfshow[j] = vget(&l[0].clshown, made_cl[j])
        }
    }
    var gmod: u64 = NONE
    for (var j: u64 = 0; j < l[0].gfns.len; j += 1) {
        if (vget(&l[0].gfns, j) == g) {
            gmod = vget(&l[0].gfmod, j)
        }
    }
    var made: u64 = gen_instance(p, l, g, &args[0], na, nfn, gmod)
    l[0].gcaps = caps
    return made
}

// Circle.area(p, i) : la méthode écrite Circle__area ; un Type.f inconnu, next(&it) : pas encore
fn gen_called(p: ptr<P>, l: ptr<L>, cur: u64, k: u64) {
    var name: u64 = get(p, k, 2)
    var t: slice<u8> = text_of(p, name)
    var dot: u64 = NONE
    for (var q: u64 = 0; q < t.len; q += 1) {
        if (t[q] == '.') {
            dot = q
        }
    }
    if (dot == NONE) {
        if ((word_is(t, "next") || word_is(t, "next_chunk")) && gen_plain(p, l, name) == NONE) {
            gen_poison(p, l, cur, 3)           // next(&it) : la méthode du type de it (generics.ADVANCE)
        }
        return
    }
    var m: u64 = gen_method(p, l, name)
    if (m != NONE) {
        set(p, k, 2, m)
        return
    }
    var owner: u64 = text_ref((name >> 24), dot)
    if (type_arg(p, l, owner)) {
        gen_poison(p, l, cur, 3)               // une méthode d'un impl générique, ou une erreur pour generics
    }
}

// generics.rewrite sur e (et la suite de sa liste si chain), dans la fonction cur
fn gen_walk(p: ptr<P>, l: ptr<L>, cur: u64, e: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var rr: u64 = gen_roles(kd)
        if (rr == NONE) {
            gen_poison(p, l, cur, 1)           // un appel caché là ne serait pas récrit
            rr = 0
        }
        if (kd == N_BINOP && gen_named(p, l, get(p, k, 2)) != NONE) {
            gen_poison(p, l, cur, 2)           // max(f32, xs) : la générique max (pas encore)
        }
        var g: u64 = NONE
        if (kd == N_FNCALL) {
            g = gen_named(p, l, get(p, k, 2))
            if (g == NONE) {
                gen_called(p, l, cur, k)       // u64.hash(a) : la méthode, u64__hash
            }
        }
        if (g != NONE) {
            gen_call(p, l, g, k, cur, 1)       // ses closures d'abord (function_arg), puis le reste
            var keep: u64 = NIL                // les arguments qui ne sont pas des types, récrits d'abord
            var pr: u64 = get(p, g, 4)
            var a: u64 = get(p, k, 4)
            while (a != NIL) {
                var nx: u64 = get(p, a, 7)
                if (pr == NIL || get(p, pr, 4) != 1) {
                    gen_walk(p, l, cur, a, 0)
                }
                if (pr != NIL) {
                    pr = get(p, pr, 7)
                }
                a = nx
            }
            var made: u64 = gen_call(p, l, g, k, cur, 0)
            if (made == NONE) {
                gen_poison(p, l, cur, 3)
            } else {
                pr = get(p, g, 4)
                a = get(p, k, 4)
                while (a != NIL) {
                    var nx2: u64 = get(p, a, 7)
                    set(p, a, 7, NIL)
                    if (get(p, pr, 4) != 1) {
                        keep = append(p, keep, a)
                    }
                    pr = get(p, pr, 7)
                    a = nx2
                }
                var cp: u64 = l[0].gcaps      // les captures des closures : des arguments de plus
                while (cp != NIL) {
                    var cn: u64 = get(p, cp, 7)
                    set(p, cp, 7, NIL)
                    keep = append(p, keep, cp)
                    cp = cn
                }
                set(p, k, 2, made)
                set(p, k, 4, keep)
            }
        } else {
            for (var fd: u64 = 2; fd < 7; fd += 1) {
                if (((rr >> fd) & 1) != 0) {
                    gen_walk(p, l, cur, get(p, k, fd), 0)
                } else if (((rr >> (fd + 8)) & 1) != 0) {
                    gen_walk(p, l, cur, get(p, k, fd), 1)
                }
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// les nœuds d'une générique (qui n'est plus dans l.fns) : neutres pour instantiate_all et retype_all
fn gen_kill(p: ptr<P>, e: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var rr: u64 = gen_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                gen_kill(p, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                gen_kill(p, get(p, k, fd), 1)
            }
        }
        if (kd != NIL) {
            set(p, k, 0, N_BREAK)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

fn generic_fns_all(p: ptr<P>, l: ptr<L>, km: u64) {
    vec_init(u64, &l[0].gfns)
    vec_init(u64, &l[0].insts)
    vec_init(u64, &l[0].gpoison)
    vec_init(u64, &l[0].gpwhy)
    vec_init(u64, &l[0].urets)
    vec_init(u64, &l[0].gfmod)
    vec_init(u64, &l[0].imods)
    vec_init(u64, &l[0].ishown)
    l[0].gkm = km
    var f0: u64 = l[0].f0[km]
    var f1: u64 = l[0].f1[km]
    for (var j: u64 = f0; j < f1; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        if (generic_fn(p, f)) {
            vec_push_or_exit(u64, &l[0].gfns, &p[0].heap, f)
            vec_push_or_exit(u64, &l[0].gfmod, &p[0].heap, vget(&l[0].fmod, j))
        }
    }
    gen_methods(p, l, km)
    if (l[0].gfns.len == 0 && l[0].mfns.len == 0) {
        return
    }
    for (var j: u64 = f0; j < f1; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        if (!generic_fn(p, f)) {
            gen_walk(p, l, f, get(p, f, 5), 1)
        }
    }
    for (var j: u64 = 0; j < l[0].mfns.len; j += 1) {   // les méthodes des impls, après les fonctions
        var f: u64 = vget(&l[0].mfns, j)
        gen_walk(p, l, f, get(p, f, 5), 1)
    }
    for (var j: u64 = l[0].t0[km]; j < l[0].t1[km]; j += 1) {
        var t: u64 = vget(&l[0].tst, j)
        gen_walk(p, l, t, get(p, t, 5), 1)
    }
    for (var j: u64 = 0; j < l[0].insts.len; j += 1) {   // une instance appelle d'autres génériques
        var f: u64 = vget(&l[0].insts, j)
        gen_walk(p, l, f, get(p, f, 5), 1)
    }
    if (l[0].cls.len > 0) {                    // _in_reductions : les fonctions, les méthodes, les instances
        for (var j: u64 = f0; j < f1; j += 1) {
            var f: u64 = vget(&l[0].fns, j)
            if (!generic_fn(p, f)) {
                in_reductions(p, l, f)
            }
        }
        for (var j: u64 = 0; j < l[0].mfns.len; j += 1) {
            in_reductions(p, l, vget(&l[0].mfns, j))
        }
        for (var j: u64 = 0; j < l[0].insts.len; j += 1) {
            in_reductions(p, l, vget(&l[0].insts, j))
        }
    }
    // l.fns : les génériques ôtées de chaque vue, les instances au bout de celle du fichier
    var nfns: Vec<u64>
    var nmod: Vec<u64>
    vec_init(u64, &nfns)
    vec_init(u64, &nmod)
    var at: u64 = 0
    for (var i: u64 = 0; i < l[0].nm; i += 1) {
        if (l[0].f0[i] != at) {
            unsupported("des fonctions hors des vues des modules (generics)")
        }
        var b0: u64 = nfns.len
        for (var j: u64 = l[0].f0[i]; j < l[0].f1[i]; j += 1) {
            var f: u64 = vget(&l[0].fns, j)
            if (!generic_fn(p, f)) {
                vec_push_or_exit(u64, &nfns, &p[0].heap, f)
                vec_push_or_exit(u64, &nmod, &p[0].heap, vget(&l[0].fmod, j))
            }
        }
        if (i == km) {
            for (var j: u64 = 0; j < l[0].mfns.len; j += 1) {
                vec_push_or_exit(u64, &nfns, &p[0].heap, vget(&l[0].mfns, j))
                vec_push_or_exit(u64, &nmod, &p[0].heap, vget(&l[0].mmod, j))
            }
            for (var j: u64 = 0; j < l[0].insts.len; j += 1) {
                vec_push_or_exit(u64, &nfns, &p[0].heap, vget(&l[0].insts, j))
                vec_push_or_exit(u64, &nmod, &p[0].heap, vget(&l[0].imods, j))
            }
            for (var j: u64 = 0; j < l[0].cls.len; j += 1) {   // les closures qu'un appel nomme, au bout
                if (vget(&l[0].clused, j) == 1) {
                    vec_push_or_exit(u64, &nfns, &p[0].heap, vget(&l[0].cls, j))
                    vec_push_or_exit(u64, &nmod, &p[0].heap, NONE)
                }
            }
        }
        at = l[0].f1[i]
        l[0].f0[i] = b0
        l[0].f1[i] = nfns.len
    }
    if (at != l[0].fns.len) {
        unsupported("des fonctions hors des vues des modules (generics)")
    }
    for (var j: u64 = 0; j < f1; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        if (generic_fn(p, f) && get(p, f, 0) == N_FUNCTION) {
            gen_kill(p, get(p, f, 4), 1)
            gen_kill(p, get(p, f, 5), 1)
            set(p, f, 0, N_BREAK)
        }
    }
    @copy
    l[0].fns = nfns
    @copy
    l[0].fmod = nmod
    merged_view(p, l, km)
}

// l'interface nommée r (Hash ; Iterator<u64> : Iterator), ou NONE
fn gen_iface(p: ptr<P>, l: ptr<L>, r: u64) -> u64 {
    var t: slice<u8> = text_of(p, r)
    var n: u64 = 0
    while (n < t.len && t[n] != '<') {
        n += 1
    }
    for (var j: u64 = 0; j < l[0].ifs.len; j += 1) {
        var i: u64 = vget(&l[0].ifs, j)
        var nm: slice<u8> = text_of(p, get(p, i, 2))
        if (nm.len == n && bytes_same(nm, t[0..n])) {
            return i
        }
    }
    return NONE
}

// generics._impls : chaque méthode d'un impl de la vue km renommée Type__f, dans l'ordre des méthodes
// de l'interface ; l.mfns, l.mmod, l.mkeys ("u64.hash")
fn gen_methods(p: ptr<P>, l: ptr<L>, km: u64) {
    for (var j: u64 = l[0].i0[km]; j < l[0].i1[km]; j += 1) {
        var im: u64 = vget(&l[0].ims, j)
        var iface: u64 = gen_iface(p, l, get(p, im, 2))
        if (iface == NONE) {
            unsupported("impl : une interface inconnue (une erreur pour generics)")
        }
        var m: u64 = get(p, iface, 4)
        while (m != NIL) {
            var f: u64 = get(p, im, 4)
            var found: u64 = NONE
            while (f != NIL) {
                if (same_text(p, get(p, f, 2), get(p, m, 2))) {
                    found = f
                }
                f = get(p, f, 7)
            }
            if (found == NONE) {
                unsupported("impl : une méthode manque (une erreur pour generics)")
            }
            var km2: u64 = mark(p)
            put_ref(p, get(p, im, 3))
            put_byte(p, '.')
            put_ref(p, get(p, m, 2))
            var key: u64 = since(p, km2)
            var fm: u64 = mark(p)
            gen_mangle(p, get(p, im, 3))
            put_str(p, "__")
            put_ref(p, get(p, m, 2))
            var full: u64 = since(p, fm)
            set(p, found, 2, full)
            vec_push_or_exit(u64, &l[0].mfns, &p[0].heap, found)
            vec_push_or_exit(u64, &l[0].mmod, &p[0].heap, vget(&l[0].imod, j))
            vec_push_or_exit(u64, &l[0].mkeys, &p[0].heap, key)
            m = get(p, m, 7)
        }
    }
}

// la méthode "u64.hash" : son nom (u64__hash), ou NONE
fn gen_method(p: ptr<P>, l: ptr<L>, key: u64) -> u64 {
    for (var j: u64 = 0; j < l[0].mkeys.len; j += 1) {
        if (same_text(p, vget(&l[0].mkeys, j), key)) {
            return get(p, vget(&l[0].mfns, j), 2)
        }
    }
    return NONE
}

// t implémente l'interface écrite k (un impl de la vue du fichier)
fn gen_implements(p: ptr<P>, l: ptr<L>, k: u64, t: u64) -> bool {
    var km: u64 = l[0].gkm
    for (var j: u64 = l[0].i0[km]; j < l[0].i1[km]; j += 1) {
        var im: u64 = vget(&l[0].ims, j)
        if (same_text(p, get(p, im, 2), k) && same_text(p, get(p, im, 3), t)) {
            return 1
        }
    }
    return 0
}

// --- generics._in_reductions : l'appel d'une closure remplacé par son expression ---------------

// la closure qu'appelle e (un N_FNCALL), son indice ; NONE sinon
fn rd_closure(p: ptr<P>, l: ptr<L>, e: u64) -> u64 {
    if (e == NIL || e == NONE || get(p, e, 0) != N_FNCALL) {
        return NONE
    }
    return gen_closure_named(p, l, get(p, e, 2))
}

// le nœud e devient une copie de x (sa place dans sa liste gardée)
fn rd_become(p: ptr<P>, l: ptr<L>, e: u64, x: u64) {
    var c: u64 = gen_copy(p, l, x, 0)
    for (var fd: u64 = 0; fd < 7; fd += 1) {
        set(p, e, fd, get(p, c, fd))
    }
}

// l'argument du paramètre nommé r (params, args : des listes), ou NONE
fn rd_arg(p: ptr<P>, params: u64, args: u64, r: u64) -> u64 {
    var pr: u64 = params
    var a: u64 = args
    while (pr != NIL && a != NIL) {
        if (same_text(p, get(p, pr, 2), r)) {
            return a
        }
        pr = get(p, pr, 7)
        a = get(p, a, 7)
    }
    return NONE
}

// _argument et les bases k[x] : dans la copie e du corps, chaque paramètre lu dans son argument
fn rd_subst(p: ptr<P>, l: ptr<L>, e: u64, chain: u64, params: u64, args: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var done: u64 = 0
        if (kd == N_NAME) {
            var t: slice<u8> = text_of(p, get(p, k, 2))
            var dot: u64 = t.len
            for (var q: u64 = 0; q < t.len; q += 1) {
                if (t[q] == '.' && dot == t.len) {
                    dot = q
                }
            }
            var head: u64 = text_ref((get(p, k, 2) >> 24), dot)
            var a: u64 = rd_arg(p, params, args, head)
            if (a != NONE && dot == t.len) {
                rd_become(p, l, k, a)
            } else if (a != NONE && get(p, a, 0) == N_INDEX) {   // x.due, x un élément : son champ
                var path: slice<u8> = t[dot + 1..t.len]
                rd_become(p, l, k, a)
                var pm: u64 = mark(p)
                if (get(p, k, 3) != NONE) {
                    put_ref(p, get(p, k, 3))
                    put_byte(p, '.')
                }
                put_str(p, path)
                set(p, k, 3, since(p, pm))
            } else if (a != NONE && get(p, a, 0) == N_NAME) {
                var path2: slice<u8> = t[dot..t.len]
                var nm: u64 = mark(p)
                put_ref(p, get(p, a, 2))
                put_str(p, path2)
                set(p, k, 2, since(p, nm))
            }
            done = 1
        }
        if (kd == N_INDEX) {                   // k[x], k un pointeur capturé : la base renommée
            var ba: u64 = rd_arg(p, params, args, get(p, k, 2))
            if (ba != NONE && get(p, ba, 0) == N_NAME) {
                set(p, k, 2, get(p, ba, 2))
            }
        }
        if (done == 0) {
            var rr: u64 = gen_roles(kd)
            if (rr == NONE) {
                rr = 0
            }
            for (var fd: u64 = 2; fd < 7; fd += 1) {
                if (((rr >> fd) & 1) != 0) {
                    rd_subst(p, l, get(p, k, fd), 0, params, args)
                } else if (((rr >> (fd + 8)) & 1) != 0) {
                    rd_subst(p, l, get(p, k, fd), 1, params, args)
                }
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// written : l'expression de la closure de call, ses paramètres lus dans les arguments (des éléments,
// des variables, des constantes) ; NONE si un argument est autre chose
fn rd_written(p: ptr<P>, l: ptr<L>, call: u64) -> u64 {
    var ci: u64 = rd_closure(p, l, call)
    if (ci == NONE) {
        return NONE
    }
    var a: u64 = get(p, call, 4)
    while (a != NIL) {
        var ak: u64 = get(p, a, 0)
        if (ak != N_INDEX && ak != N_NAME && ak != N_IMM && ak != N_FLOAT) {
            return NONE
        }
        a = get(p, a, 7)
    }
    var c: u64 = vget(&l[0].cls, ci)
    if (count(p, get(p, c, 4)) != count(p, get(p, call, 4))) {
        return NONE
    }
    var value: u64 = gen_copy(p, l, get(p, get(p, c, 5), 4), 0)
    rd_subst(p, l, value, 0, get(p, c, 4), get(p, call, 4))
    return value
}

// le nombre de lectures du nom r dans e
fn rd_reads(p: ptr<P>, e: u64, chain: u64, r: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_NAME && same_text(p, get(p, k, 2), r)) {
            n += 1
        }
        var rr: u64 = gen_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                n += rd_reads(p, get(p, k, fd), 0, r)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                n += rd_reads(p, get(p, k, fd), 1, r)
            }
        }
        if (chain == 0) {
            return n
        }
        k = get(p, k, 7)
    }
    return n
}

// once : aucun élément donné à un paramètre que la closure lit deux fois (|x| x * x)
fn rd_once(p: ptr<P>, l: ptr<L>, call: u64) -> bool {
    var c: u64 = vget(&l[0].cls, rd_closure(p, l, call))
    var pr: u64 = get(p, c, 4)
    var a: u64 = get(p, call, 4)
    while (pr != NIL && a != NIL) {
        if (get(p, a, 0) == N_INDEX && rd_reads(p, get(p, c, 5), 0, get(p, pr, 2)) > 1) {
            return 0
        }
        pr = get(p, pr, 7)
        a = get(p, a, 7)
    }
    return 1
}

fn rd_comparison(p: ptr<P>, e: u64) -> bool {
    if (e == NONE || get(p, e, 0) != N_BINOP) {
        return 0
    }
    var t: slice<u8> = text_of(p, get(p, e, 2))
    return is_comparison_text(t)
}

// les appels de closures dans e remplacés par leur expression (narrow : u8(...) autour d'un résultat
// étroit, comme dans le corps d'un for i in) ; après ses parties (map_nodes)
fn rd_calls(p: ptr<P>, l: ptr<L>, e: u64, chain: u64, narrow: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var rr: u64 = gen_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                rd_calls(p, l, get(p, k, fd), 0, narrow)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                rd_calls(p, l, get(p, k, fd), 1, narrow)
            }
        }
        var ci: u64 = rd_closure(p, l, k)
        if (ci != NONE) {
            var v: u64 = rd_written(p, l, k)
            if (v != NONE) {
                var ret: u64 = get(p, vget(&l[0].cls, ci), 3)
                var rb: u64 = int_bits(p, ret)
                if (narrow == 1 && rb != 0 && rb < 64) {
                    v = node(p, N_CONVERT, get(p, k, 1), ret, 0, v, 0, 0)
                }
                rd_become(p, l, k, v)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// une passe de _in_reductions sur e : 1 réductions, 2 for i in, 3 acc = f(acc, a[i]), 4 if (less(x, y)),
// 5 select(before(y), ...)
fn rd_pass(p: ptr<P>, l: ptr<L>, e: u64, chain: u64, which: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var rr: u64 = gen_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                rd_pass(p, l, get(p, k, fd), 0, which)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                rd_pass(p, l, get(p, k, fd), 1, which)
            }
        }
        if (which == 1 && kd == N_RED) {
            rd_calls(p, l, get(p, get(p, k, 6), 3), 0, 0)
        } else if (which == 2 && kd == N_FOREACH) {
            var st: u64 = get(p, k, 6)
            while (st != NIL) {                 // c[i] = f(a[i]) : l'expression, sans le u8(...)
                var sop: slice<u8> = ""
                if (get(p, st, 0) == N_ASSIGN) {
                    sop = text_of(p, get(p, st, 2))
                }
                if (get(p, st, 0) == N_ASSIGN && sop.len == 0 && get(p, get(p, st, 5), 0) == N_FNCALL) {
                    var v: u64 = rd_written(p, l, get(p, st, 5))
                    if (v != NONE) {
                        rd_become(p, l, get(p, st, 5), v)
                    }
                }
                st = get(p, st, 7)
            }
            rd_calls(p, l, get(p, k, 6), 1, 1)
        } else if (which == 3 && kd == N_ASSIGN) {
            var aop: slice<u8> = text_of(p, get(p, k, 2))
            var tk: u64 = get(p, get(p, k, 4), 0)
            var call: u64 = get(p, k, 5)
            if (aop.len == 0 && (tk == N_NAME || tk == N_INDEX) && rd_closure(p, l, call) != NONE && rd_once(p, l, call)) {
                var v2: u64 = rd_written(p, l, call)
                if (v2 != NONE) {
                    rd_become(p, l, call, v2)
                }
            }
        } else if (which == 4 && kd == N_COND) {
            var cop: slice<u8> = text_of(p, get(p, k, 2))
            var call2: u64 = get(p, k, 4)
            if ((word_is(cop, "!=") || word_is(cop, "==")) && rd_closure(p, l, call2) != NONE && rd_once(p, l, call2)) {
                var v3: u64 = rd_written(p, l, call2)
                var rhs: u64 = get(p, k, 5)
                var r01: u64 = NONE
                if (get(p, rhs, 0) == N_IMM && get(p, rhs, 3) == 0 && get(p, rhs, 2) <= 1) {
                    r01 = get(p, rhs, 2)
                }
                var holds: u64 = 0             // c != 0, ou c == 1 : la comparaison telle quelle
                if ((word_is(cop, "!=") && r01 == 0) || (word_is(cop, "==") && r01 == 1)) {
                    holds = 1
                }
                if (r01 != NONE && holds == 1 && rd_comparison(p, v3)) {
                    set(p, k, 2, get(p, v3, 2))
                    set(p, k, 3, 0)
                    set(p, k, 4, get(p, v3, 4))
                    set(p, k, 5, get(p, v3, 5))
                }
            }
        } else if (which == 5 && kd == N_BINOP) {
            var bop: slice<u8> = text_of(p, get(p, k, 2))
            var test: u64 = get(p, k, 4)
            if (word_is(bop, "select") && get(p, test, 0) == N_BINOP) {
                var top: slice<u8> = text_of(p, get(p, test, 2))
                var call3: u64 = get(p, test, 4)
                var z: u64 = get(p, test, 5)
                var zero: u64 = 0
                if (get(p, z, 0) == N_IMM && get(p, z, 2) == 0 && get(p, z, 3) == 0) {
                    zero = 1
                }
                if (word_is(top, "!=") && zero == 1 && rd_closure(p, l, call3) != NONE && rd_once(p, l, call3)) {
                    var v4: u64 = rd_written(p, l, call3)
                    if (rd_comparison(p, v4)) {
                        set(p, v4, 7, get(p, test, 7))
                        set(p, k, 4, v4)
                    }
                }
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

fn in_reductions(p: ptr<P>, l: ptr<L>, f: u64) {
    for (var w: u64 = 1; w <= 5; w += 1) {
        rd_pass(p, l, get(p, f, 5), 1, w)
    }
}

// instance="sum(T = u32)" de la fonction f, ou NONE
fn inst_shown(p: ptr<P>, l: ptr<L>, f: u64) -> u64 {
    for (var j: u64 = 0; j < l[0].insts.len; j += 1) {
        if (vget(&l[0].insts, j) == f) {
            return vget(&l[0].ishown, j)
        }
    }
    return NONE
}

// --- threads.rewrite : scope { } -> un bloc, sa liste de threads, un defer qui les attend ---------
//
// scope { body } devient if (1 == 1) { var scopeL.threads: ptr<u64> = 0 ; defer {
// thread_join_all(scopeL.threads) } ; body } (threads._block) ; le defer est sur la ligne de la fin.

fn th_has(p: ptr<P>, head: u64, kind: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == kind) {
            return 1
        }
        if (kd == N_IF && (th_has(p, get(p, k, 5), kind) || th_has(p, get(p, k, 6), kind))) {
            return 1
        }
        if ((kd == N_WHILE || kd == N_LOOP) && th_has(p, get(p, k, 5), kind)) {
            return 1
        }
        if ((kd == N_FOR || kd == N_FOREACH || kd == N_CFOR) && th_has(p, get(p, k, 6), kind)) {
            return 1
        }
        if ((kd == N_SCOPE || kd == N_DEFER || kd == N_SSTACK) && th_has(p, get(p, k, 4), kind)) {
            return 1
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (th_has(p, get(p, am, 5), kind)) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return 0
}

// la fonction du programme nommée t (l.fns), ou NONE ; at : sa place
fn l_fn(p: ptr<P>, l: ptr<L>, t: u64, at: ptr<u64>) -> u64 {
    var fs: slice<u64> = vec_slice(u64, &l[0].fns)
    for (var j: u64 = 0; j < fs.len; j += 1) {
        if (same_text(p, get(p, fs[j], 2), t)) {
            at[0] = j
            return fs[j]
        }
    }
    return NONE
}

fn th_name(p: ptr<P>, a: slice<u8>, ln: u64, b: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    put_str(p, a)
    put_number(p, ln)
    put_str(p, b)
    return since(p, m)
}

// threads._wrapper : fn __spawn_f(a0: u64, ..., a5: u64) { f(T0(a0), ...) }, après toutes les fonctions
fn th_wrapper(p: ptr<P>, l: ptr<L>, f: u64, at: u64) -> u64 {
    var m: u64 = mark(p)
    put_str(p, "__spawn_")
    put_ref(p, get(p, f, 2))
    var name: u64 = since(p, m)
    var where: u64 = 0
    if (l_fn(p, l, name, &where) != NONE) {
        return name
    }
    var ln: u64 = get(p, f, 1)
    var u64k: u64 = word_ref(p, "u64")
    var params: u64 = NIL
    var args: u64 = NIL
    var fp: u64 = get(p, f, 4)
    for (var k: u64 = 0; k < 6; k += 1) {
        var pn: u64 = th_name(p, "a", k, "")
        params = append(p, params, node(p, N_PARAM, ln, pn, u64k, 0, 0, 0))
        if (fp != NIL) {
            var arg: u64 = node(p, N_NAME, 0, pn, 0, 0, 0, 0)
            if (!same_text(p, get(p, fp, 3), u64k)) {
                arg = node(p, N_CONVERT, 0, get(p, fp, 3), 0, arg, 0, 0)
            }
            args = append(p, args, arg)
            fp = get(p, fp, 7)
        }
    }
    var call: u64 = node(p, N_FNCALL, 0, get(p, f, 2), 0, args, 0, 0)
    var body: u64 = node(p, N_CALLSTMT, ln, 0, 0, call, 0, 0)
    var attrs: u64 = node(p, N_FATTR, 0, NIL, NIL, NIL, 0, node(p, N_FATTR2, 0, NONE, NONE, NONE, NIL, NIL))
    var w: u64 = node(p, N_FUNCTION, ln, name, NONE, params, body, attrs)
    vec_push_or_exit(u64, &l[0].fns, &p[0].heap, w)
    vec_push_or_exit(u64, &l[0].fmod, &p[0].heap, vget(&l[0].fmod, at))
    return name
}

fn th_integer(p: ptr<P>, k: u64) -> bool {
    var t: slice<u8> = text_of(p, k)
    return word_is(t, "u8") || word_is(t, "u16") || word_is(t, "u32") || word_is(t, "u64") || word_is(t, "i8") || word_is(t, "i16") || word_is(t, "i32") || word_is(t, "i64")
}

// threads._Rewriter.spawn : le bloc qui fait et lance le thread ; ce que Python refuse, refusé ici
fn th_spawn(p: ptr<P>, l: ptr<L>, spn: u64, head: u64) -> u64 {
    var ln: u64 = get(p, spn, 1)
    var lx: slice<u64> = vec_slice(u64, &l[0].exs)
    if (lx.len > 0) {
        unsupported("spawn dans un programme qui appelle la libc (threads.spawn : refusé)")
    }
    var at: u64 = 0
    if (l_fn(p, l, word_ref(p, "thread_make"), &at) == NONE || l_fn(p, l, word_ref(p, "thread_start"), &at) == NONE || l_fn(p, l, word_ref(p, "thread_join_all"), &at) == NONE) {
        unsupported("spawn sans import std.thread")
    }
    var ssize: u64 = NONE
    var op: u64 = get(p, spn, 5)
    while (op != NIL) {
        var on: slice<u8> = text_of(p, get(p, op, 2))
        if (!word_is(on, "stack")) {
            unsupported("spawn : une option autre que stack (pin : pas encore)")
        }
        ssize = get(p, op, 3)
        op = get(p, op, 7)
    }
    if (ssize == NONE || get(p, ssize, 0) != N_IMM) {
        unsupported("spawn : stack absent ou pas un nombre écrit")
    }
    var call: u64 = get(p, spn, 4)
    var f: u64 = l_fn(p, l, get(p, call, 2), &at)
    if (f == NONE || get(p, f, 3) != NONE) {
        unsupported("spawn d'autre chose qu'une fonction du programme sans résultat")
    }
    var np: u64 = 0
    var fp: u64 = get(p, f, 4)
    while (fp != NIL) {
        if (!th_integer(p, get(p, fp, 3)) && !kt_starts(p, get(p, fp, 3), "ptr<")) {
            unsupported("spawn : un paramètre ni entier ni pointeur")
        }
        np += 1
        fp = get(p, fp, 7)
    }
    var na: u64 = 0
    var a: u64 = get(p, call, 4)
    while (a != NIL) {
        na += 1
        a = get(p, a, 7)
    }
    if (np > 6 || na != np) {
        unsupported("spawn : plus de six paramètres, ou pas autant d'arguments")
    }
    var wname: u64 = th_wrapper(p, l, f, at)
    vec_push_or_exit(u64, &l[0].sps, &p[0].heap, node(p, N_PAIR, ln, get(p, f, 2), ssize, ln, 0, 0))
    var u64k: u64 = word_ref(p, "u64")
    var out: u64 = NIL
    var words: [u64; 6]
    for (var k: u64 = 0; k < 6; k += 1) {
        words[k] = NONE
    }
    fp = get(p, f, 4)
    a = get(p, call, 4)
    for (var k: u64 = 0; k < np; k += 1) {
        var an: u64 = a
        a = get(p, a, 7)
        set(p, an, 7, NIL)
        var pk: u64 = get(p, fp, 3)
        fp = get(p, fp, 7)
        var ak: u64 = get(p, an, 0)
        if ((ak == N_NAME || ak == N_IMM) && same_text(p, pk, u64k)) {
            words[k] = an
            continue
        }
        var temp: u64 = th_name(p, "spawn", ln, ".a")
        var tm: u64 = mark(p)
        put_ref(p, temp)
        put_number(p, k)
        temp = since(p, tm)
        out = append(p, out, node(p, N_VARDECL, ln, temp, pk, an, 0, 0))
        var tn: u64 = node(p, N_NAME, 0, temp, 0, 0, 0, 0)
        if (!same_text(p, pk, u64k)) {
            tn = node(p, N_CONVERT, 0, u64k, 0, tn, 0, 0)
        }
        words[k] = tn
    }
    var t: u64 = th_name(p, "spawn", ln, ".t")
    var a1: u64 = node(p, N_NAME, 0, head, 0, 0, 0, 0)
    var a2: u64 = node(p, N_IMM, get(p, ssize, 1), get(p, ssize, 2), get(p, ssize, 3), get(p, ssize, 4), get(p, ssize, 5), get(p, ssize, 6))
    var a3: u64 = node(p, N_REF, 0, 0, 0, node(p, N_NAME, 0, wname, 0, 0, 0, 0), 0, 0)
    set(p, a1, 7, a2)
    set(p, a2, 7, a3)
    var make: u64 = node(p, N_FNCALL, 0, word_ref(p, "thread_make"), 0, a1, 0, 0)
    out = append(p, out, node(p, N_VARDECL, ln, t, word_ref(p, "ptr<u64>"), make, 0, 0))
    for (var k: u64 = 0; k < 6; k += 1) {
        var word: u64 = words[k]
        if (word == NONE) {
            word = imm(p, 0)
        }
        var ix: u64 = node(p, N_INDEX, 0, t, NONE, imm(p, k), 0, 0)
        out = append(p, out, node(p, N_ASSIGN, ln, word_ref(p, ""), 0, ix, word, 0))
    }
    var start: u64 = node(p, N_FNCALL, 0, word_ref(p, "thread_start"), 0, node(p, N_NAME, 0, t, 0, 0, 0, 0), 0, 0)
    out = append(p, out, node(p, N_ASSIGN, ln, word_ref(p, ""), 0, node(p, N_NAME, 0, head, 0, 0, 0, 0), start, 0))
    var cond: u64 = node(p, N_COND, ln, word_ref(p, "=="), 0, imm(p, 1), imm(p, 1), 0)
    return node(p, N_IF, ln, NIL, 4, cond, out, NIL)
}

// x déclarée dans un bloc à l'intérieur de head (depth > 0 : pas au niveau du scope)
fn th_nested_decl(p: ptr<P>, head: u64, x: u64, depth: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && depth > 0 && same_text(p, get(p, k, 2), x)) {
            return 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> (fd + 8)) & 1) != 0 && th_nested_decl(p, get(p, k, fd), x, depth + 1)) {
                return 1
            }
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (th_nested_decl(p, get(p, am, 5), x, depth + 1)) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return 0
}

fn th_dotted(p: ptr<P>, x: u64) -> bool {
    var xt: slice<u8> = text_of(p, x)
    for (var i: u64 = 0; i < xt.len; i += 1) {
        if (xt[i] == '.') {
            return 1
        }
    }
    return 0
}

// threads._lends, en plus prudent : ce qu'un spawn prête (&x, &x[i], x) déclaré dans un bloc du
// scope, ou un defer dans un scope qui prête : refusés (Python refuse une partie de ces cas)
fn th_lends(p: ptr<P>, scope_body: u64, head: u64) {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_SPAWN) {
            var a: u64 = get(p, get(p, k, 4), 4)
            while (a != NIL) {
                var x: u64 = NONE
                if (get(p, a, 0) == N_NAME) {
                    x = get(p, a, 2)
                } else if (get(p, a, 0) == N_REF && get(p, get(p, a, 4), 0) == N_NAME) {
                    x = get(p, get(p, a, 4), 2)
                } else if (get(p, a, 0) == N_REF && get(p, get(p, a, 4), 0) == N_INDEX) {
                    x = get(p, get(p, a, 4), 2)
                }
                if (x != NONE) {
                    if (th_dotted(p, x) || th_nested_decl(p, scope_body, x, 0)) {
                        unsupported("spawn : il prête une variable d'un bloc du scope (threads._lends)")
                    }
                    if (th_has(p, scope_body, N_DEFER)) {
                        unsupported("spawn : un defer dans un scope qui prête une variable (threads._lends)")
                    }
                }
                a = get(p, a, 7)
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> (fd + 8)) & 1) != 0) {
                th_lends(p, scope_body, get(p, k, fd))
            }
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                th_lends(p, scope_body, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// les spawns du corps d'un scope (map_nodes : à toute profondeur hors d'un autre scope)
fn th_spawns(p: ptr<P>, l: ptr<L>, body: u64, head: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = body
    while (k != NIL) {
        var next: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        var kd: u64 = get(p, k, 0)
        if (kd == N_SPAWN) {
            k = th_spawn(p, l, k, head)
        } else if (kd == N_IF) {
            set(p, k, 5, th_spawns(p, l, get(p, k, 5), head))
            set(p, k, 6, th_spawns(p, l, get(p, k, 6), head))
        } else if (kd == N_WHILE || kd == N_LOOP) {
            set(p, k, 5, th_spawns(p, l, get(p, k, 5), head))
        } else if (kd == N_FOR || kd == N_FOREACH || kd == N_CFOR) {
            set(p, k, 6, th_spawns(p, l, get(p, k, 6), head))
        } else if (kd == N_DEFER || kd == N_SSTACK) {
            set(p, k, 4, th_spawns(p, l, get(p, k, 4), head))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                set(p, am, 5, th_spawns(p, l, get(p, am, 5), head))
                am = get(p, am, 7)
            }
        }
        out = append(p, out, k)
        k = next
    }
    return out
}

fn th_scope(p: ptr<P>, l: ptr<L>, sc: u64) -> u64 {
    var body: u64 = get(p, sc, 4)
    if (th_has(p, body, N_SCOPE)) {
        unsupported("un scope dans un scope")
    }
    var ln: u64 = get(p, sc, 1)
    var head: u64 = th_name(p, "scope", ln, ".threads")
    if (th_has(p, body, N_SPAWN)) {
        th_lends(p, body, body)
        body = th_spawns(p, l, body, head)
    }
    var decl: u64 = node(p, N_VARDECL, ln, head, word_ref(p, "ptr<u64>"), imm(p, 0), 0, 0)
    var arg: u64 = node(p, N_NAME, 0, head, 0, 0, 0, 0)
    var call: u64 = node(p, N_FNCALL, 0, word_ref(p, "thread_join_all"), 0, arg, 0, 0)
    var cs: u64 = node(p, N_CALLSTMT, get(p, sc, 5), 0, 0, call, 0, 0)
    var join: u64 = node(p, N_DEFER, ln, 0, 0, cs, 0, 0)
    set(p, decl, 7, join)
    set(p, join, 7, body)
    var cond: u64 = node(p, N_COND, ln, word_ref(p, "=="), 0, imm(p, 1), imm(p, 1), 0)
    return node(p, N_IF, ln, NIL, 4, cond, decl, NIL)   // block=True : sans test
}

fn th_block(p: ptr<P>, l: ptr<L>, head: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var next: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        var kd: u64 = get(p, k, 0)
        if (kd == N_SCOPE) {
            k = th_scope(p, l, k)
        } else if (kd == N_SPAWN) {
            unsupported("spawn hors d'un scope")
        } else if (kd == N_IF) {
            set(p, k, 5, th_block(p, l, get(p, k, 5)))
            set(p, k, 6, th_block(p, l, get(p, k, 6)))
        } else if (kd == N_WHILE || kd == N_LOOP) {
            set(p, k, 5, th_block(p, l, get(p, k, 5)))
        } else if (kd == N_FOR || kd == N_FOREACH || kd == N_CFOR) {
            set(p, k, 6, th_block(p, l, get(p, k, 6)))
        } else if (kd == N_DEFER) {
            set(p, k, 4, th_block(p, l, get(p, k, 4)))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                set(p, am, 5, th_block(p, l, get(p, am, 5)))
                am = get(p, am, 7)
            }
        }
        out = append(p, out, k)
        k = next
    }
    return out
}

// sur l.fns : tous les modules (p ne tient que le dernier lu)
fn threads_all(p: ptr<P>, l: ptr<L>) {
    var ts: slice<u64> = vec_slice(u64, &l[0].tst)   // un test n'est pas abaissé, mais ses spawns et
    for (var j: u64 = 0; j < ts.len; j += 1) {        // ses parallel for font des fonctions (__spawn_f)
        if (th_has(p, get(p, ts[j], 5), N_SPAWN) || th_has(p, get(p, ts[j], 5), N_PARALLEL)) {
            unsupported("un spawn ou un parallel for dans un test (threads.rewrite : ses fonctions __spawn_f, pas encore)")
        }
    }
    var fs0: slice<u64> = vec_slice(u64, &l[0].fns)
    var nf: u64 = fs0.len                      // les __spawn_f s'ajoutent au bout
    for (var j: u64 = 0; j < nf; j += 1) {
        var fj: u64 = vget(&l[0].fns, j)
        if (th_has(p, get(p, fj, 5), N_SCOPE) || th_has(p, get(p, fj, 5), N_SPAWN)) {
            if (th_has(p, get(p, fj, 5), N_SPAWN) && vget(&l[0].fmod, j) != NONE) {
                unsupported("un spawn dans un module importé (son avertissement nomme son fichier)")
            }
            set(p, fj, 5, th_block(p, l, get(p, fj, 5)))
        }
    }
    var fs1: slice<u64> = vec_slice(u64, &l[0].fns)
    for (var i: u64 = 0; i < l[0].nm; i += 1) {   // la vue fusionnée finissait au bout : les __spawn_f en sont
        if (l[0].f1[i] == nf) {
            l[0].f1[i] = fs1.len
        }
    }
}

// defer.rewrite : chaque fonction avec ses defers copiés avant les sorties
fn defer_all(p: ptr<P>, l: ptr<L>) {
    var fs: slice<u64> = vec_slice(u64, &l[0].fns)       // tous les modules : p ne tient que le dernier lu
    for (var j: u64 = 0; j < fs.len; j += 1) {
        var fnode: u64 = fs[j]
        var body: u64 = get(p, fnode, 5)
        var first: u64 = NIL
        var found: u64 = defer_scan(p, body, &first)
        if ((found & 1) != 0) {
            if ((found & 2) != 0) {
                var m: u64 = mark(p)
                put_str(p, "defer dans ")
                put_str(p, text_of(p, get(p, fnode, 2)))
                put_str(p, ", une fonction à labels ou goto : un saut sortirait du bloc sans le defer")
                var msg: slice<u8> = text_of(p, since(p, m))
                refuse_line(p, get(p, first, 1), msg)
            }
            var seen: u64 = NIL
            var pr: u64 = get(p, fnode, 4)
            while (pr != NIL) {
                seen = node(p, N_PAIR, 0, get(p, pr, 2), 0, seen, 0, 0)
                pr = get(p, pr, 7)
            }
            var active: u64 = NIL
            defer_later(p, body, &seen, &active)
            later_report(p, active)
            set(p, fnode, 5, defer_block(p, fnode, body, NIL, 0))
        }
    }
}

// --- views.py : un pointeur qui ne nomme qu'une place d'un autre (var e: ptr<f32> = ptr<f32>(u64(p) + 16),
// var d: ptr<u64> = p, &p[i]) est replié dans les accès par Python (views.fold, views.aliases sur
// aarch64) : fold_views plus bas ; ce que le sur-ensemble voit et que fold_views ne décide pas : refusé

// ptr<T>, T un nombre (views._scalar)
fn scalar_ptr(p: ptr<P>, kind: u64) -> bool {
    var el: u64 = ptr_elem(p, kind)
    if (el == NONE) {
        return 0
    }
    if (int_bits(p, el) != 0) {
        return 1
    }
    var et: slice<u8> = text_of(p, el)
    return word_is(et, "f32") || word_is(et, "f64") || word_is(et, "bool")
}

// combien de fois t est écrit dans ces instructions (views._candidates : une déclaration avec valeur 1,
// sans valeur ou sur un paramètre 2, une affectation 1)
fn vw_writes(p: ptr<P>, e: u64, t: u64, param: u64, chain: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), t)) {
            if (get(p, k, 4) != NIL && param == 0) {
                n += 1
            } else {
                n += 2
            }
        }
        if (kd == N_ASSIGN) {
            var tg: u64 = get(p, k, 4)
            if (get(p, tg, 0) == N_NAME && same_text(p, get(p, tg, 2), t)) {
                n += 1
            }
            if (get(p, tg, 0) == N_VALUES) {
                var it: u64 = get(p, tg, 4)
                while (it != NIL) {
                    if (get(p, it, 0) == N_NAME && same_text(p, get(p, it, 2), t)) {
                        n += 1
                    }
                    it = get(p, it, 7)
                }
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                n += vw_writes(p, get(p, k, fd), t, param, 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                n += vw_writes(p, get(p, k, fd), t, param, 1)
            }
        }
        if (kd == N_FOREACH) {
            n += vw_writes(p, get(p, k, 6), t, param, 1)
        }
        if (chain == 0) {
            return n
        }
        k = get(p, k, 7)
    }
    return n
}

// &t quelque part (exprs.address_taken)
fn vw_addressed(p: ptr<P>, e: u64, t: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_REF && get(p, get(p, k, 4), 0) == N_NAME && same_text(p, get(p, get(p, k, 4), 2), t)) {
            return 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (vw_addressed(p, get(p, k, fd), t, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (vw_addressed(p, get(p, k, fd), t, 1)) {
                    return 1
                }
            }
        }
        if ((kd == N_FOREACH || kd == N_CFOR) && vw_addressed(p, get(p, k, 6), t, 1)) {
            return 1
        }
        if ((kd == N_SCOPE || kd == N_DEFER) && vw_addressed(p, get(p, k, 4), t, 1)) {
            return 1
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// le type de t : la dernière déclaration (dans tout le corps), sinon le paramètre ; NONE
fn vw_kind(p: ptr<P>, e: u64, t: u64, chain: u64) -> u64 {
    var found: u64 = NONE
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), t)) {
            found = get(p, k, 3)
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            var inner: u64 = NONE
            if (((rr >> fd) & 1) != 0) {
                inner = vw_kind(p, get(p, k, fd), t, 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                inner = vw_kind(p, get(p, k, fd), t, 1)
            }
            if (inner != NONE) {
                found = inner
            }
        }
        if (chain == 0) {
            return found
        }
        k = get(p, k, 7)
    }
    return found
}

fn vw_param(p: ptr<P>, f: u64, t: u64) -> u64 {
    var pr: u64 = get(p, f, 4)
    while (pr != NIL) {
        if (same_text(p, get(p, pr, 2), t)) {
            return pr
        }
        pr = get(p, pr, 7)
    }
    return NIL
}

// t écrit une fois, jamais par &t, déclaré au niveau du corps ou paramètre : fixed & top
fn vw_fixed_top(p: ptr<P>, f: u64, body: u64, t: u64) -> bool {
    var prm: u64 = vw_param(p, f, t)
    var isp: u64 = 0
    if (prm != NIL) {
        isp = 1
    }
    var w: u64 = isp + vw_writes(p, body, t, isp, 1)
    if (w != 1 || vw_addressed(p, body, t, 1)) {
        return 0
    }
    if (isp == 1) {
        return 1
    }
    var k: u64 = body
    while (k != NIL) {
        if (get(p, k, 0) == N_VARDECL && same_text(p, get(p, k, 2), t)) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

fn vw_kind_of(p: ptr<P>, f: u64, body: u64, t: u64) -> u64 {
    var kd: u64 = vw_kind(p, body, t, 1)
    if (kd != NONE) {
        return kd
    }
    var prm: u64 = vw_param(p, f, t)
    if (prm != NIL) {
        return get(p, prm, 3)
    }
    return NONE
}

// u64(p) dans une suite de BinOp : le nom p (views._integers), NONE s'il n'y en a pas un seul
fn vw_root(p: ptr<P>, e: u64, count: ptr<u64>) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_CONVERT && get(p, get(p, e, 4), 0) == N_NAME) {
        var ct: slice<u8> = text_of(p, get(p, e, 2))
        if (word_is(ct, "u64")) {
            count[0] += 1
            return get(p, get(p, e, 4), 2)
        }
    }
    if (kd == N_BINOP) {
        var a: u64 = vw_root(p, get(p, e, 4), count)
        var b: u64 = vw_root(p, get(p, e, 5), count)
        if (a != NONE) {
            return a
        }
        return b
    }
    return NONE
}

// u64(p) + c ou u64(p) - c, c une constante non nulle : une vue décalée (views.aliases n'en veut pas)
fn vw_offset(p: ptr<P>, init: u64) -> bool {
    if (get(p, init, 0) != N_BINOP) {
        return 0
    }
    var op: slice<u8> = text_of(p, get(p, init, 2))
    if (!word_is(op, "+") && !word_is(op, "-")) {
        return 0
    }
    var lhs: u64 = get(p, init, 4)
    var rhs: u64 = get(p, init, 5)
    if (get(p, lhs, 0) != N_CONVERT || get(p, get(p, lhs, 4), 0) != N_NAME) {
        return 0
    }
    return get(p, rhs, 0) == N_IMM && get(p, rhs, 2) != 0
}

// une déclaration que views._view lirait comme root + index * scale + disp : refusée
fn vw_decl(p: ptr<P>, f: u64, body: u64, k: u64, a64: u64, als: ptr<u64>) {
    var kind: u64 = get(p, k, 3)
    var init: u64 = get(p, k, 4)
    if (init == NIL || !scalar_ptr(p, kind)) {
        return
    }
    if (!vw_fixed_top_any(p, f, body, get(p, k, 2))) {
        return
    }
    if (get(p, init, 0) == N_CONVERT && same_text(p, get(p, init, 2), kind)) {
        init = get(p, init, 4)
    }
    var root: u64 = NONE
    var ik: u64 = get(p, init, 0)
    if (ik == N_NAME) {
        root = get(p, init, 2)
    } else if (ik == N_REF && get(p, get(p, init, 4), 0) == N_INDEX && get(p, get(p, init, 4), 3) == NONE) {
        root = get(p, get(p, init, 4), 2)
    } else {
        var count: u64 = 0
        root = vw_root(p, init, &count)
        if (count != 1) {
            return
        }
    }
    if (root == NONE || !scalar_ptr(p, vw_kind_of(p, f, body, root))) {
        return
    }
    if (!vw_fixed_top(p, f, body, root)) {
        return
    }
    var v: [u64; 5]
    if (fd_view(p, f, body, k, &v[0])) {       // une vue que views.fold n'a pas prise (ses usages)
        if (a64 == 1 && v[2] == NONE && v[4] == 0 && !th_has(p, body, N_INSTR) && !th_has(p, body, N_LABEL) && !th_has(p, body, N_GOTO)) {
            als[0] = node(p, N_PAIR, 0, get(p, k, 2), v[0], als[0], get(p, k, 3), 0)   // views.aliases : d -> (root, type de d)
        }
        return
    }
    if (vw_bare(p, body, get(p, k, 2), 1)) {  // lue comme une valeur : views._Uses la garde
        if (a64 == 0 || vw_offset(p, init)) {  // aarch64 : views.aliases fond celles sans décalage
            return                             // (u64(p) + c, c != 0 : un décalage, pas un alias)
        }
    }
    unsupported("un pointeur qui ne nomme qu'une place d'un autre (views.py) : pas encore")
}

// t lue ailleurs que comme base d'un accès t[i] (views._Uses.refused : le nom seul)
fn vw_bare(p: ptr<P>, e: u64, t: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_NAME && same_text(p, get(p, k, 2), t)) {
            return 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (vw_bare(p, get(p, k, fd), t, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (vw_bare(p, get(p, k, fd), t, 1)) {
                    return 1
                }
            }
        }
        if ((kd == N_FOREACH || kd == N_CFOR) && vw_bare(p, get(p, k, 6), t, 1)) {
            return 1
        }
        if ((kd == N_SCOPE || kd == N_DEFER) && vw_bare(p, get(p, k, 4), t, 1)) {
            return 1
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// la vue elle-même : écrite une fois, jamais par &, où qu'elle soit déclarée (fixed)
fn vw_fixed_top_any(p: ptr<P>, f: u64, body: u64, t: u64) -> bool {
    if (vw_param(p, f, t) != NIL) {
        return 0
    }
    if (vw_writes(p, body, t, 0, 1) != 1) {
        return 0
    }
    return !vw_addressed(p, body, t, 1)
}

fn vw_aliased(p: ptr<P>, als: u64, t: u64) -> bool {
    var k: u64 = als
    while (k != NIL) {
        if (same_text(p, get(p, k, 2), t)) {
            return 1
        }
        k = get(p, k, 4)
    }
    return 0
}

// views._undeclared : les déclarations des alias retirées, à toute profondeur
fn vw_undeclared(p: ptr<P>, head: u64, als: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var next: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && vw_aliased(p, als, get(p, k, 2))) {
            k = next
            continue
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> (fd + 8)) & 1) != 0) {
                set(p, k, fd, vw_undeclared(p, get(p, k, fd), als))
            }
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                set(p, am, 5, vw_undeclared(p, get(p, am, 5), als))
                am = get(p, am, 7)
            }
        }
        out = append(p, out, k)
        k = next
    }
    return out
}

fn vw_scan(p: ptr<P>, f: u64, body: u64, e: u64, chain: u64, a64: u64, als: ptr<u64>) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            vw_decl(p, f, body, k, a64, als)
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                vw_scan(p, f, body, get(p, k, fd), 0, a64, als)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                vw_scan(p, f, body, get(p, k, fd), 1, a64, als)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// --- views.fold : un pointeur qui ne nomme qu'une place d'un autre, replié dans ses accès ---------
//
// var e: ptr<f32> = ptr<f32>(u64(p) + n - 16), e jamais écrit ensuite, lu seulement comme base
// d'accès qui tiennent dans une adresse : e[k] devient f32@p[n + 4 * k - 16] (des octets), la
// déclaration disparaît (views._candidates, _view, _Uses, _moved, _without). Sur aarch64 seulement
// ce qui y coûte moins (_cheap). Ce que ce port ne sait pas décider exactement est refusé.

// la taille d'un élément (exprs.ELEM_SIZE)
fn fd_size(p: ptr<P>, t: u64) -> u64 {
    var b: u64 = int_bits(p, t)
    if (b != 0) {
        return b >> 3
    }
    var tt: slice<u8> = text_of(p, t)
    if (word_is(tt, "f32")) {
        return 4
    }
    if (word_is(tt, "f64")) {
        return 8
    }
    return 1                                   // bool
}

// u64(p) dans une suite de BinOp lu comme le nom p (views._integers) ; roots : les p trouvés
fn fd_integers(p: ptr<P>, e: u64, roots: ptr<u64>, nr: ptr<u64>) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_CONVERT && get(p, get(p, e, 4), 0) == N_NAME) {
        var ct: slice<u8> = text_of(p, get(p, e, 2))
        if (word_is(ct, "u64")) {
            if (nr[0] < 4) {
                roots[nr[0]] = get(p, get(p, e, 4), 2)
            }
            nr[0] += 1
            return get(p, e, 4)
        }
    }
    if (kd == N_BINOP) {
        var l: u64 = fd_integers(p, get(p, e, 4), roots, nr)
        var r: u64 = fd_integers(p, get(p, e, 5), roots, nr)
        return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), l, r, get(p, e, 6))
    }
    return e
}

fn fd_word(p: ptr<P>, kind: u64) -> bool {
    if (kind == NONE) {
        return 0
    }
    var kt: slice<u8> = text_of(p, kind)
    return word_is(kt, "u64") || word_is(kt, "i64")
}

fn fd_scale_ok(c: u64) -> bool {
    return c == 1 || c == 2 || c == 4 || c == 8
}

// la déclaration k : une vue (views._candidates et _view) ? v : racine, élément, indice ou NONE,
// échelle, déplacement (complément à deux)
fn fd_view(p: ptr<P>, f: u64, body: u64, k: u64, v: ptr<u64>) -> bool {
    var kind: u64 = get(p, k, 3)
    var init: u64 = get(p, k, 4)
    if (init == NIL || !scalar_ptr(p, kind)) {
        return 0
    }
    if (!vw_fixed_top_any(p, f, body, get(p, k, 2))) {
        return 0
    }
    if (get(p, init, 0) == N_CONVERT && same_text(p, get(p, init, 2), kind)) {
        init = get(p, init, 4)
    }
    var names: [u64; 8]
    var coefs: [u64; 8]
    var nn: u64 = 0
    var kk: u64 = 0
    var root: u64 = NONE
    var ik: u64 = get(p, init, 0)
    if (ik == N_NAME) {
        root = get(p, init, 2)
        if (!scalar_ptr(p, vw_kind_of(p, f, body, root))) {
            return 0
        }
    } else if (ik == N_REF && get(p, get(p, init, 4), 0) == N_INDEX && get(p, get(p, init, 4), 3) == NONE) {
        var ix: u64 = get(p, init, 4)
        root = get(p, ix, 2)
        var bk: u64 = vw_kind_of(p, f, body, root)
        if (!scalar_ptr(p, bk)) {
            return 0
        }
        var size: u64 = fd_size(p, ptr_elem(p, bk))
        if (!affine_of(p, get(p, ix, 4), &names[0], &coefs[0], &nn, &kk, 1)) {
            return 0
        }
        for (var j: u64 = 0; j < nn; j += 1) {
            coefs[j] = coefs[j] * size
        }
        kk = kk * size
    } else {
        var roots: [u64; 4]
        var nr: u64 = 0
        var e2: u64 = fd_integers(p, init, &roots[0], &nr)
        if (nr != 1 || !affine_of(p, e2, &names[0], &coefs[0], &nn, &kk, 1)) {
            return 0
        }
        root = roots[0]
        if (!scalar_ptr(p, vw_kind_of(p, f, body, root))) {
            return 0
        }
        var found: u64 = 0
        for (var j: u64 = 0; j < nn; j += 1) {
            if (same_text(p, names[j], root)) {
                if (coefs[j] != 1) {
                    return 0
                }
                coefs[j] = 0
                found = 1
            }
        }
        if (found == 0) {
            return 0
        }
    }
    var index: u64 = NONE
    var scale: u64 = 1
    var count: u64 = 0
    for (var j: u64 = 0; j < nn; j += 1) {
        if (coefs[j] != 0) {
            count += 1
            index = names[j]
            scale = coefs[j]
        }
    }
    if (count > 1) {
        return 0
    }
    if (count == 1 && (!fd_word(p, vw_kind_of(p, f, body, index)) || !fd_scale_ok(scale))) {
        return 0
    }
    if (!vw_fixed_top(p, f, body, root)) {
        return 0
    }
    if (index != NONE && !vw_fixed_top(p, f, body, index)) {
        return 0
    }
    v[0] = root
    v[1] = ptr_elem(p, kind)
    v[2] = index
    v[3] = scale
    v[4] = kk
    return 1
}

fn fd_fits32(d: u64) -> bool {
    return d < 0x80000000 || d >= 0xFFFFFFFF80000000
}

// e (base[k], base une vue v) relatif à la racine (views._moved) : un nouvel N_INDEX, NONE s'il ne
// tient pas dans une adresse
fn fd_moved(p: ptr<P>, e: u64, v: ptr<u64>) -> u64 {
    var byte: u64 = NONE
    var fld: u64 = get(p, e, 3)
    if (fld != NONE) {
        var ft: slice<u8> = text_of(p, fld)
        if (ft.len < 2 || ft[0] != '@') {
            return NONE
        }
        byte = word_ref(p, ft[1..ft.len])
    }
    var names: [u64; 8]
    var coefs: [u64; 8]
    var nn: u64 = 0
    var kk: u64 = 0
    if (!affine_of(p, get(p, e, 4), &names[0], &coefs[0], &nn, &kk, 1)) {
        return NONE
    }
    var size: u64 = 1
    if (byte == NONE) {
        size = fd_size(p, v[1])
    }
    var on: [u64; 8]                           // {n: c * size, c != 0}, dans l'ordre
    var oc: [u64; 8]
    var m: u64 = 0
    for (var j: u64 = 0; j < nn; j += 1) {
        if (coefs[j] != 0) {
            on[m] = names[j]
            oc[m] = coefs[j] * size
            m += 1
        }
    }
    if (v[2] != NONE) {
        var at: u64 = NONE
        for (var j: u64 = 0; j < m; j += 1) {
            if (same_text(p, on[j], v[2])) {
                at = j
            }
        }
        if (at == NONE) {
            on[m] = v[2]
            oc[m] = v[3]
            m += 1
        } else {
            oc[at] += v[3]
        }
        for (var j: u64 = 0; j < m; j += 1) {
            if (!fd_scale_ok(oc[j])) {
                return NONE
            }
        }
    }
    var disp: u64 = kk * size + v[4]
    if (m > 1 || !fd_fits32(disp)) {
        return NONE
    }
    var index: u64 = imm(p, disp)
    if (m == 1) {
        index = node(p, N_NAME, 0, on[0], 0, 0, 0, 0)
        if (oc[0] != 1) {
            index = node(p, N_BINOP, 0, word_ref(p, "*"), 0, index, imm(p, oc[0]), 0)
        }
        if (disp != 0) {
            if ((disp >> 63) == 0) {
                index = node(p, N_BINOP, 0, word_ref(p, "+"), 0, index, imm(p, disp), 0)
            } else {
                index = node(p, N_BINOP, 0, word_ref(p, "-"), 0, index, imm(p, 0 - disp), 0)
            }
        }
    }
    var fm: u64 = mark(p)
    put_byte(p, '@')
    if (byte != NONE) {
        put_ref(p, byte)
    } else {
        put_ref(p, v[1])
    }
    return node(p, N_INDEX, get(p, e, 1), v[0], since(p, fm), index, 0, 0)
}

// les vues trouvées dans une fonction (au plus 16) : nom, racine, élément, indice, échelle, déplacement,
// refusée, accès comptés, un accès à indice non constant
struct FD {
    n: u64
    name: [u64; 16]
    v: [u64; 80]
    refused: [u64; 16]
    nat: [u64; 16]
    nonimm: [u64; 16]
    calls: u64
    unsure: u64
}

fn fd_find(p: ptr<P>, d: ptr<FD>, t: u64) -> u64 {
    for (var j: u64 = 0; j < d[0].n; j += 1) {
        if (same_text(p, d[0].name[j], t)) {
            return j
        }
    }
    return NONE
}

fn fd_refuse_name(p: ptr<P>, d: ptr<FD>, t: u64) {
    var j: u64 = fd_find(p, d, t)
    if (j != NONE) {
        d[0].refused[j] = 1
    }
}

// views._Uses.visit : les vues lues autrement que comme base d'un accès qui tient dans une adresse
fn fd_uses(p: ptr<P>, d: ptr<FD>, e: u64, chain: u64, inloop: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var j: u64 = NONE
        if (kd == N_INDEX) {
            j = fd_find(p, d, get(p, k, 2))
        }
        if (j != NONE) {
            d[0].nat[j] += 1
            if (get(p, get(p, k, 4), 0) != N_IMM) {
                d[0].nonimm[j] = 1
            }
            if ((d[0].v[j * 5 + 2] != NONE && (inloop == 1 || d[0].calls == 1)) || fd_moved(p, k, &d[0].v[j * 5]) == NONE) {
                d[0].refused[j] = 1
            }
            fd_uses(p, d, get(p, k, 4), 0, inloop)
        } else {
            if (kd == N_NAME || kd == N_INDEX || kd == N_RANGE || kd == N_FNCALL || kd == N_FOREACH || kd == N_BIND || kd == N_CLET || kd == N_LABEL) {
                fd_refuse_name(p, d, get(p, k, 2))   // un nom ailleurs : un argument, une variable d'appel
            }
            var lp: u64 = inloop
            if (kd == N_LOOP || kd == N_WHILE || kd == N_FOR) {
                lp = 1
            }
            var rr: u64 = child_roles(kd)
            if (rr == NONE) {
                rr = 0
                if (kd == N_FOREACH || kd == N_CFOR) {
                    rr = (1 << 4) | (1 << 5) | (1 << 14)
                } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                    rr = 1 << 12
                } else if (kd != N_MODE) {
                    d[0].unsure = 1            // une instruction que ce parcours ne connaît pas
                }
            }
            for (var fd: u64 = 2; fd < 7; fd += 1) {
                if (((rr >> fd) & 1) != 0) {
                    fd_uses(p, d, get(p, k, fd), 0, lp)
                } else if (((rr >> (fd + 8)) & 1) != 0) {
                    fd_uses(p, d, get(p, k, fd), 1, lp)
                }
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// les déclarations de toute profondeur (_statements), dans d si ce sont des vues
fn fd_collect(p: ptr<P>, f: u64, body: u64, e: u64, chain: u64, d: ptr<FD>) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            var v: [u64; 5]
            if (fd_view(p, f, body, k, &v[0])) {
                if (d[0].n == 16) {
                    unsupported("plus de 16 vues dans une fonction (views.fold)")
                }
                var j: u64 = d[0].n
                d[0].name[j] = get(p, k, 2)
                for (var q: u64 = 0; q < 5; q += 1) {
                    d[0].v[j * 5 + q] = v[q]
                }
                d[0].refused[j] = 0
                d[0].nat[j] = 0
                d[0].nonimm[j] = 0
                d[0].n += 1
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 14)
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> (fd + 8)) & 1) != 0) {
                fd_collect(p, f, body, get(p, k, fd), 1, d)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// views._without : les accès relatifs aux racines, les déclarations des vues retirées
fn fd_without(p: ptr<P>, d: ptr<FD>, keep: u64, head: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var next: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            var j: u64 = fd_find(p, d, get(p, k, 2))
            if (j != NONE && ((keep >> j) & 1) != 0) {
                k = next
                continue
            }
        }
        fd_rewrite(p, d, keep, k)
        out = append(p, out, k)
        k = next
    }
    return out
}

fn fd_rewrite(p: ptr<P>, d: ptr<FD>, keep: u64, k: u64) {
    if (k == NIL || k == NONE) {
        return
    }
    var kd: u64 = get(p, k, 0)
    if (kd == N_INDEX) {
        var j: u64 = fd_find(p, d, get(p, k, 2))
        if (j != NONE && ((keep >> j) & 1) != 0) {
            fd_rewrite(p, d, keep, get(p, k, 4))
            var mv: u64 = fd_moved(p, k, &d[0].v[j * 5])
            set(p, k, 2, get(p, mv, 2))
            set(p, k, 3, get(p, mv, 3))
            set(p, k, 4, get(p, mv, 4))
            return
        }
    }
    var rr: u64 = child_roles(kd)
    if (rr == NONE) {
        rr = 0
        if (kd == N_FOREACH || kd == N_CFOR) {
            rr = (1 << 4) | (1 << 5) | (1 << 14)
        } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
            rr = 1 << 12
        }
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0) {
            fd_rewrite(p, d, keep, get(p, k, fd))
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            set(p, k, fd, fd_without(p, d, keep, get(p, k, fd)))
        }
    }
}

// exprs.fn_calls : un appel (seul, valeur d'un =, rendu), pas tail
fn fd_calls(p: ptr<P>, e: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var fcall: u64 = call_of(p, k)
        if (fcall != NIL && !tail_call(p, fcall)) {
            return 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 14)
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> (fd + 8)) & 1) != 0 && fd_calls(p, get(p, k, fd), 1)) {
                return 1
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// overflow(wrap) { } : le mode par défaut (sema : fn.overflow), seul accepté ; check, bounds : pas encore
fn wrap_mode(p: ptr<P>, k: u64) {
    var wt: slice<u8> = text_of(p, get(p, k, 2))
    var mt: slice<u8> = text_of(p, get(p, k, 3))
    if (!word_is(wt, "OverflowMode") || (!word_is(mt, "wrap") && !word_is(mt, "end"))) {
        unsupported("un mode overflow(check) ou bounds(...)")
    }
}

// un mode @overflow quelque part (views.fold n'y touche pas)
fn fd_overflow(p: ptr<P>, e: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_MODE) {
            var wt: slice<u8> = text_of(p, get(p, k, 2))
            if (!word_is(wt, "BoundsMode")) {
                return 1
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 14)
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> (fd + 8)) & 1) != 0 && fd_overflow(p, get(p, k, fd), 1)) {
                return 1
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// views.fold : un niveau à la fois (une vue d'une vue), sa racine d'abord
fn fold_views(p: ptr<P>, f: u64, body: u64, a64: u64) -> u64 {
    if (th_has(p, body, N_INSTR) || th_has(p, body, N_LABEL) || th_has(p, body, N_GOTO) || fd_overflow(p, body, 1)) {
        return body
    }
    var b: u64 = body
    for (var round: u64 = 0; round < 16; round += 1) {
        var ds: FD
        var d: ptr<FD> = &ds
        d[0].n = 0
        d[0].unsure = 0
        fd_collect(p, f, b, b, 1, d)
        if (d[0].n == 0) {
            return b
        }
        d[0].calls = 0
        if (fd_calls(p, b, 1)) {
            d[0].calls = 1
        }
        fd_uses(p, d, b, 1, 0)
        if (d[0].unsure == 1) {
            unsupported("views.fold : une instruction que ce parcours ne connaît pas")
        }
        var good: u64 = 0
        for (var j: u64 = 0; j < d[0].n; j += 1) {
            var ok: u64 = 1 - d[0].refused[j]
            if (ok == 1 && a64 == 1) {         // _cheap
                if (d[0].nonimm[j] == 1) {
                    ok = 0
                } else if (d[0].v[j * 5 + 2] == NONE) {
                    var disp: u64 = d[0].v[j * 5 + 4]
                    if (disp == 0 || disp >= 4096 || (disp & 15) != 0) {
                        ok = 0
                    }
                } else if (d[0].v[j * 5 + 3] != 1 || d[0].nat[j] != 1) {
                    ok = 0
                }
            }
            if (ok == 1) {
                good = good | (1 << j)
            }
        }
        var keep: u64 = 0
        for (var j: u64 = 0; j < d[0].n; j += 1) {
            if (((good >> j) & 1) != 0) {
                var r: u64 = fd_find(p, d, d[0].v[j * 5])
                if (r == NONE || ((good >> r) & 1) == 0) {
                    keep = keep | (1 << j)
                }
            }
        }
        if (keep == 0) {
            return b
        }
        b = fd_without(p, d, keep, b)
    }
    unsupported("views.fold : trop de niveaux")
    return b
}

// --- ?ptr<T> (nulls.py) : testé avant usage, puis un ptr<T> partout -------------------------------
// Les ensembles de variables testées non nulles : une chaîne de N_PAIR (a nom, c suivant), NIL vide ;
// NONE : un point que rien n'atteint (le None de nulls._Body.block).

struct NB {
    fname: u64              // ce que montrent les erreurs : le nom de la fonction, ou test « nom »
    ftest: u64              // 1 : un test (fname est le nom du test)
    ret: u64                // le type du résultat, ou NONE
    kinds: u64              // N_PAIR (a nom, b type, c suivant), la dernière déclaration en tête
    body: u64               // le corps (taken : &x)
    line: u64
    wk: u64                 // où va la valeur donnée (nl_where) : wk, wa, wb
    wa: u64
    wb: u64
}

fn ks_has(p: ptr<P>, s: u64, t: u64) -> bool {
    if (s == NONE) {
        return 0
    }
    var k: u64 = s
    while (k != NIL) {
        if (same_text(p, get(p, k, 2), t)) {
            return 1
        }
        k = get(p, k, 4)
    }
    return 0
}

fn ks_add(p: ptr<P>, s: u64, t: u64) -> u64 {
    if (ks_has(p, s, t)) {
        return s
    }
    return node(p, N_PAIR, 0, t, 0, s, 0, 0)
}

fn ks_without(p: ptr<P>, s: u64, t: u64) -> u64 {
    if (s == NONE || !ks_has(p, s, t)) {
        return s
    }
    var out: u64 = NIL
    var k: u64 = s
    while (k != NIL) {
        if (!same_text(p, get(p, k, 2), t)) {
            out = node(p, N_PAIR, 0, get(p, k, 2), 0, out, 0, 0)
        }
        k = get(p, k, 4)
    }
    return out
}

fn ks_union(p: ptr<P>, a: u64, b: u64) -> u64 {
    var out: u64 = a
    var k: u64 = b
    while (k != NIL) {
        out = ks_add(p, out, get(p, k, 2))
        k = get(p, k, 4)
    }
    return out
}

fn ks_inter(p: ptr<P>, a: u64, b: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = a
    while (k != NIL) {
        if (ks_has(p, b, get(p, k, 2))) {
            out = node(p, N_PAIR, 0, get(p, k, 2), 0, out, 0, 0)
        }
        k = get(p, k, 4)
    }
    return out
}

// nulls._meet : None d'un côté, l'autre
fn ks_meet(p: ptr<P>, a: u64, b: u64) -> u64 {
    if (a == NONE) {
        return b
    }
    if (b == NONE) {
        return a
    }
    return ks_inter(p, a, b)
}

// t affecté ou déclaré dans ces nœuds (nulls._assigned)
fn na_assigned(p: ptr<P>, e: u64, t: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), t)) {
            return 1
        }
        if (kd == N_ASSIGN) {
            var tg: u64 = get(p, k, 4)
            if (get(p, tg, 0) == N_NAME && same_text(p, get(p, tg, 2), t)) {
                return 1
            }
            if (get(p, tg, 0) == N_VALUES) {
                var it: u64 = get(p, tg, 4)
                while (it != NIL) {
                    if (get(p, it, 0) == N_NAME && same_text(p, get(p, it, 2), t)) {
                        return 1
                    }
                    it = get(p, it, 7)
                }
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (na_assigned(p, get(p, k, fd), t, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (na_assigned(p, get(p, k, fd), t, 1)) {
                    return 1
                }
            }
        }
        if ((kd == N_FOREACH || kd == N_CFOR) && na_assigned(p, get(p, k, 6), t, 1)) {
            return 1
        }
        if ((kd == N_SCOPE || kd == N_DEFER) && na_assigned(p, get(p, k, 4), t, 1)) {
            return 1
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// known moins ce que body affecte
fn ks_minus_assigned(p: ptr<P>, s: u64, body: u64) -> u64 {
    if (s == NONE) {
        return s
    }
    var out: u64 = NIL
    var k: u64 = s
    while (k != NIL) {
        if (!na_assigned(p, body, get(p, k, 2), 1)) {
            out = node(p, N_PAIR, 0, get(p, k, 2), 0, out, 0, 0)
        }
        k = get(p, k, 4)
    }
    return out
}

// --- les types ---------------------------------------------------------------------------------

fn kt_starts(p: ptr<P>, k: u64, w: slice<u8>) -> bool {
    if (k == NONE || k == NIL) {
        return 0
    }
    var t: slice<u8> = text_of(p, k)
    if (t.len < w.len) {
        return 0
    }
    for (var j: u64 = 0; j < w.len; j += 1) {
        if (t[j] != w[j]) {
            return 0
        }
    }
    return 1
}

fn nl_nullable(p: ptr<P>, k: u64) -> bool {
    return kt_starts(p, k, "?ptr<")
}

fn nl_strict(p: ptr<P>, k: u64) -> bool {
    return kt_starts(p, k, "ptr<") || kt_starts(p, k, "slice<")
}

// une partie d'un texte : [from, to) de r
fn sub_ref(r: u64, from: u64, to: u64) -> u64 {
    return (((r >> 24) + from) << 24) | (to - from)
}

fn nb_var(p: ptr<P>, nb: ptr<NB>, t: u64) -> u64 {
    var k: u64 = nb[0].kinds
    while (k != NIL) {
        if (same_text(p, get(p, k, 2), t)) {
            return get(p, k, 3)
        }
        k = get(p, k, 4)
    }
    return NONE
}

fn nl_struct(p: ptr<P>, name: u64) -> u64 {
    var ss: slice<u64> = vec_slice(u64, &p[0].structs)
    for (var j: u64 = 0; j < ss.len; j += 1) {
        if (same_text(p, get(p, ss[j], 2), name)) {
            return ss[j]
        }
    }
    return NIL
}

// nulls._Body.field : le type du champ name (a.b) d'une valeur de type kind
fn nl_field(p: ptr<P>, kind: u64, name: u64) -> u64 {
    if (kind == NONE || name == NONE || name == NIL) {
        return kind
    }
    var nt: slice<u8> = text_of(p, name)
    var from: u64 = 0
    var k: u64 = kind
    while (from <= nt.len) {
        var to: u64 = from
        while (to < nt.len && nt[to] != '.') {
            to += 1
        }
        var part: u64 = sub_ref(name, from, to)
        var kt: slice<u8> = text_of(p, k)
        var st: u64 = k
        if (!kt_starts(p, k, "ptr<") && !kt_starts(p, k, "?ptr<")) {
            for (var j: u64 = 0; j < kt.len; j += 1) {
                if (kt[j] == '<') {
                    st = sub_ref(k, 0, j)
                    break
                }
            }
        }
        var sn: u64 = nl_struct(p, st)
        if (sn == NIL) {
            sn = nl_struct(p, k)
        }
        if (sn == NIL) {
            return NONE
        }
        var found: u64 = NONE
        var fl: u64 = get(p, sn, 4)
        while (fl != NIL) {
            if (same_text(p, get(p, fl, 2), part)) {
                found = get(p, fl, 3)
                break
            }
            fl = get(p, fl, 7)
        }
        if (found == NONE) {
            return NONE
        }
        k = found
        from = to + 1
        nt = text_of(p, name)
    }
    return k
}

// nulls._Body.pointee
fn nl_pointee(p: ptr<P>, kind: u64) -> u64 {
    if (kind == NONE) {
        return NONE
    }
    var kt: slice<u8> = text_of(p, kind)
    if (kt.len == 0) {
        return NONE
    }
    if (kt[kt.len - 1] == '>') {
        if (kt_starts(p, kind, "?ptr<")) {
            return sub_ref(kind, 5, kt.len - 1)
        }
        if (kt_starts(p, kind, "ptr<")) {
            return sub_ref(kind, 4, kt.len - 1)
        }
        if (kt_starts(p, kind, "slice<")) {
            return sub_ref(kind, 6, kt.len - 1)
        }
    }
    if (kt[0] == '[') {                        // [T; n] : T
        var semi: u64 = NONE
        for (var j: u64 = 1; j + 1 < kt.len; j += 1) {
            if (kt[j] == ';') {
                semi = j
            }
        }
        if (semi == NONE) {
            return NONE
        }
        var a: u64 = 1
        var b: u64 = semi
        while (a < b && kt[a] == ' ') {
            a += 1
        }
        while (b > a && kt[b - 1] == ' ') {
            b -= 1
        }
        return sub_ref(kind, a, b)
    }
    return NONE
}

// le type de la variable t (a.b : un champ), ?ptr testé : ptr
fn nl_name_kind(p: ptr<P>, nb: ptr<NB>, t: u64, known: u64) -> u64 {
    var nt: slice<u8> = text_of(p, t)
    var dot: u64 = NONE
    for (var j: u64 = 0; j < nt.len; j += 1) {
        if (nt[j] == '.') {
            dot = j
            break
        }
    }
    if (dot == NONE) {
        var kind: u64 = nb_var(p, nb, t)
        if (nl_nullable(p, kind) && ks_has(p, known, t)) {
            var kl: u64 = kind & 0xFFFFFF
            return sub_ref(kind, 1, kl)        // ptr<T> : le ? ôté
        }
        return kind
    }
    var root: u64 = sub_ref(t, 0, dot)
    return nl_field(p, nb_var(p, nb, root), sub_ref(t, dot + 1, nt.len))
}

fn nl_sig(p: ptr<P>, l: ptr<L>, name: u64) -> u64 {
    var fs: slice<u64> = vec_slice(u64, &p[0].functions)
    for (var j: u64 = 0; j < fs.len; j += 1) {
        if (same_text(p, get(p, fs[j], 2), name)) {
            return fs[j]
        }
    }
    for (var i: u64 = 0; i < l[0].exs.len; i += 1) {
        var e: u64 = vget(&l[0].exs, i)
        if (same_text(p, get(p, e, 2), name)) {
            return e
        }
    }
    return NIL
}

// nulls._Body.kind
fn nl_kind(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, e: u64, known: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        return nl_name_kind(p, nb, get(p, e, 2), known)
    }
    if (kd == N_INDEX) {
        return nl_field(p, nl_pointee(p, nl_name_kind(p, nb, get(p, e, 2), known)), get(p, e, 3))
    }
    if (kd == N_CHAINED) {
        return nl_field(p, nl_pointee(p, nl_kind(p, l, nb, get(p, e, 4), known)), get(p, e, 2))
    }
    if (kd == N_FNCALL) {
        var sg: u64 = nl_sig(p, l, get(p, e, 2))
        if (sg != NIL) {
            return get(p, sg, 3)
        }
        return NONE
    }
    if (kd == N_CONVERT) {
        return get(p, e, 2)
    }
    if (kd == N_REF) {
        var inner: u64 = nl_kind(p, l, nb, get(p, e, 4), known)
        var m: u64 = mark(p)
        put_str(p, "ptr<")
        if (inner == NONE) {
            put_byte(p, '?')
        } else {
            put_ref(p, inner)
        }
        put_byte(p, '>')
        return since(p, m)
    }
    return NONE
}

// nulls._zero : 0, ptr<T>(0)
fn nl_zero(p: ptr<P>, e: u64) -> bool {
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM && get(p, e, 2) == 0) {
        return 1
    }
    if (kd == N_CONVERT && kt_starts(p, get(p, e, 2), "ptr")) {
        var a: u64 = get(p, e, 4)
        if (get(p, a, 0) == N_IMM && get(p, a, 2) == 0) {
            return 1
        }
    }
    return 0
}

// --- les erreurs (NullError : FICHIER:L:1: erreur: ...) ---------------------------------------

fn nl_fail(p: ptr<P>, nb: ptr<NB>, m: u64) {
    var msg: slice<u8> = text_of(p, since(p, m))
    refuse_line(p, nb[0].line, msg)
}

// où va la valeur : 0 un texte (a), 1 une expression (a), 2 f(... p ...) (a f, b p), 3 le résultat
fn nl_where(p: ptr<P>, nb: ptr<NB>) {
    var wk: u64 = nb[0].wk
    var wa: u64 = nb[0].wa
    var wb: u64 = nb[0].wb
    if (wk == 0) {
        put_ref(p, wa)
    } else if (wk == 1) {
        put_expr(p, wa)
    } else if (wk == 2) {
        put_ref(p, wa)
        put_str(p, "(... ")
        put_ref(p, wb)
        put_str(p, " ...)")
    } else {
        put_str(p, "le résultat de ")
        if (nb[0].ftest == 1) {
            put_str(p, "test « ")
            put_ref(p, nb[0].fname)
            put_str(p, " »")
        } else {
            put_ref(p, nb[0].fname)
        }
    }
}

// nulls._Body.given : e va là où un wanted (ptr, slice) est voulu
fn nl_given(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, wanted: u64, e: u64, known: u64) {
    if (!nl_strict(p, wanted)) {
        return
    }
    if (nl_zero(p, e)) {
        var m: u64 = mark(p)
        nl_where(p, nb)
        put_str(p, " est un ")
        put_ref(p, wanted)
        put_str(p, ", jamais nul : 0 n'y va pas. Déclare-le ?")
        if (kt_starts(p, wanted, "slice<")) {
            var wl: u64 = wanted & 0xFFFFFF
            put_str(p, "ptr<")
            put_ref(p, sub_ref(wanted, 6, wl))
        } else {
            put_ref(p, wanted)
        }
        put_str(p, " (testé avant usage), ou garde une adresse alignée jamais lue (ptr<T>(align_of(T)))")
        nl_fail(p, nb, m)
    }
    if (nl_nullable(p, nl_kind(p, l, nb, e, known))) {
        var m2: u64 = mark(p)
        put_expr(p, e)
        put_str(p, " peut être nul et ")
        nl_where(p, nb)
        put_str(p, " est un ")
        put_ref(p, wanted)
        put_str(p, " : teste-le avant (if (")
        put_expr(p, e)
        put_str(p, " != 0) { ... })")
        nl_fail(p, nb, m2)
    }
}

// nulls._Body.indexed : base, la variable t (expr NIL) ou l'expression expr
fn nl_indexed(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, t: u64, expr: u64, known: u64) {
    var kind: u64 = NONE
    if (expr == NIL) {
        kind = nl_name_kind(p, nb, t, known)
    } else {
        kind = nl_kind(p, l, nb, expr, known)
    }
    if (!nl_nullable(p, kind)) {
        return
    }
    var m: u64 = mark(p)
    var plain: u64 = 0
    if (expr == NIL) {
        put_ref(p, t)
        var tt: slice<u8> = text_of(p, t)
        plain = 1
        for (var j: u64 = 0; j < tt.len; j += 1) {
            if (tt[j] == '.') {
                plain = 0
            }
        }
    } else {
        put_expr(p, expr)
    }
    put_str(p, " peut être nul")
    if (expr == NIL && vw_addressed(p, nb[0].body, t, 1)) {
        put_str(p, " (son adresse est prise : jamais tenu pour testé)")
    }
    put_str(p, " : ")
    if (plain == 1) {
        put_str(p, "teste-le avant : if (")
        put_ref(p, t)
        put_str(p, " != 0) { ... }, ou if (")
        put_ref(p, t)
        put_str(p, " == 0) { return ... }")
    } else {
        put_str(p, "range-le dans une variable et teste-la (un champ peut changer entre deux lectures)")
    }
    nl_fail(p, nb, m)
}

// nulls._Body.narrow : (connus si c tient, connus sinon) dans tw[0], tw[1]
fn nl_narrow(p: ptr<P>, nb: ptr<NB>, c: u64, tw: ptr<u64>) {
    tw[0] = NIL
    tw[1] = NIL
    var kd: u64 = get(p, c, 0)
    if (kd == N_COND) {
        var op: slice<u8> = text_of(p, get(p, c, 2))
        var eq: u64 = 2
        if (word_is(op, "==")) {
            eq = 1
        }
        if (word_is(op, "!=")) {
            eq = 0
        }
        if (eq == 2) {
            return
        }
        var side: u64 = NIL
        if (nl_zero(p, get(p, c, 4))) {
            side = get(p, c, 5)
        } else if (nl_zero(p, get(p, c, 5))) {
            side = get(p, c, 4)
        }
        if (side == NIL) {
            return
        }
        if (get(p, side, 0) == N_CONVERT) {
            side = get(p, side, 4)
        }
        if (get(p, side, 0) != N_NAME) {
            return
        }
        var t: u64 = get(p, side, 2)
        if (!nl_nullable(p, nb_var(p, nb, t)) || vw_addressed(p, nb[0].body, t, 1)) {
            return
        }
        var v: u64 = node(p, N_PAIR, 0, t, 0, NIL, 0, 0)
        if (eq == 0) {
            tw[0] = v
        } else {
            tw[1] = v
        }
        return
    }
    if (kd == N_BOOLOP) {
        var a: [u64; 2]
        var b: [u64; 2]
        nl_narrow(p, nb, get(p, c, 4), &a[0])
        nl_narrow(p, nb, get(p, c, 5), &b[0])
        var op: slice<u8> = text_of(p, get(p, c, 2))
        if (word_is(op, "&&")) {
            tw[0] = ks_union(p, a[0], b[0])
            tw[1] = ks_inter(p, a[1], b[1])
        } else {
            tw[0] = ks_inter(p, a[0], b[0])
            tw[1] = ks_union(p, a[1], b[1])
        }
        return
    }
    if (kd == N_NOT) {
        var x: [u64; 2]
        nl_narrow(p, nb, get(p, c, 4), &x[0])
        tw[0] = x[1]
        tw[1] = x[0]
    }
}

// nulls._Body.cond
fn nl_cond(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, c: u64, known: u64) {
    var kd: u64 = get(p, c, 0)
    if (kd == N_BOOLOP) {
        nl_cond(p, l, nb, get(p, c, 4), known)
        var tw: [u64; 2]
        nl_narrow(p, nb, get(p, c, 4), &tw[0])
        var op: slice<u8> = text_of(p, get(p, c, 2))
        if (word_is(op, "&&")) {
            nl_cond(p, l, nb, get(p, c, 5), ks_union(p, known, tw[0]))
        } else {
            nl_cond(p, l, nb, get(p, c, 5), ks_union(p, known, tw[1]))
        }
        return
    }
    if (kd == N_NOT) {
        nl_cond(p, l, nb, get(p, c, 4), known)
        return
    }
    if (kd == N_COND) {
        nl_expr(p, l, nb, get(p, c, 4), known, 0)
        nl_expr(p, l, nb, get(p, c, 5), known, 0)
        return
    }
    nl_expr(p, l, nb, c, known, 0)
}

// nulls._Body.expr (chain : la suite de la liste aussi)
fn nl_expr(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, e: u64, known: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        nl_one(p, l, nb, k, known)
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

fn nl_one(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, e: u64, known: u64) {
    var kd: u64 = get(p, e, 0)
    if (kd == N_INDEX) {
        nl_indexed(p, l, nb, get(p, e, 2), NIL, known)
        nl_expr(p, l, nb, get(p, e, 4), known, 0)
        return
    }
    if (kd == N_CHAINED) {
        nl_indexed(p, l, nb, NIL, get(p, e, 4), known)
        nl_expr(p, l, nb, get(p, e, 4), known, 0)
        nl_expr(p, l, nb, get(p, e, 5), known, 0)
        return
    }
    if (kd == N_CONVERT && nl_strict(p, get(p, e, 2))) {
        var arg: u64 = get(p, e, 4)
        if (nl_nullable(p, nl_kind(p, l, nb, arg, known))) {
            var m: u64 = mark(p)
            put_ref(p, get(p, e, 2))
            put_byte(p, '(')
            put_expr(p, arg)
            put_str(p, ") : ")
            put_expr(p, arg)
            put_str(p, " peut être nul, teste-le avant (if (")
            put_expr(p, arg)
            put_str(p, " != 0) { ... })")
            nl_fail(p, nb, m)
        }
    }
    if (kd == N_FNCALL) {
        var sg: u64 = nl_sig(p, l, get(p, e, 2))
        if (sg != NIL) {
            var prm: u64 = get(p, sg, 4)
            var a: u64 = get(p, e, 4)
            while (prm != NIL && a != NIL) {
                nb[0].wk = 2
                nb[0].wa = get(p, e, 2)
                nb[0].wb = get(p, prm, 2)
                nl_given(p, l, nb, get(p, prm, 3), a, known)
                prm = get(p, prm, 7)
                a = get(p, a, 7)
            }
        }
    }
    if (kd == N_REF) {                         // une adresse : la base n'est pas lue
        var tg: u64 = get(p, e, 4)
        if (get(p, tg, 0) == N_INDEX) {
            nl_indexed(p, l, nb, get(p, tg, 2), NIL, known)
            nl_expr(p, l, nb, get(p, tg, 4), known, 0)
        } else if (get(p, tg, 0) == N_CHAINED) {
            nl_expr(p, l, nb, tg, known, 0)
        }
        return
    }
    if (kd == N_BOOLOP || kd == N_NOT || kd == N_COND) {
        nl_cond(p, l, nb, e, known)
        return
    }
    var rr: u64 = child_roles(kd)
    if (rr == NONE) {
        return
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0) {
            nl_expr(p, l, nb, get(p, e, fd), known, 0)
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            nl_expr(p, l, nb, get(p, e, fd), known, 1)
        }
    }
}

// nulls._Body.bind
fn nl_bind(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, t: u64, value: u64, known: u64) -> u64 {
    if (!nl_nullable(p, nb_var(p, nb, t)) || vw_addressed(p, nb[0].body, t, 1)) {
        return ks_without(p, known, t)
    }
    var have: u64 = nl_kind(p, l, nb, value, known)
    if (nl_strict(p, have) && !nl_zero(p, value)) {
        return ks_add(p, known, t)
    }
    return ks_without(p, known, t)
}

// nulls._breaks : un break de cette boucle (pas d'une boucle intérieure)
fn nl_breaks(p: ptr<P>, head: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_BREAK) {
            return 1
        }
        if (kd == N_IF && (nl_breaks(p, get(p, k, 5)) || nl_breaks(p, get(p, k, 6)))) {
            return 1
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (nl_breaks(p, get(p, am, 5))) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        if ((kd == N_SCOPE || kd == N_DEFER) && nl_breaks(p, get(p, k, 4))) {
            return 1
        }
        if (kd == N_CFOR && nl_breaks(p, get(p, k, 6))) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

// nulls._Body.loop : step, le pas d'un for (lu après le corps)
fn nl_loop(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, known: u64, body: u64, step: u64, c: u64, first: u64) -> u64 {
    var entry: u64 = ks_minus_assigned(p, known, body)
    if (step != NIL) {
        entry = ks_minus_assigned(p, entry, step)
    }
    var tw: [u64; 2]
    tw[0] = NIL
    tw[1] = NIL
    if (c != NIL) {
        nl_narrow(p, nb, c, &tw[0])
    }
    if (c != NIL && first == 1) {
        nl_cond(p, l, nb, c, entry)
    }
    var inside: u64 = entry
    if (first == 1) {
        inside = ks_union(p, entry, tw[0])
    }
    var after: u64 = nl_block(p, l, nb, body, inside)
    if (step != NIL && after != NONE) {
        nl_stmt(p, l, nb, step, after)
    }
    if (c != NIL && first == 0) {
        nl_cond(p, l, nb, c, entry)
    }
    if (nl_breaks(p, body)) {
        return entry
    }
    return ks_union(p, entry, tw[1])
}

fn nl_block(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, head: u64, known: u64) -> u64 {
    var kn: u64 = known
    var k: u64 = head
    while (k != NIL) {
        if (kn == NONE) {
            if (get(p, k, 0) == N_LABEL) {
                kn = NIL
                kn = nl_stmt(p, l, nb, k, kn)
            }
        } else {
            kn = nl_stmt(p, l, nb, k, kn)
        }
        k = get(p, k, 7)
    }
    return kn
}

fn nl_stmt(p: ptr<P>, l: ptr<L>, nb: ptr<NB>, x: u64, known: u64) -> u64 {
    if (get(p, x, 1) != 0) {
        nb[0].line = get(p, x, 1)
    }
    var kd: u64 = get(p, x, 0)
    if (kd == N_VARDECL) {
        var name: u64 = get(p, x, 2)
        nb[0].kinds = node(p, N_PAIR, 0, name, get(p, x, 3), nb[0].kinds, 0, 0)
        var init: u64 = get(p, x, 4)
        if (init == NIL) {
            return ks_without(p, known, name)
        }
        nl_expr(p, l, nb, init, known, 0)
        nb[0].wk = 0
        nb[0].wa = name
        nb[0].wb = 0
        nl_given(p, l, nb, get(p, x, 3), init, known)
        return nl_bind(p, l, nb, name, init, known)
    }
    if (kd == N_ASSIGN) {
        var target: u64 = get(p, x, 4)
        var value: u64 = get(p, x, 5)
        var op: slice<u8> = text_of(p, get(p, x, 2))
        nl_expr(p, l, nb, value, known, 0)
        if (get(p, target, 0) == N_VALUES) {
            var out: u64 = known
            var it: u64 = get(p, target, 4)
            while (it != NIL) {
                if (get(p, it, 0) != N_NAME) {
                    nl_expr(p, l, nb, it, known, 0)
                } else {
                    out = ks_without(p, out, get(p, it, 2))
                }
                it = get(p, it, 7)
            }
            return out
        }
        if (get(p, target, 0) != N_NAME || op.len != 0) {
            nl_expr(p, l, nb, target, known, 0)
        }
        if (op.len == 0) {
            nb[0].wk = 1
            nb[0].wa = target
            nb[0].wb = 0
            nl_given(p, l, nb, nl_kind(p, l, nb, target, NIL), value, known)
        }
        if (get(p, target, 0) == N_NAME) {
            var tt: slice<u8> = text_of(p, get(p, target, 2))
            var dotted: u64 = 0
            for (var j: u64 = 0; j < tt.len; j += 1) {
                if (tt[j] == '.') {
                    dotted = 1
                }
            }
            if (dotted == 0) {
                if (op.len == 0) {
                    return nl_bind(p, l, nb, get(p, target, 2), value, known)
                }
                return ks_without(p, known, get(p, target, 2))
            }
        }
        return known
    }
    if (kd == N_CALLSTMT) {
        var call: u64 = get(p, x, 4)
        nl_expr(p, l, nb, call, known, 0)
        if (get(p, call, 0) == N_FNCALL) {
            var sg: u64 = nl_sig(p, l, get(p, call, 2))
            if (sg != NIL && get(p, sg, 3) != NONE) {
                var rt: slice<u8> = text_of(p, get(p, sg, 3))
                if (word_is(rt, "noreturn")) {
                    return NONE
                }
            }
        }
        return known
    }
    if (kd == N_RETURN) {
        var value: u64 = get(p, x, 4)
        if (value != NIL) {
            nl_expr(p, l, nb, value, known, 0)
            if (get(p, value, 0) != N_VALUES) {
                nb[0].wk = 3
                nb[0].wa = 0
                nb[0].wb = 0
                nl_given(p, l, nb, nb[0].ret, value, known)
            }
        }
        return NONE
    }
    if (kd == N_IF) {
        if ((get(p, x, 3) & 4) != 0) {
            return nl_block(p, l, nb, get(p, x, 5), known)
        }
        var c: u64 = get(p, x, 4)
        nl_cond(p, l, nb, c, known)
        var tw: [u64; 2]
        nl_narrow(p, nb, c, &tw[0])
        var a: u64 = nl_block(p, l, nb, get(p, x, 5), ks_union(p, known, tw[0]))
        var b: u64 = nl_block(p, l, nb, get(p, x, 6), ks_union(p, known, tw[1]))
        return ks_meet(p, a, b)
    }
    if (kd == N_WHILE) {
        return nl_loop(p, l, nb, known, get(p, x, 5), NIL, get(p, x, 4), 1)
    }
    if (kd == N_LOOP) {
        return nl_loop(p, l, nb, known, get(p, x, 5), NIL, get(p, x, 4), 0)
    }
    if (kd == N_FOR) {
        var after: u64 = known
        if (get(p, x, 2) != NIL) {
            after = nl_stmt(p, l, nb, get(p, x, 2), known)
        }
        if (after == NONE) {
            return NONE
        }
        return nl_loop(p, l, nb, after, get(p, x, 6), get(p, x, 5), get(p, x, 4), 1)
    }
    if (kd == N_FOREACH) {
        nl_expr(p, l, nb, get(p, x, 4), known, 0)
        nl_expr(p, l, nb, get(p, x, 5), known, 0)
        return nl_loop(p, l, nb, known, get(p, x, 6), NIL, NIL, 1)
    }
    if (kd == N_MATCH) {
        nl_expr(p, l, nb, get(p, x, 4), known, 0)
        var am: u64 = get(p, x, 5)
        if (am == NIL) {
            return known
        }
        var out: u64 = NONE
        var first: u64 = 1
        while (am != NIL) {
            var end: u64 = nl_block(p, l, nb, get(p, am, 5), known)
            if (first == 1) {
                out = end
            } else {
                out = ks_meet(p, out, end)
            }
            first = 0
            am = get(p, am, 7)
        }
        return out
    }
    if (kd == N_CFOR) {
        return nl_block(p, l, nb, get(p, x, 6), ks_minus_assigned(p, known, get(p, x, 6)))
    }
    if (kd == N_SCOPE) {
        return nl_block(p, l, nb, get(p, x, 4), known)
    }
    if (kd == N_DEFER) {
        nl_block(p, l, nb, get(p, x, 4), NIL)
        return known
    }
    if (kd == N_BREAK || kd == N_CONTINUE || kd == N_GOTO) {
        return NONE
    }
    if (kd == N_LABEL) {
        return NIL
    }
    if (kd == N_INSTR) {
        var mt: slice<u8> = text_of(p, get(p, x, 2))
        if (word_is(mt, "ud2") || word_is(mt, "jmp") || word_is(mt, "ret") || word_is(mt, "brk")) {
            return NONE
        }
        var out2: u64 = known
        var op2: u64 = get(p, x, 4)
        while (op2 != NIL) {
            if (get(p, op2, 0) == N_NAME) {
                out2 = ks_without(p, out2, get(p, op2, 2))
            }
            op2 = get(p, op2, 7)
        }
        return out2
    }
    if (kd == N_CLET) {
        return known
    }
    nl_expr(p, l, nb, x, known, 0)
    return known
}

// ?ptr<T> écrit ptr<T> (nulls._erase_text), dans un texte de type
fn nl_erased(p: ptr<P>, k: u64) -> u64 {
    if (k == NONE || k == NIL) {
        return k
    }
    var t: slice<u8> = text_of(p, k)
    var has: u64 = 0
    for (var j: u64 = 0; j + 4 < t.len; j += 1) {
        if (t[j] == '?' && t[j + 1] == 'p' && t[j + 2] == 't' && t[j + 3] == 'r' && t[j + 4] == '<') {
            has = 1
        }
    }
    if (has == 0) {
        return k
    }
    var start: u64 = k >> 24
    var len: u64 = k & 0xFFFFFF
    var m: u64 = mark(p)
    for (var i: u64 = 0; i < len; i += 1) {
        var tx: slice<u8> = vec_slice(u8, &p[0].text)
        var c: u8 = tx[start + i]
        var skip: u64 = 0
        if (c == '?' && i + 4 < len) {
            if (tx[start + i + 1] == 'p' && tx[start + i + 2] == 't' && tx[start + i + 3] == 'r' && tx[start + i + 4] == '<') {
                skip = 1
            }
        }
        if (skip == 0) {
            put_byte(p, c)
        }
    }
    return since(p, m)
}

// chaque type écrit dans ces nœuds : ?ptr< ôté
fn nl_erase(p: ptr<P>, e: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL || kd == N_PARAM || kd == N_FUNCTION || kd == N_GLOBAL) {
            set(p, k, 3, nl_erased(p, get(p, k, 3)))
        }
        if (kd == N_CONVERT) {
            set(p, k, 2, nl_erased(p, get(p, k, 2)))
        }
        if (kd == N_CLET && get(p, k, 5) != NONE) {
            set(p, k, 5, nl_erased(p, get(p, k, 5)))
        }
        if (kd == N_FUNCTION) {
            nl_erase(p, get(p, k, 4), 1)
            nl_erase(p, get(p, k, 5), 1)
        }
        if (kd == N_STRUCT) {
            nl_erase(p, get(p, k, 4), 1)
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                nl_erase(p, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                nl_erase(p, get(p, k, fd), 1)
            }
        }
        if (kd == N_FOREACH || kd == N_CFOR) {
            nl_erase(p, get(p, k, 6), 1)
        }
        if (kd == N_SCOPE || kd == N_DEFER) {
            nl_erase(p, get(p, k, 4), 1)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// un ?ptr< dans un type du programme (nulls._mentions, sur les types)
fn nl_mentions(p: ptr<P>, e: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var kt: u64 = NONE
        if (kd == N_VARDECL || kd == N_PARAM || kd == N_FUNCTION || kd == N_GLOBAL) {
            kt = get(p, k, 3)
        }
        if (kd == N_CONVERT) {
            kt = get(p, k, 2)
        }
        if (kt != NONE && kt != NIL && nl_erased(p, kt) != kt) {
            return 1
        }
        if (kd == N_FUNCTION && (nl_mentions(p, get(p, k, 4), 1) || nl_mentions(p, get(p, k, 5), 1))) {
            return 1
        }
        if (kd == N_STRUCT && nl_mentions(p, get(p, k, 4), 1)) {
            return 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (nl_mentions(p, get(p, k, fd), 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (nl_mentions(p, get(p, k, fd), 1)) {
                    return 1
                }
            }
        }
        if ((kd == N_FOREACH || kd == N_CFOR) && nl_mentions(p, get(p, k, 6), 1)) {
            return 1
        }
        if ((kd == N_SCOPE || kd == N_DEFER) && nl_mentions(p, get(p, k, 4), 1)) {
            return 1
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// nulls.check : chaque fonction et chaque test, puis ?ptr<T> écrit ptr<T>
fn nulls_all(p: ptr<P>, l: ptr<L>) {
    var fs: slice<u64> = vec_slice(u64, &p[0].functions)
    var gs: slice<u64> = vec_slice(u64, &p[0].globals)
    var ss: slice<u64> = vec_slice(u64, &p[0].structs)
    var any: u64 = 0
    for (var j: u64 = 0; j < fs.len; j += 1) {
        if (nl_mentions(p, fs[j], 0)) {
            any = 1
        }
    }
    for (var j: u64 = 0; j < gs.len; j += 1) {
        if (nl_mentions(p, gs[j], 0)) {
            any = 1
        }
    }
    for (var j: u64 = 0; j < ss.len; j += 1) {
        if (nl_mentions(p, ss[j], 0)) {
            any = 1
        }
    }
    for (var i: u64 = 0; i < l[0].exs.len; i += 1) {
        if (nl_mentions(p, vget(&l[0].exs, i), 0)) {
            any = 1
        }
    }
    for (var i: u64 = 0; i < l[0].tst.len; i += 1) {
        if (nl_mentions(p, get(p, vget(&l[0].tst, i), 5), 1)) {
            any = 1
        }
    }
    if (any == 0) {
        return
    }
    var outside: u64 = NIL                     // les globales scalaires
    for (var j: u64 = 0; j < gs.len; j += 1) {
        if (get(p, gs[j], 4) == NONE) {
            outside = node(p, N_PAIR, 0, get(p, gs[j], 2), get(p, gs[j], 3), outside, 0, 0)
        }
    }
    for (var j: u64 = 0; j < fs.len; j += 1) {
        var nb: NB
        nb.fname = get(p, fs[j], 2)
        nb.ftest = 0
        nb.ret = get(p, fs[j], 3)
        nb.kinds = outside
        var pr: u64 = get(p, fs[j], 4)
        while (pr != NIL) {
            nb.kinds = node(p, N_PAIR, 0, get(p, pr, 2), get(p, pr, 3), nb.kinds, 0, 0)
            pr = get(p, pr, 7)
        }
        nb.body = get(p, fs[j], 5)
        nb.line = 0
        nl_block(p, l, &nb, nb.body, NIL)
    }
    for (var i: u64 = 0; i < l[0].tst.len; i += 1) {
        var tn: u64 = vget(&l[0].tst, i)
        var nt: NB
        nt.fname = get(p, tn, 2)
        nt.ftest = 1
        nt.ret = NONE
        nt.kinds = outside
        nt.body = get(p, tn, 5)
        nt.line = 0
        nl_block(p, l, &nt, nt.body, NIL)
    }
    for (var j: u64 = 0; j < fs.len; j += 1) {
        nl_erase(p, fs[j], 0)
    }
    for (var j: u64 = 0; j < gs.len; j += 1) {
        nl_erase(p, gs[j], 0)
    }
    for (var j: u64 = 0; j < ss.len; j += 1) {
        nl_erase(p, ss[j], 0)
    }
    for (var i: u64 = 0; i < l[0].exs.len; i += 1) {
        nl_erase(p, vget(&l[0].exs, i), 0)
    }
    for (var i: u64 = 0; i < l[0].tst.len; i += 1) {
        nl_erase(p, get(p, vget(&l[0].tst, i), 5), 1)
    }
}

// comptime N = v (parser.settle) : un nombre, visible jusqu'à la fin du bloc ; l'instruction s'en va
fn clet_value(p: ptr<P>, k: u64) -> u64 {
    var v: u64 = fold_consts(p, get(p, k, 4))
    if (get(p, v, 0) != N_IMM) {
        unsupported("un comptime local qui n'est pas un nombre entier")
    }
    var ty: u64 = get(p, k, 5)
    if (ty != NONE) {
        var b: u64 = int_bits(p, ty)
        if (b == 0 || ptr_elem(p, ty) != NONE) {
            unsupported("un comptime local d'un type hors des entiers")
        }
        var neg: u64 = get(p, v, 3)
        var x: u64 = get(p, v, 2)
        if (unsigned_kind(p, ty)) {
            if (neg != 0 || (b < 64 && (x >> b) != 0)) {
                unsupported("un comptime local qui ne tient pas dans son type (une erreur pour comptime)")
            }
        } else if (b < 64) {
            var half: u64 = 1 << (b - 1)
            if ((neg == 0 && x >= half) || (neg != 0 && (0 - x) > half)) {
                unsupported("un comptime local qui ne tient pas dans son type (une erreur pour comptime)")
            }
        }
    }
    return v
}

fn front_block(p: ptr<P>, head: u64) -> u64 {
    var k: u64 = head
    var prev: u64 = NIL
    var scope: u64 = p[0].clets                // les comptime de ce bloc s'en vont à sa fin
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_CLET) {
            var cv: u64 = clet_value(p, k)
            var clt: u64 = node(p, N_PAIR, 0, get(p, k, 2), cv, 0, 0, 0)
            set(p, clt, 7, p[0].clets)
            p[0].clets = clt
            var after: u64 = get(p, k, 7)
            if (prev == NIL) {
                head = after
            } else {
                set(p, prev, 7, after)
            }
            k = after
            continue
        }
        var own: u64 = 0
        if (own_size(p, k)) {
            own = 1
            p[0].sized += 1
        }
        if (kd == N_WHILE) {
            var thr: u64 = 0                   // @threaded (2, 1) : chaque bras recopie le dispatch
            if (get(p, k, 2) == 2 && get(p, k, 3) == 1) {
                thr = 1
                var tl: u64 = last_of(p, get(p, k, 5))
                if (tl == NIL || get(p, tl, 0) != N_MATCH) {
                    unsupported("@threaded sans match à la fin de la boucle (une erreur pour le parseur)")
                }
            } else if (get(p, k, 2) != 0 || get(p, k, 3) != 0) {
                unsupported("while avec @vectorize ou unroll")
            }
            var wc: u64 = fold_consts(p, get(p, k, 4))
            var always: bool = a_always(p, wc)  // while (1) : rien à tester d'abord
            if (always) {
                set(p, k, 0, N_LOOP)
                set(p, k, 2, 0)
                set(p, k, 3, thr)
                set(p, k, 4, wc)
                set(p, k, 5, front_block(p, get(p, k, 5)))
                set(p, k, 6, NIL)
                p[0].sized -= own
                prev = k
                k = get(p, k, 7)
                continue
            }
            var loop: u64 = node(p, N_LOOP, get(p, k, 1), 0, thr, wc, front_block(p, get(p, k, 5)), 0)
            move_expects(p, k, loop)
            set(p, k, 0, N_IF)                 // le nœud devient le if : il garde sa place dans la liste
            set(p, k, 2, 0)
            set(p, k, 3, 0)
            set(p, k, 4, wc)
            set(p, k, 5, loop)
            set(p, k, 6, NIL)
        } else if (kd == N_FOR) {
            // init ; if (c) { do { corps ; pas } while (c) } (comptime : s.For) ; le nœud devient
            // l'init, le if le suit, et l'un puis l'autre sont repris tels quels
            if (get(p, k, 3) != 0) {
                unsupported("for avec @vectorize ou unroll")
            }
            var init: u64 = get(p, k, 2)
            var fc: u64 = get(p, k, 4)
            var loop2: u64 = node(p, N_LOOP, get(p, k, 1), 0, 0, fc, get(p, k, 6), get(p, k, 5))
            var fi: u64 = node(p, N_IF, get(p, k, 1), 0, 0, fc, loop2, NIL)
            move_expects(p, k, loop2)
            set(p, fi, 7, get(p, k, 7))
            for (var j: u64 = 0; j < 7; j += 1) {
                set(p, k, j, get(p, init, j))
            }
            set(p, k, 7, fi)
            continue
        } else if (kd == N_IF) {
            set(p, k, 4, fold_consts(p, get(p, k, 4)))
            if (known_test(p, get(p, k, 4))) {
                p[0].known_ifs += 1
            }
            set(p, k, 5, front_block(p, get(p, k, 5)))
            set(p, k, 6, front_block(p, get(p, k, 6)))
        } else if (kd == N_LOOP) {
            set(p, k, 4, fold_consts(p, get(p, k, 4)))
            set(p, k, 5, front_block(p, get(p, k, 5)))
            set(p, k, 6, front_block(p, get(p, k, 6)))
        } else if (kd == N_VARDECL) {
            if (get(p, k, 4) != NIL) {
                set(p, k, 4, fold_consts(p, get(p, k, 4)))
            }
        } else if (kd == N_ASSIGN) {
            var tg: u64 = get(p, k, 4)
            if (get(p, tg, 0) == N_NAME && global_named(p, get(p, tg, 2)) != NONE) {
                if (!mutable_global(p, global_named(p, get(p, tg, 2)))) {
                    unsupported("une affectation à une const ou à un tableau global")
                }
            }
            set(p, k, 4, fold_consts(p, get(p, k, 4)))
            set(p, k, 5, fold_consts(p, get(p, k, 5)))
        } else if (kd == N_RETURN) {
            if (get(p, k, 4) != NIL) {
                set(p, k, 4, fold_consts(p, get(p, k, 4)))
            }
        } else if (kd == N_MATCH) {
            var mv: u64 = fold_consts(p, get(p, k, 4))
            if (has_call(p, mv)) {
                unsupported("un match sur un appel")
            }
            set(p, k, 4, mv)
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (has_instr(p, get(p, am, 5)) || pinned_decl(p, get(p, am, 5))) {
                    unsupported("un match dans une fonction écrite")
                }
                var folded: u64 = NIL
                var x: u64 = get(p, am, 4)
                while (x != NIL) {
                    var nx: u64 = get(p, x, 7)
                    set(p, x, 7, NIL)
                    var fx: u64 = fold_consts(p, x)
                    if (get(p, fx, 0) != N_IMM) {
                        unsupported("un match dont une valeur n'est pas une constante entière")
                    }
                    set(p, fx, 7, NIL)
                    folded = append(p, folded, fx)
                    x = nx
                }
                set(p, am, 4, folded)
                set(p, am, 5, front_block(p, get(p, am, 5)))
                am = get(p, am, 7)
            }
        } else if (kd == N_CALLSTMT) {
            if (get(p, get(p, k, 4), 0) != N_FNCALL) {
                unsupported("une instruction hors du premier jalon")
            }
            set(p, k, 4, fold_consts(p, get(p, k, 4)))
        } else if (kd == N_GOTO) {
            var gv: u64 = fold_consts(p, get(p, k, 4))
            if (has_call(p, gv)) {
                unsupported("un goto sur un appel")
            }
            set(p, k, 4, gv)
        } else if (kd == N_MODE) {
            wrap_mode(p, k)
        } else if (kd != N_BREAK && kd != N_CONTINUE && kd != N_INSTR && kd != N_LABEL) {
            unsupported("une instruction hors du premier jalon")
        }
        p[0].sized -= own
        prev = k
        k = get(p, k, 7)
    }
    p[0].clets = scope
    return head
}

fn is_div(p: ptr<P>, e: u64) -> bool {
    if (get(p, e, 0) != N_BINOP) {
        return 0
    }
    var op: slice<u8> = text_of(p, get(p, e, 2))
    return word_is(op, "/") || word_is(op, "%")
}

// un appel ou une division : calculé avant, dans une instruction (_needs_statement)
fn needs_stmt(p: ptr<P>, e: u64) -> bool {
    if (e == NIL) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_FNCALL || kd == N_CHAINED || is_div(p, e)) {
        return 1
    }
    if (kd == N_BINOP) {
        return needs_stmt(p, get(p, e, 4)) || needs_stmt(p, get(p, e, 5))
    }
    if (kd == N_CONVERT) {
        return needs_stmt(p, get(p, e, 4))
    }
    if (kd == N_INDEX) {                       // un indice qu'une adresse ne tient pas : calculé avant
        return !affine_ok(p, get(p, e, 4)) || needs_stmt(p, get(p, e, 4))
    }
    return 0
}

// son type se connaît par un nom qu'elle lit (Kinds.of : une constante seule n'en a pas)
// après && ou || : n / 8 -> n >> 3, n % 8 -> n & 7 (shifted)
fn shifted(p: ptr<P>, h: ptr<H>, e: u64) -> u64 {
    if (get(p, e, 0) == N_CONVERT) {
        return node(p, N_CONVERT, get(p, e, 1), get(p, e, 2), 0, shifted(p, h, get(p, e, 4)), 0, 0)
    }
    if (get(p, e, 0) != N_BINOP) {
        return e
    }
    var a: u64 = shifted(p, h, get(p, e, 4))
    var b: u64 = shifted(p, h, get(p, e, 5))
    if (is_div(p, e) && get(p, b, 0) == N_IMM && get(p, b, 3) == 0 && get(p, b, 2) != 0 && (get(p, b, 2) & (get(p, b, 2) - 1)) == 0 && unsigned_kind(p, kind_of(p, h, get(p, e, 4)))) {
        var v: u64 = get(p, b, 2)
        var sop: slice<u8> = text_of(p, get(p, e, 2))
        if (word_is(sop, "/")) {
            var k: u64 = 0
            while ((v >> k) != 1) {
                k += 1
            }
            return node(p, N_BINOP, get(p, e, 1), word_ref(p, ">>"), 0, a, imm_node(p, k, 0), 0)
        }
        return node(p, N_BINOP, get(p, e, 1), word_ref(p, "&"), 0, a, imm_node(p, v - 1, 0), 0)
    }
    return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), a, b, get(p, e, 6))
}

fn has_call(p: ptr<P>, e: u64) -> bool {
    if (e == NIL) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_FNCALL) {
        return 1
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP) {
        return has_call(p, get(p, e, 4)) || has_call(p, get(p, e, 5))
    }
    if (kd == N_NOT || kd == N_CONVERT || kd == N_INDEX) {
        return has_call(p, get(p, e, 4))
    }
    return 0
}

fn calls_checked(p: ptr<P>, head: u64) {
    var k: u64 = head
    while (k != NIL) {
        check_calls(p, k)
        var kd: u64 = get(p, k, 0)
        if (kd == N_IF || kd == N_LOOP) {
            calls_checked(p, get(p, k, 5))
            calls_checked(p, get(p, k, 6))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                calls_checked(p, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// un appel : seul, ou toute la valeur d'une déclaration, d'une affectation ou d'un return
fn check_calls(p: ptr<P>, st: u64) {
    var kd: u64 = get(p, st, 0)
    var call: u64 = call_of(p, st)
    if (call != NIL) {
        if (il_mode(p, call) == 3 && kd != N_RETURN) {   // tail : return tail g(x) (lower_tail) ; inline.py
            unsupported("un appel tail hors d'un return")
        }
        var a: u64 = get(p, call, 4)
        while (a != NIL) {
            if (has_call(p, a)) {
                unsupported("un appel dans une expression")
            }
            a = get(p, a, 7)
        }
        if (kd == N_ASSIGN) {
            var op: slice<u8> = text_of(p, get(p, st, 2))
            if (op.len != 0) {
                unsupported("un appel affecté avec un opérateur")
            }
        }
        return
    }
    if (kd == N_VARDECL || kd == N_RETURN || kd == N_IF || kd == N_LOOP) {
        if (has_call(p, get(p, st, 4))) {
            unsupported("un appel dans une expression")
        }
    } else if (kd == N_ASSIGN && has_call(p, get(p, st, 5))) {
        unsupported("un appel dans une expression")
    }
}

// --- une boucle finie par || : sa condition dans un drapeau, recalculée au latch (conditions.hoist) ---

struct H {
    lines: [u64; 64]        // les lignes déjà nommées, et combien de noms chacune
    counts: [u64; 64]
    n: u64
    m: ptr<M>               // les fonctions du module : leurs paramètres et leur résultat
    kn: [u64; 256]          // conditions.Kinds.vars : nom -> type (texte)
    kk: [u64; 256]
    nk: u64
    ret: u64                // le type rendu par la fonction, ou NONE
}

// --- les types des expressions (conditions.Kinds) ----------------------------------------------

// T de ptr<T>, NONE pour un autre type
fn ptr_elem(p: ptr<P>, kind: u64) -> u64 {
    if (kind == NONE) {
        return NONE
    }
    var k: slice<u8> = text_of(p, kind)
    if (k.len < 6 || k[0] != 'p' || k[1] != 't' || k[2] != 'r' || k[3] != '<' || k[k.len - 1] != '>') {
        return NONE
    }
    var buf: [u8; 64]                          // copié d'abord : word_ref agrandit le texte d'où vient k
    var n: u64 = k.len - 5
    if (n > 64) {
        unsupported("un type d'élément trop long")
    }
    for (var j: u64 = 0; j < n; j += 1) {
        buf[j] = k[4 + j]
    }
    var inner: slice<u8> = buf[0..n]
    return word_ref(p, inner)
}

// e de la forme somme(coef * nom) + constante (exprs.affine) ; nn noms au plus dans names/coefs
fn affine_of(p: ptr<P>, e: u64, names: ptr<u64>, coefs: ptr<u64>, nn: ptr<u64>, k: ptr<u64>, sign: u64) -> bool {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        for (var j: u64 = 0; j < nn[0]; j += 1) {
            if (same_text(p, names[j], get(p, e, 2))) {
                coefs[j] += sign
                return 1
            }
        }
        if (nn[0] == 8) {
            return 0
        }
        names[nn[0]] = get(p, e, 2)
        coefs[nn[0]] = sign
        nn[0] += 1
        return 1
    }
    if (kd == N_IMM) {
        k[0] += sign * get(p, e, 2)
        return 1
    }
    if (kd != N_BINOP) {
        return 0
    }
    if (op_is(p, e, "+") || op_is(p, e, "-")) {
        var s2: u64 = sign
        if (op_is(p, e, "-")) {
            s2 = 0 - sign
        }
        return affine_of(p, get(p, e, 4), names, coefs, nn, k, sign) && affine_of(p, get(p, e, 5), names, coefs, nn, k, s2)
    }
    if (op_is(p, e, "*")) {                    // l'un des deux côtés sans nom : son coefficient
        var nl: [u64; 8]
        var cl: [u64; 8]
        var ml: u64 = 0
        var kl: u64 = 0
        var nr: [u64; 8]
        var cr: [u64; 8]
        var mr: u64 = 0
        var kr: u64 = 0
        if (!affine_of(p, get(p, e, 4), &nl[0], &cl[0], &ml, &kl, 1) || !affine_of(p, get(p, e, 5), &nr[0], &cr[0], &mr, &kr, 1)) {
            return 0
        }
        if (ml != 0 && mr != 0) {
            return 0
        }
        if (ml == 0) {
            return affine_of(p, get(p, e, 5), names, coefs, nn, k, sign * kl)
        }
        return affine_of(p, get(p, e, 4), names, coefs, nn, k, sign * kr)
    }
    return 0
}

fn affine_ok(p: ptr<P>, e: u64) -> bool {
    var names: [u64; 8]
    var coefs: [u64; 8]
    var nn: u64 = 0
    var k: u64 = 0
    return affine_of(p, e, &names[0], &coefs[0], &nn, &k, 1)
}

// la largeur d'un entier pour conditions.Kinds (INT_BITS) : un pointeur n'y est pas
fn kind_bits(p: ptr<P>, kind: u64) -> u64 {
    if (ptr_elem(p, kind) != NONE) {
        return 0
    }
    return int_bits(p, kind)
}

// la largeur d'un entier (8 à 64), d'un pointeur (64), 0 pour un autre type
// --- les structs (exprs.layout_structs : chaque champ aligné sur sa taille, comme en C) ----------

fn struct_named(p: ptr<P>, name: u64) -> u64 {
    if (name == NONE) {
        return NONE
    }
    var ss: slice<u64> = vec_slice(u64, &p[0].structs)
    for (var j: u64 = 0; j < ss.len; j += 1) {
        if (same_text(p, get(p, ss[j], 2), name)) {
            return ss[j]
        }
    }
    return NONE
}

// enums._with_niche : deux variantes, une seule valeur, un pointeur, une slice, un bool ou une enum
fn union_niche(p: ptr<P>, st: u64, uname: u64) -> bool {
    var payload: u64 = get(p, get(p, st, 4), 7)
    if (payload == NIL || get(p, payload, 7) != NIL) {
        return 0
    }
    var nvar: u64 = 0
    var ens: slice<u64> = vec_slice(u64, &p[0].enums)
    for (var j: u64 = 0; j < ens.len; j += 1) {
        if (get(p, ens[j], 5) != NONE && same_text(p, get(p, ens[j], 5), uname)) {
            var vr: u64 = get(p, ens[j], 4)
            while (vr != NIL) {
                nvar += 1
                vr = get(p, vr, 7)
            }
        }
    }
    if (nvar != 2) {
        return 0
    }
    var k: slice<u8> = text_of(p, get(p, payload, 3))
    if (word_is(k, "bool") || word_is(k, "ptr") || (k.len > 4 && word_is(k[0..4], "ptr<")) || (k.len > 6 && word_is(k[0..6], "slice<"))) {
        return 1
    }
    for (var j: u64 = 0; j < ens.len; j += 1) {
        if (same_text(p, get(p, ens[j], 2), get(p, payload, 3))) {
            return 1
        }
    }
    return 0
}

const NICHE_BIT = 1 << 62                  // N_STRUCT e : une union sans tag (enums._with_niche)

// une niche de pointeur : notée (regunions la met dans un registre) ; d'un bool, d'une enum, d'une slice : refusée
fn niche_mark(p: ptr<P>, st: u64) {
    var k: slice<u8> = text_of(p, get(p, get(p, get(p, st, 4), 7), 3))
    if (!(k.len > 4 && word_is(k[0..4], "ptr<"))) {
        unsupported("une union sans tag (enums._with_niche : la valeur libre d'un bool, d'une enum, d'une slice)")
    }
    set(p, st, 6, get(p, st, 6) | NICHE_BIT)
}

// une union (exprs._register_union) : le tag en 0, chaque variante au premier déplacement aligné
// pour toutes ; la taille arrondie au plus grand alignement
fn union_field(p: ptr<P>, st: u64, name: u64, off: ptr<u64>) -> u64 {
    if ((get(p, st, 6) & NICHE_BIT) != 0) {
        unsupported("une union sans tag en mémoire (exprs : un pointeur seul, pas encore)")
    }
    var tagf: u64 = get(p, st, 4)
    var tag_size: u64 = field_size(p, get(p, tagf, 3))
    var align: u64 = 1
    var largest: u64 = 0
    var f: u64 = get(p, tagf, 7)
    while (f != NIL) {
        var sz: u64 = field_size(p, get(p, f, 3))
        if (sz > align) {
            align = sz
        }
        if (sz > largest) {
            largest = sz
        }
        f = get(p, f, 7)
    }
    var at: u64 = (tag_size + align - 1) & (0 - align)
    if (name != NONE) {
        if (same_text(p, get(p, tagf, 2), name)) {
            off[0] = 0
            return get(p, tagf, 3)
        }
        f = get(p, tagf, 7)
        while (f != NIL) {
            if (same_text(p, get(p, f, 2), name)) {
                off[0] = at
                return get(p, f, 3)
            }
            f = get(p, f, 7)
        }
    }
    var salign: u64 = align
    if (tag_size > salign) {
        salign = tag_size
    }
    off[0] = (at + largest + salign - 1) & (0 - salign)
    return NONE
}

// les octets d'un champ : un entier ou un pointeur (une struct, un tableau, un flottant : refusés)
fn field_size(p: ptr<P>, kind: u64) -> u64 {
    var b: u64 = int_bits(p, kind)
    if (b == 0) {
        unsupported("un champ de struct hors des entiers et des pointeurs")
    }
    return b >> 3
}

// le type du champ name de st, son déplacement dans off ; name NONE : NONE, et la taille de st
fn field_of(p: ptr<P>, st: u64, name: u64, off: ptr<u64>) -> u64 {
    if (get(p, st, 3) == 1) {
        return union_field(p, st, name, off)
    }
    var o: u64 = 0
    var align: u64 = 1
    var f: u64 = get(p, st, 4)
    while (f != NIL) {
        var sz: u64 = field_size(p, get(p, f, 3))
        o = (o + sz - 1) & (0 - sz)            // les tailles sont des puissances de 2
        if (name != NONE && same_text(p, get(p, f, 2), name)) {
            off[0] = o
            return get(p, f, 3)
        }
        o += sz
        if (sz > align) {
            align = sz
        }
        f = get(p, f, 7)
    }
    off[0] = (o + align - 1) & (0 - align)
    return NONE
}

fn struct_size(p: ptr<P>, st: u64) -> u64 {
    var size: u64 = 0
    field_of(p, st, NONE, &size)
    return size
}

// le type d'un champ de ptr<S>, NONE si S n'est pas une struct ou n'a pas ce champ
fn field_kind(p: ptr<P>, pkind: u64, name: u64) -> u64 {
    var el: u64 = ptr_elem(p, pkind)
    if (el == NONE) {
        el = arr_elem(p, pkind)                // [S; 1] (structvars) : son élément (enums._elem)
    }
    var st: u64 = struct_named(p, el)
    if (st == NONE) {
        return NONE
    }
    var off: u64 = 0
    return field_of(p, st, name, &off)
}

// T de [T; n], NONE pour un autre type
fn arr_elem(p: ptr<P>, kind: u64) -> u64 {
    if (kind == NONE || kind == NIL) {
        return NONE
    }
    var t: slice<u8> = text_of(p, kind)
    if (t.len < 2 || t[0] != '[') {
        return NONE
    }
    var semi: u64 = NONE
    for (var j: u64 = 1; j < t.len && semi == NONE; j += 1) {
        if (t[j] == ';') {
            semi = j
        }
    }
    if (semi == NONE) {
        return NONE
    }
    var hi: u64 = semi
    while (hi > 1 && t[hi - 1] == ' ') {
        hi -= 1
    }
    return word_ref(p, t[1..hi])
}

fn int_bits(p: ptr<P>, kind: u64) -> u64 {
    if (kind == NONE) {
        return 0
    }
    if (ptr_elem(p, kind) != NONE) {
        return 64
    }
    var k: slice<u8> = text_of(p, kind)
    if (k.len > 3 && k[0] == 'f' && k[1] == 'n' && k[2] == '(') {
        return 64                              // fn(...) : une adresse de fonction (exprs.type_of)
    }
    if (word_is(k, "u8") || word_is(k, "i8") || word_is(k, "bool")) {   // bool : 0 ou 1, un octet
        return 8
    }
    if (word_is(k, "u16") || word_is(k, "i16")) {
        return 16
    }
    if (word_is(k, "u32") || word_is(k, "i32")) {
        return 32
    }
    if (word_is(k, "u64") || word_is(k, "i64")) {
        return 64
    }
    return 0
}

fn unsigned_kind(p: ptr<P>, kind: u64) -> bool {
    if (int_bits(p, kind) == 0) {
        return 0
    }
    var k: slice<u8> = text_of(p, kind)
    return k[0] == 'u' || word_is(k, "bool") || k[0] == 'f'   // fn(...) : sans signe
}

// kind, ou le type autour quand c'est un entier plus large (conditions.wider)
fn wider(p: ptr<P>, kind: u64, want: u64) -> u64 {
    var kb: u64 = kind_bits(p, kind)
    if (kb > 0 && kb < kind_bits(p, want)) {
        return want
    }
    if (kind != NONE) {
        return kind
    }
    return want
}

fn kind_add(h: ptr<H>, name: u64, kind: u64) {
    if (h[0].nk == 256) {
        unsupported("plus de 256 noms dans une fonction")
    }
    h[0].kn[h[0].nk] = name
    h[0].kk[h[0].nk] = kind
    h[0].nk += 1
}

fn kind_of_name(p: ptr<P>, h: ptr<H>, name: u64) -> u64 {
    var found: u64 = NONE
    for (var k: u64 = 0; k < h[0].nk; k += 1) {
        if (same_text(p, h[0].kn[k], name)) {
            found = h[0].kk[k]
        }
    }
    return found
}

fn kinds_collect(p: ptr<P>, h: ptr<H>, head: u64) {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            kind_add(h, get(p, k, 2), get(p, k, 3))
        } else if (kd == N_IF || kd == N_LOOP) {
            kinds_collect(p, h, get(p, k, 5))
            kinds_collect(p, h, get(p, k, 6))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                kinds_collect(p, h, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

fn fn_node(p: ptr<P>, m: ptr<M>, name: u64) -> u64 {
    for (var j: u64 = 0; j < m[0].ne; j += 1) {
        if (same_text(p, get(p, m[0].fnode[j], 2), name)) {
            return m[0].fnode[j]
        }
    }
    return NIL
}

// le type de l'argument k d'un appel à name, ou NONE
fn param_kind(p: ptr<P>, m: ptr<M>, name: u64, k: u64) -> u64 {
    var f: u64 = fn_node(p, m, name)
    if (f == NIL) {
        return NONE
    }
    var prm: u64 = get(p, f, 4)
    var j: u64 = 0
    while (prm != NIL) {
        if (j == k) {
            return get(p, prm, 3)
        }
        j += 1
        prm = get(p, prm, 7)
    }
    return NONE
}

// Kinds.of_field : le type de p[i].f, celui de kind_of sinon
fn kind_of_field(p: ptr<P>, h: ptr<H>, e: u64) -> u64 {
    if (is_kind(p, e, N_INDEX) && get(p, e, 3) != NONE) {
        return field_kind(p, kind_of_name(p, h, get(p, e, 2)), get(p, e, 3))
    }
    return kind_of(p, h, e)
}

fn kind_of(p: ptr<P>, h: ptr<H>, e: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        return kind_of_name(p, h, get(p, e, 2))
    }
    if (kd == N_FNCALL) {
        var f: u64 = fn_node(p, h[0].m, get(p, e, 2))
        if (f == NIL) {
            return NONE
        }
        return get(p, f, 3)
    }
    if (kd == N_CONVERT) {
        return get(p, e, 2)
    }
    if (kd == N_INDEX) {                       // l'élément d'un ptr<T> (un champ : of_field seulement)
        if (get(p, e, 3) != NONE) {
            return NONE
        }
        return ptr_elem(p, kind_of_name(p, h, get(p, e, 2)))
    }
    if (kd == N_BINOP) {
        var a: u64 = kind_of(p, h, get(p, e, 4))
        var b: u64 = kind_of(p, h, get(p, e, 5))
        var o: slice<u8> = text_of(p, get(p, e, 2))
        var shift: u64 = 0
        if (word_is(o, "<<") || word_is(o, ">>")) {
            shift = 1
        }
        var ab: u64 = kind_bits(p, a)
        if (shift == 0 && ab > 0 && ab < kind_bits(p, b)) {
            return b
        }
        if (a != NONE) {
            return a
        }
        return b
    }
    return NONE
}

// e peut sortir du type de ce qu'elle lit (conditions._leaves)
fn leaves(p: ptr<P>, e: u64) -> bool {
    if (get(p, e, 0) != N_BINOP) {
        return 0
    }
    var o: slice<u8> = text_of(p, get(p, e, 2))
    if (word_is(o, ">>") && !is_kind(p, get(p, e, 5), N_IMM)) {
        return 1
    }
    if (word_is(o, "+") || word_is(o, "-") || word_is(o, "*") || word_is(o, "<<")) {
        return 1
    }
    return leaves(p, get(p, e, 4)) || leaves(p, get(p, e, 5))
}

// --- les appels hors des expressions (conditions._Hoister) -------------------------------------

// les temporaires d'un drapeau : déclarés une fois, avant (une boucle les recalcule au latch)
struct T {
    names: [u64; 64]
    kinds: [u64; 64]
    n: u64
}

fn copy_node(p: ptr<P>, e: u64) -> u64 {
    return node(p, get(p, e, 0), get(p, e, 1), get(p, e, 2), get(p, e, 3), get(p, e, 4), get(p, e, 5), get(p, e, 6))
}

fn temp_decl(p: ptr<P>, line: u64, name: u64, kind: u64, init: u64) -> u64 {
    return node(p, N_VARDECL, line, name, kind, init, 0, 0)
}

// e avec chaque appel qui n'en est pas le tout (top) calculé avant dans une variable, ceux de
// l'intérieur d'abord, de gauche à droite (calls) ; pre reçoit les déclarations. Rend des nœuds
// neufs : une condition de while sert au if et à la boucle.
// want : le type dans lequel e est calculée (stockée, passée, rendue), ou NONE (calls)
fn hoist_expr(p: ptr<P>, h: ptr<H>, e: u64, line: u64, top: u64, want: u64, pre: ptr<u64>) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_FNCALL) {
        var call: u64 = node(p, N_FNCALL, get(p, e, 1), get(p, e, 2), get(p, e, 3), passed(p, h, e, line, pre), 0, 0)
        if (top == 1) {
            return call
        }
        return hoisted_name(p, h, call, word_ref(p, "u64"), NONE, line, pre)
    }
    if (kd == N_BINOP) {
        var l: u64 = hoist_expr(p, h, get(p, e, 4), line, 0, want, pre)
        var r: u64 = hoist_expr(p, h, get(p, e, 5), line, 0, want, pre)
        if (is_div(p, e) && top == 0) {        // une division dans une expression : seule, avant
            var kind: u64 = kind_of(p, h, e)
            if (kind == NONE) {
                kind = word_ref(p, "u64")
            }
            if (leaves(p, get(p, e, 4)) || leaves(p, get(p, e, 5))) {
                kind = wider(p, kind, want)
            }
            var dlhs: u64 = div_operand(p, h, l, kind, line, pre)
            var drhs: u64 = div_operand(p, h, r, kind, line, pre)
            var div: u64 = node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), dlhs, drhs, get(p, e, 6))
            return hoisted_name(p, h, div, kind, kind, line, pre)
        }
        return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), l, r, get(p, e, 6))
    }
    if (kd == N_CONVERT) {
        return node(p, N_CONVERT, get(p, e, 1), get(p, e, 2), 0, hoist_expr(p, h, get(p, e, 4), line, 0, NONE, pre), 0, 0)
    }
    if (kd == N_INDEX) {
        return hoist_index(p, h, e, line, pre)
    }
    if (kd == N_CHAINED) {
        return hoist_chain(p, h, e, line, pre)
    }
    if (kd == N_VALUES) {                      // return (a / b, a % b) : chaque valeur, pas au sommet
        var items: u64 = NIL
        var it: u64 = get(p, e, 4)
        while (it != NIL) {
            var nx: u64 = get(p, it, 7)
            var got: u64 = hoist_expr(p, h, it, line, 0, NONE, pre)
            if (got == it) {
                got = copy_node(p, it)
            }
            set(p, got, 7, NIL)
            items = append(p, items, got)
            it = nx
        }
        return node(p, N_VALUES, get(p, e, 1), get(p, e, 2), get(p, e, 3), items, get(p, e, 5), get(p, e, 6))
    }
    return e
}

// p[i].next[j].x (_Hoister.chain) : le pointeur de chaque maillon chargé d'abord dans sa variable,
// var __c12_0: ptr<Node> = p[i].next, puis __c12_0[j].x
fn hoist_chain(p: ptr<P>, h: ptr<H>, e: u64, line: u64, pre: ptr<u64>) -> u64 {
    var first: u64 = get(p, e, 4)
    if (is_kind(p, first, N_CHAINED)) {
        first = hoist_chain(p, h, first, line, pre)
    }
    var inner: u64 = hoist_expr(p, h, first, line, 0, NONE, pre)
    if (is_kind(p, inner, N_REF)) {
        unsupported("un maillon de chaîne qui est un tableau (son adresse)")
    }
    var kind: u64 = kind_of_field(p, h, inner)
    if (kind == NONE || ptr_elem(p, kind) == NONE) {
        unsupported("un maillon de chaîne qui n'est pas un ptr<T> (une erreur pour sema)")
    }
    var held: u64 = hoisted_name(p, h, inner, kind, NONE, line, pre)
    var idx: u64 = node(p, N_INDEX, get(p, e, 1), get(p, held, 2), get(p, e, 2), get(p, e, 5), 0, 0)
    return hoist_index(p, h, idx, line, pre)
}

// a[idx[i]], a[i * j] : un indice qu'une adresse ne tient pas, calculé avant, seul ; k de e + k
// reste au déplacement (_Hoister.index)
fn hoist_index(p: ptr<P>, h: ptr<H>, e: u64, line: u64, pre: ptr<u64>) -> u64 {
    var nw: u64 = hoist_expr(p, h, get(p, e, 4), line, 0, NONE, pre)
    if (!affine_ok(p, nw)) {
        var kind: u64 = kind_of_field(p, h, nw)
        if (kind == NONE) {
            kind = word_ref(p, "u64")
        }
        var rest: u64 = nw
        var k: u64 = 0
        var going: u64 = 1
        while (going == 1) {
            going = 0
            if (is_kind(p, rest, N_BINOP) && op_is(p, rest, "+") && is_kind(p, get(p, rest, 4), N_IMM) && !affine_ok(p, get(p, rest, 5))) {
                k += get(p, get(p, rest, 4), 2)
                rest = get(p, rest, 5)
                going = 1
            } else if (is_kind(p, rest, N_BINOP) && op_is(p, rest, "+") && is_kind(p, get(p, rest, 5), N_IMM) && !affine_ok(p, get(p, rest, 4))) {
                k += get(p, get(p, rest, 5), 2)
                rest = get(p, rest, 4)
                going = 1
            } else if (is_kind(p, rest, N_BINOP) && op_is(p, rest, "-") && is_kind(p, get(p, rest, 5), N_IMM) && !affine_ok(p, get(p, rest, 4))) {
                k -= get(p, get(p, rest, 5), 2)
                rest = get(p, rest, 4)
                going = 1
            }
        }
        var held: u64 = hoisted_name(p, h, rest, kind, NONE, line, pre)
        nw = held
        if (k != 0) {
            if ((k >> 63) == 0) {
                nw = node(p, N_BINOP, line, word_ref(p, "+"), 0, held, imm(p, k), 0)
            } else {
                nw = node(p, N_BINOP, line, word_ref(p, "-"), 0, held, imm(p, 0 - k), 0)
            }
        }
    }
    return node(p, N_INDEX, get(p, e, 1), get(p, e, 2), get(p, e, 3), nw, 0, 0)
}

// les arguments d'un appel, chacun calculé dans le type de son paramètre (passed)
fn passed(p: ptr<P>, h: ptr<H>, call: u64, line: u64, pre: ptr<u64>) -> u64 {
    var args: u64 = NIL
    var a: u64 = get(p, call, 4)
    var k: u64 = 0
    while (a != NIL) {
        var want: u64 = param_kind(p, h[0].m, get(p, call, 2), k)
        args = append(p, args, copy_node(p, hoist_expr(p, h, a, line, 0, want, pre)))
        a = get(p, a, 7)
        k += 1
    }
    return args
}

// e dans une variable de son type (kind s'il est inconnu), ou de least s'il est plus large (named)
fn hoisted_name(p: ptr<P>, h: ptr<H>, e: u64, kind: u64, least: u64, line: u64, pre: ptr<u64>) -> u64 {
    var name: u64 = flag_name(p, h, line)
    var held: u64 = kind_of(p, h, e)
    if (held == NONE) {
        held = kind
    }
    if (least != NONE) {
        held = wider(p, held, least)
        if (held == NONE) {
            held = kind
        }
    }
    kind_add(h, name, held)
    pre[0] = append(p, pre[0], temp_decl(p, line, name, held, e))
    return node(p, N_NAME, 0, name, 0, 0, 0, 0)
}

// ce qu'une division lit : une variable ou une constante (operand)
fn div_operand(p: ptr<P>, h: ptr<H>, e: u64, kind: u64, line: u64, pre: ptr<u64>) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME || kd == N_IMM) {
        return e
    }
    var x: u64 = split(p, h, e, kind, line, pre)
    if (get(p, x, 0) == N_NAME) {
        return x
    }
    var least: u64 = NONE
    if (leaves(p, x)) {
        least = kind
    }
    return hoisted_name(p, h, x, kind, least, line, pre)
}

// une comparaison gardée dans un bool (kind bool) : ses côtés que cmp ne prend pas (un calcul, un
// élément qui n'est pas u64 / i64, le gauche de deux éléments, une constante hors d'un imm32, un
// flottant) rangés d'abord dans une variable (conditions._Hoister.compared)
fn bool_compared(p: ptr<P>, h: ptr<H>, e: u64, kind: u64, line: u64, pre: ptr<u64>) -> u64 {
    if (kind == NONE || kind == NIL || e == NIL || !is_kind(p, e, N_BINOP) || !is_cmp(p, e)) {
        return e
    }
    var kt: slice<u8> = text_of(p, kind)
    if (!word_is(kt, "bool")) {
        return e
    }
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    var element: u64 = 0
    if (is_kind(p, lhs, N_INDEX) && is_kind(p, rhs, N_INDEX)) {
        element = 1
    }
    var l2: u64 = compared_side(p, h, lhs, rhs, element, line, pre)
    var r2: u64 = compared_side(p, h, rhs, lhs, 0, line, pre)
    return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), l2, r2, get(p, e, 6))
}

fn compared_side(p: ptr<P>, h: ptr<H>, side: u64, other: u64, left_of_two: u64, line: u64, pre: ptr<u64>) -> u64 {
    var held: u64 = kind_of_field(p, h, side)
    if (held == NONE && !is_kind(p, other, N_IMM) && !is_kind(p, other, N_FLOAT)) {
        held = kind_of_field(p, h, other)
    }
    var simple: u64 = 0
    if (is_kind(p, side, N_NAME) || is_kind(p, side, N_IMM)) {
        simple = 1
    }
    if (is_kind(p, side, N_IMM) && !fits32(p, side)) {
        var high: u64 = 0                      // HIGH : un imm32 négatif, étendu de son signe
        if (get(p, side, 3) == 0 && get(p, side, 2) >= 0xFFFFFFFF80000000) {
            high = 1
        }
        if (high == 0) {
            simple = 0
            held = kind_of_field(p, h, other)
        }
    }
    if (is_kind(p, side, N_INDEX)) {
        simple = 0
        if (held != NONE && held != NIL && left_of_two == 0) {
            var ht: slice<u8> = text_of(p, held)
            if (word_is(ht, "u64") || word_is(ht, "i64")) {
                simple = 1
            }
        }
    }
    if (is_kind(p, side, N_FLOAT)) {
        simple = 0
        held = kind_of_field(p, h, other)
        if (held == NONE) {
            held = word_ref(p, "f64")
        }
    }
    if (simple == 1) {
        return side
    }
    if (is_kind(p, side, N_BINOP) && is_cmp(p, side)) {
        unsupported("une comparaison d'une comparaison (conditions.named : un bool)")
    }
    if (held == NONE || held == NIL) {
        held = word_ref(p, "u64")
    }
    return hoisted_name(p, h, side, held, NONE, line, pre)
}

// un côté de comparaison : ses appels et divisions avant, côté par côté (split)
fn split(p: ptr<P>, h: ptr<H>, e: u64, kind: u64, line: u64, pre: ptr<u64>) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_FNCALL) {
        var call: u64 = node(p, N_FNCALL, get(p, e, 1), get(p, e, 2), get(p, e, 3), passed(p, h, e, line, pre), 0, 0)
        return hoisted_name(p, h, call, kind, NONE, line, pre)
    }
    if (is_div(p, e) && needs_stmt(p, e)) {
        var a: u64 = div_operand(p, h, get(p, e, 4), kind, line, pre)
        var b: u64 = div_operand(p, h, get(p, e, 5), kind, line, pre)
        var div: u64 = node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), a, b, get(p, e, 6))
        return hoisted_name(p, h, div, kind, NONE, line, pre)
    }
    if (kd == N_BINOP) {
        var l: u64 = split(p, h, get(p, e, 4), kind, line, pre)
        var r: u64 = split(p, h, get(p, e, 5), kind, line, pre)
        return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), l, r, get(p, e, 6))
    }
    if (kd == N_CONVERT) {
        var inner: u64 = kind_of(p, h, get(p, e, 4))
        if (inner == NONE) {
            inner = kind
        }
        return node(p, N_CONVERT, get(p, e, 1), get(p, e, 2), 0, split(p, h, get(p, e, 4), inner, line, pre), 0, 0)
    }
    if (kd == N_INDEX) {
        return hoist_index(p, h, e, line, pre)
    }
    if (kd == N_CHAINED) {
        return hoist_chain(p, h, e, line, pre)
    }
    return e
}

// un côté de comparaison, le type de l'autre côté s'il le faut (side)
fn side_split(p: ptr<P>, h: ptr<H>, e: u64, other: u64, line: u64, pre: ptr<u64>) -> u64 {
    if (!needs_stmt(p, e)) {
        return e
    }
    var kind: u64 = kind_of(p, h, e)
    if (kind == NONE && !is_kind(p, other, N_IMM)) {
        kind = kind_of(p, h, other)
    }
    if (kind == NONE) {
        kind = word_ref(p, "u64")
    }
    return split(p, h, e, kind, line, pre)
}

// une feuille, ses côtés sans appel (cond, side)
fn hoist_cond(p: ptr<P>, h: ptr<H>, c: u64, pre: ptr<u64>) -> u64 {
    var first: u64 = 1
    return hoist_leaves(p, h, c, pre, &first)
}

fn hoist_leaves(p: ptr<P>, h: ptr<H>, c: u64, pre: ptr<u64>, first: ptr<u64>) -> u64 {
    var kd: u64 = get(p, c, 0)
    if (kd == N_COND) {
        var line: u64 = get(p, c, 1)
        var l: u64 = get(p, c, 4)
        var r: u64 = get(p, c, 5)
        if (first[0] == 0) {                   // après && / || : une division par 2^k est un décalage
            l = shifted(p, h, l)
            r = shifted(p, h, r)
        }
        var l2: u64 = side_split(p, h, l, r, line, pre)
        r = side_split(p, h, r, l, line, pre)
        l = l2
        first[0] = 0
        return node(p, N_COND, line, get(p, c, 2), get(p, c, 3), l, r, get(p, c, 6))
    }
    if (kd == N_BOOLOP) {
        var lside: u64 = hoist_leaves(p, h, get(p, c, 4), pre, first)
        var rside: u64 = hoist_leaves(p, h, get(p, c, 5), pre, first)
        return node(p, N_BOOLOP, get(p, c, 1), get(p, c, 2), get(p, c, 3), lside, rside, get(p, c, 6))
    }
    return node(p, N_NOT, get(p, c, 1), 0, 0, hoist_leaves(p, h, get(p, c, 4), pre, first), 0, 0)
}

fn leaf_calls(p: ptr<P>, h: ptr<H>, c: u64, seen: ptr<u64>) -> bool {
    var kd: u64 = get(p, c, 0)
    if (kd == N_COND) {
        seen[0] += 1
        return seen[0] > 1 && (needs_stmt(p, shifted(p, h, get(p, c, 4))) || needs_stmt(p, shifted(p, h, get(p, c, 5))))
    }
    if (kd == N_BOOLOP) {
        var first: bool = leaf_calls(p, h, get(p, c, 4), seen)
        var second: bool = leaf_calls(p, h, get(p, c, 5), seen)
        return first || second
    }
    return leaf_calls(p, h, get(p, c, 4), seen)
}

// c se teste tel qu'écrit : après sa première feuille, aucun appel (eager)
fn eager(p: ptr<P>, h: ptr<H>, c: u64) -> bool {
    var seen: u64 = 0
    return !leaf_calls(p, h, c, &seen)
}

// les instructions qui laissent la valeur de c (0 ou 1) dans flag, chaque terme calculé
// seulement si ceux d'avant ne décident pas (conditions._Hoister.lazy)
fn lazy(p: ptr<P>, h: ptr<H>, c: u64, flag: u64, line: u64, temps: ptr<T>) -> u64 {
    var kd: u64 = get(p, c, 0)
    if (kd == N_COND) {
        var pre: u64 = NIL
        var leaf: u64 = hoist_cond(p, h, c, &pre)
        var out: u64 = NIL
        var d: u64 = pre
        while (d != NIL) {
            if (temps[0].n == 64) {
                unsupported("plus de 64 appels dans une condition")
            }
            temps[0].names[temps[0].n] = get(p, d, 2)
            temps[0].kinds[temps[0].n] = get(p, d, 3)
            temps[0].n += 1
            var target: u64 = node(p, N_NAME, 0, get(p, d, 2), 0, 0, 0, 0)
            out = append(p, out, node(p, N_ASSIGN, line, word_ref(p, ""), 0, target, get(p, d, 4), 0))
            d = get(p, d, 7)
        }
        var one: u64 = flag_set(p, flag, "", 1, line)
        var set_one: u64 = node(p, N_IF, line, 0, 0, leaf, one, NIL)
        return append(p, append(p, out, flag_set(p, flag, "", 0, line)), set_one)
    }
    if (kd == N_BOOLOP) {
        var rest: u64 = lazy(p, h, get(p, c, 5), flag, line, temps)
        var op: slice<u8> = "=="
        if (op_is(p, c, "&&")) {
            op = "!="
        }
        var fname: u64 = node(p, N_NAME, 0, flag, 0, 0, 0, 0)
        var decided: u64 = node(p, N_COND, line, word_ref(p, op), 0, fname, imm_node(p, 0, 0), 0)
        var first: u64 = lazy(p, h, get(p, c, 4), flag, line, temps)
        return append(p, first, node(p, N_IF, line, 0, 0, decided, rest, NIL))
    }
    var inner: u64 = lazy(p, h, get(p, c, 4), flag, line, temps)
    return append(p, inner, flag_set(p, flag, "^", 1, line))
}

// c calculée dans un drapeau : decls reçoit les déclarations, body le calcul ; rend le test flag != 0
fn flagged(p: ptr<P>, h: ptr<H>, c: u64, line: u64, decls: ptr<u64>, body: ptr<u64>) -> u64 {
    var flag: u64 = flag_name(p, h, line)
    kind_add(h, flag, word_ref(p, "u8"))
    var temps: T
    temps.n = 0
    body[0] = lazy(p, h, c, flag, line, &temps)
    decls[0] = node(p, N_VARDECL, line, flag, word_ref(p, "u8"), NIL, 0, 0)
    for (var j: u64 = 0; j < temps.n; j += 1) {
        decls[0] = append(p, decls[0], temp_decl(p, line, temps.names[j], temps.kinds[j], NIL))
    }
    var fname: u64 = node(p, N_NAME, 0, flag, 0, 0, 0, 0)
    return node(p, N_COND, line, word_ref(p, "!="), 0, fname, imm_node(p, 0, 0), 0)
}

// les appels hors des expressions et des conditions (conditions._Hoister.block)
fn hoist_block(p: ptr<P>, h: ptr<H>, head: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var nxt: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        var kd: u64 = get(p, k, 0)
        var line: u64 = get(p, k, 1)
        var pre: u64 = NIL
        if (kd == N_ASSIGN) {
            var op: slice<u8> = text_of(p, get(p, k, 2))
            var top: u64 = 0
            if (op.len == 0) {
                top = 1
            }
            var held: u64 = NONE
            var target: u64 = get(p, k, 4)
            var elem: u64 = 0
            if (is_kind(p, target, N_INDEX) || is_kind(p, target, N_CHAINED)) {
                elem = 1                       // p[i].next[0].v = x : la chaîne chargée avant (calls)
            }
            if (is_kind(p, get(p, k, 5), N_FNCALL) && (op.len != 0 || elem == 1)) {
                // p[i] = f(x), s += f(x) : l'appel d'abord, dans une variable, puis le store
                set(p, k, 5, hoist_expr(p, h, get(p, k, 5), line, 0, NONE, &pre))
                if (elem == 1) {
                    set(p, k, 4, hoist_expr(p, h, target, line, 0, NONE, &pre))
                }
            } else {
                if (elem == 1) {
                    set(p, k, 4, hoist_expr(p, h, target, line, 0, NONE, &pre))
                }
                if (is_kind(p, target, N_NAME) || is_kind(p, target, N_INDEX)) {
                    held = kind_of_field(p, h, target)   // une chaîne : Kinds.of n'en sait rien
                }
                var hv: u64 = hoist_expr(p, h, get(p, k, 5), line, top, held, &pre)
                var ck: u64 = held
                if (op.len != 0) {
                    ck = NONE
                }
                set(p, k, 5, bool_compared(p, h, hv, ck, line, &pre))
            }
        } else if (kd == N_VARDECL && get(p, k, 4) != NIL) {
            var dv: u64 = hoist_expr(p, h, get(p, k, 4), line, 1, get(p, k, 3), &pre)
            set(p, k, 4, bool_compared(p, h, dv, get(p, k, 3), line, &pre))
        } else if (kd == N_RETURN && get(p, k, 4) != NIL) {
            var rv: u64 = hoist_expr(p, h, get(p, k, 4), line, 1, h[0].ret, &pre)
            set(p, k, 4, bool_compared(p, h, rv, h[0].ret, line, &pre))
        } else if (kd == N_CALLSTMT) {
            set(p, k, 4, hoist_expr(p, h, get(p, k, 4), line, 1, NONE, &pre))
        }
        out = append(p, out, pre)
        if (kd == N_IF && !eager(p, h, get(p, k, 4))) {
            var decls: u64 = NIL
            var body: u64 = NIL
            set(p, k, 4, flagged(p, h, get(p, k, 4), line, &decls, &body))
            out = append(p, append(p, out, decls), hoist_block(p, h, body))
            set(p, k, 5, hoist_block(p, h, get(p, k, 5)))
            set(p, k, 6, hoist_block(p, h, get(p, k, 6)))
        } else if (kd == N_LOOP && (!eager(p, h, get(p, k, 4)) || final_or(p, get(p, k, 4)))) {
            // une boucle est un do-while : c se calcule à la fin du tour (au latch)
            var ldecls: u64 = NIL
            var lbody: u64 = NIL
            set(p, k, 4, flagged(p, h, get(p, k, 4), line, &ldecls, &lbody))
            var again: u64 = hoist_block(p, h, lbody)
            out = append(p, out, ldecls)
            set(p, k, 5, hoist_block(p, h, get(p, k, 5)))
            set(p, k, 6, append(p, hoist_block(p, h, get(p, k, 6)), again))
        } else if (kd == N_IF) {
            var ipre: u64 = NIL
            set(p, k, 4, hoist_cond(p, h, get(p, k, 4), &ipre))
            var dk: u64 = ipre
            while (dk != NIL) {                // déclarées à la ligne du if (les noms : celle de la feuille)
                set(p, dk, 1, line)
                dk = get(p, dk, 7)
            }
            out = append(p, out, ipre)
            set(p, k, 5, hoist_block(p, h, get(p, k, 5)))
            set(p, k, 6, hoist_block(p, h, get(p, k, 6)))
        } else if (kd == N_LOOP) {
            var lpre: u64 = NIL
            set(p, k, 4, hoist_cond(p, h, get(p, k, 4), &lpre))
            var redo: u64 = NIL                // déclarées une fois, dehors ; recalculées au latch
            var d: u64 = lpre
            while (d != NIL) {
                out = append(p, out, temp_decl(p, line, get(p, d, 2), get(p, d, 3), NIL))
                var target: u64 = node(p, N_NAME, 0, get(p, d, 2), 0, 0, 0, 0)
                redo = append(p, redo, node(p, N_ASSIGN, line, word_ref(p, ""), 0, target, get(p, d, 4), 0))
                d = get(p, d, 7)
            }
            set(p, k, 5, hoist_block(p, h, get(p, k, 5)))
            set(p, k, 6, append(p, hoist_block(p, h, get(p, k, 6)), redo))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                set(p, am, 5, hoist_block(p, h, get(p, am, 5)))
                am = get(p, am, 7)
            }
        }
        out = append(p, out, k)
        k = nxt
    }
    return out
}

// __c<ligne>_<k>
fn flag_name(p: ptr<P>, h: ptr<H>, line: u64) -> u64 {
    var k: u64 = 0
    var at: u64 = NONE
    for (var j: u64 = 0; j < h[0].n; j += 1) {
        if (h[0].lines[j] == line) {
            at = j
        }
    }
    if (at == NONE) {
        if (h[0].n == 64) {
            unsupported("plus de 64 lignes à drapeau")
        }
        at = h[0].n
        h[0].lines[at] = line
        h[0].counts[at] = 0
        h[0].n += 1
    }
    k = h[0].counts[at]
    h[0].counts[at] += 1
    var m: u64 = mark(p)
    put_str(p, "__c")
    put_number(p, line)
    put_byte(p, '_')
    put_number(p, k)
    return since(p, m)
}

fn final_or(p: ptr<P>, c: u64) -> bool {
    var x: u64 = c
    while (get(p, x, 0) == N_BOOLOP && op_is(p, x, "&&")) {
        x = get(p, x, 5)
    }
    return get(p, x, 0) == N_BOOLOP
}

fn flag_set(p: ptr<P>, flag: u64, op: slice<u8>, v: u64, line: u64) -> u64 {
    var target: u64 = node(p, N_NAME, 0, flag, 0, 0, 0, 0)
    return node(p, N_ASSIGN, line, word_ref(p, op), 0, target, imm_node(p, v, 0), 0)
}



// --- les durées de vie (exprs.live_ranges, _exact) ----------------------------------------------

// les variables qu'une expression ou une condition lit (bits)
fn reads(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM || kd == N_ADDROF) {
        return 0
    }
    if (kd == N_NAME && arr_index(c, get(p, e, 2)) != NONE) {
        return 0                               // un tableau local : son adresse, aucune variable lue
    }
    if (kd == N_NAME) {
        var v: u64 = vindex(c, get(p, e, 2))
        if (v == NONE) {
unsupported("un nom qui n'est pas une variable de la fonction")
        }
        return 1 << v
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP) {
        return reads(c, get(p, e, 4)) | reads(c, get(p, e, 5))
    }
    if (kd == N_NOT || kd == N_CONVERT || kd == N_REF) {
        return reads(c, get(p, e, 4))
    }
    if (is_gview(p, e)) {                      // T@&G[k] : aucune variable pour base
        return reads(c, get(p, e, 4))
    }
    if (kd == N_INDEX && arr_index(c, get(p, e, 2)) != NONE) {
        return reads(c, get(p, e, 4))          // un tableau local : aucune variable pour base
    }
    if (kd == N_INDEX) {                       // la base, puis l'indice (exprs._names)
        var bv: u64 = vindex(c, get(p, e, 2))
        if (bv == NONE) {
            unsupported("un accès p[i] hors d'une variable ptr<entier>")
        }
        return (1 << bv) | reads(c, get(p, e, 4))
    }
    if (kd == N_FNCALL || kd == N_VALUES) {
        var out: u64 = 0
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            out = out | reads(c, a)
            a = get(p, a, 7)
        }
        return out
    }
    if (kd == N_ATOMIC) {                      // s.misplaced_atomic : l'erreur de Python
        unsupported("une opération atomique ailleurs que seule sur sa ligne")
    }
    unsupported("une expression hors du premier jalon")
    return 0
}

// ce que lisent les arguments d'une opération atomique (exprs._names)
fn atomic_reads(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = 0
    var a: u64 = get(p, e, 4)
    while (a != NIL) {
        out = out | reads(c, a)
        a = get(p, a, 7)
    }
    return out
    return 0
}

fn grow(c: ptr<C>, at: u64) {
    while (c[0].use.len <= at) {
        vec_push_or_exit(u64, &c[0].use, &c[0].p[0].heap, 0)
        vec_push_or_exit(u64, &c[0].defs, &c[0].p[0].heap, 0)
        vec_push_or_exit(u64, &c[0].succ, &c[0].p[0].heap, NIL)
    }
}

fn touch(c: ptr<C>, at: u64, bits: u64, write: u64) {
    grow(c, at)
    if (write == 1) {
        vput(&c[0].defs, at, vget(&c[0].defs, at) | bits)
    } else {
        vput(&c[0].use, at, vget(&c[0].use, at) | bits)
    }
}

// les positions : une par instruction ; if et do-while en prennent une, puis leurs corps (le test
// d'une boucle : une de plus, à sa fin), puis une après eux
fn visit(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var at: u64 = c[0].npos
        vput(&c[0].pos, k, at)
        grow(c, at)
        var kd: u64 = get(p, k, 0)
        var call: u64 = call_of(p, k)
        if (call != NIL) {                     // sema : live.calls, live.callees
            vec_push_or_exit(u64, &c[0].calls, &p[0].heap, at)
            vec_push_or_exit(u64, &c[0].calls, &p[0].heap, fn_index(c[0].m, p, get(p, call, 2)))
            if (il_mode(p, call) == 3) {
                c[0].tails += 1
            }
        }
        if (div_of(p, k) != NIL) {
            vec_push_or_exit(u64, &c[0].divs, &p[0].heap, at)
        } else if (cas_of(p, k)) {             // lock cmpxchg : rax seul (taken_at), le bit 62
            vec_push_or_exit(u64, &c[0].divs, &p[0].heap, at | (1 << 62))
        }
        var by: u64 = 0
        if (kd == N_VARDECL || kd == N_RETURN) {
            by = turn_counts(c, get(p, k, 4))
        } else if (kd == N_ASSIGN) {
            by = turn_counts(c, get(p, k, 5))
        }
        if (by != 0) {                         // sema : live.turns
            vec_push_or_exit(u64, &c[0].turns, &p[0].heap, at)
            vec_push_or_exit(u64, &c[0].turns, &p[0].heap, by)
        }
        if (kd == N_VARDECL && arr_index(c, get(p, k, 2)) != NONE) {
            // un tableau local : aucune variable, rien de vivant (son adresse est x29 / rsp + k)
        } else if (kd == N_VARDECL) {
            var dv: u64 = vindex(c, get(p, k, 2))
            if (get(p, k, 4) != NIL) {
                touch(c, at, reads(c, get(p, k, 4)), 0)
                touch(c, at, 1 << dv, 1)
            } else if (c[0].declared[dv] == NONE) {
                c[0].declared[dv] = at          // sans valeur : pas vivante ; jamais utilisée, sa place est ici
            }
        } else if (kd == N_ASSIGN && is_kind(p, get(p, k, 5), N_ATOMIC)) {
            var ar: u64 = atomic_reads(c, get(p, k, 5))
            var atg: u64 = get(p, k, 4)
            if (is_kind(p, atg, N_NAME)) {     // old = atomic_add(c[i], v) : assign
                var atv: u64 = 1 << vindex(c, get(p, atg, 2))
                if ((ar & atv) == 0) {
                    touch(c, at, ar, 0)
                    touch(c, at, atv, 1)
                } else {
                    touch(c, at, atv | ar, 0)
                }
            } else {                           // atomic_add(c[i], 1), fence() : sans résultat
                touch(c, at, ar, 0)
            }
        } else if (kd == N_ASSIGN) {
            var target: u64 = get(p, k, 4)
            if (get(p, target, 0) == N_INDEX) {    // un store : il lit la base, l'indice et la valeur
                touch(c, at, reads(c, target) | reads(c, get(p, k, 5)), 0)
                c[0].npos += 1
                k = get(p, k, 7)
                continue
            }
            if (get(p, target, 0) == N_VALUES) {   // q, r = divmod(a, b) : les deux écrites
                var rv: u64 = reads(c, get(p, k, 5))
                var wv: u64 = reads(c, target)
                var vop: slice<u8> = text_of(p, get(p, k, 2))
                if (vop.len == 0 && (rv & wv) == 0) {
                    touch(c, at, rv, 0)
                    touch(c, at, wv, 1)
                } else {
                    touch(c, at, wv | rv, 0)
                }
                c[0].npos += 1
                k = get(p, k, 7)
                continue
            }
            if (get(p, target, 0) != N_NAME) {
                unsupported("une affectation à autre chose qu'une variable")
            }
            var tv: u64 = 1 << vindex(c, get(p, target, 2))
            var rd: u64 = reads(c, get(p, k, 5))
            var op: slice<u8> = text_of(p, get(p, k, 2))
            if (op.len == 0 && (rd & tv) == 0) {
                touch(c, at, rd, 0)
                touch(c, at, tv, 1)
            } else {
                touch(c, at, tv | rd, 0)
            }
        } else if (kd == N_RETURN || kd == N_CALLSTMT) {
            touch(c, at, reads(c, get(p, k, 4)), 0)
        } else if (kd == N_LOOP) {
            c[0].npos += 1
            visit(c, get(p, k, 5))
            visit(c, get(p, k, 6))
            var test: u64 = c[0].npos
            touch(c, test, reads(c, get(p, k, 4)), 0)
            vput(&c[0].loop_end, k, test)
        } else if (kd == N_IF) {
            touch(c, at, reads(c, get(p, k, 4)), 0)
            c[0].npos += 1
            visit(c, get(p, k, 5))
            visit(c, get(p, k, 6))
        } else if (kd == N_MATCH) {             // comme un if à plusieurs branches
            touch(c, at, reads(c, get(p, k, 4)), 0)
            c[0].npos += 1
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                visit(c, get(p, am, 5))
                am = get(p, am, 7)
            }
        } else if (kd == N_GOTO) {             // sans durées de vie ensuite (nolive)
            touch(c, at, reads(c, get(p, k, 4)), 0)
        } else if (kd == N_INSTR) {            // live_ranges : les noms lus, le premier écrit entier (_written_whole)
            var wv: u64 = instr_whole(c, k)
            var ir: u64 = 0
            var io: u64 = get(p, k, 4)
            if (wv != NONE) {
                io = get(p, io, 7)
            }
            while (io != NIL) {
                ir = ir | instr_reads(c, io)
                io = get(p, io, 7)
            }
            touch(c, at, ir, 0)
            if (wv != NONE) {
                touch(c, at, 1 << wv, 1)
            }
        } else if (kd != N_BREAK && kd != N_CONTINUE && kd != N_LABEL && kd != N_MODE) {
            unsupported("une instruction hors du premier jalon")
        }
        c[0].npos += 1
        k = get(p, k, 7)
    }
}

// les variables qu'un opérande d'instruction écrite nomme (un registre : aucune)
fn instr_reads(c: ptr<C>, o: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, o, 0)
    if (kd == N_NAME) {
        var v: u64 = vindex(c, get(p, o, 2))
        if (v == NONE) {
            return 0
        }
        return 1 << v
    }
    if (kd == N_MEM) {
        var out: u64 = 0
        var t: u64 = get(p, o, 4)
        while (t != NIL) {
            if (get(p, t, 2) != NONE) {
                var tv: u64 = vindex(c, get(p, t, 2))
                if (tv != NONE) {
                    out = out | (1 << tv)
                }
            }
            t = get(p, t, 7)
        }
        return out
    }
    return 0
}

// exprs._written_whole : la variable que l'instruction écrit sans la lire (tzcnt k, m), NONE ;
// pas un u8 ni un u16 (le haut du registre gardé)
fn instr_whole(c: ptr<C>, k: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var mn: slice<u8> = text_of(p, get(p, k, 2))
    var first: u64 = get(p, k, 4)
    if (first == NIL) {
        return NONE
    }
    var n: u64 = 0
    var o: u64 = first
    while (o != NIL) {
        n += 1
        o = get(p, o, 7)
    }
    var sem: u64 = isa_sem(mn)
    var whole: bool = 0
    if (sem != NONE && (sem & S_DW) != 0 && (sem & S_DR) == 0) {
        whole = 1
    }
    if (!whole && !writes_first_a64(mn, n)) {
        return NONE
    }
    if (get(p, first, 0) != N_NAME) {
        return NONE
    }
    var v: u64 = vindex(c, get(p, first, 2))
    if (v == NONE) {
        return NONE
    }
    o = get(p, first, 7)
    while (o != NIL) {
        if ((instr_reads(c, o) & (1 << v)) != 0) {
            return NONE
        }
        o = get(p, o, 7)
    }
    if (int_bits(p, c[0].vkind[v]) < 32) {
        return NONE
    }
    return v
}

// isa.writes_first : ces mnémoniques aarch64 écrivent leur premier opérande entier (pris tels quels,
// même sur x86 : shl k, 3 ne lit pas k pour live_ranges)
fn writes_first_a64(mn: slice<u8>, n: u64) -> bool {
    if (word_is(mn, "and")) {
        return n == 3
    }
    if (word_is(mn, "cmeq") || word_is(mn, "cmgt") || word_is(mn, "cmge") || word_is(mn, "cmhi") || word_is(mn, "cmhs")) {
        return 1
    }
    if (word_is(mn, "fcmeq") || word_is(mn, "fcmgt") || word_is(mn, "fcmge") || word_is(mn, "mvn") || word_is(mn, "orr")) {
        return 1
    }
    if (word_is(mn, "shrn") || word_is(mn, "ushr") || word_is(mn, "shl") || word_is(mn, "fmov") || word_is(mn, "umov")) {
        return 1
    }
    if (word_is(mn, "rbit") || word_is(mn, "clz") || word_is(mn, "rev") || word_is(mn, "cnt") || word_is(mn, "tbl")) {
        return 1
    }
    if (word_is(mn, "ext") || word_is(mn, "pmull") || word_is(mn, "addp") || word_is(mn, "uaddw") || word_is(mn, "uaddw2")) {
        return 1
    }
    if (word_is(mn, "saddw") || word_is(mn, "saddw2")) {
        return 1
    }
    if (mn.len >= 4 && (mn[0] == 's' || mn[0] == 'u') && ((mn[1] == 'm' && mn[2] == 'a' && mn[3] == 'x') || (mn[1] == 'm' && mn[2] == 'i' && mn[3] == 'n'))) {
        return mn.len == 4 || (mn.len == 5 && mn[4] == 'v')
    }
    return 0
}

fn edge(c: ptr<C>, a: u64, b: u64) {
    if (b != NONE) {
        grow(c, a)
        var e: u64 = node(c[0].p, N_PAIR, 0, b, 0, 0, 0, 0)
        set(c[0].p, e, 7, vget(&c[0].succ, a))
        vput(&c[0].succ, a, e)
    }
}

// les arêtes de stmts, dont la fin va à nxt : la position où ils commencent
fn flow(c: ptr<C>, head: u64, nxt: u64, brk: u64, cont: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var n: u64 = count(p, head)
    var start: u64 = nxt
    while (n > 0) {                            // à l'envers : du dernier au premier
        var k: u64 = head
        for (var j: u64 = 1; j < n; j += 1) {
            k = get(p, k, 7)
        }
        start = flow_one(c, k, start, brk, cont)
        n -= 1
    }
    return start
}

fn flow_one(c: ptr<C>, st: u64, nxt: u64, brk: u64, cont: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var at: u64 = vget(&c[0].pos, st)
    var kd: u64 = get(p, st, 0)
    if (kd == N_RETURN) {
        return at
    }
    if (kd == N_BREAK) {
        edge(c, at, brk)
        return at
    }
    if (kd == N_CONTINUE) {
        edge(c, at, cont)
        return at
    }
    if (kd == N_IF) {
        edge(c, at, flow(c, get(p, st, 5), nxt, brk, cont))
        edge(c, at, flow(c, get(p, st, 6), nxt, brk, cont))
        return at
    }
    if (kd == N_MATCH) {
        var am: u64 = get(p, st, 5)
        var has_else: u64 = 0
        while (am != NIL) {
            edge(c, at, flow(c, get(p, am, 5), nxt, brk, cont))
            if (get(p, am, 4) == NIL) {
                has_else = 1
            }
            am = get(p, am, 7)
        }
        if (has_else == 0) {                   // sans else : une valeur d'aucun bras continue
            edge(c, at, nxt)
        }
        return at
    }
    if (kd == N_LOOP) {
        var test: u64 = vget(&c[0].loop_end, st)
        var latch_at: u64 = flow(c, get(p, st, 6), test, nxt, test)
        var body_at: u64 = flow(c, get(p, st, 5), latch_at, nxt, latch_at)
        edge(c, at, body_at)
        edge(c, test, at)                      // le retour : à l'étiquette de la boucle, puis son corps
        edge(c, test, nxt)
        return at
    }
    edge(c, at, nxt)
    return at
}

// le flot de données classique : vivantes en entrée = lues, ou vivantes en sortie et pas écrites ;
// puis ce qui peut tenir une valeur (en avant) ; une variable occupe son registre où elle arrive
// vivante, est lue ou écrite. Les morceaux : les suites de positions (dans l'ordre) où elle l'occupe
fn liveness(c: ptr<C>) {
    var p: ptr<P> = c[0].p
    var n: u64 = c[0].npos
    grow(c, n)
    var seen: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        seen = seen | vget(&c[0].use, j) | vget(&c[0].defs, j)
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {  // déclarée, jamais utilisée : écrite à sa déclaration
        if (c[0].declared[v] != NONE && (seen & (1 << v)) == 0) {
            touch(c, c[0].declared[v], 1 << v, 1)
        }
    }
    var live_in: Vec<u64>
    vec_init(u64, &live_in)
    var held: Vec<u64>
    vec_init(u64, &held)
    var node_at: Vec<u64>                     // 1 : une position de l'arbre (un nœud du flot)
    vec_init(u64, &node_at)
    for (var j: u64 = 0; j <= n; j += 1) {
        vec_push_or_exit(u64, &live_in, &p[0].heap, 0)
        vec_push_or_exit(u64, &held, &p[0].heap, 0)
        vec_push_or_exit(u64, &node_at, &p[0].heap, 0)
    }
    vput(&node_at, 0, 1)
    var nodes: slice<u64> = vec_slice(u64, &c[0].pos)
    for (var j: u64 = 0; j < nodes.len; j += 1) {
        if (nodes[j] != NONE) {
            vput(&node_at, nodes[j], 1)
        }
    }
    var ends: slice<u64> = vec_slice(u64, &c[0].loop_end)
    for (var j: u64 = 0; j < ends.len; j += 1) {
        if (ends[j] != NONE) {
            vput(&node_at, ends[j], 1)
        }
    }
    var changed: u64 = 1
    while (changed == 1) {                     // en arrière, jusqu'au point fixe
        changed = 0
        var at: u64 = n + 1
        while (at > 0) {
            at -= 1
            if (vget(&node_at, at) == 0) {
                continue
            }
            var after: u64 = 0
            var e: u64 = vget(&c[0].succ, at)
            while (e != NIL) {
                after = after | vget(&live_in, get(p, e, 2))
                e = get(p, e, 7)
            }
            var now: u64 = vget(&c[0].use, at) | (after & (vget(&c[0].defs, at) ^ 0xFFFFFFFFFFFFFFFF))
            if (now != vget(&live_in, at)) {
                vput(&live_in, at, now)
                changed = 1
            }
        }
    }
    changed = 1
    while (changed == 1) {                     // en avant : ce qui peut tenir une valeur
        changed = 0
        for (var a: u64 = 0; a <= n; a += 1) {
            if (vget(&node_at, a) == 0) {
                continue
            }
            var out: u64 = vget(&held, a) | vget(&c[0].defs, a) | vget(&c[0].use, a)
            var e: u64 = vget(&c[0].succ, a)
            while (e != NIL) {
                var b: u64 = get(p, e, 2)
                if ((vget(&held, b) | out) != vget(&held, b)) {
                    vput(&held, b, vget(&held, b) | out)
                    changed = 1
                }
                e = get(p, e, 7)
            }
        }
    }
    vec_init(u64, &c[0].taken)
    vec_init(u64, &c[0].came)
    vec_init(u64, &c[0].goes)
    for (var j: u64 = 0; j <= n; j += 1) {
        var arriving: u64 = vget(&live_in, j) & vget(&held, j)
        vec_push_or_exit(u64, &c[0].came, &p[0].heap, arriving)
        vec_push_or_exit(u64, &c[0].taken, &p[0].heap, arriving | vget(&c[0].use, j) | vget(&c[0].defs, j))
    }
    for (var j: u64 = 0; j <= n; j += 1) {
        var leaving: u64 = 0
        var e: u64 = vget(&c[0].succ, j)
        while (e != NIL) {
            leaving = leaving | vget(&c[0].came, get(p, e, 2))
            e = get(p, e, 7)
        }
        vec_push_or_exit(u64, &c[0].goes, &p[0].heap, leaving)
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {  // les morceaux, sur les positions de l'arbre seulement
        var bit: u64 = 1 << v
        var open: u64 = NONE
        var previous: u64 = 0
        var pieces: u64 = NIL
        for (var j: u64 = 0; j <= n; j += 1) {
            if (vget(&node_at, j) == 0) {
                continue
            }
            var here: u64 = vget(&c[0].taken, j) & bit
            if (here == 0 && open != NONE) {
                pieces = append(p, pieces, node(p, N_PAIR, 0, open, previous, 0, 0, 0))
                open = NONE
            } else if (here != 0 && open == NONE) {
                open = j
            }
            previous = j
        }
        if (open != NONE) {
            pieces = append(p, pieces, node(p, N_PAIR, 0, open, previous, 0, 0, 0))
        }
        c[0].seg[v] = pieces
    }
}

// --- les registres (exprs.allocate), sans appel ni division -------------------------------------

fn pieces_meet(c: ptr<C>, a: u64, b: u64, lo_out: ptr<u64>, hi_out: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    var found: u64 = 0                         // le nombre de rencontres ; la première dans lo_out, hi_out
    var x: u64 = c[0].seg[a]
    while (x != NIL) {
        var y: u64 = c[0].seg[b]
        while (y != NIL) {
            var lo: u64 = get(p, x, 2)
            if (get(p, y, 2) > lo) {
                lo = get(p, y, 2)
            }
            var hi: u64 = get(p, x, 3)
            if (get(p, y, 3) < hi) {
                hi = get(p, y, 3)
            }
            if (lo <= hi) {
                if (found == 0) {
                    lo_out[0] = lo
                    hi_out[0] = hi
                }
                found += 1
            }
            y = get(p, y, 7)
        }
        x = get(p, x, 7)
    }
    return found
}

fn ends_at(c: ptr<C>, v: u64, at: u64) -> bool {
    var b: u64 = 1 << v
    return (vget(&c[0].taken, at) & b) != 0 && (vget(&c[0].goes, at) & b) == 0
}

fn starts_at(c: ptr<C>, v: u64, at: u64) -> bool {
    var b: u64 = 1 << v
    return (vget(&c[0].taken, at) & b) != 0 && (vget(&c[0].came, at) & b) == 0
}

// les copies : a = b, var a = b (a -> chaque b, et la dernière)
// ptr<T>(b), b un nom (exprs._copies)
fn ptr_copy(p: ptr<P>, e: u64) -> bool {
    return get(p, e, 0) == N_CONVERT && kt_starts(p, get(p, e, 2), "ptr<") && get(p, get(p, e, 4), 0) == N_NAME
}

fn copy_of(c: ptr<C>, head: u64, a: u64, last: ptr<u64>, all: ptr<u64>) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var src: u64 = NIL
        var dst: u64 = NONE
        if (kd == N_VARDECL && get(p, k, 4) != NIL && get(p, get(p, k, 4), 0) == N_NAME) {
            dst = vindex(c, get(p, k, 2))
            src = get(p, k, 4)
        }
        if (kd == N_VARDECL && get(p, k, 4) != NIL && ptr_copy(p, get(p, k, 4))) {
            dst = vindex(c, get(p, k, 2))      // var a = ptr<T>(b) : une copie aussi (exprs._copies)
            src = get(p, get(p, k, 4), 4)
        }
        var plain: u64 = 0
        if (kd == N_ASSIGN) {
            var aop: slice<u8> = text_of(p, get(p, k, 2))
            if (aop.len == 0) {
                plain = 1
            }
        }
        if (plain == 1 && get(p, get(p, k, 4), 0) == N_NAME && get(p, get(p, k, 5), 0) == N_NAME) {
            dst = vindex(c, get(p, get(p, k, 4), 2))
            src = get(p, k, 5)
        }
        if (plain == 1 && get(p, get(p, k, 4), 0) == N_NAME && ptr_copy(p, get(p, k, 5))) {
            dst = vindex(c, get(p, get(p, k, 4), 2))
            src = get(p, get(p, k, 5), 4)
        }
        if (dst == a && src != NIL) {
            var sv: u64 = vindex(c, get(p, src, 2))
            last[0] = sv
            all[0] = all[0] | (1 << sv)
        }
        if (kd == N_LOOP) {
            copy_of(c, get(p, k, 5), a, last, all)
            copy_of(c, get(p, k, 6), a, last, all)
        }
        if (kd == N_IF) {
            copy_of(c, get(p, k, 5), a, last, all)
            copy_of(c, get(p, k, 6), a, last, all)
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                copy_of(c, get(p, am, 5), a, last, all)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// les positions où v est écrite : déclarations et affectations (exprs._write_positions)
fn writes_of(c: ptr<C>, head: u64, v: u64, n: ptr<u64>, first: ptr<u64>) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var w: u64 = NONE
        if (kd == N_VARDECL) {
            w = vindex(c, get(p, k, 2))
        }
        if (kd == N_ASSIGN && is_kind(p, get(p, k, 4), N_NAME)) {
            w = vindex(c, get(p, get(p, k, 4), 2))
        }
        if (kd == N_ASSIGN && is_kind(p, get(p, k, 4), N_VALUES) && (reads(c, get(p, k, 4)) & (1 << v)) != 0) {
            w = v                              // q, r = f(x) : chacune écrite
        }
        if (kd == N_INSTR) {                   // une autre instruction : chaque nom qu'elle tient (_all_names)
            var io: u64 = get(p, k, 4)
            while (io != NIL) {
                if ((instr_reads(c, io) & (1 << v)) != 0) {
                    w = v
                }
                io = get(p, io, 7)
            }
        }
        if (w == v) {
            if (n[0] == 0) {
                first[0] = vget(&c[0].pos, k)
            }
            n[0] += 1
        }
        if (kd == N_LOOP) {
            writes_of(c, get(p, k, 5), v, n, first)
            writes_of(c, get(p, k, 6), v, n, first)
        }
        if (kd == N_IF) {
            writes_of(c, get(p, k, 5), v, n, first)
            writes_of(c, get(p, k, 6), v, n, first)
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                writes_of(c, get(p, am, 5), v, n, first)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

fn hull(c: ptr<C>, v: u64, lo: ptr<u64>, hi: ptr<u64>) -> bool {
    var p: ptr<P> = c[0].p
    var s: u64 = c[0].seg[v]
    if (s == NIL) {
        return 0
    }
    lo[0] = get(p, s, 2)
    hi[0] = get(p, last_of(p, s), 3)
    return 1
}

// l'une est une copie de l'autre, écrite là seulement, et l'autre n'est pas écrite pendant qu'elle vit
// exprs.allocate.same_value : le même type, ou deux pointeurs (var q: ptr<Pt> = ptr<Pt>(p))
fn same_kinds(p: ptr<P>, a: u64, b: u64) -> bool {
    if (same_text(p, a, b)) {
        return 1
    }
    return kt_starts(p, a, "ptr<") && kt_starts(p, b, "ptr<")
}

fn same_value(c: ptr<C>, a: u64, b: u64) -> bool {
    var body: u64 = get(c[0].p, c[0].f, 5)
    for (var turn: u64 = 0; turn < 2; turn += 1) {
        var x: u64 = a
        var y: u64 = b
        if (turn == 1) {
            x = b
            y = a
        }
        var last: u64 = NONE
        var all: u64 = 0
        copy_of(c, body, x, &last, &all)
        if (last != y || !same_kinds(c[0].p, c[0].vkind[x], c[0].vkind[y])) {
            continue                           // une copie d'un autre type n'est pas la même valeur
        }
        var nw: u64 = 0
        var fw: u64 = 0
        writes_of(c, body, x, &nw, &fw)
        var lo: u64 = 0
        var hi: u64 = 0
        if (nw != 1 || !hull(c, x, &lo, &hi)) {
            continue
        }
        if (fw != lo) {
            continue
        }
        if (!written_between(c, body, y, lo, hi)) {
            return 1
        }
    }
    return 0
}

fn written_between(c: ptr<C>, head: u64, v: u64, lo: u64, hi: u64) -> bool {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var w: u64 = NONE
        if (kd == N_VARDECL) {
            w = vindex(c, get(p, k, 2))
        }
        if (kd == N_ASSIGN && is_kind(p, get(p, k, 4), N_NAME)) {
            w = vindex(c, get(p, get(p, k, 4), 2))
        }
        var at: u64 = vget(&c[0].pos, k)
        if (w == v && lo <= at && at <= hi) {
            return 1
        }
        if (kd == N_LOOP && (written_between(c, get(p, k, 5), v, lo, hi) || written_between(c, get(p, k, 6), v, lo, hi))) {
            return 1
        }
        if (kd == N_IF && (written_between(c, get(p, k, 5), v, lo, hi) || written_between(c, get(p, k, 6), v, lo, hi))) {
            return 1
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (written_between(c, get(p, am, 5), v, lo, hi)) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return 0
}

fn sources_of(c: ptr<C>, v: u64) -> u64 {
    var last: u64 = NONE
    var all: u64 = 0
    copy_of(c, get(c[0].p, c[0].f, 5), v, &last, &all)
    return all
}

// toutes deux vivantes quelque part en même temps (exactement)
fn overlap(c: ptr<C>, a: u64, b: u64) -> bool {
    if (c[0].nolive == 1) {
        return 1
    }
    if (same_value(c, a, b)) {
        return 0
    }
    var lo: u64 = 0
    var hi: u64 = 0
    var n: u64 = pieces_meet(c, a, b, &lo, &hi)
    if (n != 1 || lo != hi) {
        return n != 0
    }
    var at: u64 = lo                           // une seule position : l'une finit où l'autre commence ?
    var first: u64 = b
    var then: u64 = a
    if (ends_at(c, a, at) && starts_at(c, b, at)) {
        first = a
        then = b
    }
    if (!(ends_at(c, first, at) && starts_at(c, then, at))) {
        return 1
    }
    // t = g(..., r), r morte après : r est lue avant l'appel, t écrite après
    if (at_call(c, at) && ((returned_names(c, get(c[0].p, c[0].f, 5)) | c[0].hax | c[0].hdx) & (1 << then)) != 0) {
        return 0
    }
    return (sources_of(c, then) & (1 << first)) == 0  // la copie lit la source, puis écrit le même registre
}

fn at_call(c: ptr<C>, at: u64) -> bool {
    var s: slice<u64> = vec_slice(u64, &c[0].calls)
    for (var j: u64 = 0; j < s.len; j += 2) {
        if (s[j] == at) {
            return 1
        }
    }
    return 0
}

// les comptes des rotations par une variable d'une expression (exprs._counts)
fn turn_counts(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_BINOP) {
        var k: u64 = NIL
        var turns: u64 = 0
        if (op_is(p, e, "|")) {
            if (a_turning(p, get(p, e, 4), get(p, e, 5), 64, &k) != NIL || a_turning(p, get(p, e, 4), get(p, e, 5), 32, &k) != NIL) {
                turns = 1
            }
        }
        if (turns == 1) {
            var v: u64 = vindex(c, get(p, k, 2))
            if (v != NONE) {
                return 1 << v
            }
            return 0
        }
        return turn_counts(c, get(p, e, 4)) | turn_counts(c, get(p, e, 5))
    }
    if (kd == N_CONVERT) {
        return turn_counts(c, get(p, e, 4))
    }
    if (kd == N_FNCALL) {
        var out: u64 = 0
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            out = out | turn_counts(c, a)
            a = get(p, a, 7)
        }
        return out
    }
    return 0
}

// vivante à une rotation par une autre variable : mieux hors de rcx, où rol veut le compte (off_count)
fn off_count(c: ptr<C>, v: u64) -> bool {
    if (c[0].nolive == 1) {
        return 0
    }
    var s: slice<u64> = vec_slice(u64, &c[0].turns)
    for (var j: u64 = 0; j < s.len; j += 2) {
        if ((vget(&c[0].taken, s[j]) & (1 << v)) != 0 && s[j + 1] != (1 << v)) {
            return 1
        }
    }
    return 0
}

// le compte d'une rotation par une variable (allocate : counting)
fn counting(c: ptr<C>, v: u64) -> bool {
    if (c[0].nolive == 1) {
        return 0
    }
    var s: slice<u64> = vec_slice(u64, &c[0].turns)
    for (var j: u64 = 0; j < s.len; j += 2) {
        if ((s[j + 1] & (1 << v)) != 0) {
            return 1
        }
    }
    return 0
}

// vivante à une division : rax et rdx, que div écrit (allocate : at_div)
fn at_div(c: ptr<C>, v: u64) -> u64 {
    var s: slice<u64> = vec_slice(u64, &c[0].divs)
    if (c[0].nolive == 1) {
        if (s.len > 0) {
            return (1 << R_AX) | (1 << R_DX)
        }
        return 0
    }
    var out: u64 = 0
    for (var j: u64 = 0; j < s.len; j += 1) {
        var at: u64 = s[j] & ((1 << 62) - 1)
        if ((vget(&c[0].taken, at) & (1 << v)) != 0) {
            if ((s[j] >> 62) != 0) {
                out = out | (1 << R_AX)
            } else {
                out = out | (1 << R_AX) | (1 << R_DX)
            }
        }
    }
    return out
}

// vivante avant et après un appel : les registres que ces appels écrivent (allocate : crossed)
fn crossed(c: ptr<C>, v: u64) -> u64 {
    var out: u64 = 0
    if (c[0].nolive == 1) {                    // vivante partout : à travers chaque appel
        if (c[0].calling == 1) {
            return c[0].clobbered | (1 << 63)
        }
        return 0
    }
    var s: slice<u64> = vec_slice(u64, &c[0].calls)
    for (var j: u64 = 0; j < s.len; j += 2) {
        var at: u64 = s[j]
        if ((vget(&c[0].came, at) & vget(&c[0].goes, at) & (1 << v)) != 0) {
            out = out | call_writes(c, s[j + 1]) | (1 << 63)   // le bit 63 : elle en traverse un
        }
    }
    return out
}

// exprs.ret_kinds : -> (u64, ptr<u8>) : 2 ; -> u64 : 1 ; rien : 0
fn ret_count(p: ptr<P>, ret: u64) -> u64 {
    if (ret == NONE || ret == NIL) {
        return 0
    }
    var t: slice<u8> = text_of(p, ret)
    if (t.len == 0 || t[0] != '(') {
        return 1
    }
    var n: u64 = 1
    var depth: u64 = 0
    for (var j: u64 = 1; j + 1 < t.len; j += 1) {
        if (t[j] == '<' || t[j] == '(' || t[j] == '[') {
            depth += 1
        } else if (t[j] == '>' || t[j] == ')' || t[j] == ']') {
            depth -= 1
        } else if (t[j] == ',' && depth == 0) {
            n += 1
        }
    }
    return n
}

// le type de la k-ième valeur de -> (a, b), un mot à lui
fn ret_kind_at(p: ptr<P>, ret: u64, k: u64) -> u64 {
    var buf: [u8; 128]
    var nb: u64 = 0
    var t: slice<u8> = text_of(p, ret)
    var at: u64 = 0
    var depth: u64 = 0
    for (var j: u64 = 1; j + 1 < t.len; j += 1) {
        var ch2: u8 = t[j]
        if (ch2 == ',' && depth == 0) {
            at += 1
        } else {
            if (ch2 == '<' || ch2 == '(' || ch2 == '[') {
                depth += 1
            } else if (ch2 == '>' || ch2 == ')' || ch2 == ']') {
                depth -= 1
            }
            if (at == k && !(ch2 == ' ' && nb == 0) && nb < 128) {
                buf[nb] = ch2
                nb += 1
            }
        }
    }
    while (nb > 0 && buf[nb - 1] == ' ') {
        nb -= 1
    }
    var mk: u64 = mark(p)
    for (var j: u64 = 0; j < nb; j += 1) {
        put_byte(p, buf[j])
    }
    return since(p, mk)
}

// _return_hints, les paires : la 1re place d'un a, b = f(x) ou d'un return (a, b) vers rax, la 2e
// vers rdx (la dernière rencontrée l'emporte)
fn pair_hints(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var items: u64 = NIL
        if (kd == N_ASSIGN && is_kind(p, get(p, k, 4), N_VALUES) && is_kind(p, get(p, k, 5), N_FNCALL)) {
            items = get(p, get(p, k, 4), 4)
        } else if (kd == N_RETURN && get(p, k, 4) != NIL && is_kind(p, get(p, k, 4), N_VALUES)) {
            items = get(p, get(p, k, 4), 4)
        }
        var pos: u64 = 0
        while (items != NIL && pos < 2) {
            if (is_kind(p, items, N_NAME)) {
                var v: u64 = vindex(c, get(p, items, 2))
                if (v != NONE) {
                    var keep: u64 = (1 << v) ^ 0xFFFFFFFFFFFFFFFF
                    c[0].hax = c[0].hax & keep
                    c[0].hdx = c[0].hdx & keep
                    if (pos == 0) {
                        c[0].hax = c[0].hax | (1 << v)
                    } else {
                        c[0].hdx = c[0].hdx | (1 << v)
                    }
                }
            }
            pos += 1
            items = get(p, items, 7)
        }
        if (kd == N_LOOP || kd == N_IF) {
            pair_hints(c, get(p, k, 5))
            pair_hints(c, get(p, k, 6))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                pair_hints(c, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// exprs._parallel_moves, vers des registres : dest <- src tous à la fois ; une destination source d'un
// autre attend ; un échange, xchg. dests[k] : le registre, NONE pour une case (ops[k] : son opérande)
fn x_parallel(c: ptr<C>, n: u64, dests: ptr<u64>, mops: ptr<u64>, srcs: ptr<u64>) {
    var p: ptr<P> = c[0].p
    var pd: [u64; 4]
    var ps: [u64; 4]
    var np: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        if (dests[k] == NONE) {
            emit2(c, "mov", mops[k], reg_op(p, srcs[k], 64))
        } else if (dests[k] != srcs[k]) {
            pd[np] = dests[k]
            ps[np] = srcs[k]
            np += 1
        }
    }
    while (np > 0) {
        var ready: u64 = NONE
        for (var k: u64 = 0; k < np && ready == NONE; k += 1) {
            var src_of: u64 = 0
            for (var j: u64 = 0; j < np; j += 1) {
                if (ps[j] == pd[k]) {
                    src_of = 1
                }
            }
            if (src_of == 0) {
                ready = k
            }
        }
        if (ready != NONE) {
            emit2(c, "mov", reg_op(p, pd[ready], 64), reg_op(p, ps[ready], 64))
            for (var j: u64 = ready; j + 1 < np; j += 1) {
                pd[j] = pd[j + 1]
                ps[j] = ps[j + 1]
            }
            np -= 1
        } else {
            var held: u64 = pd[0]              // un échange
            var moved: u64 = ps[0]
            emit2(c, "xchg", reg_op(p, held, 64), reg_op(p, moved, 64))
            for (var j: u64 = 0; j + 1 < np; j += 1) {
                pd[j] = pd[j + 1]
                ps[j] = ps[j + 1]
            }
            np -= 1
            var keep: u64 = 0
            for (var j: u64 = 0; j < np; j += 1) {
                if (ps[j] == held) {
                    ps[j] = moved
                }
                if (pd[j] != ps[j]) {
                    pd[keep] = pd[j]
                    ps[keep] = ps[j]
                    keep += 1
                }
            }
            np = keep
        }
    }
}

// exprs._receive : q, r = f(x), les résultats de rax / rdx dans les variables
fn x_receive(c: ptr<C>, st: u64, call: u64, target: u64, got: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var m: ptr<M> = c[0].m
    var g: u64 = fn_index(m, p, get(p, call, 2))
    var ret: u64 = get(p, m[0].fnode[g], 3)
    var nk: u64 = ret_count(p, ret)
    var items: u64 = get(p, target, 4)
    if (nk < 2 || count(p, items) != nk) {
        unsupported("a, b = f(x) : f n'en rend pas autant (une erreur pour exprs)")
    }
    if (nk > 2) {
        unsupported("plus de deux résultats (une erreur pour exprs.result_registers)")
    }
    var dests: [u64; 2]
    var mops: [u64; 2]
    var srcs: [u64; 2]
    var it: u64 = items
    for (var k: u64 = 0; k < nk; k += 1) {
        if (!is_kind(p, it, N_NAME)) {
            unsupported("a, b = f(x) hors des variables (une erreur pour exprs)")
        }
        var v: u64 = var_of(c, it)
        var kt: u64 = ret_kind_at(p, ret, k)
        if (!same_text(p, c[0].vkind[v], kt)) {
            unsupported("a, b = f(x) : une variable d'un autre type que son résultat (une erreur pour exprs)")
        }
        srcs[k] = R_AX
        if (k == 1) {
            srcs[k] = R_DX
        }
        if (c[0].slot[v] != NONE) {
            dests[k] = NONE
            mops[k] = slot_op(c, v)
        } else {
            dests[k] = c[0].vreg[v]
            mops[k] = NIL
        }
        it = get(p, it, 7)
    }
    c[0].out = got
    var base: u64 = stmt_text(p, st)
    var mk: u64 = mark(p)                      // l'origine : [résultats : q <- rax, r <- rdx]
    put_ref(p, base)
    put_str(p, "  [résultats : ")
    it = items
    for (var k: u64 = 0; k < nk; k += 1) {
        if (k > 0) {
            put_str(p, ", ")
        }
        put_ref(p, get(p, it, 2))
        put_str(p, " <- ")
        if (k == 0) {
            put_str(p, "rax")
        } else {
            put_str(p, "rdx")
        }
        it = get(p, it, 7)
    }
    put_str(p, "]")
    c[0].origin = since(p, mk)
    x_parallel(c, nk, &dests[0], &mops[0], &srcs[0])
    return c[0].out
}

// exprs._return_values : return (q, r), chaque valeur dans son registre, toutes à la fois (une valeur
// qui n'est pas une variable calculée à part d'abord : rax, rdx tiennent peut-être les autres)
fn x_return_values(c: ptr<C>, values: u64) {
    var p: ptr<P> = c[0].p
    var ret: u64 = get(p, c[0].f, 3)
    var items: u64 = get(p, values, 4)
    if (count(p, items) != c[0].nrets) {
        unsupported("return (...) d'un autre nombre de valeurs (une erreur pour exprs)")
    }
    var busy: u64 = ((1 << R_AX) | (1 << R_DX)) & (c[0].temps ^ 0xFFFFFFFFFFFFFFFF)
    c[0].temps = c[0].temps | busy             // les temporaires évitent rax, rdx
    var dests: [u64; 2]
    var mops: [u64; 2]
    var srcs: [u64; 2]
    var tmps: [u64; 2]
    var nt: u64 = 0
    var base: u64 = c[0].origin
    c[0].nmem = 0
    var it: u64 = items
    for (var k: u64 = 0; k < c[0].nrets; k += 1) {
        if (get(p, it, 0) == N_FNCALL) {
            unsupported("un appel dans return (...) (une erreur pour exprs)")
        }
        c[0].xty = ret_kind_at(p, ret, k)
        x_check(c, it, c[0].xty)
        narrow_pre(c, it)
        var ready: u64 = unspill(c, x_indexed(c, it))
        if (is_kind(p, ready, N_NAME) && vindex(c, get(p, ready, 2)) != NONE) {
            srcs[k] = c[0].vreg[vindex(c, get(p, ready, 2))]
        } else {
            var tr: u64 = temp(c)
            tmps[nt] = tr
            nt += 1
            ready = unspill(c, x_indexed(c, ready))
            gen_typed(c, ready, tr)
            srcs[k] = tr
        }
        release_index_temps(c)
        dests[k] = R_AX
        if (k == 1) {
            dests[k] = R_DX
        }
        mops[k] = NIL
        it = get(p, it, 7)
    }
    var mk: u64 = mark(p)
    put_ref(p, base)
    if (c[0].nrets == 2) {
        put_str(p, "  [résultats dans rax, rdx]")
    } else {
        put_str(p, "  [résultats dans rax]")
    }
    c[0].origin = since(p, mk)
    c[0].temps = c[0].temps & (busy ^ 0xFFFFFFFFFFFFFFFF)
    if (c[0].short == 0) {
        x_parallel(c, c[0].nrets, &dests[0], &mops[0], &srcs[0])
    }
    for (var j: u64 = 0; j < nt; j += 1) {
        release(c, tmps[j])
    }
}

// la valeur rendue (return x) : dans rax, sans copie (exprs._return_hints)
fn returned_names(c: ptr<C>, head: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = 0
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_RETURN && get(p, k, 4) != NIL && get(p, get(p, k, 4), 0) == N_NAME) {
            out = out | (1 << vindex(c, get(p, get(p, k, 4), 2)))
        }
        if (kd == N_VARDECL && call_of(p, k) != NIL) {   // le résultat d'un appel : dans rax
            out = out | (1 << vindex(c, get(p, k, 2)))
        }
        if (kd == N_ASSIGN && call_of(p, k) != NIL) {
            out = out | (1 << vindex(c, get(p, get(p, k, 4), 2)))
        }
        if (kd == N_LOOP) {
            out = out | returned_names(c, get(p, k, 5)) | returned_names(c, get(p, k, 6))
        }
        if (kd == N_IF) {
            out = out | returned_names(c, get(p, k, 5)) | returned_names(c, get(p, k, 6))
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                out = out | returned_names(c, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return out
}

// --- les temporaires qu'une instruction peut vouloir (exprs._su, statement_need, temp_need) ---

fn su(p: ptr<P>, e: u64) -> u64 {
    if (e == NIL) {
        return 0
    }
    if (is_kind(p, e, N_BINOP)) {
        var rhs: u64 = get(p, e, 5)
        var a: u64 = su(p, get(p, e, 4))
        var b: u64 = 0
        if (!is_kind(p, rhs, N_NAME) && !(is_kind(p, rhs, N_IMM) && fits32(p, rhs))) {
            b = su(p, rhs)
        }
        if (a == b) {
            return a + 1
        }
        if (a > b) {
            return a
        }
        return b
    }
    if (is_kind(p, e, N_CONVERT)) {
        return su(p, get(p, e, 4))
    }
    if (is_kind(p, e, N_INDEX)) {              // a[i] : au moins un registre, l'indice d'abord
        var ix: u64 = su(p, get(p, e, 4))
        if (ix > 1) {
            return ix
        }
    }
    return 1
}

fn leaf(p: ptr<P>, e: u64) -> bool {
    return is_kind(p, e, N_NAME) || is_kind(p, e, N_IMM)
}

fn cond_need(p: ptr<P>, e: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_COND) {
        var l: u64 = get(p, e, 4)
        var r: u64 = get(p, e, 5)
        if (!leaf(p, l) && !leaf(p, r)) {
            var a: u64 = su(p, l)
            var b: u64 = 1 + su(p, r)
            if (a > b) {
                return a
            }
            return b
        }
        if (!leaf(p, l)) {
            return su(p, l)
        }
        if (!leaf(p, r)) {
            return su(p, r)
        }
        return 0
    }
    if (kd == N_BOOLOP) {
        var x: u64 = cond_need(p, get(p, e, 4))
        var y: u64 = cond_need(p, get(p, e, 5))
        if (x > y) {
            return x
        }
        return y
    }
    return cond_need(p, get(p, e, 4))
}

fn statement_need(p: ptr<P>, st: u64) -> u64 {
    var kd: u64 = get(p, st, 0)
    var call: u64 = call_of(p, st)
    if (call != NIL && get(p, call, 4) != NIL) {
        // les arguments, chacun gardé une fois chargé : un qui veut un temporaire en veut un de plus
        var most: u64 = 0
        var a: u64 = get(p, call, 4)
        while (a != NIL) {
            var s: u64 = su(p, a)
            if (s > most) {
                most = s
            }
            a = get(p, a, 7)
        }
        return most + 1
    }
    if (kd == N_ASSIGN) {
        var value: u64 = get(p, st, 5)
        var o: slice<u8> = text_of(p, get(p, st, 2))
        if (is_kind(p, value, N_BINOP)) {
            if (o.len > 0) {
                return su(p, value) + 2
            }
            return su(p, value) + 1
        }
        if (o.len > 0) {
            return 1
        }
        return 0
    }
    if (kd == N_VARDECL && get(p, st, 4) != NIL && is_kind(p, get(p, st, 4), N_BINOP)) {
        return su(p, get(p, st, 4)) + 1
    }
    if (kd == N_IF || kd == N_LOOP) {
        return cond_need(p, get(p, st, 4))
    }
    if (kd == N_RETURN && get(p, st, 4) != NIL && is_kind(p, get(p, st, 4), N_BINOP)) {
        return su(p, get(p, st, 4))
    }
    return 0
}

// ok = cas(c[i], e, n), ou cas(...) seul (int_divisions : lock cmpxchg prend rax)
fn cas_of(p: ptr<P>, st: u64) -> bool {
    if (get(p, st, 0) != N_ASSIGN) {
        return 0
    }
    var op: slice<u8> = text_of(p, get(p, st, 2))
    var v: u64 = get(p, st, 5)
    if (op.len != 0 || v == NIL || get(p, v, 0) != N_ATOMIC) {
        return 0
    }
    var fname: slice<u8> = text_of(p, get(p, v, 2))
    return word_is(fname, "cas")
}

// une division entière : q = a / b, var q = a % b, x /= b (int_divisions) ; rend l'opérateur, sinon NIL
fn div_of(p: ptr<P>, st: u64) -> u64 {
    var kd: u64 = get(p, st, 0)
    if (kd == N_VARDECL && get(p, st, 4) != NIL && is_div(p, get(p, st, 4))) {
        return get(p, get(p, st, 4), 2)
    }
    if (kd == N_ASSIGN) {
        var op: slice<u8> = text_of(p, get(p, st, 2))
        if (word_is(op, "/") || word_is(op, "%")) {
            return get(p, st, 2)
        }
        if (op.len == 0 && is_div(p, get(p, st, 5))) {
            return get(p, get(p, st, 5), 2)
        }
    }
    return NIL
}

// l'appel d'une instruction : f(a) seul, var x = f(a), x = f(a), return f(a) ; NIL sinon
fn call_of(p: ptr<P>, st: u64) -> u64 {
    var kd: u64 = get(p, st, 0)
    var e: u64 = NIL
    if (kd == N_CALLSTMT || kd == N_VARDECL || kd == N_RETURN) {
        e = get(p, st, 4)
    } else if (kd == N_ASSIGN) {
        e = get(p, st, 5)
    }
    if (e != NIL && get(p, e, 0) == N_FNCALL) {
        return e
    }
    return NIL
}

fn temp_need(p: ptr<P>, head: u64) -> u64 {
    var most: u64 = 0
    var k: u64 = head
    while (k != NIL) {
        var n: u64 = statement_need(p, k)
        if (n > most) {
            most = n
        }
        var kd: u64 = get(p, k, 0)
        if (kd == N_IF || kd == N_LOOP) {
            n = temp_need(p, get(p, k, 5))
            if (n > most) {
                most = n
            }
            n = temp_need(p, get(p, k, 6))
            if (n > most) {
                most = n
            }
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                n = temp_need(p, get(p, am, 5))
                if (n > most) {
                    most = n
                }
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return most
}

// l'usage de chaque variable (exprs.usage) : 8 ** (profondeur de boucle) par occurrence
fn count_names(c: ptr<C>, e: u64, w: u64) {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = vindex(c, get(p, e, 2))
        if (v != NONE) {
            c[0].weight[v] += w
        }
    } else if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP) {
        count_names(c, get(p, e, 4), w)
        count_names(c, get(p, e, 5), w)
    } else if (kd == N_NOT || kd == N_CONVERT || kd == N_REF || kd == N_BUILTIN) {
        count_names(c, get(p, e, 4), w)        // &p[i], hsum(v) : ce qu'ils lisent (exprs._names)
    } else if (kd == N_INDEX) {
        var bv: u64 = vindex(c, get(p, e, 2))
        if (bv != NONE) {
            c[0].weight[bv] += w
        }
        count_names(c, get(p, e, 4), w)
    } else if (kd == N_MASKED) {               // masked(a[i], on) : le masque, puis le lieu
        var mv: u64 = vindex(c, get(p, e, 2))
        if (mv != NONE) {
            c[0].weight[mv] += w
        }
        count_names(c, get(p, e, 4), w)
    } else if (kd == N_FNCALL || kd == N_ATOMIC || kd == N_VALUES) {
        if (kd == N_FNCALL) {                  // un appel indirect lit la variable qui tient l'adresse
            var fv: u64 = vindex(c, get(p, e, 2))
            if (fv != NONE) {
                c[0].weight[fv] += w
            }
        }
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            count_names(c, a, w)
            a = get(p, a, 7)
        }
    }
}

fn usage(c: ptr<C>, head: u64, w: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_ASSIGN) {
            count_names(c, get(p, k, 4), w)
            count_names(c, get(p, k, 5), w)
        } else if (kd == N_VARDECL || kd == N_RETURN || kd == N_CALLSTMT || kd == N_GOTO) {
            count_names(c, get(p, k, 4), w)
        } else if (kd == N_INSTR) {            // usage : chaque nom de ses opérandes
            var uo: u64 = get(p, k, 4)
            while (uo != NIL) {
                var ub: u64 = instr_reads(c, uo)
                for (var uv: u64 = 0; uv < c[0].nv; uv += 1) {
                    if (((ub >> uv) & 1) != 0) {
                        c[0].weight[uv] += w
                    }
                }
                uo = get(p, uo, 7)
            }
        } else if (kd == N_LOOP) {
            usage(c, get(p, k, 5), w * 8)
            usage(c, get(p, k, 6), w * 8)
            count_names(c, get(p, k, 4), w * 8)
        } else if (kd == N_IF) {
            count_names(c, get(p, k, 4), w)
            usage(c, get(p, k, 5), w)
            usage(c, get(p, k, 6), w)
        } else if (kd == N_MATCH) {
            count_names(c, get(p, k, 4), w)
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                usage(c, get(p, am, 5), w)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

fn hungry_of(c: ptr<C>, line: u64) -> u64 {
    for (var j: u64 = 0; j < c[0].nh; j += 1) {
        if (c[0].hl[j] == line) {
            return c[0].hn[j]
        }
    }
    return 0
}

fn note_hungry(c: ptr<C>, line: u64, n: u64) {
    for (var j: u64 = 0; j < c[0].nh; j += 1) {
        if (c[0].hl[j] == line) {
            if (n > c[0].hn[j]) {
                c[0].hn[j] = n
            }
            return
        }
    }
    if (c[0].nh == 64) {
        unsupported("plus de 64 lignes à court de registres")
    }
    c[0].hl[c[0].nh] = line
    c[0].hn[c[0].nh] = n
    c[0].nh += 1
}

// (position, besoin) des instructions qui veulent plus d'un temporaire (allocate : greedy)
fn find_greedy(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var at: u64 = vget(&c[0].pos, k)
        if (at != NONE) {
            var n: u64 = statement_need(p, k)
            var h: u64 = hungry_of(c, get(p, k, 1))
            if (h > n) {
                n = h
            }
            if (n > 1) {
                vec_push_or_exit(u64, &c[0].greedy, &p[0].heap, at)
                vec_push_or_exit(u64, &c[0].greedy, &p[0].heap, n)
            }
        }
        var kd: u64 = get(p, k, 0)
        if (kd == N_IF || kd == N_LOOP) {
            find_greedy(c, get(p, k, 5))
            find_greedy(c, get(p, k, 6))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                find_greedy(c, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// les temporaires voulus à la fois là où v est vivante (allocate : needs_free)
fn needs_free(c: ptr<C>, v: u64) -> u64 {
    var most: u64 = 1
    if (c[0].nolive == 1) {                    // greedy : vide sans durées de vie
        return 1
    }
    var s: slice<u64> = vec_slice(u64, &c[0].greedy)
    for (var j: u64 = 0; j + 1 < s.len; j += 2) {
        if ((vget(&c[0].taken, s[j]) & (1 << v)) != 0 && s[j + 1] > most) {
            most = s[j + 1]
        }
    }
    return most
}

// allocate, puis, si des variables restent en mémoire plus utilisées qu'un paramètre qui garde un
// registre, encore avec les paramètres hors de leurs registres d'arrivée ; la moins coûteuse
fn allocate_all(c: ptr<C>) {
    allocate(c, 0)
    var most: u64 = 0
    var spilled: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].slot[v] != NONE && c[0].vglob[v] == NONE) {
            spilled += c[0].weight[v]
            if (c[0].weight[v] > most) {
                most = c[0].weight[v]
            }
        }
    }
    if (spilled == 0 && most == 0) {
        var any: u64 = 0
        for (var v: u64 = 0; v < c[0].nv; v += 1) {
            if (c[0].slot[v] != NONE && c[0].vglob[v] == NONE) {
                any = 1
            }
        }
        if (any == 0) {
            return
        }
    }
    var least: u64 = NONE
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1 && c[0].vreg[v] != NONE && c[0].weight[v] < least) {
            least = c[0].weight[v]
        }
    }
    if (least == NONE || most <= least) {
        return
    }
    allocate(c, 1)
    var again: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].slot[v] != NONE && c[0].vglob[v] == NONE) {
            again += c[0].weight[v]
        }
    }
    if (again >= spilled) {
        allocate(c, 0)
    }
}

fn allocate(c: ptr<C>, free_params: u64) {
    var holders: u64 = 0                       // les variables qui ont un registre (bits)
    var nparams: u64 = 0
    var params_regs: u64 = 0
    c[0].nmoves = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        c[0].vmoved[v] = 0
        if (c[0].vparam[v] == 1) {
            if (nparams == 6) {
                unsupported("plus de six paramètres")
            }
            c[0].abi[v] = abi_reg(nparams)
            nparams += 1
            var cr: u64 = crossed(c, v)
            var moved_out: u64 = 0
            if (((cr >> 63) == 1 && (cr & (1 << c[0].abi[v])) != 0) || (at_div(c, v) & (1 << c[0].abi[v])) != 0) {
                moved_out = 1
            }
            if (c[0].abi[v] == R_CX && off_count(c, v)) {
                moved_out = 1
            }
            if (c[0].vaddr[v] == 1) {
                moved_out = 1                  // &x : copié dans sa case à l'entrée
            }
            if (free_params == 1 || moved_out == 1) {
                // un appel écrirait son registre (ou tous copiés à l'entrée) : placé comme une variable
                c[0].vmoved[v] = 1
                c[0].vreg[v] = NONE
                c[0].moves[c[0].nmoves] = v
                c[0].nmoves += 1
                continue
            }
            c[0].vreg[v] = c[0].abi[v]
            params_regs = params_regs | (1 << c[0].abi[v])
            holders = holders | (1 << v)
        }
    }
    var held: u64 = c[0].held
    if (held > 9) {
        held = 9
    }
    if (c[0].held > 1) {
        // la reprise : les paramètres remplissent les registres qui resteraient libres ; les
        // moins utilisés quittent leur registre d'arrivée (copiés à l'entrée)
        var spare: u64 = 0
        for (var k: u64 = 0; k < NPOOL; k += 1) {
            if ((params_regs & (1 << pool_reg(k))) == 0) {
                spare += 1
            }
        }
        var byuse: [u64; 64]
        var nb: u64 = 0
        for (var v: u64 = 0; v < c[0].nv; v += 1) {
            if ((holders & (1 << v)) != 0) {
                var j: u64 = nb
                while (j > 0 && c[0].weight[byuse[j - 1]] > c[0].weight[v]) {
                    byuse[j] = byuse[j - 1]
                    j -= 1
                }
                byuse[j] = v
                nb += 1
            }
        }
        for (var i: u64 = 0; i < nb && spare < held; i += 1) {
            var v: u64 = byuse[i]
            c[0].vmoved[v] = 1
            c[0].vreg[v] = NONE
            holders = holders & ((1 << v) ^ 0xFFFFFFFFFFFFFFFF)
            params_regs = params_regs & ((1 << c[0].abi[v]) ^ 0xFFFFFFFFFFFFFFFF)
            c[0].moves[c[0].nmoves] = v
            c[0].nmoves += 1
            spare += 1
        }
    }
    var wanted: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if ((c[0].vparam[v] == 0 || c[0].vmoved[v] == 1) && c[0].vglob[v] == NONE && c[0].vaddr[v] == 0) {
            wanted += 1
        }
    }
    var free: u64 = 0
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        var r: u64 = c[0].caller[k]
        if ((params_regs & (1 << r)) == 0 && !(c[0].calling == 1 && (c[0].clobbered & (1 << r)) != 0)) {
            free += 1
        }
    }
    var need: u64 = 1
    if (held > 1) {
        need = held
    }
    var kept: u64 = 0                          // gardés libres partout (bits)
    c[0].nregional = 0
    if (wanted > free || (c[0].held > 1 && wanted + need > free)) {
        var got: u64 = 0
        var k: u64 = NPOOL
        var first: u64 = NONE
        while (k > 0 && got < need) {
            k -= 1
            var r: u64 = c[0].caller[k]
            if ((params_regs & (1 << r)) == 0) {
                if (first == NONE) {
                    first = r
                }
                kept = kept | (1 << r)
                c[0].regional[got] = r
                got += 1
            }
        }
        var s: slice<u64> = vec_slice(u64, &c[0].greedy)
        if (s.len > 0 && got > 1) {
            kept = 1 << first
            for (var j: u64 = 1; j < got; j += 1) {
                c[0].regional[j - 1] = c[0].regional[j]
            }
            c[0].nregional = got - 1
        }
    }
    var order: [u64; 64]
    var n: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if ((c[0].vparam[v] == 0 || c[0].vmoved[v] == 1) && c[0].vglob[v] == NONE && c[0].vaddr[v] == 0) {
            order[n] = v
            n += 1
        }
    }
    var pool: [u64; 9]
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        pool[k] = c[0].caller[k]
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        c[0].slot[v] = NONE
    }
    c[0].saved = 0
    c[0].frame = 0
    if (color(c, &order[0], n, kept, holders, &pool[0], NPOOL) != 0) {
        place_failed(c, &order[0], n, kept, holders, &pool[0])
    }
    place_memory(c)
}

fn place_failed(c: ptr<C>, order: ptr<u64>, n: u64, kept: u64, holders: u64, pool: ptr<u64>) {
    if (c[0].mixed == 1) {                     // allocate : raw passe d'abord ; pas encore
        unsupported("trop de variables dans une fonction à instructions écrites")
    }
    // les plus utilisées d'abord (une lecture dans une boucle pèse plus ; à usage égal, la première déclarée)
    for (var i: u64 = 1; i < n; i += 1) {
        var x: u64 = order[i]
        var j: u64 = i
        while (j > 0 && c[0].weight[order[j - 1]] < c[0].weight[x]) {
            order[j] = order[j - 1]
            j -= 1
        }
        order[j] = x
    }
    if (color(c, order, n, kept, holders, pool, NPOOL) == 0) {
        return
    }
    // les autres : un registre callee-saved si elles servent dans une boucle (un push et un pop par
    // appel, au lieu d'accès mémoire à chaque tour), sinon la mémoire (allocate : to_callee)
    var eligible: [u64; 64]
    var ne: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (c[0].vreg[order[i]] == NONE && (c[0].calling == 1 || c[0].weight[order[i]] >= 8)) {
            eligible[ne] = order[i]
            ne += 1
        }
    }
    var callee: [u64; 6]
    callee[0] = 3                              // rbx rbp r12 r13 r14 r15
    callee[1] = 5
    callee[2] = 12
    callee[3] = 13
    callee[4] = 14
    callee[5] = 15
    if (ne > 0) {
        color(c, &eligible[0], ne, 0, 0, &callee[0], 6)
    }
    // une copie d'une variable mise dans un registre callee-saved : ce registre, s'il est libre pour elle
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = order[i]
        if (c[0].vreg[x] == NONE || !in_pool(c[0].vreg[x])) {
            continue
        }
        var last: u64 = NONE
        var all: u64 = 0
        copy_of(c, get(c[0].p, c[0].f, 5), x, &last, &all)
        if (last == NONE || c[0].vreg[last] == NONE || in_pool(c[0].vreg[last])) {
            continue
        }
        var src: u64 = c[0].vreg[last]
        var put: u64 = 0                       // last a pris src à ce tour (got_saved), pas avant
        for (var j: u64 = 0; j < ne; j += 1) {
            if (eligible[j] == last) {
                put = 1
            }
        }
        if (put == 0 || c[0].nolive == 1 || !same_value(c, x, last)) {
            continue
        }
        var clash: u64 = 0
        for (var o: u64 = 0; o < c[0].nv; o += 1) {
            if (o != x && o != last && c[0].vreg[o] == src && overlap(c, o, x)) {
                clash = 1
            }
        }
        if (clash == 0) {
            c[0].vreg[x] = src
        }
    }
}

// les variables sans registre : en mémoire, dans l'ordre des déclarations ; un cadre si besoin
fn place_memory(c: ptr<C>) {
    var end: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if ((c[0].vparam[v] == 1 && c[0].vmoved[v] == 0) || c[0].vglob[v] != NONE) {
            continue
        }
        if (c[0].vreg[v] == NONE) {
            c[0].slot[v] = end                 // dans l'ordre des déclarations
            end += 8
        } else if (!in_pool(c[0].vreg[v])) {
            c[0].saved = c[0].saved | (1 << c[0].vreg[v])
        }
    }
    for (var a: u64 = 0; a < c[0].nla; a += 1) {   // les tableaux locaux : après les cases, alignés
        var esz: u64 = c[0].lesz[a]
        var asz: u64 = esz * c[0].lcount[a]
        var align: u64 = esz
        if (asz >= 32) {
            align = 32
        }
        end = (end + align - 1) / align * align
        c[0].lat[a] = end
        end += asz
    }
    // au-delà de la red zone, des variables en mémoire et un appel (syscall compris), ou des appels
    // typés : un cadre, rsp aligné sur 16 aux appels (exprs.allocate : frame)
    // (callees(f) : tout appel, return tail compris)
    if (end > 128 || c[0].aligned == 1 || (end > 0 && (c[0].calling == 1 || c[0].tails > 0))) {
        var pushed: u64 = 0
        for (var k: u64 = 0; k < 6; k += 1) {
            if ((c[0].saved & (1 << callee_reg(k))) != 0) {
                pushed += 8
            }
        }
        c[0].frame = end + (8 - (end + pushed) % 16) % 16
    }
    for (var a: u64 = 0; a < c[0].nla; a += 1) {
        if (c[0].frame == 0) {                 // la red zone : sous rsp
            c[0].lat[a] = 0 - (c[0].lat[a] + (c[0].lesz[a]) * c[0].lcount[a])
        }
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].slot[v] != NONE && c[0].frame == 0) {
            c[0].slot[v] = 0 - (c[0].slot[v] + 8)   // [rsp - 8], [rsp - 16]...
        }
        if (c[0].vglob[v] != NONE) {
            c[0].slot[v] = 0                   // en mémoire, à [rip + nom] (slot_op)
        }
    }
}

fn reg_in(regs: ptr<u64>, n: u64, r: u64) -> bool {
    for (var k: u64 = 0; k < n; k += 1) {
        if (regs[k] == r) {
            return 1
        }
    }
    return 0
}

// chaque variable de order reçoit un registre qu'aucune variable qui la chevauche ne tient ; un
// registre encore jamais pris d'abord (allocate : color). Rend le nombre de celles qui n'en ont pas.
fn color(c: ptr<C>, order: ptr<u64>, n: u64, kept: u64, start: u64, regs: ptr<u64>, nregs: u64) -> u64 {
    var nregional: u64 = c[0].nregional
    var holders: u64 = start
    var hord: [u64; 64]                        // les détenteurs, dans l'ordre où ils ont pris leur registre
    var nh: u64 = 0
    for (var o: u64 = 0; o < c[0].nv; o += 1) {
        if ((start & (1 << o)) != 0) {
            hord[nh] = o
            nh += 1
        }
    }
    var failed: u64 = 0
    var hints: u64 = returned_names(c, get(c[0].p, c[0].f, 5)) | c[0].hax | c[0].hdx
    for (var i: u64 = 0; i < n; i += 1) {
        c[0].vreg[order[i]] = NONE
    }
    for (var i: u64 = 0; i < n; i += 1) {
        var v: u64 = order[i]
        var forbid: u64 = kept
        if (nregional > 0) {
            var nf: u64 = needs_free(c, v)
            for (var j: u64 = 0; j + 1 < nf && j < nregional; j += 1) {
                forbid = forbid | (1 << c[0].regional[j])
            }
        }
        forbid = forbid | (crossed(c, v) & 0x7FFFFFFFFFFFFFFF) | at_div(c, v)
        var used: u64 = 0
        for (var o: u64 = 0; o < c[0].nv; o += 1) {
            if ((holders & (1 << o)) == 0) {
                continue
            }
            used = used | (1 << c[0].vreg[o])
            if (overlap(c, o, v)) {
                forbid = forbid | (1 << c[0].vreg[o])
            }
        }
        var hint: u64 = NONE
        if ((c[0].hdx & (1 << v)) != 0) {      // _return_hints : la 2e place de a, b = f(x), de return (a, b)
            hint = R_DX
        } else if ((hints & (1 << v)) != 0) {
            hint = R_AX
        }
        if (off_count(c, v)) {                 // hors de rcx, s'il reste un autre registre
            var other: u64 = 0
            for (var k: u64 = 0; k < nregs; k += 1) {
                if (regs[k] != R_CX && (forbid & (1 << regs[k])) == 0) {
                    other = 1
                }
            }
            if (other == 1) {
                forbid = forbid | (1 << R_CX)
            }
        } else if (counting(c, v)) {
            hint = R_CX
        }
        var srcs: u64 = sources_of(c, v)
        if (srcs != 0) {                       // une copie : le registre d'une source qui ne la chevauche pas
            for (var h: u64 = 0; h < nh; h += 1) {
                var o: u64 = hord[h]
                if ((srcs & (1 << o)) != 0 && !overlap(c, o, v)) {
                    hint = c[0].vreg[o]
                    break
                }
            }
        } else {                               // la source d'une copie déjà placée : le même registre
            for (var h: u64 = 0; h < nh; h += 1) {
                var o: u64 = hord[h]
                if ((sources_of(c, o) & (1 << v)) != 0 && reg_in(regs, nregs, c[0].vreg[o]) && (kept & (1 << c[0].vreg[o])) == 0) {
                    hint = c[0].vreg[o]
                    break
                }
            }
        }
        var reg: u64 = NONE
        if (hint != NONE && reg_in(regs, nregs, hint) && (forbid & (1 << hint)) == 0) {
            reg = hint
        }
        for (var k: u64 = 0; k < nregs && reg == NONE; k += 1) {
            var r: u64 = regs[k]
            if ((forbid & (1 << r)) == 0 && (used & (1 << r)) == 0) {
                reg = r
            }
        }
        for (var k: u64 = 0; k < nregs && reg == NONE; k += 1) {
            var r: u64 = regs[k]
            if ((forbid & (1 << r)) == 0) {
                reg = r
            }
        }
        if (reg == NONE) {
            failed += 1
            continue
        }
        c[0].vreg[v] = reg
        holders = holders | (1 << v)
        hord[nh] = v
        nh += 1
    }
    return failed
}

fn in_pool(r: u64) -> bool {
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        if (pool_reg(k) == r) {
            return 1
        }
    }
    return 0
}

// --- les textes, comme str() des nœuds Python ---------------------------------------------------

fn put_signed(p: ptr<P>, v: u64, negative: u64) {
    if (negative != 0) {
        put_byte(p, '-')
        put_number(p, 0 - v)
    } else {
        put_number(p, v)
    }
}

// la précédence d'un opérateur (syntax.PRECEDENCE)
fn precedence(op: slice<u8>) -> u64 {
    if (word_is(op, "|")) {
        return 1
    }
    if (word_is(op, "^")) {
        return 2
    }
    if (word_is(op, "&")) {
        return 3
    }
    if (word_is(op, "<<") || word_is(op, ">>")) {
        return 4
    }
    if (word_is(op, "+") || word_is(op, "-")) {
        return 5
    }
    if (word_is(op, "*") || word_is(op, "/") || word_is(op, "%")) {
        return 6
    }
    return 0
}

fn commutative(op: slice<u8>) -> bool {
    if (word_is(op, "+") || word_is(op, "*") || word_is(op, "&")) {
        return 1
    }
    return word_is(op, "|") || word_is(op, "^")
}

fn plain_op(op: slice<u8>) -> bool {
    return precedence(op) != 0
}

fn put_side(p: ptr<P>, e: u64, outer: slice<u8>, right: u64) {
    if (get(p, e, 0) == N_BINOP) {
        var inner: slice<u8> = text_of(p, get(p, e, 2))
        if (plain_op(inner) || is_cmp_text(inner)) {   // une comparaison : 0 (syntax.PRECEDENCE)
            var pi: u64 = precedence(inner)
            var po: u64 = precedence(outer)
            var wrap: u64 = 0
            if (pi < po) {
                wrap = 1
            }
            if (right == 1 && pi == po && !commutative(outer)) {
                wrap = 1
            }
            if (wrap == 1) {
                put_byte(p, '(')
                put_expr(p, e)
                put_byte(p, ')')
                return
            }
        }
    }
    put_expr(p, e)
}

fn put_expr(p: ptr<P>, e: u64) {
    var kd: u64 = get(p, e, 0)
    if (kd == I_SLOT && get(p, e, 4) != 0) {   // qword [nom] : une globale
        put_str(p, "qword [")
        put_ref(p, get(p, e, 4) - 1)
        put_byte(p, ']')
        return
    }
    if (kd == I_SLOT) {                        // qword [rsp - 8], comme str(s.Mem)
        put_str(p, "qword [rsp")
        var d: u64 = get(p, e, 3)
        if ((d >> 63) == 1) {
            put_str(p, " - ")
            put_number(p, 0 - d)
        } else if (d != 0) {
            put_str(p, " + ")
            put_number(p, d)
        }
        put_byte(p, ']')
        return
    }
    if (kd == N_ADDROF) {                      // &nom (str(s.AddrOf))
        put_byte(p, '&')
        put_ref(p, get(p, e, 2))
        return
    }
    if (kd == N_REF) {                         // &x, &p[i] (str(s.Ref))
        put_byte(p, '&')
        put_expr(p, get(p, e, 4))
        return
    }
    if (kd == N_NAME) {
        put_ref(p, get(p, e, 2))
        return
    }
    if (kd == N_IMM) {
        put_signed(p, get(p, e, 2), get(p, e, 3))
        return
    }
    if (kd == N_FNCALL) {
        if (get(p, e, 3) != 0 && get(p, e, 3) != NONE) {   // noinline f(x) : le mode d'abord (FnCall.__str__)
            put_ref(p, get(p, e, 3))
            put_byte(p, ' ')
        }
        put_ref(p, get(p, e, 2))
        put_byte(p, '(')
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            put_expr(p, a)
            a = get(p, a, 7)
            if (a != NIL) {
                put_str(p, ", ")
            }
        }
        put_byte(p, ')')
        return
    }
    if (kd == N_BINOP) {
        var op: slice<u8> = text_of(p, get(p, e, 2))
        if (!plain_op(op) && !is_cmp_text(op)) {
            unsupported("une opération écrite en fonction (min, max, fma...)")
        }
        put_side(p, get(p, e, 4), op, 0)
        put_byte(p, ' ')
        put_ref(p, get(p, e, 2))
        put_byte(p, ' ')
        put_side(p, get(p, e, 5), op, 1)
        return
    }
    if (kd == N_COND) {
        if (get(p, e, 6) != 0) {
            put_str(p, "signed ")
        }
        put_expr(p, get(p, e, 4))
        put_byte(p, ' ')
        put_ref(p, get(p, e, 2))
        put_byte(p, ' ')
        put_expr(p, get(p, e, 5))
        return
    }
    if (kd == N_BOOLOP) {
        put_byte(p, '(')
        put_expr(p, get(p, e, 4))
        put_byte(p, ' ')
        put_ref(p, get(p, e, 2))
        put_byte(p, ' ')
        put_expr(p, get(p, e, 5))
        put_byte(p, ')')
        return
    }
    if (kd == N_CONVERT) {
        put_ref(p, get(p, e, 2))
        put_byte(p, '(')
        put_expr(p, get(p, e, 4))
        put_byte(p, ')')
        return
    }
    if (is_view(p, e)) {                       // u64@&G[8] (str(s.Index), views.py)
        var fv: slice<u8> = text_of(p, get(p, e, 3))
        put_str(p, fv[1..fv.len])
        put_byte(p, '@')
        put_ref(p, get(p, e, 2))
        put_byte(p, '[')
        put_expr(p, get(p, e, 4))
        put_byte(p, ']')
        return
    }
    if (kd == N_INDEX) {
        put_ref(p, get(p, e, 2))
        put_byte(p, '[')
        put_expr(p, get(p, e, 4))
        put_byte(p, ']')
        if (get(p, e, 3) != NONE) {            // p[i].champ
            put_byte(p, '.')
            put_ref(p, get(p, e, 3))
        }
        return
    }
    if (kd == N_ATOMIC) {                      // str(s.Atomic) : l'ordre, sauf seq_cst et local
        put_ref(p, get(p, e, 2))
        put_byte(p, '(')
        var aa: u64 = get(p, e, 4)
        var afirst: u64 = 1
        while (aa != NIL) {
            if (afirst == 0) {
                put_str(p, ", ")
            }
            afirst = 0
            put_expr(p, aa)
            aa = get(p, aa, 7)
        }
        var ord: slice<u8> = text_of(p, get(p, e, 3))
        if (!word_is(ord, "seq_cst") && !word_is(ord, "local")) {
            if (afirst == 0) {
                put_str(p, ", ")
            }
            put_ref(p, get(p, e, 3))
        }
        put_byte(p, ')')
        return
    }
    if (kd == N_NOT) {
        var inner: u64 = get(p, e, 4)
        if (get(p, inner, 0) == N_COND) {
            put_str(p, "!(")
            put_expr(p, inner)
            put_byte(p, ')')
        } else {
            put_byte(p, '!')
            put_expr(p, inner)
        }
        return
    }
    if (kd == N_VALUES) {                      // (q, r)
        put_byte(p, '(')
        var vi: u64 = get(p, e, 4)
        while (vi != NIL) {
            put_expr(p, vi)
            if (get(p, vi, 7) != NIL) {
                put_str(p, ", ")
            }
            vi = get(p, vi, 7)
        }
        put_byte(p, ')')
        return
    }
    unsupported("une expression hors du premier jalon")
}

// str(stmt) : x = v, x += v, return v
fn stmt_text(p: ptr<P>, st: u64) -> u64 {
    var m: u64 = mark(p)
    var kd: u64 = get(p, st, 0)
    if (kd == N_VARDECL && call_of(p, st) != NIL) {   // str(VarDecl) : lower_call le montre tel quel
        put_str(p, "var ")
        put_ref(p, get(p, st, 2))
        put_str(p, ": ")
        put_ref(p, get(p, st, 3))
        put_str(p, " = ")
        put_expr(p, get(p, st, 4))
    } else if (kd == N_CALLSTMT) {
        put_expr(p, get(p, st, 4))
    } else if (kd == N_VARDECL) {
        put_ref(p, get(p, st, 2))
        put_str(p, " = ")
        put_expr(p, get(p, st, 4))
    } else if (kd == N_ASSIGN && is_kind(p, get(p, st, 4), N_VALUES) && get(p, get(p, st, 4), 4) != NIL) {
        var vi: u64 = get(p, get(p, st, 4), 4)     // q, r = divmod(a, b) : sans parenthèses
        while (vi != NIL) {
            put_expr(p, vi)
            if (get(p, vi, 7) != NIL) {
                put_str(p, ", ")
            }
            vi = get(p, vi, 7)
        }
        put_str(p, " = ")
        put_expr(p, get(p, st, 5))
    } else if (kd == N_ASSIGN && is_kind(p, get(p, st, 4), N_VALUES) && get(p, get(p, st, 4), 4) == NIL) {
        put_expr(p, get(p, st, 5))             // atomic_add(c[i], 1), fence() : str(Assign)
    } else if (kd == N_ASSIGN && copy_assign(p, st)) {
        put_str(p, "@copy ")                   // str(Assign) : @copy a[i] = b[j]
        put_expr(p, get(p, st, 4))
        put_str(p, " = ")
        put_expr(p, get(p, st, 5))
    } else if (kd == N_ASSIGN) {
        put_expr(p, get(p, st, 4))
        put_byte(p, ' ')
        put_ref(p, get(p, st, 2))
        put_str(p, "= ")
        put_expr(p, get(p, st, 5))
    } else if (get(p, st, 4) == NIL) {
        put_str(p, "return")
    } else {
        put_str(p, "return ")
        put_expr(p, get(p, st, 4))
    }
    return since(p, m)
}

// --- les instructions --------------------------------------------------------------------------

fn put_size(p: ptr<P>, size: u64) {
    if (size == 1) {
        put_str(p, "qword ")
    } else if (size == 3) {
        put_str(p, "dword ")
    } else if (size == 4) {
        put_str(p, "word ")
    } else if (size == 5) {
        put_str(p, "byte ")
    } else if (size == 7) {
        put_str(p, "xmmword ")
    } else if (size == 8) {
        put_str(p, "ymmword ")
    }
}

fn reg_op(p: ptr<P>, r: u64, bits: u64) -> u64 {
    return node(p, O_REG, 0, r, bits, 0, 0, 0)
}

fn imm_op(p: ptr<P>, v: u64, negative: u64) -> u64 {
    return node(p, O_IMM, 0, v, negative, 0, 0, 0)
}

// un opérande comme le texte des instructions le montre : la variable qui occupe le registre
fn put_operand(c: ptr<C>, o: u64) {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, o, 0)
    if (kd == O_IMM) {
        put_signed(p, get(p, o, 2), get(p, o, 3))
        return
    }
    if (kd == O_MEM && get(p, o, 2) == G_RIP) {   // qword [nom], [nom + k]
        put_size(p, get(p, o, 4))
        put_byte(p, '[')
        put_ref(p, get(p, o, 3))
        var gd: u64 = get(p, o, 6)
        if (gd != 0 && (gd >> 63) == 1) {
            put_str(p, " - ")
            put_number(p, 0 - gd)
        } else if (gd != 0) {
            put_str(p, " + ")
            put_number(p, gd)
        }
        put_byte(p, ']')
        return
    }
    if (kd == O_MEM && get(p, o, 6) != 0) {    // exprs.Lowerer.text : [base + index*scale ± disp]
        put_size(p, get(p, o, 4))
        put_byte(p, '[')
        var parts: u64 = 0
        if (get(p, o, 2) != NONE) {
            put_operand(c, reg_op(p, get(p, o, 2), 64))
            parts = 1
        }
        if (get(p, o, 5) != NONE) {
            if (parts == 1) {
                put_str(p, " + ")
            }
            put_operand(c, reg_op(p, get(p, o, 5), 64))
            if (get(p, o, 6) != 1) {
                put_byte(p, '*')
                put_number(p, get(p, o, 6))
            }
            parts = 1
        }
        var dd: u64 = get(p, o, 3)
        if (dd != 0 && parts == 1) {
            if ((dd >> 63) == 1) {
                put_str(p, " - ")
                put_number(p, 0 - dd)
            } else {
                put_str(p, " + ")
                put_number(p, dd)
            }
        } else if (parts == 0) {
            put_signed(p, dd, dd >> 63)
        }
        put_byte(p, ']')
        return
    }
    var r: u64 = get(p, o, 2)
    if (kd == O_REG && r >= 16 && r < 48) {    // xmm k, ymm k (16 + k)
        if (get(p, o, 3) == 128) {
            put_str(p, "xmm")
        } else {
            put_str(p, "ymm")
        }
        put_number(p, r - 16)
        return
    }
    var who: u64 = c[0].owner[r]
    if (kd == O_MEM) {
        if (get(p, o, 4) == 1) {
            put_str(p, "qword ")
        } else if (get(p, o, 4) == 3) {
            put_str(p, "dword ")
        }
        put_byte(p, '[')
        put_operand(c, reg_op(p, r, 64))
        var d: u64 = get(p, o, 3)
        if (d == 0 && (get(p, o, 4) == 1 || get(p, o, 4) == 3)) {
            put_byte(p, ']')
            return
        }
        if ((d >> 63) == 1) {
            put_str(p, " - ")
            put_number(p, 0 - d)
        } else {
            put_str(p, " + ")
            put_number(p, d)
        }
        put_byte(p, ']')
        return
    }
    if ((c[0].lent & (1 << r)) != 0 || who == NONE) {
        var shown: slice<u8> = reg_name(r, get(p, o, 3))
        put_str(p, shown)
        return
    }
    if (who == SELF) {
        var self_name: slice<u8> = reg64(r)
        put_str(p, self_name)
        return
    }
    put_ref(p, c[0].vname[who])
}

fn instr(c: ptr<C>, kind: u64, mnemonic: slice<u8>, ops: u64, line: u64, origin: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var mn: u64 = word_ref(p, mnemonic)
    var m: u64 = mark(p)
    put_ref(p, mn)
    var o: u64 = ops
    var first: u64 = 1
    while (o != NIL) {
        if (first == 1) {
            put_byte(p, ' ')
        } else {
            put_str(p, ", ")
        }
        first = 0
        put_operand(c, o)
        o = get(p, o, 7)
    }
    return node(p, kind, line, mn, since(p, m), ops, origin, P_NONE)
}

fn emit(c: ptr<C>, mnemonic: slice<u8>, ops: u64) {
    if (c[0].w32 == 1) {                       // rax -> eax, qword [m] -> dword [m] (_view32)
        var p: ptr<P> = c[0].p
        var o: u64 = ops
        while (o != NIL) {
            if (get(p, o, 0) == O_REG && get(p, o, 3) == 64) {
                set(p, o, 3, 32)
            } else if (get(p, o, 0) == O_MEM && get(p, o, 4) == 1) {
                set(p, o, 4, 3)
            }
            o = get(p, o, 7)
        }
    }
    c[0].out = append(c[0].p, c[0].out, instr(c, I_INSTR, mnemonic, ops, c[0].line, c[0].origin))
}

// emit avec les registres tels quels, pas leur vue 32 bits (exprs.Lowerer.raw)
fn raw2(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64) {
    var w: u64 = c[0].w32
    c[0].w32 = 0
    emit2(c, mnemonic, a, b)
    c[0].w32 = w
}

fn raw1(c: ptr<C>, mnemonic: slice<u8>, a: u64) {
    var w: u64 = c[0].w32
    c[0].w32 = 0
    set(c[0].p, a, 7, NIL)
    emit(c, mnemonic, a)
    c[0].w32 = w
}

fn emit2(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64) {
    set(c[0].p, a, 7, b)
    emit(c, mnemonic, a)
}

fn emit3(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64, d: u64) {
    set(c[0].p, a, 7, b)
    set(c[0].p, b, 7, d)
    emit(c, mnemonic, a)
}

// --- les temporaires (sema._Fn.temp) -----------------------------------------------------------

fn live_here(c: ptr<C>, v: u64) -> bool {
    var p: ptr<P> = c[0].p
    if (c[0].returned != NONE) {
        return (c[0].returned & (1 << v)) != 0
    }
    var s: u64 = c[0].seg[v]
    if (s == NIL) {
        return 1
    }
    while (s != NIL) {
        if (get(p, s, 2) <= c[0].at && c[0].at <= get(p, s, 3)) {
            return 1
        }
        s = get(p, s, 7)
    }
    return 0
}

// les registres de variables dont aucune ne vit ici
fn dead_here(c: ptr<C>) -> u64 {
    if (c[0].at == NONE) {
        return 0
    }
    var seen: u64 = 0
    var held: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vreg[v] == NONE) {
            continue
        }
        var bit: u64 = 1 << c[0].vreg[v]
        seen = seen | bit
        if (live_here(c, v)) {
            held = held | bit
        }
    }
    return seen & (held ^ 0xFFFFFFFFFFFFFFFF) & (c[0].temps ^ 0xFFFFFFFFFFFFFFFF)
}

fn temp(c: ptr<C>) -> u64 {
    if (c[0].short == 1) {
        return R_AX
    }
    var busy: u64 = c[0].reserved | c[0].temps
    for (var r: u64 = 0; r < NREG; r += 1) {
        if (c[0].owner[r] != NONE) {
            busy = busy | (1 << r)
        }
    }
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        var r: u64 = pool_reg(k)
        if ((busy & (1 << r)) == 0) {
            c[0].temps = c[0].temps | (1 << r)
            return r
        }
    }
    var dead: u64 = dead_here(c) | (c[0].spare & (c[0].temps ^ 0xFFFFFFFFFFFFFFFF))
    for (var k: u64 = 0; k < NPOOL; k += 1) {
        var r: u64 = pool_reg(k)
        if ((dead & (1 << r)) != 0) {
            c[0].lent = c[0].lent | (1 << r)
            c[0].temps = c[0].temps | (1 << r)
            return r
        }
    }
    shortage(c)
    return R_AX
}

// plus de registre libre pour un résultat intermédiaire : l'instruction est abandonnée (ses
// temporaires restent pris), sa ligne notée ; sema recommence avec plus de registres gardés libres
fn shortage(c: ptr<C>) {
    if (c[0].short == 0 && c[0].nsl < 256) {
        c[0].sl[c[0].nsl] = c[0].line
        c[0].nsl += 1
    }
    c[0].short = 1
}

// ce registre-là pour un résultat intermédiaire, si rien de vivant n'y est (sema.take)
fn take(c: ptr<C>, r: u64) -> bool {
    var bit: u64 = 1 << r
    if (((c[0].reserved | c[0].temps) & bit) != 0) {
        return 0
    }
    if (c[0].owner[r] != NONE) {
        if (((dead_here(c) | c[0].spare) & bit) == 0) {
            return 0
        }
        c[0].lent = c[0].lent | bit
    }
    c[0].temps = c[0].temps | bit
    return 1
}

fn release(c: ptr<C>, r: u64) {
    if (c[0].short == 1) {
        return
    }
    var keep: u64 = (1 << r) ^ 0xFFFFFFFFFFFFFFFF
    c[0].temps = c[0].temps & keep
    c[0].lent = c[0].lent & keep
}

// --- les expressions entières (exprs.Lowerer : gen_int, int_binop, int_apply) -------------------

fn var_of(c: ptr<C>, e: u64) -> u64 {
    var v: u64 = vindex(c, get(c[0].p, e, 2))
    if (v == NONE) {
unsupported("un nom qui n'est pas une variable de la fonction")
    }
    return v
}

fn reg_of(c: ptr<C>, e: u64) -> u64 {
    return c[0].vreg[var_of(c, e)]
}

// les registres que l'expression lit (bits)
fn regs_read(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        return 1 << reg_of(c, e)
    }
    if (kd == N_BINOP) {
        return regs_read(c, get(p, e, 4)) | regs_read(c, get(p, e, 5))
    }
    if (kd == N_CONVERT) {
        return regs_read(c, get(p, e, 4))
    }
    if (kd == I_MEM && get(p, e, 2) == G_RIP) {
        return 0
    }
    if (kd == I_MEM) {
        var out: u64 = 1 << term_reg(c, get(p, e, 2))
        if (get(p, e, 3) != NONE) {
            out = out | (1 << term_reg(c, get(p, e, 3)))
        }
        return out
    }
    return 0
}

fn is_kind(p: ptr<P>, e: u64, kd: u64) -> bool {
    return get(p, e, 0) == kd
}

fn op_is(p: ptr<P>, e: u64, w: slice<u8>) -> bool {
    var op: slice<u8> = text_of(p, get(p, e, 2))
    return word_is(op, w)
}

fn fits32(p: ptr<P>, e: u64) -> bool {
    var v: u64 = get(p, e, 2)
    if (get(p, e, 3) != 0) {
        return v >= 0xFFFFFFFF80000000
    }
    return v < 0x80000000
}

fn int_simple(c: ptr<C>, e: u64) -> bool {
    var p: ptr<P> = c[0].p
    if (is_kind(p, e, N_NAME) || is_kind(p, e, I_SLOT)) {
        return 1
    }
    if (is_kind(p, e, I_MEM)) {
        return get(p, e, 6) == NONE
    }
    if (is_kind(p, e, N_IMM) && int_bits(p, c[0].xty) == 32 && get(p, e, 3) == 0 && get(p, e, 2) < 0x100000000) {
        return 1                               // une opération sur 32 bits : 0xffffffff est l'imm32 -1
    }
    return is_kind(p, e, N_IMM) && fits32(p, e)
}

// qword [rsp + disp] : la case d'une variable en mémoire
fn slot_op(c: ptr<C>, v: u64) -> u64 {
    if (c[0].vglob[v] != NONE) {
        return node(c[0].p, O_MEM, 0, G_RIP, c[0].vname[v], 1, 0, 0)
    }
    return node(c[0].p, O_MEM, 0, 4, c[0].slot[v], 1, 0, 0)
}

// e, ses variables en mémoire remplacées par leur case (sema._Fn.unspill)
fn unspill(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return NIL
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = var_of(c, e)
        if (c[0].slot[v] != NONE) {
            var gname: u64 = 0                 // une globale : son nom + 1 (put_expr : qword [nom])
            if (c[0].vglob[v] != NONE) {
                gname = c[0].vname[v] + 1
            }
            return node(p, I_SLOT, 0, v, c[0].slot[v], gname, 0, 0)
        }
        return e
    }
    if (kd == N_BINOP) {
        var l: u64 = unspill(c, get(p, e, 4))
        var r: u64 = unspill(c, get(p, e, 5))
        if (l == get(p, e, 4) && r == get(p, e, 5)) {
            return e
        }
        return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), l, r, get(p, e, 6))
    }
    if (kd == N_CONVERT) {
        var a: u64 = unspill(c, get(p, e, 4))
        if (a == get(p, e, 4)) {
            return e
        }
        return node(p, N_CONVERT, get(p, e, 1), get(p, e, 2), get(p, e, 3), a, 0, 0)
    }
    return e
}

fn operand(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (is_kind(p, e, N_NAME)) {
        var av: u64 = vindex(c, get(p, e, 2))
        if (av != NONE && c[0].valias[av] != 0) {
            return reg_op(p, c[0].vreg[av], (c[0].valias[av] >> 8) & 0xFFF)
        }
        return reg_op(p, reg_of(c, e), 64)
    }
    if (is_kind(p, e, N_IMM)) {
        return imm_op(p, get(p, e, 2), get(p, e, 3))
    }
    if (is_kind(p, e, I_SLOT)) {
        return slot_op(c, get(p, e, 2))
    }
    if (is_kind(p, e, I_MEM) && get(p, e, 2) == G_RIP) {   // [rip + G + k] : le déplacement en champ 6
        return node(p, O_MEM, 0, G_RIP, get(p, e, 4), size_code(p, get(p, e, 6)), NONE, get(p, e, 5))
    }
    if (is_kind(p, e, I_MEM)) {
        var ir2: u64 = NONE
        if (get(p, e, 3) != NONE) {
            ir2 = term_reg(c, get(p, e, 3))
        }
        return mem_op(p, term_reg(c, get(p, e, 2)), ir2, get(p, e, 4), get(p, e, 5), size_code(p, get(p, e, 6)))
    }
    unsupported("un opérande hors du premier jalon")
    return 0
}

// k pour une constante 2^k (k >= 1), sinon 0
fn log2_of(p: ptr<P>, e: u64) -> u64 {
    if (!is_kind(p, e, N_IMM) || get(p, e, 3) != 0) {
        return 0
    }
    var v: u64 = get(p, e, 2)
    if (v <= 1 || (v & (v - 1)) != 0) {
        return 0
    }
    var k: u64 = 0
    while (v > 1) {
        v = v >> 1
        k += 1
    }
    return k
}

// --- les types sur x86-64 (exprs.Lowerer : gen_typed, canonical, normalize) --------------------

fn x_signed(p: ptr<P>, kind: u64) -> bool {
    return int_bits(p, kind) != 0 && !unsigned_kind(p, kind)
}

// une valeur de src, gardée étendue à 64 bits, est déjà une valeur de dst (exprs.widens)
fn widens(p: ptr<P>, src: u64, dst: u64) -> bool {
    var sw: u64 = int_bits(p, src)
    var dw: u64 = int_bits(p, dst)
    if (dw == 64) {
        return 1
    }
    if (sw == 64) {
        return 0
    }
    if (sw == dw) {
        return x_signed(p, src) == x_signed(p, dst)
    }
    return sw < dw && (x_signed(p, dst) || !x_signed(p, src))
}

// le type dans lequel e se calcule quand rien ne l'impose (exprs.Lowerer.source_type)
fn x_source(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        return c[0].vkind[var_of(c, e)]
    }
    if (kd == I_SLOT) {
        return c[0].vkind[get(p, e, 2)]
    }
    if (kd == N_INDEX) {
        return index_elem(c, e)
    }
    if (kd == I_MEM) {
        if (get(p, e, 6) != NONE) {
            return get(p, e, 6)
        }
        return word_ref(p, "u64")
    }
    if (kd == N_CONVERT) {
        return get(p, e, 2)
    }
    if (kd == N_BINOP) {
        var li: bool = is_kind(p, get(p, e, 4), N_IMM)
        var ri: bool = is_kind(p, get(p, e, 5), N_IMM)
        if (li && !ri) {
            return x_source(c, get(p, e, 5))
        }
        if (ri && !li) {
            return x_source(c, get(p, e, 4))
        }
        var a: u64 = x_source(c, get(p, e, 4))
        var b: u64 = x_source(c, get(p, e, 5))
        if (int_bits(p, a) >= int_bits(p, b)) {
            return a
        }
        return b
    }
    return word_ref(p, "u64")
}

// e est déjà sous la forme 64 bits de ty : une copie, une constante (exprs.Lowerer.canonical)
fn x_canonical(c: ptr<C>, e: u64, ty: u64) -> bool {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        return widens(p, c[0].vkind[var_of(c, e)], ty)
    }
    if (kd == N_CONVERT) {
        return widens(p, get(p, e, 2), ty)
    }
    if (kd == N_IMM) {
        return 1
    }
    if (kd == I_MEM) {
        return get(p, e, 6) != NONE && widens(p, get(p, e, 6), ty)
    }
    if (kd == N_BINOP && is_cmp(p, e)) {
        return 1                               // 0 ou 1
    }
    if (kd == N_BINOP && (op_is(p, e, "&") || op_is(p, e, "|") || op_is(p, e, "^")) && bl_kind(p, ty)) {
        return 1                               // de deux bool : un bool
    }
    if (kd == N_BINOP && (op_is(p, e, "&") || op_is(p, e, "|") || op_is(p, e, "^"))) {
        return (int_bits(p, ty) < 32 || x_signed(p, ty)) && x_canonical(c, get(p, e, 4), ty) && x_canonical(c, get(p, e, 5), ty)
    }
    return 0
}

// t ramené à la forme 64 bits de ty, après un calcul étroit (exprs.Lowerer.normalize)
fn x_normalize(c: ptr<C>, ty: u64, t: u64, force: u64) {
    var p: ptr<P> = c[0].p
    var w: u64 = int_bits(p, ty)
    if (w == 64 || w == 0 || bl_kind(p, ty)) {   // un bool : 0 ou 1, déjà là
        return
    }
    if (w == 32 && !x_signed(p, ty)) {
        var wrote: u64 = 0                     // la dernière instruction a écrit t sur 32 bits
        if (force == 0 && c[0].out != NIL) {
            var last: u64 = c[0].out
            while (get(p, last, 7) != NIL) {
                last = get(p, last, 7)
            }
            var o: u64 = get(p, last, 4)
            if (get(p, last, 0) == I_INSTR && o != NIL && get(p, o, 0) == O_REG && get(p, o, 2) == t && get(p, o, 3) == 32) {
                var mn: slice<u8> = text_of(p, get(p, last, 2))
                if (!word_is(mn, "cmp") && !word_is(mn, "test") && !word_is(mn, "div") && !word_is(mn, "idiv") && !word_is(mn, "mul")) {
                    wrote = 1                  // isa.semantics(...).dest_written
                }
            }
        }
        if (wrote == 0) {
            raw2(c, "mov", reg_op(p, t, 32), reg_op(p, t, 32))  // efface la moitié haute
        }
        return
    }
    if (x_signed(p, ty)) {
        var mn2: slice<u8> = "movsx"
        if (w == 32) {
            mn2 = "movsxd"
        }
        raw2(c, mn2, reg_op(p, t, 64), reg_op(p, t, w))
    } else {
        raw2(c, "movzx", reg_op(p, t, 32), reg_op(p, t, w))
    }
}

// les côtés d'une comparaison gardée dans un bool, tels que conditions.compared les laisse : une
// variable, une constante imm32, un élément u64 / i64 (pas les deux à gauche) ; un autre côté,
// Python le range d'abord dans une variable (pas encore ici : refusé), sur les deux cibles
fn cmp_simple(c: ptr<C>, e: u64) {
    var p: ptr<P> = c[0].p
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    var both: u64 = 0
    if (is_kind(p, lhs, N_INDEX) && is_kind(p, rhs, N_INDEX)) {
        both = 1
    }
    for (var k: u64 = 0; k < 2; k += 1) {
        var o: u64 = lhs
        if (k == 1) {
            o = rhs
        }
        if (is_kind(p, o, N_NAME)) {
            if (int_bits(p, c[0].vkind[var_of(c, o)]) == 0) {
                unsupported("une comparaison qui n'est pas entre entiers (float_setcc : pas encore)")
            }
        } else if (is_kind(p, o, N_IMM)) {
            if (!fits32(p, o)) {
                unsupported("une comparaison à une constante hors d'un imm32 (conditions.compared : rangée d'abord)")
            }
        } else if (is_kind(p, o, N_INDEX)) {
            var et: slice<u8> = text_of(p, index_elem(c, o))
            if ((!word_is(et, "u64") && !word_is(et, "i64")) || (both == 1 && k == 0)) {
                unsupported("une comparaison sur un élément que conditions.compared range d'abord")
            }
        } else {
            unsupported("une comparaison d'un côté calculé (conditions.compared : rangé d'abord)")
        }
    }
    if (is_kind(p, lhs, N_IMM) && is_kind(p, rhs, N_IMM)) {
        unsupported("une comparaison de deux constantes")
    }
}

// b = x < y (exprs.Lowerer.check_compare_int) : des variables entières ou des constantes, ou un
// élément de 64 bits ; signée si l'un l'est
fn x_check_compare(c: ptr<C>, e: u64) {
    var p: ptr<P> = c[0].p
    cmp_simple(c, e)
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    var memory: u64 = 0
    if (is_kind(p, lhs, N_INDEX)) {
        memory += 1
    }
    if (is_kind(p, rhs, N_INDEX)) {
        memory += 1
    }
    var sgn: u64 = 0
    for (var k: u64 = 0; k < 2; k += 1) {
        var o: u64 = lhs
        if (k == 1) {
            o = rhs
        }
        if (is_kind(p, o, N_INDEX) && memory == 1) {
            var et: u64 = index_elem(c, o)
            if (int_bits(p, et) != 64) {
                unsupported("une comparaison sur un élément qui n'est pas de 64 bits (exprs : chargé d'abord)")
            }
            if (x_signed(p, et)) {
                sgn = 1
            }
        } else if (is_kind(p, o, N_NAME)) {
            var ot: u64 = c[0].vkind[var_of(c, o)]
            if (int_bits(p, ot) == 0) {
                unsupported("une comparaison qui n'est pas entre entiers (float_setcc : pas encore)")
            }
            if (x_signed(p, ot)) {
                sgn = 1
            }
        } else if (!is_kind(p, o, N_IMM)) {
            unsupported("une comparaison d'autre chose que des variables, des constantes ou un élément")
        }
    }
    if (is_kind(p, lhs, N_IMM) && is_kind(p, rhs, N_IMM)) {
        unsupported("une comparaison de deux constantes")
    }
    c[0].xcmps = sgn
}

// t = (a op b) : cmp puis setcc dans l'octet bas ; t mis à zéro avant quand la comparaison ne le
// lit pas (exprs.Lowerer.setcc)
fn x_setcc(c: ptr<C>, e: u64, t: u64) {
    var p: ptr<P> = c[0].p
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    var op: slice<u8> = text_of(p, get(p, e, 2))
    if (is_kind(p, lhs, N_IMM)) {
        var x: u64 = lhs
        lhs = rhs
        rhs = x
        if (word_is(op, "<")) {
            op = ">"
        } else if (word_is(op, "<=")) {
            op = ">="
        } else if (word_is(op, ">")) {
            op = "<"
        } else if (word_is(op, ">=")) {
            op = "<="
        }
    }
    var mn: slice<u8> = "sete"
    if (word_is(op, "!=")) {
        mn = "setne"
    } else if (c[0].xcmps == 1) {
        if (word_is(op, "<")) {
            mn = "setl"
        } else if (word_is(op, "<=")) {
            mn = "setle"
        } else if (word_is(op, ">")) {
            mn = "setg"
        } else if (word_is(op, ">=")) {
            mn = "setge"
        }
    } else {
        if (word_is(op, "<")) {
            mn = "setb"
        } else if (word_is(op, "<=")) {
            mn = "setbe"
        } else if (word_is(op, ">")) {
            mn = "seta"
        } else if (word_is(op, ">=")) {
            mn = "setae"
        }
    }
    var lmem: u64 = 0
    if (is_kind(p, lhs, I_MEM) || is_kind(p, lhs, I_SLOT)) {
        lmem = 1
    }
    var rmem: u64 = 0
    if (is_kind(p, rhs, I_MEM) || is_kind(p, rhs, I_SLOT)) {
        rmem = 1
    }
    if (lmem == 1 && rmem == 1) {                        // deux variables en mémoire : l'une chargée dans t
        if ((regs_read(c, rhs) & (1 << t)) != 0) {
            unsupported("une comparaison de deux opérandes en mémoire qui lit son résultat")
        }
        raw2(c, "mov", reg_op(p, t, 64), operand(c, lhs))
        raw2(c, "cmp", reg_op(p, t, 64), operand(c, rhs))
        raw1(c, mn, reg_op(p, t, 8))
        raw2(c, "movzx", reg_op(p, t, 32), reg_op(p, t, 8))
        return
    }
    var a: u64 = operand(c, lhs)
    var b: u64 = operand(c, rhs)
    if (get(p, a, 0) == O_MEM && get(p, b, 0) == O_IMM) {   // cmp qword ptr [...], 0 : la taille n'est pas dite
        set(p, a, 4, 1)
    }
    var zero_first: u64 = 0
    if ((regs_read(c, e) & (1 << t)) == 0) {
        zero_first = 1
    }
    if (zero_first == 1) {
        raw2(c, "xor", reg_op(p, t, 32), reg_op(p, t, 32))
    }
    raw2(c, "cmp", a, b)
    raw1(c, mn, reg_op(p, t, 8))
    if (zero_first == 0) {
        raw2(c, "movzx", reg_op(p, t, 32), reg_op(p, t, 8))
    }
}

// e dans t, étendue à 64 bits comme son type le veut (exprs.Lowerer.gen_typed)
fn gen_typed(c: ptr<C>, e: u64, t: u64) {
    if (c[0].short == 1) {
        return
    }
    var p: ptr<P> = c[0].p
    var ty: u64 = c[0].xty
    if (int_bits(p, ty) == 64) {
        gen_int(c, e, t)
        return
    }
    if (is_kind(p, e, N_IMM) && get(p, e, 2) != 0) {
        var bits: u64 = 32
        if (get(p, e, 3) != 0) {
            bits = 64
        }
        raw2(c, "mov", reg_op(p, t, bits), imm_op(p, get(p, e, 2), get(p, e, 3)))
        return
    }
    if (x_canonical(c, e, ty)) {
        gen_int(c, e, t)
        return
    }
    c[0].w32 = 1
    gen_int(c, e, t)
    c[0].w32 = 0
    x_normalize(c, ty, t, 0)
}

// t = kt(arg) : un entier rétréci ou élargi (exprs.Lowerer.convert_int)
fn convert_int(c: ptr<C>, kt: u64, arg: u64, t: u64) {
    var p: ptr<P> = c[0].p
    if (int_bits(p, kt) == 0) {
        unsupported("une conversion hors des entiers")
    }
    var outer: u64 = c[0].xty
    var w: u64 = c[0].w32
    var at: u64 = c[0].cvt_at
    if (at == 0) {
        at = x_source(c, arg)
    }
    c[0].xty = at
    c[0].w32 = 0
    gen_typed(c, arg, t)
    if (!widens(p, at, kt)) {
        x_normalize(c, kt, t, 1)
    }
    c[0].xty = outer
    c[0].w32 = w
}

// e, une conversion qui élargit une variable remplacée par la variable (exprs.Lowerer.indexed) ;
// une conversion gardée retient le type de ce qu'elle convertit (son champ 3)
fn x_indexed(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_BINOP) {
        var l: u64 = x_indexed(c, get(p, e, 4))
        var r: u64 = x_indexed(c, get(p, e, 5))
        return node(p, N_BINOP, get(p, e, 1), get(p, e, 2), get(p, e, 3), l, r, get(p, e, 6))
    }
    if (kd == N_CONVERT && kt_starts(p, get(p, e, 2), "ptr<")) {
        return x_indexed(c, get(p, e, 4))      // la même valeur vue comme un autre pointeur : aucune instruction
    }
    if (kd == N_CONVERT) {
        var arg: u64 = get(p, e, 4)
        var at: u64 = get(p, e, 3)
        if (at == 0) {
            at = x_source(c, arg)
        }
        if (is_kind(p, arg, N_NAME) && int_bits(p, get(p, e, 2)) != 0 && widens(p, at, get(p, e, 2))) {
            return arg                         // déjà une valeur du type plus large : aucune instruction
        }
        var inner: u64 = unspill(c, x_indexed(c, arg))
        return node(p, N_CONVERT, get(p, e, 1), get(p, e, 2), at, inner, 0, 0)
    }
    if (kd == N_INDEX) {
        return index_mem(c, e)
    }
    return e
}

// T de base[i] (base : ptr<T>, T un entier), ou du champ de base[i].f (base : ptr<S>), le pas
// d'un élément et le déplacement du champ (exprs.element, aarch64.place_of)
fn index_place(c: ptr<C>, e: u64, stride: ptr<u64>, off: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    if (is_view(p, e)) {                       // T@&G[octets] : l'indice est déjà en octets
        var fv: slice<u8> = text_of(p, get(p, e, 3))
        off[0] = 0
        stride[0] = 1
        return word_ref(p, fv[1..fv.len])
    }
    var ba: u64 = arr_index(c, get(p, e, 2))
    if (ba != NONE && get(p, e, 3) == NONE && (int_bits(p, c[0].lelem[ba]) != 0 || c[0].whole == 1)) {
        off[0] = 0                             // un tableau local : son élément (@copy : la struct entière)
        stride[0] = c[0].lesz[ba]
        return c[0].lelem[ba]
    }
    if (ba != NONE && get(p, e, 3) != NONE) {  // s[0].a d'un tableau local de structs
        var lst: u64 = struct_named(p, c[0].lelem[ba])
        if (lst == NONE) {
            unsupported("un champ d'autre chose qu'une struct")
        }
        var lf: u64 = field_of(p, lst, get(p, e, 3), off)
        if (lf == NONE || int_bits(p, lf) == 0) {
            unsupported("un champ inconnu ou dans une struct intérieure")
        }
        stride[0] = c[0].lesz[ba]
        return lf
    }
    if (ba != NONE) {
        unsupported("un élément entier d'un tableau local de structs")
    }
    var bv: u64 = vindex(c, get(p, e, 2))
    if (bv == NONE) {
        unsupported("un accès p[i] hors d'une variable ptr<entier>")
    }
    var bk: u64 = alias_kind(c, get(p, e, 2))  // aarch64 : un alias lit avec son type à lui, pas celui de sa racine
    if (bk == NONE) {
        bk = c[0].vkind[bv]
    }
    var elem: u64 = ptr_elem(p, bk)
    off[0] = 0
    stride[0] = 0
    if (get(p, e, 3) != NONE) {
        var st: u64 = struct_named(p, elem)
        if (st == NONE) {
            unsupported("un champ d'autre chose qu'une struct")
        }
        elem = field_of(p, st, get(p, e, 3), off)
        if (elem == NONE) {
            unsupported("un champ inconnu ou dans une struct intérieure")
        }
        stride[0] = struct_size(p, st)
    } else if (c[0].whole == 1 && struct_named(p, elem) != NONE) {
        stride[0] = struct_size(p, struct_named(p, elem))
        return elem                            // @copy : la struct entière, son adresse seule
    } else if (elem != NONE) {
        stride[0] = int_bits(p, elem) >> 3
    }
    if (elem == NONE || int_bits(p, elem) == 0) {
        unsupported("un accès p[i] hors d'une variable ptr<entier>")
    }
    return elem
}

fn index_elem(c: ptr<C>, e: u64) -> u64 {
    var stride: u64 = 0
    var off: u64 = 0
    return index_place(c, e, &stride, &off)
}

// `a[i + 8]` avec a: ptr<u32> -> `dword [a + i*4 + 32]` (exprs.Lowerer.index_mem)
fn index_mem(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var stride: u64 = 0
    var off: u64 = 0
    var elem: u64 = index_place(c, e, &stride, &off)
    var names: [u64; 8]
    var coefs: [u64; 8]
    var nn: u64 = 0
    var k: u64 = 0
    if (!affine_of(p, get(p, e, 4), &names[0], &coefs[0], &nn, &k, 1)) {
        unsupported("un indice qui n'est pas affine")
    }
    var narrow0: u64 = NONE
    if (int_bits(p, elem) < 64 && c[0].whole == 0) {
        narrow0 = elem
    }
    if (is_gview(p, e)) {                      // [rip + G + octets] : le symbole dans c (sans indice)
        var gt: slice<u8> = text_of(p, get(p, e, 2))
        for (var j: u64 = 0; j < nn; j += 1) {
            if (coefs[j] != 0) {
                unsupported("views.globals_at : un indice variable")
            }
        }
        return narrow_note(c, e, node(p, I_MEM, 0, G_RIP, NONE, word_ref(p, gt[1..gt.len]), k, narrow0))
    }
    var vs: [u64; 8]
    var cs: [u64; 8]
    var m: u64 = 0
    for (var j: u64 = 0; j < nn; j += 1) {
        if (coefs[j] != 0) {
            var v: u64 = vindex(c, names[j])
            if (v == NONE) {
unsupported("un nom qui n'est pas une variable de la fonction")
            }
            vs[m] = v
            cs[m] = coefs[j]
            m += 1
        }
    }
    var base: u64 = NONE
    var la: u64 = arr_index(c, get(p, e, 2))
    if (la != NONE) {                          // un tableau local : [rsp + lat + ...]
        base = TEMPREG | R_SP
        off = off + c[0].lat[la]
    } else {
        base = in_register(c, vindex(c, get(p, e, 2)))
    }
    var idx: u64 = NONE
    var scale: u64 = 1
    if (m > 1) {
        summed_index(c, &vs[0], &cs[0], m, stride, &idx, &scale)
    } else if (m == 1) {
        var sc: u64 = cs[0] * stride
        if (sc == 1 || sc == 2 || sc == 4 || sc == 8) {
            idx = in_register(c, vs[0])
            scale = sc
        } else {
            scaled_index(c, vs[0], sc, &idx, &scale)
        }
    }
    var narrow: u64 = NONE
    if (int_bits(p, elem) < 64 && c[0].whole == 0) {
        narrow = elem
    }
    return narrow_note(c, e, node(p, I_MEM, 0, base, idx, scale, k * stride + off, narrow))
}

// exprs.Lowerer.narrow, un dict clé s.Mem rempli par indexed sur toute l'expression avant d'en
// écrire une instruction : u32@p[0] et p[0] (p: ptr<i32>) sont la même clé (dword [p]), le dernier
// accès écrit donne son type aux deux ; m garde le type de ce dernier (narrow_pre l'a noté)
fn narrow_note(c: ptr<C>, e: u64, m: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (get(p, m, 6) == NONE) {
        return m
    }
    var j: u64 = c[0].nmem
    while (j > 0) {
        j -= 1
        var o: u64 = c[0].mems[j]
        if (o == e) {
            return m                           // e lui-même, le dernier de sa clé
        }
        if (same_place(c, o, e)) {
            set(p, m, 6, index_elem(c, o))
            return m
        }
    }
    return m
}

// exprs.Lowerer.indexed : les accès p[i] de e, dans son ordre (gauche, droite)
fn narrow_pre(c: ptr<C>, e: u64) {
    var p: ptr<P> = c[0].p
    if (e == NIL || e == NONE) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_BINOP) {
        narrow_pre(c, get(p, e, 4))
        narrow_pre(c, get(p, e, 5))
    } else if (kd == N_CONVERT) {
        narrow_pre(c, get(p, e, 4))
    } else if (kd == N_INDEX && c[0].nmem < 32) {
        c[0].mems[c[0].nmem] = e
        c[0].nmem += 1
    }
}

// deux accès a[i] au même s.Mem : même base, même indice affine, même déplacement, même taille
fn same_place(c: ptr<C>, a: u64, b: u64) -> bool {
    var p: ptr<P> = c[0].p
    if (!same_text(p, get(p, a, 2), get(p, b, 2))) {
        return 0
    }
    var sa: u64 = 0
    var oa: u64 = 0
    var ea: u64 = index_place(c, a, &sa, &oa)
    var sb: u64 = 0
    var ob: u64 = 0
    var eb: u64 = index_place(c, b, &sb, &ob)
    if (int_bits(p, ea) != int_bits(p, eb)) {
        return 0
    }
    var na: [u64; 8]
    var ca: [u64; 8]
    var nna: u64 = 0
    var ka: u64 = 0
    var nb: [u64; 8]
    var cb: [u64; 8]
    var nnb: u64 = 0
    var kb: u64 = 0
    if (!affine_of(p, get(p, a, 4), &na[0], &ca[0], &nna, &ka, 1)) {
        return 0
    }
    if (!affine_of(p, get(p, b, 4), &nb[0], &cb[0], &nnb, &kb, 1)) {
        return 0
    }
    if (ka * sa + oa != kb * sb + ob) {
        return 0
    }
    for (var j: u64 = 0; j < nna; j += 1) {     // chaque nom de a : le même coefficient fois le pas dans b
        if (ca[j] != 0 && !coef_in(p, na[j], ca[j] * sa, &nb[0], &cb[0], nnb, sb)) {
            return 0
        }
    }
    for (var j: u64 = 0; j < nnb; j += 1) {
        if (cb[j] != 0 && !coef_in(p, nb[j], cb[j] * sb, &na[0], &ca[0], nna, sa)) {
            return 0
        }
    }
    return 1
}

fn coef_in(p: ptr<P>, name: u64, scaled: u64, ns: ptr<u64>, cs: ptr<u64>, n: u64, stride: u64) -> bool {
    var total: u64 = 0
    for (var j: u64 = 0; j < n; j += 1) {
        if (same_text(p, ns[j], name)) {
            total += cs[j] * stride
        }
    }
    return total == scaled
}

// la clé d'un terme déjà calculé dans l'instruction (scaled), NONE sinon
fn scaled_find(c: ptr<C>, key: u64, sc: u64, idx: ptr<u64>, scale: ptr<u64>) -> bool {
    var p: ptr<P> = c[0].p
    for (var j: u64 = 0; j < c[0].nsc; j += 1) {
        if (c[0].scs[j] == sc && same_text(p, c[0].sck[j], key)) {
            idx[0] = c[0].scr[j]
            scale[0] = c[0].sct[j]
            return 1
        }
    }
    return 0
}

fn scaled_keep(c: ptr<C>, key: u64, sc: u64, idx: u64, scale: u64) {
    if (c[0].nsc == 16) {
        return
    }
    c[0].sck[c[0].nsc] = key
    c[0].scs[c[0].nsc] = sc
    c[0].scr[c[0].nsc] = idx
    c[0].sct[c[0].nsc] = scale
    c[0].nsc += 1
}

// un argument va dans ce registre : une base ou un indice qui y était se rechargera (overwritten)
fn overwritten(c: ptr<C>, r: u64) {
    if ((c[0].itemps & (1 << r)) == 0) {
        return
    }
    c[0].itemps = c[0].itemps & ((1 << r) ^ 0xFFFFFFFFFFFFFFFF)
    release(c, r)
    var kept: u64 = 0
    for (var j: u64 = 0; j < c[0].nsc; j += 1) {
        if (c[0].scr[j] != (TEMPREG | r)) {
            c[0].sck[kept] = c[0].sck[j]
            c[0].scs[kept] = c[0].scs[j]
            c[0].scr[kept] = c[0].scr[j]
            c[0].sct[kept] = c[0].sct[j]
            kept += 1
        }
    }
    c[0].nsc = kept
}

// un temporaire d'adresse, libéré à la fin de l'instruction (index_temp)
fn index_temp(c: ptr<C>) -> u64 {
    var r: u64 = temp(c)
    if (c[0].short == 0) {                     // à court : rax prêté pour la forme, pas à rendre
        c[0].itemps = c[0].itemps | (1 << r)
    }
    return r
}

fn release_index_temps(c: ptr<C>) {
    var short: u64 = c[0].short             // rendus même après un échec (finally de Python)
    c[0].short = 0
    for (var r: u64 = 0; r < NREG; r += 1) {
        if ((c[0].itemps & (1 << r)) != 0) {
            release(c, r)
        }
    }
    c[0].short = short
    c[0].itemps = 0
    c[0].nsc = 0
    c[0].nmem = 0
}

// le registre d'une variable d'adresse : en mémoire, chargée d'abord dans un temporaire (in_register)
fn in_register(c: ptr<C>, v: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (c[0].slot[v] == NONE) {
        return v
    }
    var idx: u64 = NONE
    var sc: u64 = 0
    if (scaled_find(c, c[0].vname[v], 0, &idx, &sc)) {
        return idx
    }
    var r: u64 = index_temp(c)
    raw2(c, "mov", reg_op(p, r, 64), slot_op(c, v))
    scaled_keep(c, c[0].vname[v], 0, TEMPREG | r, 1)
    return TEMPREG | r
}

// la taille d'accès d'un élément : 0 (rien, 64 bits), 3 dword, 4 word, 5 byte
fn size_code(p: ptr<P>, elem: u64) -> u64 {
    if (elem == NONE) {
        return 0
    }
    var b: u64 = int_bits(p, elem)
    if (b == 32) {
        return 3
    }
    if (b == 16) {
        return 4
    }
    if (b == 8) {
        return 5
    }
    return 0
}

fn mem_op(p: ptr<P>, base: u64, idx: u64, scale: u64, disp: u64, size: u64) -> u64 {
    return node(p, O_MEM, 0, base, disp, size, idx, scale)
}

fn term_reg(c: ptr<C>, x: u64) -> u64 {
    if ((x & TEMPREG) != 0) {
        return x & 0xFFFF
    }
    return c[0].vreg[x]
}

// i * scale quand scale n'est pas 1, 2, 4 ou 8 : un lea (k * 1, 2, 4, 8), sinon mov + imul (scaled_index)
fn scaled_index(c: ptr<C>, v: u64, sc: u64, idx: ptr<u64>, scale: ptr<u64>) {
    var p: ptr<P> = c[0].p
    if (scaled_find(c, c[0].vname[v], sc, idx, scale)) {
        return
    }
    var r: u64 = index_temp(c)
    if (c[0].short == 1) {
        return
    }
    var src: u64 = c[0].vreg[v]
    if (c[0].slot[v] != NONE) {
        raw2(c, "mov", reg_op(p, r, 64), slot_op(c, v))
        src = r
    }
    var ks: [u64; 6]
    ks[0] = 2
    ks[1] = 4
    ks[2] = 8
    ks[3] = 3
    ks[4] = 5
    ks[5] = 9
    var done: u64 = 0
    for (var j: u64 = 0; j < 6 && done == 0; j += 1) {
        var kk: u64 = ks[j]
        var rest: u64 = sc / kk
        if (sc % kk == 0 && (rest == 1 || rest == 2 || rest == 4 || rest == 8)) {
            var mem: u64 = mem_op(p, src, src, kk - 1, 0, 0)
            if (kk == 2) {
                mem = mem_op(p, src, src, 1, 0, 0)
            } else if (kk == 4 || kk == 8) {
                mem = mem_op(p, NONE, src, kk, 0, 0)
            }
            raw2(c, "lea", reg_op(p, r, 64), mem)
            idx[0] = TEMPREG | r
            scale[0] = rest
            done = 1
        }
    }
    if (done == 0) {
        raw2(c, "mov", reg_op(p, r, 64), reg_op(p, src, 64))
        raw2(c, "imul", reg_op(p, r, 64), imm_op(p, sc, 0))
        idx[0] = TEMPREG | r
        scale[0] = 1
    }
    scaled_keep(c, c[0].vname[v], sc, idx[0], scale[0])
}

fn gcd(a: u64, b: u64) -> u64 {
    var x: u64 = a
    var y: u64 = b
    if ((x >> 63) == 1) {
        x = 0 - x
    }
    if ((y >> 63) == 1) {
        y = 0 - y
    }
    while (y != 0) {
        var t2: u64 = x % y
        x = y
        y = t2
    }
    return x
}

// le texte "c*n + c*n" d'une somme d'indices (la clé de summed_index)
fn sum_key(c: ptr<C>, vs: ptr<u64>, cs: ptr<u64>, m: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var mk: u64 = mark(p)
    for (var j: u64 = 0; j < m; j += 1) {
        if (j > 0) {
            put_str(p, " + ")
        }
        put_signed(p, cs[j], cs[j] >> 63)
        put_byte(p, '*')
        put_ref(p, c[0].vname[vs[j]])
    }
    return since(p, mk)
}

// i + j, i - j, i + 2*j : la somme calculée à part, lea t, [i + j] puis [a + t*4] (summed_index)
fn summed_index(c: ptr<C>, vs: ptr<u64>, cs: ptr<u64>, m: u64, stride: u64, idx: ptr<u64>, scale: ptr<u64>) {
    var p: ptr<P> = c[0].p
    var key: u64 = sum_key(c, vs, cs, m)
    if (scaled_find(c, key, stride, idx, scale)) {
        return
    }
    var unit: u64 = 0
    for (var j: u64 = 0; j < m; j += 1) {
        unit = gcd(unit, cs[j])
    }
    var pv: [u64; 8]                           // ceux de coefficient unit d'abord, dans l'ordre
    var pc: [u64; 8]
    var n2: u64 = 0
    for (var j: u64 = 0; j < m; j += 1) {
        if (cs[j] / unit == 1) {
            pv[n2] = vs[j]
            pc[n2] = 1
            n2 += 1
        }
    }
    for (var j: u64 = 0; j < m; j += 1) {
        if (cs[j] / unit != 1) {
            pv[n2] = vs[j]
            if ((cs[j] >> 63) == 1) {
                pc[n2] = 0 - ((0 - cs[j]) / unit)
            } else {
                pc[n2] = cs[j] / unit
            }
            n2 += 1
        }
    }
    var tr: u64 = index_temp(c)
    if (c[0].short == 1) {
        return
    }
    var t64: u64 = reg_op(p, tr, 64)
    var from: u64 = 2
    var r0: bool = c[0].slot[pv[0]] == NONE
    var r1: bool = c[0].slot[pv[1]] == NONE
    if (pc[0] == 1 && (pc[1] == 1 || pc[1] == 2 || pc[1] == 4 || pc[1] == 8) && r0 && r1) {
        raw2(c, "lea", t64, mem_op(p, c[0].vreg[pv[0]], c[0].vreg[pv[1]], pc[1], 0, 0))
    } else {
        raw2(c, "mov", t64, operand(c, unspill(c, node(p, N_NAME, 0, c[0].vname[pv[0]], 0, 0, 0, 0))))
        if (pc[0] != 1) {
            raw2(c, "imul", reg_op(p, tr, 64), imm_op(p, pc[0], pc[0] >> 63))
        }
        from = 1
    }
    for (var j: u64 = from; j < n2; j += 1) {
        var cj: u64 = pc[j]
        var src: u64 = operand(c, unspill(c, node(p, N_NAME, 0, c[0].vname[pv[j]], 0, 0, 0, 0)))
        if (cj == 1) {
            raw2(c, "add", reg_op(p, tr, 64), src)
        } else if (cj == 0xFFFFFFFFFFFFFFFF) {
            raw2(c, "sub", reg_op(p, tr, 64), src)
        } else if ((cj == 2 || cj == 4 || cj == 8) && c[0].slot[pv[j]] == NONE) {
            raw2(c, "lea", reg_op(p, tr, 64), mem_op(p, tr, c[0].vreg[pv[j]], cj, 0, 0))
        } else {
            var u: u64 = index_temp(c)
            raw2(c, "mov", reg_op(p, u, 64), src)
            raw2(c, "imul", reg_op(p, u, 64), imm_op(p, cj, cj >> 63))
            raw2(c, "add", reg_op(p, tr, 64), reg_op(p, u, 64))
        }
    }
    var sc: u64 = unit * stride
    if (sc != 1 && sc != 2 && sc != 4 && sc != 8) {
        raw2(c, "imul", reg_op(p, tr, 64), imm_op(p, sc, 0))
        sc = 1
    }
    idx[0] = TEMPREG | tr
    scale[0] = sc
    scaled_keep(c, key, stride, idx[0], sc)
}

// rien de plus large que le type calculé n'est lu sans conversion (exprs.Lowerer.check, en partie)
fn x_check(c: ptr<C>, e: u64, ty: u64) {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = var_of(c, e)
        if (int_bits(p, c[0].vkind[v]) > int_bits(p, ty)) {
            unsupported("une valeur plus large que sa destination, sans conversion")
        }
    } else if (kd == N_CONVERT) {
        if (int_bits(p, get(p, e, 2)) > int_bits(p, ty)) {
            unsupported("une valeur plus large que sa destination, sans conversion")
        }
    } else if (kd == N_BINOP && is_cmp(p, e)) {
        x_check_compare(c, e)
    } else if (kd == N_BINOP) {
        x_check(c, get(p, e, 4), ty)
        x_check(c, get(p, e, 5), ty)
    } else if (kd == N_INDEX) {                // check_index : l'élément, pas plus large
        if (int_bits(p, index_elem(c, e)) > int_bits(p, ty)) {
            unsupported("une valeur plus large que sa destination, sans conversion")
        }
    }
}

fn gen_int(c: ptr<C>, e: u64, t: u64) {
    if (c[0].short == 1) {                 // abandonnée : rien de plus
        return
    }
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_BINOP && is_cmp(p, e)) {
        x_setcc(c, e, t)
        return
    }
    if (kd == N_BINOP) {
        int_binop(c, e, t)
        return
    }
    if (kd == N_IMM && get(p, e, 2) == 0) {
        emit2(c, "xor", reg_op(p, t, 32), reg_op(p, t, 32))  // l'idiome du zéro
        return
    }
    if (kd == N_NAME && reg_of(c, e) == t) {
        return
    }
    if (kd == I_MEM && get(p, e, 6) != NONE) {  // un élément étroit : étendu au chargement (ext_load)
        var eb: u64 = int_bits(p, get(p, e, 6))
        if (eb == 32 && x_signed(p, get(p, e, 6))) {
            raw2(c, "movsxd", reg_op(p, t, 64), operand(c, e))
        } else if (eb == 32) {
            raw2(c, "mov", reg_op(p, t, 32), operand(c, e))
        } else if (x_signed(p, get(p, e, 6))) {
            raw2(c, "movsx", reg_op(p, t, 64), operand(c, e))
        } else {
            raw2(c, "movzx", reg_op(p, t, 32), operand(c, e))
        }
        return
    }
    if (kd == N_NAME || kd == N_IMM || kd == I_SLOT || kd == I_MEM) {
        emit2(c, "mov", reg_op(p, t, 64), operand(c, e))
        return
    }
    if (kd == N_CONVERT) {
        c[0].cvt_at = get(p, e, 3)
        convert_int(c, get(p, e, 2), get(p, e, 4), t)
        return
    }
    if (kd == N_ADDROF) {                      // lea t, [rip + nom]
        emit2(c, "lea", reg_op(p, t, 64), node(p, O_MEM, 0, G_RIP, get(p, e, 2), 0, NONE, 0))
        return
    }
    if (kd == N_REF && get(p, get(p, e, 4), 0) == N_INDEX) {  // &p[i], &u64@&G[k] : le lea de l'accès (gen_ref)
        var mo: u64 = operand(c, index_mem(c, get(p, e, 4)))
        set(p, mo, 4, 0)                       // une adresse : sans taille
        emit2(c, "lea", reg_op(p, t, 64), mo)
        return
    }
    if (kd == N_REF && get(p, get(p, e, 4), 0) == N_NAME && arr_index(c, get(p, get(p, e, 4), 2)) != NONE) {
        var ta: u64 = arr_index(c, get(p, get(p, e, 4), 2))   // &t d'un tableau local : lea [rsp + lat]
        emit2(c, "lea", reg_op(p, t, 64), mem_op(p, R_SP, NONE, 1, c[0].lat[ta], 0))
        return
    }
    if (kd == N_REF && get(p, get(p, e, 4), 0) == N_NAME) {   // &x : le lea de sa case (gen_ref)
        var xv: u64 = vindex(c, get(p, get(p, e, 4), 2))
        if (xv == NONE || c[0].slot[xv] == NONE || c[0].vglob[xv] != NONE) {
            unsupported("&x d'une variable sans case")
        }
        var nm: u64 = mark(p)
        put_str(p, "'")
        put_ref(p, c[0].vname[xv])
        put_str(p, "' vit en mémoire : son adresse est prise, chaque lecture est un chargement")
        var note: u64 = since(p, nm)
        if (!text_has(p, c[0].origin, note)) {
            var om: u64 = mark(p)
            put_ref(p, c[0].origin)
            put_str(p, "  [")
            put_ref(p, note)
            put_byte(p, ']')
            c[0].origin = since(p, om)
        }
        emit2(c, "lea", reg_op(p, t, 64), mem_op(p, 4, NONE, 1, c[0].slot[xv], 0))
        return
    }
    unsupported("une expression hors du premier jalon")
}

fn int_apply(c: ptr<C>, op: u64, t: u64, rhs: u64) {
    if (c[0].short == 1) {                 // abandonnée : rien de plus
        return
    }
    var p: ptr<P> = c[0].p
    var o: slice<u8> = text_of(p, op)
    var mnemonic: slice<u8> = "add"
    if (word_is(o, "-")) {
        mnemonic = "sub"
    } else if (word_is(o, "*")) {
        mnemonic = "imul"
    } else if (word_is(o, "&")) {
        mnemonic = "and"
    } else if (word_is(o, "|")) {
        mnemonic = "or"
    } else if (word_is(o, "^")) {
        mnemonic = "xor"
    } else if (word_is(o, "<<")) {
        mnemonic = "shl"
    } else if (!word_is(o, "+")) {
        unsupported("un opérateur hors du premier jalon (/, %, comparaison...)")
    }
    if (int_simple(c, rhs)) {
        emit2(c, mnemonic, reg_op(p, t, 64), operand(c, rhs))
        return
    }
    var tmp: u64 = temp(c)
    gen_int(c, rhs, tmp)
    emit2(c, mnemonic, reg_op(p, t, 64), reg_op(p, tmp, 64))
    release(c, tmp)
}

// x & m, (x >> k) & m, m = 2^n - 1 : le champ sans copier x (exprs.Lowerer.bitfield)
fn bitfield(c: ptr<C>, e: u64, t: u64) -> bool {
    var p: ptr<P> = c[0].p
    var rhs: u64 = get(p, e, 5)
    if (!op_is(p, e, "&") || !is_kind(p, rhs, N_IMM) || get(p, rhs, 3) != 0) {
        return 0
    }
    var m: u64 = get(p, rhs, 2)
    var n: u64 = 0
    while (n < 64 && (m >> n) != 0) {
        n += 1
    }
    if (m == 0 || n > 32 || m != (1 << n) - 1) {
        return 0
    }
    var src: u64 = get(p, e, 4)
    var k: u64 = 0
    if (is_kind(p, src, N_BINOP) && op_is(p, src, ">>") && is_kind(p, get(p, src, 5), N_IMM)) {
        var by: u64 = get(p, src, 5)
        k = get(p, by, 2)
        if (get(p, by, 3) != 0 || k == 0 || k >= 64 || k + n > 64) {
            return 0
        }
        src = get(p, src, 4)
    }
    if (!is_kind(p, src, N_NAME) || x_signed(p, c[0].xty) || x_signed(p, c[0].vkind[var_of(c, src)])) {
        return 0
    }
    var width: u64 = 0
    if (n == 8 || n == 16 || n == 32) {
        width = n
    }
    if (k == 0 && width == 0) {
        return 0
    }
    var sc: u64 = reg_of(c, src)
    if (k == 0) {
        if (width == 32) {
            emit2(c, "mov", reg_op(p, t, 32), reg_op(p, sc, 32))
        } else {
            emit2(c, "movzx", reg_op(p, t, 32), reg_op(p, sc, width))
        }
        return 1
    }
    if (k == 8 && n == 8 && sc <= 3 && t <= 7) {   // ah..dh : sans préfixe REX
        emit2(c, "movzx", reg_op(p, t, 32), reg_op(p, sc, 9))
        return 1
    }
    emit3(c, "rorx", reg_op(p, t, 64), reg_op(p, sc, 64), imm_op(p, k, 0))
    if (width == 32) {
        emit2(c, "mov", reg_op(p, t, 32), reg_op(p, t, 32))
    } else if (width != 0) {
        emit2(c, "movzx", reg_op(p, t, 32), reg_op(p, t, width))
    } else {
        emit2(c, "and", reg_op(p, t, 64), imm_op(p, m, 0))
    }
    return 1
}

fn shift_by_imm(p: ptr<P>, e: u64, w: slice<u8>) -> bool {
    return is_kind(p, e, N_BINOP) && op_is(p, e, w) && is_kind(p, get(p, e, 4), N_NAME) && is_kind(p, get(p, e, 5), N_IMM)
}

fn imm_is(p: ptr<P>, e: u64, v: u64) -> bool {
    return is_kind(p, e, N_IMM) && get(p, e, 3) == 0 && get(p, e, 2) == v
}

// c & 63 : c, sinon NIL
fn masked63(p: ptr<P>, e: u64) -> u64 {
    if (is_kind(p, e, N_BINOP) && op_is(p, e, "&") && imm_is(p, get(p, e, 5), 63)) {
        return get(p, e, 4)
    }
    return NIL
}

fn turning_way(p: ptr<P>, main: u64, other: u64) -> bool {
    if (!is_kind(p, main, N_BINOP) || !is_kind(p, other, N_BINOP)) {
        return 0
    }
    var mo: slice<u8> = text_of(p, get(p, main, 2))
    var oo: slice<u8> = text_of(p, get(p, other, 2))
    var shifts: u64 = 0
    if ((word_is(mo, "<<") && word_is(oo, ">>")) || (word_is(mo, ">>") && word_is(oo, "<<"))) {
        shifts = 1
    }
    var a: u64 = get(p, main, 4)
    var b: u64 = get(p, other, 4)
    if (shifts == 0 || !is_kind(p, a, N_NAME) || !is_kind(p, b, N_NAME)) {
        return 0
    }
    if (!same_text(p, get(p, a, 2), get(p, b, 2))) {
        return 0
    }
    var k: u64 = masked63(p, get(p, main, 5))
    var left: u64 = masked63(p, get(p, other, 5))
    if (k == NIL || left == NIL || !is_kind(p, left, N_BINOP) || !op_is(p, left, "-") || !imm_is(p, get(p, left, 4), 64)) {
        return 0
    }
    var inner: u64 = masked63(p, get(p, left, 5))
    if (inner == NIL) {
        inner = get(p, left, 5)
    }
    return is_kind(p, k, N_NAME) && is_kind(p, inner, N_NAME) && same_text(p, get(p, k, 2), get(p, inner, 2))
}

// (x << (k & 63)) | (x >> ((64 - k) & 63)), dans un sens ou l'autre (exprs.turning)
fn turning(p: ptr<P>, e: u64) -> bool {
    if (!is_kind(p, e, N_BINOP) || !op_is(p, e, "|")) {
        return 0
    }
    return turning_way(p, get(p, e, 4), get(p, e, 5)) || turning_way(p, get(p, e, 5), get(p, e, 4))
}

// une rotation par une variable : rol t, cl (Lowerer.turn) ; 0 quand rcx tient autre chose
fn x_turn(c: ptr<C>, e: u64, t: u64) -> bool {
    var p: ptr<P> = c[0].p
    var ty: u64 = c[0].xty
    var width: u64 = int_bits(p, ty)
    if (x_signed(p, ty) || (width != 32 && width != 64) || !op_is(p, e, "|")) {
        return 0
    }
    var k: u64 = NIL
    var main: u64 = a_turning(p, get(p, e, 4), get(p, e, 5), width, &k)
    if (main == NIL) {
        return 0
    }
    var x: u64 = get(p, main, 4)
    var xv: u64 = var_of(c, x)
    var kv: u64 = var_of(c, k)
    if (!same_text(p, c[0].vkind[xv], ty) || int_bits(p, c[0].vkind[kv]) == 0) {
        return 0
    }
    if (c[0].vreg[xv] == NONE || c[0].vreg[kv] == NONE || c[0].slot[xv] != NONE || c[0].slot[kv] != NONE) {
        return 0
    }
    var way: slice<u8> = text_of(p, get(p, main, 2))
    var right: bool = word_is(way, ">>")
    var src: u64 = c[0].vreg[xv]
    var kc: u64 = c[0].vreg[kv]
    var taken: u64 = 0
    if (t != R_CX && kc != R_CX) {
        if (!take(c, R_CX)) {
            return 0
        }
        taken = 1
    }
    var to: u64 = t
    if (t == R_CX) {                           // le compte est là : tourné ailleurs
        to = temp(c)
        if (c[0].short == 1) {
            return 1
        }
    }
    if (to == kc) {                            // k = rotl(x, k) : le compte lu d'abord
        raw2(c, "mov", reg_op(p, R_CX, 32), reg_op(p, kc, 32))
    }
    if (to != src) {
        raw2(c, "mov", reg_op(p, to, width), reg_op(p, src, width))
    }
    if (kc != R_CX && kc != to) {
        raw2(c, "mov", reg_op(p, R_CX, 32), reg_op(p, kc, 32))
    }
    if (right) {
        raw2(c, "ror", reg_op(p, to, width), reg_op(p, R_CX, 8))
    } else {
        raw2(c, "rol", reg_op(p, to, width), reg_op(p, R_CX, 8))
    }
    if (taken == 1) {
        release(c, R_CX)
    }
    if (to != t) {
        raw2(c, "mov", reg_op(p, t, width), reg_op(p, to, width))
        release(c, to)
    }
    return 1
}

fn int_binop(c: ptr<C>, e: u64, t: u64) {
    if (c[0].short == 1) {                 // abandonnée : rien de plus
        return
    }
    var p: ptr<P> = c[0].p
    var op: slice<u8> = text_of(p, get(p, e, 2))
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    var ty: u64 = c[0].xty
    var width: u64 = int_bits(p, ty)
    var sgn: bool = x_signed(p, ty)
    if (x_turn(c, e, t)) {
        return
    }
    var tbit: u64 = 1 << t
    if ((regs_read(c, rhs) & tbit) != 0) {
        if (commutative(op) && (regs_read(c, lhs) & tbit) == 0) {
            var x: u64 = lhs
            lhs = rhs
            rhs = x
        } else if (is_kind(p, lhs, N_NAME) && reg_of(c, lhs) == t && precedence(op) >= 1 && !word_is(op, "<<") && !word_is(op, ">>") && !word_is(op, "*")) {
            int_apply(c, get(p, e, 2), t, rhs)   // x = x op (... x ...) : la droite à part, puis op sur x
            return
        } else {
            var tmp: u64 = temp(c)
            int_binop(c, e, tmp)
            emit2(c, "mov", reg_op(p, t, 64), reg_op(p, tmp, 64))
            release(c, tmp)
            return
        }
    }
    if (word_is(op, "*")) {
        var k: u64 = log2_of(p, rhs)
        var other: u64 = lhs
        if (is_kind(p, lhs, N_IMM)) {
            k = log2_of(p, lhs)
            other = rhs
        }
        if (k != 0 && k < width) {             // x * 2^k : shl
            var by: u64 = node(p, N_IMM, 0, k, 0, 0, 0, 0)
            var sh: u64 = node(p, N_BINOP, 0, word_ref(p, "<<"), 0, other, by, 0)
            int_binop(c, sh, t)
            return
        }
    }
    if (bitfield(c, e, t)) {
        return
    }
    if (word_is(op, "|") && !sgn && (width == 32 || width == 64)) {  // (x << a) | (x >> b), a + b = 64 : rorx
        var left: u64 = lhs
        var right: u64 = rhs
        if (is_kind(p, left, N_BINOP) && op_is(p, left, ">>")) {
            left = rhs
            right = lhs
        }
        if (shift_by_imm(p, left, "<<") && shift_by_imm(p, right, ">>")) {
            var a: u64 = get(p, left, 5)
            var b: u64 = get(p, right, 5)
            var same: bool = same_text(p, get(p, get(p, left, 4), 2), get(p, get(p, right, 4), 2))
            var x: u64 = get(p, left, 4)
            if (same && get(p, a, 3) == 0 && get(p, b, 3) == 0 && get(p, a, 2) > 0 && get(p, b, 2) > 0 && get(p, a, 2) + get(p, b, 2) == width && is_kind(p, x, N_NAME) && same_text(p, c[0].vkind[var_of(c, x)], ty)) {
                emit3(c, "rorx", reg_op(p, t, width), reg_op(p, reg_of(c, x), width), imm_op(p, get(p, b, 2), 0))
                return
            }
        }
    }
    if (!plain_op(op) || word_is(op, "/") || word_is(op, "%")) {
        unsupported("un opérateur hors du premier jalon (/, %, min, max...)")
    }
    gen_int(c, lhs, t)
    if ((word_is(op, "<<") || word_is(op, ">>")) && is_kind(p, rhs, N_IMM)) {
        var mn: slice<u8> = "shl"
        if (word_is(op, ">>") && sgn) {
            mn = "sar"
        } else if (word_is(op, ">>")) {
            mn = "shr"
        }
        emit2(c, mn, reg_op(p, t, 64), imm_op(p, get(p, rhs, 2) & 63, 0))
        return
    }
    if (word_is(op, "<<") || word_is(op, ">>")) {  // par une variable : shlx (BMI2)
        var mx: slice<u8> = "shlx"
        if (word_is(op, ">>") && sgn) {
            mx = "sarx"
        } else if (word_is(op, ">>")) {
            mx = "shrx"
        }
        if (is_kind(p, rhs, N_NAME)) {
            emit3(c, mx, reg_op(p, t, 64), reg_op(p, t, 64), operand(c, rhs))
            return
        }
        var tmp2: u64 = temp(c)
        gen_int(c, rhs, tmp2)
        emit3(c, mx, reg_op(p, t, 64), reg_op(p, t, 64), reg_op(p, tmp2, 64))
        release(c, tmp2)
        return
    }
    int_apply(c, get(p, e, 2), t, rhs)
}

// --- les instructions du source (sema._lower_block) ---------------------------------------------

fn focus(c: ptr<C>, e: u64) {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = var_of(c, e)
        if (c[0].vreg[v] != NONE) {
            c[0].owner[c[0].vreg[v]] = v
        }
        return
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP) {
        focus(c, get(p, e, 4))
        focus(c, get(p, e, 5))
        return
    }
    if (kd == N_NOT || kd == N_CONVERT) {
        focus(c, get(p, e, 4))
    }
    if (kd == N_INDEX && (is_gview(p, e) || arr_index(c, get(p, e, 2)) != NONE)) {
        focus(c, get(p, e, 4))
    } else if (kd == N_INDEX) {
        focus(c, node(p, N_NAME, 0, get(p, e, 2), 0, 0, 0, 0))
        focus(c, get(p, e, 4))
    }
    if (kd == N_FNCALL || kd == N_ATOMIC || kd == N_VALUES) {
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            focus(c, a)
            a = get(p, a, 7)
        }
    }
}

// chaque nom une fois, dans l'ordre de sa première lecture (sema._focus d'un return)
fn focus_once(c: ptr<C>, e: u64) {
    var order: [u64; 64]
    var n: u64 = 0
    first_reads(c, e, &order[0], &n)
    for (var j: u64 = 0; j < n; j += 1) {
        if (c[0].vreg[order[j]] != NONE) {     // en mémoire : aucun registre à nommer
            c[0].owner[c[0].vreg[order[j]]] = order[j]
        }
    }
}

fn first_reads(c: ptr<C>, e: u64, order: ptr<u64>, n: ptr<u64>) {
    var p: ptr<P> = c[0].p
    if (e == NIL) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = var_of(c, e)
        for (var j: u64 = 0; j < n[0]; j += 1) {
            if (order[j] == v) {
                return
            }
        }
        order[n[0]] = v
        n[0] += 1
    } else if (kd == N_BINOP) {
        first_reads(c, get(p, e, 4), order, n)
        first_reads(c, get(p, e, 5), order, n)
    } else if (kd == N_CONVERT) {
        first_reads(c, get(p, e, 4), order, n)
    } else if (kd == N_INDEX && (is_gview(p, e) || arr_index(c, get(p, e, 2)) != NONE)) {
        first_reads(c, get(p, e, 4), order, n)
    } else if (kd == N_INDEX) {
        first_reads(c, node(p, N_NAME, 0, get(p, e, 2), 0, 0, 0, 0), order, n)
        first_reads(c, get(p, e, 4), order, n)
    } else if (kd == N_FNCALL || kd == N_ATOMIC || kd == N_VALUES) {
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            first_reads(c, a, order, n)
            a = get(p, a, 7)
        }
    }
}

// les instructions sans pos reçoivent celle-ci (dans les boucles aussi)
fn tag(p: ptr<P>, head: u64, pos: u64) {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if ((kd == I_INSTR || kd == I_BR0 || kd == I_BR1) && get(p, k, 6) == P_NONE) {
            set(p, k, 6, pos)
        } else if ((kd == I_INSTR || kd == I_BR0 || kd == I_BR1) && get(p, k, 6) == P_NONE_D) {
            set(p, k, 6, dispatch_pos(pos))
        }
        if (kd == I_LOOP) {
            tag(p, get(p, k, 4), pos)
        }
        k = get(p, k, 7)
    }
}

// la pos pos, marquée dispatch_part
fn dispatch_pos(pos: u64) -> u64 {
    if (pos == P_NONE || pos == P_NONE_D) {
        return P_NONE_D
    }
    if (pos == P_LOOP || pos == P_LOOP_D) {
        return P_LOOP_D
    }
    return pos | D_BIT
}

// ir.mark_dispatch : les instructions de head jusqu'à stop (exclu), pas celles des boucles dedans
fn mark_dispatch(p: ptr<P>, head: u64, stop: u64) {
    var k: u64 = head
    while (k != NIL && k != stop) {
        var kd: u64 = get(p, k, 0)
        if (kd == I_INSTR || kd == I_BR0 || kd == I_BR1) {
            set(p, k, 6, dispatch_pos(get(p, k, 6)))
        }
        k = get(p, k, 7)
    }
}

fn is_dispatch(p: ptr<P>, k: u64) -> bool {
    var pos: u64 = get(p, k, 6)
    return pos == P_NONE_D || pos == P_LOOP_D || (pos < P_LOOP_D && (pos & D_BIT) != 0)
}

fn label_ref(c: ptr<C>, what: slice<u8>, k: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var m: u64 = mark(p)
    put_str(p, ".L")
    put_ref(p, c[0].fname)
    put_byte(p, '_')
    put_str(p, what)
    put_number(p, k)
    return since(p, m)
}

fn ir_label(c: ptr<C>, l: u64) -> u64 {
    return node(c[0].p, I_LABEL, 0, l, 0, 0, 0, 0)
}

fn new_label(c: ptr<C>, what: slice<u8>) -> u64 {
    var k: u64 = c[0].if_count
    c[0].if_count += 1
    return label_ref(c, what, k)
}

fn jump_name(op: slice<u8>, inverse: u64, sgn: u64) -> slice<u8> {
    var ops: slice<u8> = "<   <=  >   >=  ==  !=  "
    var direct: slice<u8> = "jb  jbe ja  jae je  jne "
    var inverted: slice<u8> = "jae ja  jbe jb  jne je  "
    if (sgn == 1) {                            // sema.COND_JUMP_SIGNED
        direct = "jl  jle jg  jge je  jne "
        inverted = "jge jg  jle jl  jne je  "
    }
    var names: slice<u8> = direct
    if (inverse == 1) {
        names = inverted
    }
    for (var k: u64 = 0; k < 6; k += 1) {
        var n: u64 = 2
        if (ops[k * 4 + 1] == ' ') {
            n = 1
        }
        if (op.len == n && op[0] == ops[k * 4] && (n == 1 || op[1] == ops[k * 4 + 1])) {
            var len: u64 = 3
            if (names[k * 4 + 2] == ' ') {
                len = 2
            }
            return names[k * 4..k * 4 + len]
        }
    }
    unsupported("une comparaison inconnue")
    return names[0..2]
}

fn mirrored(p: ptr<P>, op: u64) -> u64 {
    var o: slice<u8> = text_of(p, op)
    if (word_is(o, "<")) {
        return word_ref(p, ">")
    }
    if (word_is(o, ">")) {
        return word_ref(p, "<")
    }
    if (word_is(o, "<=")) {
        return word_ref(p, ">=")
    }
    if (word_is(o, ">=")) {
        return word_ref(p, "<=")
    }
    return op
}

fn negated(p: ptr<P>, op: u64) -> u64 {
    var o: slice<u8> = text_of(p, op)
    if (word_is(o, "<")) {
        return word_ref(p, ">=")
    }
    if (word_is(o, ">=")) {
        return word_ref(p, "<")
    }
    if (word_is(o, "<=")) {
        return word_ref(p, ">")
    }
    if (word_is(o, ">")) {
        return word_ref(p, "<=")
    }
    if (word_is(o, "==")) {
        return word_ref(p, "!=")
    }
    return word_ref(p, "==")
}

// plus de ! : la comparaison contraire, De Morgan pour && et || (sema.normalize)
fn normalize(p: ptr<P>, e: u64, negate: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NOT) {
        return normalize(p, get(p, e, 4), 1 - negate)
    }
    if (kd == N_BOOLOP) {
        var op: u64 = get(p, e, 2)
        if (negate == 1) {
            var o: slice<u8> = text_of(p, op)
            if (word_is(o, "&&")) {
                op = word_ref(p, "||")
            } else {
                op = word_ref(p, "&&")
            }
        }
        var l: u64 = normalize(p, get(p, e, 4), negate)
        var r: u64 = normalize(p, get(p, e, 5), negate)
        return node(p, N_BOOLOP, get(p, e, 1), op, 0, l, r, 0)
    }
    if (kd != N_COND) {
        unsupported("une condition hors du premier jalon")
    }
    if (negate == 1) {                         // `signed` reste (dataclasses.replace)
        return node(p, N_COND, get(p, e, 1), negated(p, get(p, e, 2)), 0, get(p, e, 4), get(p, e, 5), get(p, e, 6))
    }
    return e
}

fn side_ok(p: ptr<P>, e: u64) -> bool {
    return is_kind(p, e, N_NAME) || (is_kind(p, e, N_IMM) && fits32(p, e))
}

// saute à target quand c vaut when ; && et || s'arrêtent dès que le résultat est connu
// u64(b) d'une variable u64 : la variable elle-même, comparée telle quelle (exprs._same_bits)
fn same_bits(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (!is_kind(p, e, N_CONVERT)) {
        return e
    }
    var kt: slice<u8> = text_of(p, get(p, e, 2))
    if (word_is(kt, "u64") && is_kind(p, get(p, e, 4), N_NAME)) {
        var k: u64 = c[0].vkind[var_of(c, get(p, e, 4))]
        if (int_bits(p, k) == 64 && !x_signed(p, k)) {
            return get(p, e, 4)
        }
    }
    return e
}

// un côté calculé l'est sur 64 bits, signé ou non comme son type (lower_cond_sides)
fn side_type(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (x_signed(p, x_source(c, e))) {
        return word_ref(p, "i64")
    }
    return word_ref(p, "u64")
}

// un nom de variable typée (sema : fn.types), pas un registre épinglé
fn typed_name(c: ptr<C>, e: u64) -> bool {
    var p: ptr<P> = c[0].p
    if (!is_kind(p, e, N_NAME)) {
        return 0
    }
    var v: u64 = vindex(c, get(p, e, 2))
    return v != NONE && c[0].valias[v] == 0
}

// comparaison entre entiers signé et non signé (c) : signée
fn mixed_signs(c: ptr<C>, line: u64, e: u64) {
    var p: ptr<P> = c[0].p
    var text: u64 = cond_text_s(p, get(p, e, 4), get(p, e, 2), get(p, e, 5), get(p, e, 6))
    var mk: u64 = mark(p)
    put_str(p, "comparaison entre entiers signé et non signé (")
    put_ref(p, text)
    put_str(p, "): signée")
    warn_at(c, line, since(p, mk))
}

fn name_signed(c: ptr<C>, e: u64) -> bool {
    var p: ptr<P> = c[0].p
    return is_kind(p, e, N_NAME) && x_signed(p, c[0].vkind[var_of(c, e)])
}

// un côté a[i] d'une comparaison d'entiers : l'opérande mémoire (qword sans taille) quand l'autre
// côté est une constante ou un registre et l'élément pas étroit, sinon chargé dans t (lower_cond_sides)
fn cond_element(c: ptr<C>, side: u64, other: u64, t: ptr<u64>, ok: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    var elem: u64 = index_elem(c, side)
    c[0].xty = elem
    var mem: u64 = index_mem(c, side)
    // un nom, même en mémoire (I_SLOT : une variable déversée, une globale) : s.Name pour sema
    if (is_kind(p, other, N_IMM) || (get(p, mem, 6) == NONE && (is_kind(p, other, N_NAME) || is_kind(p, other, I_SLOT)))) {
        var op: u64 = operand(c, mem)
        if (get(p, op, 4) == 0) {
            set(p, op, 4, 1)
        }
        return op
    }
    t[0] = temp(c)
    ok[0] = 1 - c[0].short
    gen_int(c, mem, t[0])
    return reg_op(p, t[0], 64)
}

fn cond_jumps(c: ptr<C>, e: u64, target: u64, when: u64, text: u64, skip: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = NIL
    if (get(p, e, 0) == N_COND) {
        var lhs: u64 = get(p, e, 4)
        var rhs: u64 = get(p, e, 5)
        var op: u64 = get(p, e, 2)
        if (is_kind(p, lhs, N_IMM) && !is_kind(p, rhs, N_IMM)) {  // 5 < x : la constante en second
            lhs = get(p, e, 5)
            rhs = get(p, e, 4)
            op = mirrored(p, op)
        }
        c[0].out = NIL
        c[0].line = get(p, e, 1)
        var named: u64 = 0                     // sema.typed_cond : une variable signée la rend signée
        if (get(p, e, 6) != 0 || name_signed(c, lhs) || name_signed(c, rhs)) {
            named = 1
        }
        if (typed_name(c, lhs) && typed_name(c, rhs) && name_signed(c, lhs) != name_signed(c, rhs)) {
            mixed_signs(c, get(p, e, 1), e)
        }
        var sgn: u64 = named
        if ((!is_kind(p, lhs, N_IMM) && x_signed(p, x_source(c, lhs))) || (!is_kind(p, rhs, N_IMM) && x_signed(p, x_source(c, rhs)))) {
            sgn = 1
        }
        var written_l: u64 = lhs
        var written_r: u64 = rhs
        lhs = same_bits(c, lhs)
        rhs = same_bits(c, rhs)
        var ul: u64 = unspill(c, lhs)          // les variables en mémoire : lues dans leur case
        var ur: u64 = unspill(c, rhs)
        var tl: u64 = NONE
        var tr: u64 = NONE
        var lok: u64 = 0                       // tl, tr pris pour de bon : rendus même après un échec (lower_cond_sides)
        var rok: u64 = 0
        var kept_idx: u64 = 0                  // les indices d'un a[i] comparé en place : pris jusqu'au cmp
        var lop: u64 = NIL
        var rop: u64 = NIL
        var wide: u64 = 0                      // cmp prend un imm32 : une constante plus large, ou à gauche, d'abord dans un registre
        if (is_kind(p, lhs, N_IMM) || (is_kind(p, rhs, N_IMM) && !fits32(p, rhs))) {
            wide = 1
        }
        if (wide == 1 && is_kind(p, rhs, N_IMM) && !is_kind(p, lhs, N_IMM) && !side_ok(p, lhs) && int_bits(p, x_source(c, lhs)) == 64) {
            // (p7 >> p6) * x < (1 << 40) : l'expression d'abord (comparée à 0, pour son texte), puis la constante
            c[0].origin = cond_text_s(p, written_l, op, imm_node(p, 0, 0), named)
            if (is_kind(p, lhs, N_INDEX)) {    // b[n] < 0 d'abord : l'élément comparé en place, ses indices gardés
                lop = cond_element(c, lhs, imm_node(p, 0, 0), &tl, &lok)
                if (tl == NONE) {
                    kept_idx = kept_idx | c[0].itemps
                    c[0].itemps = 0
                }
            } else {
                tl = temp(c)
                lok = 1 - c[0].short
                c[0].xty = side_type(c, lhs)
                gen_typed(c, unspill(c, x_indexed(c, lhs)), tl)
                lop = reg_op(p, tl, 64)
            }
            tr = temp(c)
            rok = 1 - c[0].short
            rop = imm_op(p, get(p, rhs, 2), get(p, rhs, 3))
            var ml: u64 = mark(p)
            var tn: slice<u8> = reg64(tr)
            put_str(p, "mov ")
            put_str(p, tn)
            put_str(p, ", ")
            put_signed(p, get(p, rhs, 2), get(p, rhs, 3))
            var load_text: u64 = since(p, ml)
            var load_ops: u64 = reg_op(p, tr, 64)
            set(p, load_ops, 7, rop)
            var load: u64 = node(p, I_INSTR, get(p, e, 1), word_ref(p, "mov"), load_text, load_ops, NONE, P_NONE)
            c[0].out = append(p, c[0].out, load)
            rop = reg_op(p, tr, 64)
        } else {
            c[0].origin = cond_text_s(p, written_l, op, written_r, named)
            if (wide == 1 && is_kind(p, lhs, N_IMM)) {
                tl = temp(c)
                lok = 1 - c[0].short
                emit2(c, "mov", reg_op(p, tl, 64), operand(c, lhs))
            }
            if (is_kind(p, rhs, N_IMM) && !fits32(p, rhs)) {
                tr = temp(c)
                rok = 1 - c[0].short
                emit2(c, "mov", reg_op(p, tr, 64), operand(c, rhs))
            }
            var other_l: u64 = ul              // lower_cond_sides sur la condition récrite : rcx à la place de la constante
            var other_r: u64 = ur
            if (tl != NONE || tr != NONE) {
                var shown_l: u64 = written_l
                var shown_r: u64 = written_r
                if (tl != NONE) {
                    shown_l = reg_name_node(p, tl, get(p, e, 1))
                    other_l = shown_l
                }
                if (tr != NONE) {
                    shown_r = reg_name_node(p, tr, get(p, e, 1))
                    other_r = shown_r
                }
                c[0].origin = cond_text_s(p, shown_l, op, shown_r, named)
            }
            // un côté après l'autre (lower_cond_sides) : a[i] comparé en place contre une constante ou
            // un nom, ses indices gardés jusqu'au cmp ; sinon chargé ; une expression : calculée dans
            // un temporaire, au moment du test, ses indices rendus aussitôt
            if (tl == NONE && is_kind(p, lhs, N_INDEX)) {
                lop = cond_element(c, lhs, other_r, &tl, &lok)
                if (tl == NONE) {
                    kept_idx = kept_idx | c[0].itemps
                    c[0].itemps = 0
                }
            }
            if (tl == NONE && lop == NIL && !side_ok(p, lhs)) {
                tl = temp(c)
                lok = 1 - c[0].short
                c[0].xty = side_type(c, lhs)
                gen_typed(c, unspill(c, x_indexed(c, lhs)), tl)
                release_index_temps(c)
            }
            if (tr == NONE && is_kind(p, rhs, N_INDEX)) {
                rop = cond_element(c, rhs, other_l, &tr, &rok)
                if (tr == NONE) {
                    kept_idx = kept_idx | c[0].itemps
                    c[0].itemps = 0
                }
            }
            if (tr == NONE && rop == NIL && !side_ok(p, rhs)) {
                tr = temp(c)
                rok = 1 - c[0].short
                c[0].xty = side_type(c, rhs)
                gen_typed(c, unspill(c, x_indexed(c, rhs)), tr)
                release_index_temps(c)
            }
            if (tl != NONE) {
                lop = reg_op(p, tl, 64)
            } else if (lop == NIL) {
                lop = operand(c, ul)
            }
            if (tr != NONE) {
                rop = reg_op(p, tr, 64)
            } else if (rop == NIL) {
                rop = operand(c, ur)
            }
        }
        var lmem: u64 = 0                      // une case mémoire de chaque côté : une variable, ou a[i] en place
        if (is_kind(p, ul, I_SLOT) || (is_kind(p, lhs, N_INDEX) && lop != NIL && is_kind(p, lop, O_MEM))) {
            lmem = 1
        }
        var rmem: u64 = 0
        if (is_kind(p, ur, I_SLOT) || (is_kind(p, rhs, N_INDEX) && rop != NIL && is_kind(p, rop, O_MEM))) {
            rmem = 1
        }
        if (tl == NONE && tr == NONE && lmem == 1 && rmem == 1) {
            // x86 compare une seule case mémoire : la première dans un registre (sema._Fn.compare)
            var ld: u64 = temp(c)
            if (c[0].short == 1) {
                unsupported("deux opérandes en mémoire et plus de registre pour en charger un")
            }
            release(c, ld)
            var mld: u64 = mark(p)
            var ldn: slice<u8> = reg64(ld)
            put_str(p, "mov ")
            put_str(p, ldn)
            put_str(p, ", ")
            if (is_kind(p, lhs, N_INDEX)) {
                put_operand(c, lop)
            } else {
                put_expr(p, ul)
            }
            var ld_text: u64 = since(p, mld)
            var ld_ops: u64 = reg_op(p, ld, 64)
            set(p, ld_ops, 7, lop)
            c[0].out = append(p, c[0].out, node(p, I_INSTR, get(p, e, 1), word_ref(p, "mov"), ld_text, ld_ops, NONE, P_NONE))
            tl = ld
            lop = reg_op(p, ld, 64)
            c[0].temps = c[0].temps | (1 << ld)    // rendu juste après le cmp, comme les autres
        }
        out = c[0].out
        var m: u64 = mark(p)                   // cmp : les opérandes tels qu'écrits, un temporaire par son registre
        put_str(p, "cmp ")
        if (tl != NONE) {
            var ln64: slice<u8> = reg64(tl)
            put_str(p, ln64)
        } else if (is_kind(p, lhs, N_INDEX)) {
            put_operand(c, lop)
        } else {
            put_expr(p, ul)
        }
        put_str(p, ", ")
        if (tr != NONE) {
            var rn64: slice<u8> = reg64(tr)
            put_str(p, rn64)
        } else if (is_kind(p, rhs, N_INDEX)) {
            put_operand(c, rop)
        } else {
            put_expr(p, ur)
        }
        var ops: u64 = lop
        set(p, ops, 7, rop)
        var cmp_text: u64 = since(p, m)
        var cmp: u64 = node(p, I_INSTR, get(p, e, 1), word_ref(p, "cmp"), cmp_text, ops, NONE, P_NONE)
        var was_short: u64 = c[0].short
        c[0].short = 0
        if (tl != NONE && (was_short == 0 || lok == 1)) {
            release(c, tl)
        }
        if (tr != NONE && (was_short == 0 || rok == 1)) {
            release(c, tr)
        }
        c[0].short = was_short
        c[0].itemps = c[0].itemps | kept_idx
        release_index_temps(c)
        if (c[0].short == 1) {                 // le côté n'a pas pu se calculer : ni cmp ni saut
            c[0].short = 0
            return NIL
        }
        if (!flags_set(p, out, lop, rop)) {
            out = append(p, out, cmp)
        }
        var o: slice<u8> = text_of(p, op)
        var jn: slice<u8> = jump_name(o, 1 - when, sgn)
        var jmn: u64 = word_ref(p, jn)
        var m2: u64 = mark(p)
        put_ref(p, jmn)
        put_str(p, " <")
        put_ref(p, text)
        put_byte(p, '>')
        var kind: u64 = I_BR0
        if (when == 1) {
            kind = I_BR1
        }
        var lab: u64 = node(p, O_LABEL, 0, target, 0, c[0].profile, 0, 0)
        var jcc: u64 = node(p, kind, get(p, e, 1), jmn, since(p, m2), lab, NONE, P_NONE)
        return append(p, out, jcc)
    }
    var l: u64 = get(p, e, 4)
    var r: u64 = get(p, e, 5)
    var both: u64 = 0                          // && vrai, || faux : les deux doivent tenir
    if (op_is(p, e, "&&")) {
        if (when == 1) {
            both = 1
        }
    } else if (when == 0) {
        both = 1
    }
    if (both == 1) {
        var other: u64 = skip
        if (skip == NONE) {
            other = new_label(c, "cond")
        }
        out = cond_jumps(c, l, other, 1 - when, text, NONE)
        out = append(p, out, cond_jumps(c, r, target, when, text, skip))
        if (skip == NONE) {
            out = append(p, out, ir_label(c, other))
        }
        return out
    }
    out = cond_jumps(c, l, target, when, text, NONE)
    return append(p, out, cond_jumps(c, r, target, when, text, skip))
}

// and t, b ; cmp t, 0 : le and a mis les drapeaux que le cmp mettrait (sema._flags_set)
fn flags_set(p: ptr<P>, before: u64, lop: u64, rop: u64) -> bool {
    var last: u64 = last_of(p, before)
    if (last == NIL || get(p, last, 0) != I_INSTR || get(p, last, 5) == NONE) {
        return 0
    }
    if (!mnemonic_is(p, last, "and") && !mnemonic_is(p, last, "or") && !mnemonic_is(p, last, "xor")) {
        return 0
    }
    var r: u64 = reg64_of(p, lop)
    var dest: u64 = reg64_of(p, get(p, last, 4))
    if (r == NONE || dest != r || get(p, rop, 0) != O_IMM) {
        return 0
    }
    return get(p, rop, 2) == 0
}

// str(Cond) : a op b
fn cond_text(p: ptr<P>, lhs: u64, op: u64, rhs: u64) -> u64 {
    return cond_text_s(p, lhs, op, rhs, 0)
}

// le texte d'une comparaison, `signed ` devant si elle l'est (str(s.Cond))
// un N_NAME du registre r (rcx) : pour le texte d'une condition récrite
fn reg_name_node(p: ptr<P>, r: u64, ln: u64) -> u64 {
    var m: u64 = mark(p)
    put_str(p, reg64(r))
    var t: u64 = since(p, m)
    return node(p, N_NAME, ln, t, 0, 0, 0, 0)
}

fn cond_text_s(p: ptr<P>, lhs: u64, op: u64, rhs: u64, sgn: u64) -> u64 {
    var m: u64 = mark(p)
    if (sgn == 1) {
        put_str(p, "signed ")
    }
    put_expr(p, lhs)
    put_byte(p, ' ')
    put_ref(p, op)
    put_byte(p, ' ')
    put_expr(p, rhs)
    return since(p, m)
}

fn worded(p: ptr<P>, word: slice<u8>, cond: u64) -> u64 {
    var m: u64 = mark(p)
    put_str(p, word)
    put_expr(p, cond)
    put_byte(p, ')')
    return since(p, m)
}

fn last_jumps(p: ptr<P>, head: u64) -> bool {
    var last: u64 = last_of(p, head)
    if (last == NIL || get(p, last, 0) != I_INSTR) {
        return 0
    }
    var mn: slice<u8> = text_of(p, get(p, last, 2))
    return word_is(mn, "jmp") || word_is(mn, "ret")
}

// @branch, @cold d'un if : le profil (taken, pattern) d'une comparaison simple, rien d'autre
fn branch_checked(c: ptr<C>, st: u64, cond: u64) {
    var p: ptr<P> = c[0].p
    if (get(p, st, 3) != 0) {
        unsupported("un if @cold")
    }
    if (loop_expects(p, st) != NIL) {
        unsupported("un @branch avec des contrats")
    }
    var prof: u64 = get(p, st, 2)
    if (prof != NIL && (get(p, prof, 4) != 0 || get(p, cond, 0) != N_COND)) {
        unsupported("un @branch(check) ou sur une condition composée")
    }
}

fn lower_if(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var k: u64 = c[0].if_count
    c[0].if_count += 1
    var else_label: u64 = label_ref(c, "else", k)
    var end_label: u64 = label_ref(c, "endif", k)
    var cond: u64 = normalize(p, get(p, st, 4), 0)
    var then: u64 = get(p, st, 5)
    var orelse: u64 = get(p, st, 6)
    if (get(p, st, 3) == 4 && orelse == NIL) {  // un bloc à part (scope, comptime if, { }) : sans test
        return append(p, lower_block(c, then), ir_label(c, end_label))
    }
    branch_checked(c, st, cond)
    if (orelse == NIL && then != NIL && get(p, then, 7) == NIL && c[0].depth > 0) {
        var only: u64 = get(p, then, 0)
        if (only == N_BREAK || only == N_CONTINUE) { // if (c) { break } : un seul saut conditionnel
            var d: u64 = c[0].depth - 1
            var target: u64 = NIL
            var word: slice<u8> = "break si ("
            if (only == N_BREAK) {
                c[0].lend[d] = 1
                target = label_ref(c, "end", c[0].lk[d])
            } else {
                c[0].lnext[d] = 1
                target = label_ref(c, "next", c[0].lk[d])
                word = "continue si ("
            }
            c[0].profile = get(p, st, 2)
            var only_jump: u64 = cond_jumps(c, cond, target, 1, worded(p, word, get(p, st, 4)), NONE)
            c[0].profile = NIL
            return only_jump
        }
    }
    var target2: u64 = end_label
    if (orelse != NIL) {
        target2 = else_label
    }
    c[0].profile = get(p, st, 2)
    var out: u64 = cond_jumps(c, cond, target2, 0, worded(p, "si non (", get(p, st, 4)), NONE)
    c[0].profile = NIL
    var body: u64 = lower_block(c, then)
    var body_jumps: bool = last_jumps(p, body)
    out = append(p, out, body)
    if (orelse != NIL) {
        if (!body_jumps) {
            var lab: u64 = node(p, O_LABEL, 0, end_label, 0, 0, 0, 0)
            var jmp: u64 = node(p, I_INSTR, get(p, st, 1), word_ref(p, "jmp"), word_ref(p, "jmp <fin du if>"), lab, NONE, P_NONE)
            out = append(p, out, jmp)
        }
        out = append(p, out, ir_label(c, else_label))
        out = append(p, out, lower_block(c, orelse))
    }
    return append(p, out, ir_label(c, end_label))
}

// --- match (sema._lower_match, exprs.lower_match_dispatch) ------------------------------------

const MIN_TABLE = 4
const MAX_TABLE = 4096

// un temporaire de l'aiguillage ; aucun : refusé (Python : une erreur, pas une reprise)
// sans registre libre : shortage (temp), l'aiguillage est abandonné et sema recommence
fn match_temp(c: ptr<C>, taken: ptr<u64>) -> u64 {
    var r: u64 = temp(c)
    if (c[0].short == 0) {
        taken[0] = taken[0] | (1 << r)
    }
    return r
}

// la clé de tri d'une valeur signée (N_IMM : a valeur, b négative)
fn imm_key(p: ptr<P>, e: u64) -> u64 {
    return get(p, e, 2) ^ 0x8000000000000000
}

// un saut de l'aiguillage : sans BranchInfo, avec l'origine du match
fn match_jump(c: ptr<C>, mn: slice<u8>, target: u64, text: u64) {
    var p: ptr<P> = c[0].p
    var lab: u64 = node(p, O_LABEL, 0, target, 0, 0, 0, 0)
    c[0].out = append(p, c[0].out, node(p, I_INSTR, c[0].line, word_ref(p, mn), text, lab, c[0].origin, P_NONE))
}

// l'aiguillage d'un match (exprs.lower_match_dispatch) : vers arm_labels[varm[x]] pour vals[x],
// sinon default ; copy : le bras après lequel il est recopié (@threaded), NONE sinon
fn match_dispatch(c: ptr<C>, st: u64, ar: ptr<Arms>, tlabel: u64, copy: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var vals: ptr<u64> = ar[0].vals
    var varm: ptr<u64> = ar[0].varm
    var nv: u64 = ar[0].nv
    var arm_labels: ptr<u64> = ar[0].labels
    var default: u64 = ar[0].default
    var taken: u64 = 0                         // les temporaires de l'aiguillage : rendus même après un échec (finally)
    var saved_w32: u64 = c[0].w32
    c[0].w32 = 0
    c[0].line = get(p, st, 1)
    var value: u64 = get(p, st, 4)
    var note: u64 = mark(p)
    if (copy != NONE) {                        // @threaded : la copie après un bras
        put_str(p, " ; copie du dispatch après le bras ")
        put_number(p, copy)
        put_str(p, " (@threaded)")
    }
    if (get(p, st, 2) != 0) {                  // ; Op : 5/6 variantes
        var en: u64 = get(p, st, 2) - 1
        var total: u64 = 0
        var vr: u64 = get(p, en, 4)
        while (vr != NIL) {
            total += 1
            vr = get(p, vr, 7)
        }
        put_str(p, " ; ")
        if (get(p, en, 6) != NONE) {           // enum.display : union U
            put_ref(p, get(p, en, 6))
        } else {
            put_ref(p, get(p, en, 2))
        }
        put_str(p, " : ")
        put_number(p, total - get(p, st, 3))
        put_byte(p, '/')
        put_number(p, total)
        put_str(p, " variantes")
    }
    var notes: u64 = since(p, note)
    var out0: u64 = c[0].out
    c[0].out = NIL
    // une variable dans un registre : lue là ; sinon calculée dans un temporaire (_load)
    var vreg: u64 = NONE
    var vtemp: u64 = NONE
    if (is_kind(p, value, N_NAME)) {
        var vv: u64 = var_of(c, value)
        if (c[0].vreg[vv] != NONE && c[0].vreg[vv] < NREG) {
            vreg = c[0].vreg[vv]
        }
    }
    if (vreg == NONE) {
        var vm: u64 = mark(p)
        put_str(p, what_word(ar))
        put_expr(p, value)
        put_byte(p, ')')
        c[0].origin = since(p, vm)
        vtemp = match_temp(c, &taken)
        vreg = vtemp
        var src: u64 = word_ref(p, "u64")
        if (!is_kind(p, value, N_IMM)) {
            src = x_source(c, value)
        }
        if (x_signed(p, src)) {
            c[0].xty = word_ref(p, "i64")
        } else {
            c[0].xty = word_ref(p, "u64")
        }
        x_check(c, value, c[0].xty)
        var twice: u64 = unspill(c, x_indexed(c, value))   // exprs : _load(indexed(...)), indexed deux fois
        gen_typed(c, unspill(c, x_indexed(c, twice)), vtemp)
        release_index_temps(c)
    }
    var lo: u64 = 0
    var hi: u64 = 0
    var span: u64 = 0
    if (nv > 0) {
        lo = get(p, vals[0], 2)
        hi = get(p, vals[nv - 1], 2)
        span = hi - lo + 1
    }
    var dense: u64 = 0
    if (nv >= MIN_TABLE && span <= 2 * nv && span <= MAX_TABLE) {
        dense = 1
    }
    if (ar[0].what == 1) {                     // un goto : toujours la table
        dense = 1
    }
    var v: u64 = reg_op(p, vreg, 64)
    if (dense == 1) {
        var entries: u64 = masked_entries(p, value)
        var bounded: u64 = 0
        if (entries != 0 && (lo >> 63) == 0 && (hi < entries || (lo == 0 && entries <= span))) {
            bounded = 1
            if (hi < entries) {
                lo = 0
                hi = entries - 1
                span = entries
            }
        }
        var om: u64 = mark(p)
        put_str(p, what_word(ar))
        put_expr(p, value)
        put_str(p, ")  [table de sauts : ")
        put_number(p, span)
        put_str(p, " entrées, 1 saut indirect")
        put_ref(p, notes)
        if (bounded == 1) {
            put_str(p, " ; valeur masquée : sans borne")
        }
        put_byte(p, ']')
        c[0].origin = since(p, om)
        var idx: u64 = vreg
        var t1: u64 = NONE
        if (lo != 0) {
            idx = match_temp(c, &taken)
            t1 = idx
            emit2(c, "mov", reg_op(p, idx, 64), reg_op(p, vreg, 64))
            if ((lo >> 63) == 0) {
                emit2(c, "sub", reg_op(p, idx, 64), imm_op(p, lo, 0))
            } else {
                emit2(c, "add", reg_op(p, idx, 64), imm_op(p, 0 - lo, 0))
            }
        }
        if (bounded == 0) {
            emit2(c, "cmp", reg_op(p, idx, 64), imm_op(p, span - 1, 0))
            var jm: u64 = mark(p)
            put_str(p, "ja <match: hors table, ")
            var dt: slice<u8> = text_of(p, default)
            var us: u64 = dt.len
            while (us > 0 && dt[us - 1] != '_') {
                us -= 1
            }
            put_str(p, dt[us..dt.len])
            put_byte(p, '>')
            match_jump(c, "ja", default, since(p, jm))
        }
        var targets: u64 = NIL
        var at: u64 = 0
        for (var x: u64 = 0; x < span; x += 1) {
            var goes: u64 = default
            if (at < nv && get(p, vals[at], 2) == lo + x) {
                goes = arm_labels[varm[at]]
                at += 1
            }
            targets = append(p, targets, node(p, O_LABEL, 0, goes, 0, 0, 0, 0))
        }
        var start: u64 = match_temp(c, &taken)
        var offset: u64 = match_temp(c, &taken)
        emit2(c, "lea", reg_op(p, start, 64), node(p, O_MEM, 0, G_RIP, tlabel, 0, NONE, 0))
        emit2(c, "movsxd", reg_op(p, offset, 64), mem_op(p, start, idx, 4, 0, 3))
        emit2(c, "add", reg_op(p, start, 64), reg_op(p, offset, 64))
        var tb: u64 = node(p, I_TABLE, 0, tlabel, 0, targets, idx, 0)
        var jop: u64 = reg_op(p, start, 64)
        set(p, jop, 5, tb)
        set(p, jop, 6, ar[0].jump)             // dispatch=1 : un goto dans une boucle
        c[0].out = append(p, c[0].out, node(p, I_INSTR, c[0].line, word_ref(p, "jmp"), jmp_text(p, ar), jop, c[0].origin, P_NONE))
        c[0].tables = append(p, c[0].tables, node(p, N_NAME, 0, tb, 0, 0, 0, 0))
        release(c, start)
        release(c, offset)
        if (t1 != NONE) {
            release(c, t1)
        }
    } else {
        var om2: u64 = mark(p)
        put_str(p, what_word(ar))
        put_expr(p, value)
        put_str(p, ")  [")
        put_number(p, nv)
        put_str(p, " comparaison(s) : valeurs dispersées")
        put_ref(p, notes)
        put_byte(p, ']')
        c[0].origin = since(p, om2)
        var wides: u64 = 0
        for (var x: u64 = 0; x < nv; x += 1) {
            var kv: u64 = vals[x]
            if (fits32(p, kv)) {
                emit2(c, "cmp", reg_op(p, vreg, 64), imm_op(p, get(p, kv, 2), get(p, kv, 3)))
            } else {
                var wide: u64 = match_temp(c, &taken)
                raw2(c, "mov", reg_op(p, wide, 64), imm_op(p, get(p, kv, 2), get(p, kv, 3)))
                emit2(c, "cmp", reg_op(p, vreg, 64), reg_op(p, wide, 64))
                wides = wides | (1 << wide)        // rendus à la fin, comme Python (finally)
            }
            var em: u64 = mark(p)
            put_str(p, "je <match: ")
            put_signed(p, get(p, kv, 2), get(p, kv, 3))
            put_byte(p, '>')
            match_jump(c, "je", arm_labels[varm[x]], since(p, em))
        }
        match_jump(c, "jmp", default, word_ref(p, "jmp <match: aucune valeur>"))
        for (var r: u64 = 0; r < NREG; r += 1) {
            if (((wides >> r) & 1) == 1) {
                release(c, r)
            }
        }
    }
    if (vtemp != NONE) {
        release(c, vtemp)
    }
    c[0].w32 = saved_w32
    var out: u64 = c[0].out
    c[0].out = out0
    if (c[0].short == 1) {                     // la ligne notée : une autre tentative
        c[0].short = 0
        for (var r: u64 = 0; r < NREG; r += 1) {
            if (((taken >> r) & 1) == 1) {
                release(c, r)
            }
        }
    }
    return out
}

fn what_word(ar: ptr<Arms>) -> slice<u8> {
    if (ar[0].what == 1) {
        return "goto ("
    }
    return "match ("
}

fn jmp_text(p: ptr<P>, ar: ptr<Arms>) -> u64 {
    if (ar[0].what == 1) {
        return word_ref(p, "jmp <table du goto>")
    }
    return word_ref(p, "jmp <table du match>")
}

// .Lf_nom : une étiquette de la fonction (sema._Fn.label)
fn user_label(c: ptr<C>, name: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var m: u64 = mark(p)
    put_str(p, ".L")
    put_ref(p, c[0].fname)
    put_byte(p, '_')
    put_ref(p, name)
    return since(p, m)
}

// goto (v) [a, b] (sema._lower_goto) : l'aiguillage d'un match dont les bras sont des étiquettes ;
// une valeur hors de la liste continue après le goto
fn lower_goto(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var k: u64 = c[0].if_count
    c[0].if_count += 1
    var base: u64 = label_ref(c, "goto", k)
    var after: u64 = suffixed(p, base, "_end")
    var vals: [u64; 256]
    var varm: [u64; 256]
    var targets: [u64; 256]
    var n: u64 = 0
    var x: u64 = get(p, st, 5)
    while (x != NIL) {
        if (n == 256) {
            unsupported("un goto vers plus de 256 étiquettes")
        }
        vals[n] = node(p, N_IMM, 0, n, 0, 0, 0, 0)
        varm[n] = n
        targets[n] = user_label(c, get(p, x, 2))
        n += 1
        x = get(p, x, 7)
    }
    var ar: Arms
    ar.vals = &vals[0]
    ar.varm = &varm[0]
    ar.nv = n
    ar.labels = &targets[0]
    ar.default = after
    ar.what = 1
    ar.jump = 0
    if (c[0].depth > 0) {
        ar.jump = 1
    }
    var out: u64 = match_dispatch(c, st, &ar, suffixed(p, base, "_table"), NONE)
    mark_dispatch(p, out, NIL)
    return append(p, out, ir_label(c, after))
}

// une instruction goto quelque part dans ces instructions
fn has_goto(p: ptr<P>, head: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_GOTO) {
            return 1
        }
        if ((kd == N_IF || kd == N_LOOP) && (has_goto(p, get(p, k, 5)) || has_goto(p, get(p, k, 6)))) {
            return 1
        }
        if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (has_goto(p, get(p, am, 5))) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return 0
}

// match (x & m), m = 2^n - 1 : 2^n entrées, sans borne à vérifier (syntax.masked_entries) ; 0 sinon
fn masked_entries(p: ptr<P>, value: u64) -> u64 {
    if (!is_kind(p, value, N_BINOP)) {
        return 0
    }
    var op: slice<u8> = text_of(p, get(p, value, 2))
    if (!word_is(op, "&")) {
        return 0
    }
    var rhs: u64 = get(p, value, 5)
    if (!is_kind(p, rhs, N_IMM) || get(p, rhs, 3) != 0) {
        return 0
    }
    var m: u64 = get(p, rhs, 2)
    if (m > 0 && (m & (m + 1)) == 0 && m < MAX_TABLE) {
        return m + 1
    }
    return 0
}

fn lower_match(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var thr: u64 = 0
    var tloop: u64 = NONE
    var tk: u64 = 0
    var td: u64 = 0
    if (c[0].thr_match == st) {                // @threaded : pris une fois (fn.threads.pop)
        thr = 1
        tloop = c[0].thr_loop
        tk = c[0].thr_k
        td = c[0].thr_d
        c[0].thr_match = NONE
    }
    var k: u64 = c[0].if_count
    c[0].if_count += 1
    var base: u64 = label_ref(c, "match", k)
    var end: u64 = suffixed(p, base, "_end")
    var tlabel: u64 = suffixed(p, base, "_table")
    var arms: [u64; 256]
    var arm_labels: [u64; 256]
    var na: u64 = 0
    var default: u64 = end
    var a: u64 = get(p, st, 5)
    while (a != NIL) {
        if (na == 256) {
            unsupported("un match de plus de 256 bras")
        }
        arms[na] = a
        if (get(p, a, 4) == NIL) {
            arm_labels[na] = suffixed(p, base, "_else")
            default = arm_labels[na]
        } else {
            var m: u64 = mark(p)
            put_ref(p, base)
            put_str(p, "_arm")
            put_number(p, na)
            arm_labels[na] = since(p, m)
        }
        na += 1
        a = get(p, a, 7)
    }
    // les valeurs, triées, et leur bras
    var vals: [u64; 1024]
    var varm: [u64; 1024]
    var nv: u64 = 0
    for (var j: u64 = 0; j < na; j += 1) {
        var x: u64 = get(p, arms[j], 4)
        while (x != NIL) {
            if (nv == 1024) {
                unsupported("un match de plus de 1024 valeurs")
            }
            var i: u64 = nv
            while (i > 0 && imm_key(p, vals[i - 1]) > imm_key(p, x)) {
                vals[i] = vals[i - 1]
                varm[i] = varm[i - 1]
                i -= 1
            }
            if (i > 0 && imm_key(p, vals[i - 1]) == imm_key(p, x)) {
                unsupported("un match dont une valeur apparaît deux fois")
            }
            vals[i] = x
            varm[i] = j
            nv += 1
            x = get(p, x, 7)
        }
    }
    var ar: Arms
    ar.vals = &vals[0]
    ar.varm = &varm[0]
    ar.nv = nv
    ar.labels = &arm_labels[0]
    ar.default = default
    ar.what = 0
    ar.jump = 0
    var out: u64 = match_dispatch(c, st, &ar, tlabel, NONE)
    mark_dispatch(p, out, NIL)
    for (var j: u64 = 0; j < na; j += 1) {
        out = append(p, out, ir_label(c, arm_labels[j]))
        var body: u64 = lower_block(c, get(p, arms[j], 5))
        out = append(p, out, body)
        if (thr == 1 && !last_jumps(p, body)) {
            var tm: u64 = mark(p)
            put_ref(p, tlabel)
            put_number(p, j)
            var tail: u64 = thread_tail(c, st, tloop, tk, td, &ar, since(p, tm), j)
            mark_dispatch(p, tail, NIL)
            out = append(p, out, tail)
            continue
        }
        if (j + 1 < na && !last_jumps(p, body)) {
            var lab: u64 = node(p, O_LABEL, 0, end, 0, 0, 0, 0)
            var jmp: u64 = node(p, I_INSTR, get(p, arms[j], 1), word_ref(p, "jmp"), word_ref(p, "jmp <fin du match>"), lab, NONE, P_NONE_D)
            out = append(p, out, jmp)
        }
    }
    return append(p, out, ir_label(c, end))
}

// @threaded, après le bras j (sema._thread_tail) : le test de la boucle (sortie s'il est faux ; le
// dernier saut loop_test), les instructions avant le match (une déclaration devient l'affectation de
// sa valeur), puis l'aiguillage, sous sa propre table
fn thread_tail(c: ptr<C>, st: u64, loop: u64, k: u64, d: u64, ar: ptr<Arms>, tlabel: u64, j: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = lower_block(c, get(p, loop, 6))  // le latch (vide pour un while)
    c[0].at = NONE
    c[0].origin = NONE
    var cond: u64 = get(p, loop, 4)
    focus(c, cond)
    c[0].lend[d] = 1
    var test: u64 = cond_jumps(c, normalize(p, cond, 0), label_ref(c, "end", k), 0, word_ref(p, "fin de boucle (test répliqué)"), NONE)
    var lastj: u64 = NIL
    var x: u64 = test
    while (x != NIL) {
        if (get(p, x, 0) == I_BR0 || get(p, x, 0) == I_BR1) {
            lastj = x
        }
        x = get(p, x, 7)
    }
    if (lastj != NIL) {
        set(p, get(p, lastj, 4), 5, 1)         // loop_test, sur l'opérande label
    }
    out = append(p, out, test)
    var s: u64 = get(p, loop, 5)
    while (s != NIL && s != st) {
        if (get(p, s, 0) == N_VARDECL) {
            if (get(p, s, 4) != NIL) {
                var name: u64 = node(p, N_NAME, get(p, s, 1), get(p, s, 2), 0, 0, 0, 0)
                var asg: u64 = node(p, N_ASSIGN, get(p, s, 1), word_ref(p, ""), 0, name, get(p, s, 4), 0)
                out = append(p, out, lower_stmt(c, asg, NONE, P_LOOP))
            }
        } else {
            var pos: u64 = vget(&c[0].pos, s)
            out = append(p, out, lower_stmt(c, s, pos, pos))
        }
        s = get(p, s, 7)
    }
    // l'aiguillage : fn.pos laissé par la dernière instruction recopiée, sans _focus
    return append(p, out, match_dispatch(c, st, ar, tlabel, j))
}

fn suffixed(p: ptr<P>, r: u64, s: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    put_ref(p, r)
    put_str(p, s)
    return since(p, m)
}

fn lower_loop(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var k: u64 = c[0].loop_count
    var label: u64 = label_ref(c, "loop", k)
    c[0].loop_count += 1
    if (c[0].depth == 32) {
        unsupported("plus de 32 boucles imbriquées")
    }
    var d: u64 = c[0].depth
    c[0].lk[d] = k
    c[0].lend[d] = 0
    c[0].lnext[d] = 0
    c[0].depth += 1
    var src_last: u64 = last_of(p, get(p, st, 5))
    var threaded: u64 = 0
    var saved_m: u64 = c[0].thr_match
    var saved_l: u64 = c[0].thr_loop
    var saved_k: u64 = c[0].thr_k
    var saved_d: u64 = c[0].thr_d
    if (get(p, st, 3) == 1 && src_last != NIL && get(p, src_last, 0) == N_MATCH) {
        threaded = 1
        c[0].thr_match = src_last
        c[0].thr_loop = st
        c[0].thr_k = k
        c[0].thr_d = d
    }
    var body: u64 = lower_block(c, get(p, st, 5))
    c[0].thr_match = saved_m
    c[0].thr_loop = saved_l
    c[0].thr_k = saved_k
    c[0].thr_d = saved_d
    c[0].depth -= 1
    var switch: u64 = 0
    if (threaded == 0 && src_last != NIL && get(p, src_last, 0) == N_MATCH) {
        switch = 1
    }
    if (switch == 1) {                              // une boucle de match : d'un bras au suivant, ce qui précède le match aussi
        var first: u64 = body
        while (first != NIL && !(instr_kind(p, first) && is_dispatch(p, first))) {
            first = get(p, first, 7)
        }
        if (first != NIL) {
            mark_dispatch(p, body, first)
        }
    }
    var tail_from: u64 = last_of(p, body)      // ... et le latch et le test (après le corps)
    if (c[0].lnext[d] == 1) {
        body = append(p, body, ir_label(c, label_ref(c, "next", k)))
    }
    body = append(p, body, lower_block(c, get(p, st, 6)))
    c[0].at = NONE                             // le test : à la fin du corps
    if (a_always(p, get(p, st, 4))) {         // quittée par return ou break : jmp sans condition
        var wc: u64 = get(p, st, 4)
        var at: u64 = get(p, wc, 1)
        if (get(p, wc, 0) != N_COND || at == 0) {
            at = get(p, st, 1)
        }
        var back: u64 = node(p, O_LABEL, 0, label, 0, 0, 0, 0)
        body = append(p, body, node(p, I_INSTR, at, word_ref(p, "jmp"), word_ref(p, "jmp <début de boucle>"), back, NONE, P_NONE))
        check_expects(p, st)
        var forever: u64 = node(p, I_LOOP, get(p, st, 1), label, loop_role(p, st), body, loop_expects(p, st), 0)
        if (c[0].lend[d] == 1) {
            set(p, forever, 7, ir_label(c, label_ref(c, "end", k)))
        }
        return forever
    }
    var cond: u64 = normalize(p, get(p, st, 4), 0)
    var last: u64 = cond
    while (get(p, last, 0) == N_BOOLOP && op_is(p, last, "&&")) {
        last = get(p, last, 5)
    }
    if (get(p, last, 0) == N_BOOLOP) {
        unsupported("une condition de boucle finie par ||")
    }
    focus(c, get(p, st, 4))
    var end_label: u64 = label_ref(c, "end", k)
    body = append(p, body, cond_jumps(c, cond, label, 1, word_ref(p, "début de boucle"), end_label))
    if (switch == 1) {
        if (tail_from == NIL) {
            mark_dispatch(p, body, NIL)
        } else {
            mark_dispatch(p, get(p, tail_from, 7), NIL)
        }
    }
    check_expects(p, st)
    var out: u64 = node(p, I_LOOP, get(p, st, 1), label, loop_role(p, st), body, loop_expects(p, st), 0)
    if (c[0].lend[d] == 1 || get(p, cond, 0) == N_BOOLOP) {
        set(p, out, 7, ir_label(c, end_label))
    }
    return out
}

fn lower_break(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (c[0].depth == 0) {
        unsupported("break hors d'une boucle")
    }
    var d: u64 = c[0].depth - 1
    var target: u64 = NIL
    var text: slice<u8> = "jmp <break: après la boucle>"
    var origin: slice<u8> = "break"
    if (get(p, st, 0) == N_BREAK) {
        c[0].lend[d] = 1
        target = label_ref(c, "end", c[0].lk[d])
    } else {
        c[0].lnext[d] = 1
        target = label_ref(c, "next", c[0].lk[d])
        text = "jmp <continue: test de la boucle>"
        origin = "continue"
    }
    var lab: u64 = node(p, O_LABEL, 0, target, 0, 0, 0, 0)
    return node(p, I_INSTR, get(p, st, 1), word_ref(p, "jmp"), word_ref(p, text), lab, word_ref(p, origin), P_NONE)
}

fn lower_assign(c: ptr<C>, st: u64, target: u64, op: u64, value: u64) -> u64 {
    var got: u64 = lower_assign_in(c, st, target, op, value)
    if (c[0].short == 1) {
        c[0].short = 0
        return NIL
    }
    return got
}

fn lower_assign_in(c: ptr<C>, st: u64, target: u64, op: u64, value: u64) -> u64 {
    var out: u64 = lower_assign_body(c, st, target, op, value)
    if (is_kind(c[0].p, value, N_ATOMIC)) {    // exprs.Lowerer.atomic ne les rend pas : pris jusqu'au bout
        c[0].itemps = 0
        c[0].nsc = 0
        return out
    }
    release_index_temps(c)                     // ses adresses : jusqu'à la fin de l'instruction
    return out
}

fn lower_assign_body(c: ptr<C>, st: u64, target: u64, op: u64, value: u64) -> u64 {
    var p: ptr<P> = c[0].p
    c[0].out = NIL
    c[0].line = get(p, st, 1)
    c[0].origin = stmt_text(p, st)
    var e: u64 = value
    var o: slice<u8> = text_of(p, op)
    c[0].nmem = 0
    if (o.len != 0 && is_kind(p, target, N_INDEX)) {
        narrow_pre(c, target)                  // x op= v : indexed(BinOp(x, v))
    }
    narrow_pre(c, value)
    if (is_kind(p, value, N_ATOMIC)) {
        lower_atomic(c, target, o, value)
        section_mark(c, value)
        return c[0].out
    }
    if (word_is(o, "copy")) {
        x_struct_copy(c, target, value)
        return c[0].out
    }
    if (is_kind(p, target, N_INDEX)) {
        lower_store(c, target, op, value)
        return c[0].out
    }
    if (o.len > 0) {
        e = node(p, N_BINOP, 0, op, 0, target, value, 0)
    }
    var tv: u64 = var_of(c, target)
    c[0].xty = c[0].vkind[tv]
    x_check(c, e, c[0].xty)
    e = x_indexed(c, e)
    value = x_indexed(c, value)
    if (c[0].slot[tv] != NONE && int_bits(p, c[0].xty) < 64) {  // étroite en mémoire : calculée, étendue, rangée
        var ntmp: u64 = temp(c)
        gen_typed(c, unspill(c, e), ntmp)
        raw2(c, "mov", slot_op(c, tv), reg_op(p, ntmp, 64))
        release(c, ntmp)
        return c[0].out
    }
    if (c[0].slot[tv] != NONE) {               // en mémoire : un store (exprs.Lowerer.store)
        var mem: u64 = slot_op(c, tv)
        var rhs: u64 = unspill(c, value)
        var direct: u64 = 0
        if (is_kind(p, rhs, N_NAME) || (is_kind(p, rhs, N_IMM) && fits32(p, rhs))) {
            direct = 1
        }
        var m: slice<u8> = "mov"
        if (word_is(o, "+")) {
            m = "add"
        } else if (word_is(o, "-")) {
            m = "sub"
        } else if (word_is(o, "&")) {
            m = "and"
        } else if (word_is(o, "|")) {
            m = "or"
        } else if (word_is(o, "^")) {
            m = "xor"
        } else if (o.len > 0) {
            direct = 0
        }
        if (direct == 1) {
            emit2(c, m, mem, operand(c, rhs))
            return c[0].out
        }
        var tmp: u64 = temp(c)
        gen_int(c, unspill(c, e), tmp)
        emit2(c, "mov", slot_op(c, tv), reg_op(p, tmp, 64))
        release(c, tmp)
        return c[0].out
    }
    e = unspill(c, e)
    gen_typed(c, e, reg_of(c, target))         // exprs.Lowerer.gen_typed
    return c[0].out
}

// @copy a = b : l'affectation d'une struct entière
fn copy_assign(p: ptr<P>, st: u64) -> bool {
    var o: slice<u8> = text_of(p, get(p, st, 2))
    return word_is(o, "copy")
}

// la struct de p[i], p un ptr<S> de la fonction, sans champ (exprs.struct_of) ; refusé sinon
fn copied_struct(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (is_kind(p, e, N_INDEX) && get(p, e, 3) == NONE && arr_index(c, get(p, e, 2)) != NONE) {
        var la: u64 = arr_index(c, get(p, e, 2))   // it[0] d'une struct tenue (structvars) : son tableau
        var lst: u64 = struct_named(p, c[0].lelem[la])
        if (lst == NONE) {
            unsupported("@copy hors de p[i] = q[j] d'un ptr<struct>")
        }
        return lst
    }
    if (!is_kind(p, e, N_INDEX) || get(p, e, 3) != NONE || is_view(p, e) || is_gview(p, e) || arr_index(c, get(p, e, 2)) != NONE) {
        unsupported("@copy hors de p[i] = q[j] d'un ptr<struct>")
    }
    var bv: u64 = vindex(c, get(p, e, 2))
    if (bv == NONE) {
        unsupported("@copy hors de p[i] = q[j] d'un ptr<struct>")
    }
    var ck: u64 = alias_kind(c, get(p, e, 2))
    if (ck == NONE) {
        ck = c[0].vkind[bv]
    }
    var st: u64 = struct_named(p, ptr_elem(p, ck))
    if (st == NONE) {
        unsupported("@copy hors de p[i] = q[j] d'un ptr<struct>")
    }
    return st
}

// les morceaux d'une copie de size octets (exprs.copy_plan) : le k-ième, sa largeur (0 : fini)
fn copy_piece(size: u64, k: u64, off: ptr<u64>) -> u64 {
    var at: u64 = 0
    var j: u64 = 0
    var n: u64 = 32
    while (n > 0) {
        while (size - at >= n) {
            if (j == k) {
                off[0] = at
                return n
            }
            at += n
            j += 1
        }
        n = n >> 1
    }
    return 0
}

// @copy p[i] = q[j] : la struct par morceaux, les plus larges d'abord (exprs.struct_copy) : ymm 32
// octets, xmm 16, puis 8 / 4 / 2 / 1 par un registre entier ; la première lecture : copy=taille
fn x_struct_copy(c: ptr<C>, target: u64, value: u64) {
    var p: ptr<P> = c[0].p
    var st: u64 = copied_struct(c, target)
    if (copied_struct(c, value) != st) {
        unsupported("@copy entre deux structs différentes")
    }
    var size: u64 = struct_size(p, st)
    var off: u64 = 0
    var np: u64 = 0
    while (copy_piece(size, np, &off) != 0) {
        np += 1
    }
    var m: u64 = mark(p)
    put_ref(p, c[0].origin)
    put_str(p, "  [struct ")
    put_ref(p, get(p, st, 2))
    put_str(p, " : ")
    put_number(p, size)
    put_str(p, " o en ")
    put_number(p, np)
    put_str(p, " morceau(x), ")
    for (var k: u64 = 0; k < np; k += 1) {
        if (k > 0) {
            put_str(p, " + ")
        }
        put_number(p, copy_piece(size, k, &off))
        put_str(p, " o")
    }
    put_byte(p, ']')
    c[0].origin = since(p, m)
    c[0].whole = 1
    var dst: u64 = index_mem(c, target)
    var src: u64 = index_mem(c, value)
    c[0].whole = 0
    var gpr: u64 = NONE
    var first: u64 = 1
    for (var k: u64 = 0; k < np; k += 1) {
        var n: u64 = copy_piece(size, k, &off)
        var rn: u64 = 16                       // ymm0 / xmm0 : aucune autre valeur vecteur ici
        var code: u64 = 7
        var mn: slice<u8> = "vmovups"
        if (n == 32) {
            code = 8
            c[0].uses_ymm = 1
        } else if (n < 16) {
            if (gpr == NONE) {
                gpr = temp(c)
            }
            rn = gpr
            mn = "mov"
            code = 1
            if (n == 4) {
                code = 3
            } else if (n == 2) {
                code = 4
            } else if (n == 1) {
                code = 5
            }
        }
        var sm: u64 = operand(c, src)
        set(p, sm, 3, get(p, sm, 3) + off)
        set(p, sm, 4, code)
        if (first == 1) {
            set(p, sm, 1, get(p, sm, 1) | (size << 16))   // copy=taille (copies_per_iter)
            first = 0
        }
        raw2(c, mn, reg_op(p, rn, n * 8), sm)
        var dm: u64 = operand(c, dst)
        set(p, dm, 3, get(p, dm, 3) + off)
        set(p, dm, 4, code)
        raw2(c, mn, dm, reg_op(p, rn, n * 8))
    }
    if (gpr != NONE) {
        release(c, gpr)
    }
}

// --- les opérations atomiques (exprs.Lowerer.atomic) : x86 -------------------------------------

// ok = cas(c[i], e, n) (exprs.Lowerer.cas) : lock cmpxchg [m], n ; si [m] == rax, [m] = n (ZF = 1),
// sinon rax = [m] ; ok : sete (overflow_flag, movzx après)
fn x_cas(c: ptr<C>, cell: u64, result: u64) {
    var p: ptr<P> = c[0].p
    var busy: u64 = (1 << R_AX) & (c[0].temps ^ 0xFFFFFFFFFFFFFFFF)
    c[0].temps = c[0].temps | busy
    var expected: u64 = get(p, cell, 7)
    var nw: u64 = get(p, expected, 7)
    if (((cell_regs(c, cell) | cell_regs(c, expected) | cell_regs(c, nw)) & (1 << R_AX)) != 0) {
        unsupported("un argument de cas dans rax, que cmpxchg prend")
    }
    var mem: u64 = atomic_cell(c, cell)
    gen_int(c, unspill(c, expected), R_AX)
    var n: u64 = unspill(c, nw)
    var src: u64 = NONE
    if (is_kind(p, n, N_NAME)) {
        src = reg_of(c, n)
    } else {
        src = temp(c)
        gen_int(c, n, src)
    }
    raw2(c, "lock cmpxchg", mem, reg_op(p, src, 64))
    if (!is_kind(p, n, N_NAME)) {
        release(c, src)
    }
    if (result != NIL) {
        var home: u64 = unspill(c, result)
        var dest: u64 = NONE
        if (is_kind(p, home, N_NAME)) {
            dest = reg_of(c, home)
        } else {
            dest = temp(c)
        }
        var low: u64 = reg_op(p, dest, 8)
        set(p, low, 4, 1)                      // overflow_flag : fn.defined.add (setcc garde le reste, movzx le jette)
        raw1(c, "sete", low)
        raw2(c, "movzx", reg_op(p, dest, 32), reg_op(p, dest, 8))
        if (!is_kind(p, home, N_NAME)) {
            var hm: u64 = operand(c, home)
            set(p, hm, 4, 1)
            raw2(c, "mov", hm, reg_op(p, dest, 64))
            release(c, dest)
        }
    }
    c[0].temps = c[0].temps & (busy ^ 0xFFFFFFFFFFFFFFFF)
}

// c[i] : son adresse, qword ; mark 1 : atomic=1 (une lecture, une écriture que les autres cœurs voient entière)
fn atomic_cell(c: ptr<C>, cell: u64) -> u64 {
    var mem: u64 = operand(c, unspill(c, index_mem(c, cell)))
    set(c[0].p, mem, 4, 1)
    return mem
}

// les registres que lit c[i] (exprs.Lowerer.reads) : sa base, les variables de son indice
fn cell_regs(c: ptr<C>, cell: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var vs: u64 = reads(c, cell)
    var out: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if ((vs & (1 << v)) != 0 && c[0].vreg[v] != NONE && c[0].slot[v] == NONE) {
            out = out | (1 << c[0].vreg[v])
        }
    }
    return out
}

// v (une variable, une constante, déjà déchargée) dans un opérande d'écriture : imm32, son registre, ou un temporaire
fn atomic_value_store(c: ptr<C>, mn: slice<u8>, mem: u64, value: u64) {
    var p: ptr<P> = c[0].p
    if (is_kind(p, value, N_IMM) && fits32(p, value)) {
        raw2(c, mn, mem, imm_op(p, get(p, value, 2), get(p, value, 3)))
    } else if (is_kind(p, value, N_NAME)) {
        raw2(c, mn, mem, reg_op(p, reg_of(c, value), 64))
    } else {
        var tmp: u64 = temp(c)
        gen_int(c, value, tmp)
        raw2(c, mn, mem, reg_op(p, tmp, 64))
        release(c, tmp)
    }
}

// le rôle d'une boucle engendrée (lock(m[i]) { } : "prise du verrou"...), 0 sinon ; IrLoop.role
fn loop_role(p: ptr<P>, st: u64) -> u64 {
    if (get(p, st, 0) != N_LOOP) {
        return 0
    }
    var r: u64 = get(p, st, 2)
    if (r == NIL || r == 0) {
        return 0
    }
    var rt: slice<u8> = text_of(p, r)
    if (rt.len == 0) {
        return 0
    }
    return r
}

// lock(m[i]) { } : l'instruction qui prend (section="acquire", 4) ou rend (section="release", 8) le
// verrou, la dernière atomique ou lock ... (exprs.Lowerer.atomic, aarch64.marked) ; sur son opérande
// mémoire, au-dessus de la marque atomic / consume
fn section_mark(c: ptr<C>, e: u64) {
    var p: ptr<P> = c[0].p
    var role: u64 = get(p, e, 5)
    if (role == 0 || role == NIL || c[0].short == 1) {
        return
    }
    var rt: slice<u8> = text_of(p, role)
    var bit: u64 = 0
    if (word_is(rt, "acquire")) {
        bit = 4
    } else if (word_is(rt, "release")) {
        bit = 8
    } else {
        unsupported("une section de verrou d'un autre rôle")
    }
    var found: u64 = NIL
    var k: u64 = c[0].out
    while (k != NIL) {
        if (get(p, k, 0) == I_INSTR) {
            var mn: slice<u8> = text_of(p, get(p, k, 2))
            var locked: u64 = 0
            if (mn.len > 5 && mn[0] == 'l' && mn[1] == 'o' && mn[2] == 'c' && mn[3] == 'k' && mn[4] == ' ') {
                locked = 1
            }
            var o: u64 = get(p, k, 4)
            while (o != NIL) {
                if (get(p, o, 0) == O_MEM && ((get(p, o, 1) & 3) == 1 || locked == 1)) {
                    found = o
                }
                o = get(p, o, 7)
            }
        }
        k = get(p, k, 7)
    }
    if (found == NIL) {
        unsupported("une section de verrou sans instruction atomique")
    }
    set(p, found, 1, get(p, found, 1) | bit)
}

// la dernière instruction émise : atomic=1 (mark 1) ou consume=1 (mark 2), sur son opérande mémoire
fn atomic_mark(c: ptr<C>, mark: u64) {
    var p: ptr<P> = c[0].p
    var last: u64 = c[0].out
    while (last != NIL && get(p, last, 7) != NIL) {
        last = get(p, last, 7)
    }
    var o: u64 = get(p, last, 4)
    while (o != NIL) {
        if (get(p, o, 0) == O_MEM) {
            set(p, o, 1, mark)
        }
        o = get(p, o, 7)
    }
}

fn lower_atomic(c: ptr<C>, target: u64, o: slice<u8>, e: u64) {
    var p: ptr<P> = c[0].p
    if (c[0].short == 1) {
        return
    }
    var fname: slice<u8> = text_of(p, get(p, e, 2))
    var ord: slice<u8> = text_of(p, get(p, e, 3))
    var result: u64 = NIL
    if (is_kind(p, target, N_NAME)) {
        result = target
    } else if (!is_kind(p, target, N_VALUES) || get(p, target, 4) != NIL) {
        unsupported("le résultat d'une opération atomique ailleurs que dans une variable")
    }
    if (o.len > 0) {
        unsupported("le résultat d'une opération atomique dans x op= ...")
    }
    if (word_is(fname, "fence")) {
        if (result != NIL) {
            unsupported("fence() qui rend quelque chose")
        }
        if (word_is(ord, "seq_cst")) {         // acquire, release : x86 garde cet ordre
            emit(c, "mfence", NIL)
        }
        return
    }
    if (word_is(fname, "pause")) {
        if (result != NIL) {
            unsupported("pause() qui rend quelque chose")
        }
        emit(c, "pause", NIL)
        return
    }
    var known: u64 = 0
    if (word_is(fname, "atomic_load") || word_is(fname, "atomic_store") || word_is(fname, "atomic_add") || word_is(fname, "atomic_swap") || word_is(fname, "cas")) {
        known = 1
    }
    if (known == 0) {
        unsupported("cette opération atomique (cas, rc_inc, rc_dec, stack_*)")
    }
    if (word_is(fname, "atomic_store") && result != NIL) {
        unsupported("atomic_store qui rend quelque chose")
    }
    if (word_is(fname, "atomic_load") && result == NIL) {
        unsupported("atomic_load sans variable pour son résultat")
    }
    var cell: u64 = get(p, e, 4)
    if (!is_kind(p, cell, N_INDEX)) {
        unsupported("une opération atomique sur autre chose qu'un élément c[i]")
    }
    var elem: u64 = index_elem(c, cell)
    var et: slice<u8> = text_of(p, elem)
    if (!word_is(et, "u64") && !word_is(et, "i64")) {
        unsupported("une opération atomique sur un élément qui n'est pas u64 / i64")
    }
    c[0].xty = elem
    var arg: u64 = get(p, cell, 7)
    while (arg != NIL) {
        if (!is_kind(p, arg, N_NAME) && !is_kind(p, arg, N_IMM)) {
            unsupported("un argument d'opération atomique qui n'est ni une variable ni une constante")
        }
        x_check(c, arg, elem)
        arg = get(p, arg, 7)
    }
    if (result != NIL) {
        var rk: slice<u8> = text_of(p, c[0].vkind[var_of(c, result)])
        if (word_is(fname, "cas")) {
            if (!word_is(rk, "bool")) {
                unsupported("le résultat de cas dans une variable qui n'est pas un bool")
            }
        } else if (!word_is(rk, "u64") && !word_is(rk, "i64")) {
            unsupported("le résultat d'une opération atomique dans une variable qui n'est pas u64 / i64")
        }
    }
    if (word_is(fname, "cas")) {
        x_cas(c, cell, result)
        return
    }
    var mem: u64 = atomic_cell(c, cell)
    if (word_is(fname, "atomic_load")) {
        var home: u64 = unspill(c, result)
        var dest: u64 = NONE
        if (is_kind(p, home, N_NAME)) {
            dest = reg_of(c, home)
        } else {
            dest = temp(c)
        }
        raw2(c, "mov", reg_op(p, dest, 64), mem)
        if (word_is(ord, "consume")) {
            atomic_mark(c, 2)
        } else {
            atomic_mark(c, 1)
        }
        if (!is_kind(p, home, N_NAME)) {
            finish_reg(c, result, dest, 0)
            release(c, dest)
        }
        return
    }
    var value: u64 = unspill(c, get(p, cell, 7))
    if (word_is(fname, "atomic_store")) {
        if (!word_is(ord, "seq_cst")) {        // relaxed, release : un mov (TSO garde l'ordre des stores)
            atomic_value_store(c, "mov", mem, value)
            atomic_mark(c, 1)
            return
        }
        var xt: u64 = temp(c)                  // seq_cst : lock xchg, une barrière complète
        gen_int(c, value, xt)
        raw2(c, "lock xchg", mem, reg_op(p, xt, 64))
        release(c, xt)
        return
    }
    if (word_is(fname, "atomic_add") && result == NIL) {
        atomic_value_store(c, "lock add", mem, value)
        return
    }
    var in_place: u64 = 0
    var rhome: u64 = NIL
    if (result != NIL) {
        rhome = unspill(c, result)
        if (is_kind(p, rhome, N_NAME) && (cell_regs(c, cell) & (1 << reg_of(c, rhome))) == 0) {
            in_place = 1
        }
    }
    var dst: u64 = NONE
    if (in_place == 1) {
        dst = reg_of(c, rhome)
    } else {
        dst = temp(c)
    }
    gen_int(c, value, dst)
    if (word_is(fname, "atomic_add")) {
        raw2(c, "lock xadd", mem, reg_op(p, dst, 64))   // dst : la valeur d'avant
    } else {
        raw2(c, "lock xchg", mem, reg_op(p, dst, 64))
    }
    if (in_place == 0) {
        if (result != NIL) {
            finish_reg(c, result, dst, 0)
        }
        release(c, dst)
    }
}

// p[i] op= value (exprs.Lowerer.assign puis store) : l'élément a son type
fn lower_store(c: ptr<C>, target: u64, op: u64, value: u64) {
    var p: ptr<P> = c[0].p
    var o: slice<u8> = text_of(p, op)
    var ty: u64 = index_elem(c, target)
    c[0].xty = ty
    x_check(c, node(p, N_BINOP, 0, op, 0, target, value, 0), ty)
    var mem: u64 = x_indexed(c, target)
    var val: u64 = unspill(c, x_indexed(c, value))
    var ev: u64 = val
    if (o.len > 0) {
        ev = node(p, N_BINOP, 0, op, 0, mem, val, 0)
    }
    var width: u64 = int_bits(p, ty)
    if (width < 64) {                          // étroit : calculé dans un registre, rangé par sa vue basse
        if (o.len == 0 && is_kind(p, val, N_IMM)) {
            raw2(c, "mov", operand(c, mem), imm_op(p, get(p, val, 2) & ((1 << width) - 1), 0))
            return
        }
        var held: u64 = held_low(c, ev, width)
        if (held != NONE) {
            raw2(c, "mov", operand(c, mem), reg_op(p, held, width))
            return
        }
        var tmp: u64 = temp(c)
        gen_typed(c, ev, tmp)
        raw2(c, "mov", operand(c, mem), reg_op(p, tmp, width))
        release(c, tmp)
        return
    }
    var direct: u64 = 0
    if (is_kind(p, val, N_NAME) || (is_kind(p, val, N_IMM) && fits32(p, val))) {
        direct = 1
    }
    var m: slice<u8> = "mov"
    if (word_is(o, "+")) {
        m = "add"
    } else if (word_is(o, "-")) {
        m = "sub"
    } else if (word_is(o, "&")) {
        m = "and"
    } else if (word_is(o, "|")) {
        m = "or"
    } else if (word_is(o, "^")) {
        m = "xor"
    } else if (o.len > 0) {
        direct = 0
    }
    if (direct == 1) {
        var dst: u64 = operand(c, mem)
        if (is_kind(p, val, N_IMM)) {
            set(p, dst, 4, 1)                  // qword : une constante n'a pas de taille
        }
        emit2(c, m, dst, operand(c, val))
        return
    }
    var tmp2: u64 = temp(c)
    gen_int(c, ev, tmp2)
    emit2(c, "mov", operand(c, mem), reg_op(p, tmp2, 64))
    release(c, tmp2)
}

// le registre dont les bits bas sont la valeur étroite à ranger : une variable entière, ou sa
// conversion vers un type au moins aussi large que l'élément (held_low)
fn held_low(c: ptr<C>, value: u64, width: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var v: u64 = value
    if (is_kind(p, v, N_CONVERT)) {
        if (int_bits(p, get(p, v, 2)) < width) {
            return NONE
        }
        v = get(p, v, 4)
    }
    if (!is_kind(p, v, N_NAME)) {
        return NONE
    }
    return reg_of(c, v)
}

// q = a / b, r = a % b (exprs.Lowerer.divide) : par 2^k un décalage ou un and ; par une autre
// constante une multiplication par un nombre magique ; sinon div, le dividende dans rdx:rax
fn lower_divide(c: ptr<C>, st: u64, target: u64, op: u64, a: u64, b: u64) -> u64 {
    var got: u64 = lower_divide_in(c, st, target, op, a, b)
    release_index_temps(c)                     // a[i] = x / d : son adresse (le finally de Lowerer)
    if (c[0].short == 1) {
        c[0].short = 0
        return NIL
    }
    return got
}

fn lower_divide_in(c: ptr<C>, st: u64, target: u64, op: u64, a: u64, b: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var quotient: u64 = 0
    var dop_text: slice<u8> = text_of(p, op)
    if (word_is(dop_text, "/")) {
        quotient = 1
    }
    if (!(is_kind(p, a, N_NAME) || is_kind(p, a, N_IMM) || is_kind(p, a, N_INDEX)) || !(is_kind(p, b, N_NAME) || is_kind(p, b, N_IMM) || is_kind(p, b, N_INDEX))) {
        unsupported("une division sur autre chose que des variables, des constantes et des p[i]")
    }
    var ty: u64 = NONE
    if (is_kind(p, target, N_INDEX)) {         // a[i] = x / y : le type de l'élément
        ty = index_elem(c, target)
    } else {
        ty = c[0].vkind[var_of(c, target)]
    }
    c[0].xty = ty
    x_check(c, a, ty)
    x_check(c, b, ty)
    var sgn: bool = x_signed(p, ty)
    if (is_kind(p, b, N_IMM)) {
        var d: u64 = get(p, b, 2)
        if (d == 0) {
            unsupported("une division par zéro")
        }
        if (get(p, b, 3) == 0 && (d & (d - 1)) == 0 && !sgn) {      // par 2^k : shr ou and, comme une affectation
            var value: u64 = NIL
            if (quotient == 1) {
                var k: u64 = 0
                while ((d >> k) != 1) {
                    k += 1
                }
                value = node(p, N_BINOP, 0, word_ref(p, ">>"), 0, a, imm_node(p, k, 0), 0)
            } else {
                value = node(p, N_BINOP, 0, word_ref(p, "&"), 0, a, imm_node(p, d - 1, 0), 0)
            }
            return lower_assign_in(c, st, target, word_ref(p, ""), value)
        }
    }
    c[0].out = NIL
    c[0].line = get(p, st, 1)
    c[0].origin = stmt_text(p, st)
    var busy: u64 = ((1 << R_AX) | (1 << R_DX)) & (c[0].temps ^ 0xFFFFFFFFFFFFFFFF)
    c[0].temps = c[0].temps | busy             // avant les adresses : un indice dans rax serait perdu (#755)
    var ua: u64 = unspill(c, x_indexed(c, a))
    var ub: u64 = unspill(c, x_indexed(c, b))
    var tmp: u64 = NONE
    var tmp2: u64 = NONE
    var result: u64 = NONE
    if (is_kind(p, ub, N_NAME) && (reg_of(c, ub) == R_AX || reg_of(c, ub) == R_DX)) {
        unsupported("un diviseur dans rax ou rdx")
    }
    var norm: u64 = 0
    if (is_kind(p, ub, N_IMM) && get(p, ub, 3) == 0 && !sgn) {
        result = divide_by_constant(c, quotient, ua, get(p, ub, 2), &tmp)
    } else if (is_kind(p, ub, N_IMM) && sgn && (get(p, ub, 3) != 0 || (get(p, ub, 2) >> 63) == 0)) {
        result = divide_signed_by_constant(c, quotient, ua, get(p, ub, 2), get(p, ub, 3), &tmp, &tmp2, &norm)
    } else {
        if (int_bits(p, ty) <= 32) {
            c[0].w32 = 1                       // div ecx : plus court que div rcx
        }
        gen_int(c, ua, R_AX)
        var dop: u64 = NIL
        if (is_kind(p, ub, N_NAME)) {
            dop = reg_op(p, reg_of(c, ub), 64)
        } else if (is_kind(p, ub, N_IMM) || (is_kind(p, ub, I_MEM) && get(p, ub, 6) != NONE)) {
            tmp = temp(c)                      // une constante négative, un élément étroit : dans un temporaire
            gen_int(c, ub, tmp)
            dop = reg_op(p, tmp, 64)
        } else if (is_kind(p, ub, I_MEM)) {    // div qword [p + i*8], dword en 32 bits
            dop = operand(c, ub)
            if (c[0].w32 == 1) {
                set(p, dop, 4, 3)
            } else {
                set(p, dop, 4, 1)
            }
        } else {
            dop = operand(c, ub)               // en mémoire : div qword [rsp + ...]
        }
        if (sgn && c[0].w32 == 1) {
            emit(c, "cdq", NIL)
        } else if (sgn) {
            emit(c, "cqo", NIL)
        } else {
            raw2(c, "xor", reg_op(p, R_DX, 32), reg_op(p, R_DX, 32))
        }
        if (sgn) {
            emit(c, "idiv", dop)
        } else {
            emit(c, "div", dop)
        }
        c[0].w32 = 0
        result = R_DX
        if (quotient == 1) {
            result = R_AX
        }
        if (sgn && int_bits(p, ty) < 64) {
            norm = 1
        }
    }
    c[0].w32 = 0
    if (c[0].short == 0) {
        finish_reg(c, target, result, norm)
    }
    if (tmp != NONE) {
        release(c, tmp)
    }
    if (tmp2 != NONE) {
        release(c, tmp2)
    }
    c[0].temps = c[0].temps & (busy ^ 0xFFFFFFFFFFFFFFFF)
    return c[0].out
}

// target = le registre src
// target = src, le registre du résultat ; norm : ramené à la forme de son type (finish_reg)
fn finish_reg(c: ptr<C>, target: u64, src: u64, norm: u64) {
    var p: ptr<P> = c[0].p
    if (is_kind(p, target, N_INDEX)) {         // a[i] : son adresse d'abord, puis le résultat ramené et rangé
        var mem: u64 = index_mem(c, target)
        var mop: u64 = operand(c, mem)
        if (norm == 1) {
            x_normalize(c, c[0].xty, src, 1)
        }
        if (get(p, mem, 6) != NONE) {
            raw2(c, "mov", mop, reg_op(p, src, int_bits(p, get(p, mem, 6))))
        } else {
            set(p, mop, 4, 1)
            raw2(c, "mov", mop, reg_op(p, src, 64))
        }
        return
    }
    var tv: u64 = var_of(c, target)
    if (c[0].slot[tv] != NONE) {
        if (norm == 1) {
            x_normalize(c, c[0].xty, src, 1)
        }
        emit2(c, "mov", slot_op(c, tv), reg_op(p, src, 64))
        return
    }
    if (c[0].vreg[tv] != src) {
        emit2(c, "mov", reg_op(p, c[0].vreg[tv], 64), reg_op(p, src, 64))
    }
    if (norm == 1) {
        x_normalize(c, c[0].xty, c[0].vreg[tv], 1)
    }
}

// a / d, a % d non signés par une constante : q = haut(a * m) >> p, ou, quand m veut 65 bits,
// t = haut(a * m), q = (((a - t) >> 1) + t) >> (p - 1) ; a % d = a - q * d. Rend le registre du résultat.
// a / d, a % d signés par une constante, tronqués comme idiv (divide_signed_by_constant) ;
// rend le registre du résultat, norm à 1 s'il faut le ramener à son type
fn divide_signed_by_constant(c: ptr<C>, quotient: u64, a: u64, dv: u64, dneg: u64, tmp: ptr<u64>, tmp2: ptr<u64>, norm: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    var n: u64 = temp(c)
    tmp[0] = n
    gen_int(c, a, n)                           // étendu à 64 bits avec son signe
    if (c[0].short == 1) {
        return R_AX
    }
    var size: u64 = dv
    if (dneg != 0) {
        size = 0 - dv
    }
    if ((size & (size - 1)) == 0) {
        var k: u64 = 0
        while ((size >> k) != 1) {
            k += 1
        }
        if (quotient == 0 && k == 0) {
            raw2(c, "xor", reg_op(p, R_AX, 32), reg_op(p, R_AX, 32))
            return R_AX
        }
        if (k != 0) {
            raw2(c, "mov", reg_op(p, R_AX, 64), reg_op(p, n, 64))
            if (k > 1) {
                raw2(c, "sar", reg_op(p, R_AX, 64), imm_op(p, 63, 0))
            }
            raw2(c, "shr", reg_op(p, R_AX, 64), imm_op(p, 64 - k, 0))
            raw2(c, "add", reg_op(p, R_AX, 64), reg_op(p, n, 64))
        }
        if (quotient == 0) {                   // a - (a arrondi vers 0 à un multiple de d)
            if (k < 32) {
                raw2(c, "and", reg_op(p, R_AX, 64), imm_op(p, 0 - size, 1))
            } else {
                raw2(c, "shr", reg_op(p, R_AX, 64), imm_op(p, k, 0))
                raw2(c, "shl", reg_op(p, R_AX, 64), imm_op(p, k, 0))
            }
            raw2(c, "sub", reg_op(p, n, 64), reg_op(p, R_AX, 64))
            return n
        }
        var q: u64 = n
        if (k != 0) {
            q = R_AX
            raw2(c, "sar", reg_op(p, q, 64), imm_op(p, k, 0))
        }
        if (dneg != 0) {
            var wneg: u64 = c[0].w32
            c[0].w32 = 0
            emit(c, "neg", reg_op(p, q, 64))
            c[0].w32 = wneg
        }
        if (dneg != 0 && size == 1 && int_bits(p, c[0].xty) < 64) {
            norm[0] = 1
        }
        return q
    }
    var m: u64 = 0
    var shift: u64 = 0
    var q2: u64 = R_AX
    var sign: u64 = R_DX
    if (int_bits(p, c[0].xty) <= 32 && size < 0x80000000) {
        a_magic_signed(size, 32, &m, &shift)
        if (m < 0x80000000) {
            var o3: u64 = reg_op(p, R_AX, 64)
            set(p, o3, 7, reg_op(p, n, 64))
            set(p, get(p, o3, 7), 7, imm_op(p, m, 0))
            var w3: u64 = c[0].w32
            c[0].w32 = 0
            emit(c, "imul", o3)
            c[0].w32 = w3
        } else {
            raw2(c, "mov", reg_op(p, R_AX, 64), imm_op(p, m, 0))
            raw2(c, "imul", reg_op(p, R_AX, 64), reg_op(p, n, 64))
        }
        raw2(c, "sar", reg_op(p, R_AX, 64), imm_op(p, 32 + shift, 0))
    } else {
        a_magic_signed(size, 64, &m, &shift)
        var less: u64 = temp(c)
        if (c[0].short == 1) {
            return R_AX
        }
        tmp2[0] = less                         // pris jusqu'à la fin de la division (temps)
        raw2(c, "mov", reg_op(p, R_AX, 64), imm_op(p, m, 0))
        raw2(c, "mov", reg_op(p, less, 64), reg_op(p, n, 64))
        raw2(c, "sar", reg_op(p, less, 64), imm_op(p, 63, 0))
        raw2(c, "and", reg_op(p, less, 64), reg_op(p, R_AX, 64))
        var w4: u64 = c[0].w32
        c[0].w32 = 0
        emit(c, "mul", reg_op(p, n, 64))
        c[0].w32 = w4
        raw2(c, "sub", reg_op(p, R_DX, 64), reg_op(p, less, 64))
        if (shift != 0) {
            raw2(c, "sar", reg_op(p, R_DX, 64), imm_op(p, shift, 0))
        }
        q2 = R_DX
        sign = R_AX
    }
    raw2(c, "mov", reg_op(p, sign, 64), reg_op(p, n, 64))
    raw2(c, "sar", reg_op(p, sign, 64), imm_op(p, 63, 0))
    if (quotient == 1 && dneg != 0) {          // -(q - sign)
        raw2(c, "sub", reg_op(p, sign, 64), reg_op(p, q2, 64))
        return sign
    }
    raw2(c, "sub", reg_op(p, q2, 64), reg_op(p, sign, 64))
    if (quotient == 1) {
        return q2
    }
    if (size < 0x80000000) {
        var o5: u64 = reg_op(p, q2, 64)
        set(p, o5, 7, reg_op(p, q2, 64))
        set(p, get(p, o5, 7), 7, imm_op(p, size, 0))
        var w5: u64 = c[0].w32
        c[0].w32 = 0
        emit(c, "imul", o5)
        c[0].w32 = w5
    } else {
        raw2(c, "mov", reg_op(p, sign, 64), imm_op(p, size, 0))
        raw2(c, "imul", reg_op(p, q2, 64), reg_op(p, sign, 64))
    }
    raw2(c, "sub", reg_op(p, n, 64), reg_op(p, q2, 64))
    return n
}

fn divide_by_constant(c: ptr<C>, quotient: u64, a: u64, d: u64, tmp: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    var m: u64 = 0
    var shift: u64 = 0
    var fixup: u64 = magic_divisor(d, &m, &shift)
    var n: u64 = NONE
    if (quotient == 1 && is_kind(p, a, N_NAME) && int_bits(p, c[0].xty) == 64 && reg_of(c, a) != R_AX && reg_of(c, a) != R_DX) {
        n = reg_of(c, a)                       // mul le lit, rien ne l'écrit
    } else {
        n = temp(c)
        tmp[0] = n
        gen_int(c, a, n)
    }
    if (c[0].short == 1) {
        return R_AX
    }
    emit2(c, "mov", reg_op(p, R_AX, 64), imm_op(p, m, 0))
    emit(c, "mul", reg_op(p, n, 64))
    var q: u64 = R_DX
    if (fixup == 1) {
        emit2(c, "mov", reg_op(p, R_AX, 64), reg_op(p, n, 64))
        emit2(c, "sub", reg_op(p, R_AX, 64), reg_op(p, R_DX, 64))
        emit2(c, "shr", reg_op(p, R_AX, 64), imm_op(p, 1, 0))
        emit2(c, "add", reg_op(p, R_AX, 64), reg_op(p, R_DX, 64))
        q = R_AX
        shift -= 1
    }
    if (shift != 0) {
        emit2(c, "shr", reg_op(p, q, 64), imm_op(p, shift, 0))
    }
    if (quotient == 1) {
        return q
    }
    if (d < 0x80000000) {
        emit3(c, "imul", reg_op(p, q, 64), reg_op(p, q, 64), imm_op(p, d, 0))
    } else {
        var other: u64 = R_DX
        if (q == R_DX) {
            other = R_AX
        }
        emit2(c, "mov", reg_op(p, other, 64), imm_op(p, d, 0))
        emit2(c, "imul", reg_op(p, q, 64), reg_op(p, other, 64))
    }
    emit2(c, "sub", reg_op(p, n, 64), reg_op(p, q, 64))
    return n
}

// (hi:lo) / d sur 128 bits, bit à bit : le quotient dans qh:ql, rend le reste
fn udiv128(hi: u64, lo: u64, d: u64, qh: ptr<u64>, ql: ptr<u64>) -> u64 {
    var r: u64 = 0
    qh[0] = 0
    ql[0] = 0
    for (var i: u64 = 0; i < 128; i += 1) {
        var bit: u64 = 0
        if (i < 64) {
            bit = (hi >> (63 - i)) & 1
        } else {
            bit = (lo >> (127 - i)) & 1
        }
        var carry: u64 = r >> 63
        r = (r << 1) | bit
        var one: u64 = 0
        if (carry == 1 || r >= d) {
            r = r - d
            one = 1
        }
        qh[0] = (qh[0] << 1) | (ql[0] >> 63)
        ql[0] = (ql[0] << 1) | one
    }
    return r
}

// (m, p, fixup) d'une division non signée sur 64 bits par d, pas une puissance de deux
// (exprs.magic_divisor : Granlund et Montgomery)
fn magic_divisor(d: u64, m: ptr<u64>, shift: ptr<u64>) -> u64 {
    for (var k: u64 = 0; k < 64; k += 1) {
        var qh: u64 = 0
        var ql: u64 = 0
        var r: u64 = udiv128(1 << k, 0, d, &qh, &ql)    // 2^(64+k) / d
        var up: u64 = 0
        if (r != 0) {
            up = 1
        }
        if (qh != 0 || (ql == 0xFFFFFFFFFFFFFFFF && up == 1)) {
            break                              // m >= 2^64
        }
        // m * d - 2^(64+k) : 0 si d divise, sinon d - r
        if (up == 0 || d - r <= (1 << k)) {
            m[0] = ql + up
            shift[0] = k
            return 0
        }
    }
    var s: u64 = 0
    while (s < 64 && ((d - 1) >> s) != 0) {
        s += 1
    }
    var qh2: u64 = 0
    var ql2: u64 = 0
    var top: u64 = 0 - d                       // 2^s - d, s = 64 compris
    if (s < 64) {
        top = (1 << s) - d
    }
    udiv128(top, 0, d, &qh2, &ql2)
    m[0] = ql2 + 1
    shift[0] = s
    return 1
}

// les registres des variables qu'une expression lit (bits)
fn reg_reads(c: ptr<C>, e: u64) -> u64 {
    var out: u64 = 0
    var rd: u64 = reads(c, e)
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if ((rd & (1 << v)) != 0 && c[0].vreg[v] != NONE) {
            out = out | (1 << c[0].vreg[v])
        }
    }
    return out
}

// `x = f(a, b)` ou `f(a, b)` : les arguments dans les registres System V (une copie parallèle),
// call, le résultat depuis rax (exprs.lower_call, _load_register_args)
fn lower_call(c: ptr<C>, st: u64, call: u64, tv: u64) -> u64 {
    var out: u64 = lower_call_body(c, st, call, tv)
    release_index_temps(c)                     // les adresses des arguments : jusqu'après le call
    return out
}

fn lower_call_body(c: ptr<C>, st: u64, call: u64, tv: u64) -> u64 {
    var got: u64 = lower_call_in(c, st, call, tv)
    if (c[0].short == 1) {
        c[0].short = 0
        return NIL
    }
    return got
}

fn lower_call_in(c: ptr<C>, st: u64, call: u64, tv: u64) -> u64 {
    var p: ptr<P> = c[0].p
    c[0].out = NIL
    c[0].line = get(p, st, 1)
    c[0].origin = stmt_text(p, st)
    var stmt_origin: u64 = c[0].origin           // le call : l'origine de l'instruction, sans les notes des arguments
    var m: ptr<M> = c[0].m
    var g: u64 = fn_index(m, p, get(p, call, 2))
    if (g == NONE) {
        unsupported("un appel d'une fonction hors du module")
    }
    var kernel: u64 = 0
    if (g == m[0].sysg) {
        kernel = 1
    } else {
        extern_call_checked(p, m, g)
    }
    var gs: A
    var ga: ptr<A> = &gs
    var pa: [u64; 7]                           // les arguments : l'expression
    var np: u64 = 0
    var a: u64 = get(p, call, 4)
    var all_reads: u64 = 0
    while (a != NIL) {
        if (kernel == 1 && np == 7) {
            unsupported("syscall : le numéro et au plus 6 arguments")
        }
        if (kernel == 0 && (np == m[0].nparams[g] || np == 6)) {
            unsupported("un appel avec trop d'arguments")
        }
        pa[np] = a
        ga[0].pd[np] = abi_reg(np)
        if (kernel == 1) {
            ga[0].pd[np] = sys_reg(np)
            sys_arg_checked(c, np, a)
        }
        ga[0].pr[np] = reg_reads(c, a)
        all_reads = all_reads | reads(c, a)
        np += 1
        a = get(p, a, 7)
    }
    if (np != m[0].nparams[g] && (kernel == 0 || np == 0)) {
        unsupported("un appel avec trop peu d'arguments")
    }
    if (tv != NONE && g < m[0].n && ret_count(p, get(p, m[0].fnode[g], 3)) > 1) {
        unsupported("un seul résultat reçu d'une fonction qui en rend plusieurs (une erreur pour exprs)")
    }
    if (tv != NONE && m[0].has_ret[g] == 0) {
        unsupported("le résultat d'une fonction qui ne rend rien")
    }
    // la variable qui reçoit le résultat est écrite par l'appel : pendant les arguments, son
    // registre peut tenir un temporaire (sauf si un argument la lit, ou lit son registre)
    c[0].spare = 0
    if (tv != NONE && (all_reads & (1 << tv)) == 0 && c[0].vreg[tv] != NONE) {
        var shared: u64 = 0
        for (var j: u64 = 0; j < np; j += 1) {
            if ((ga[0].pr[j] & (1 << c[0].vreg[tv])) != 0) {
                shared = 1
            }
        }
        if (shared == 0) {
            c[0].spare = 1 << c[0].vreg[tv]
        }
    }
    ga[0].np = np
    ga[0].nd = 0
    ga[0].loaded = 0
    var left: u64 = np
    for (var j: u64 = 0; j < np; j += 1) {
        ga[0].done[j] = 0
    }
    while (left > 0 && c[0].short == 0) {
        flush_args(c, ga)
        var k: u64 = NONE
        for (var j: u64 = 0; j < np && k == NONE; j += 1) {
            if (ga[0].done[j] == 0 && !pending_reads(ga, j, ga[0].pd[j])) {
                k = j
            }
        }
        if (k != NONE) {
            ga[0].done[k] = 1
            left -= 1
            if (get(p, pa[k], 0) != N_INDEX) {  // a[i] seul lit son adresse, puis écrit d
                overwritten(c, ga[0].pd[k])
            }
            var d: u64 = 1 << ga[0].pd[k]
            var mine: u64 = 0
            if ((c[0].temps & d) == 0) {
                mine = 1
            }
            c[0].temps = c[0].temps | d        // sa destination : aucun temporaire de son calcul ne la prend
            arg_typed(c, get(p, call, 2), k, pa[k], ga[0].pd[k])
            if (mine == 1) {
                c[0].temps = c[0].temps & (d ^ 0xFFFFFFFFFFFFFFFF)
            }
            if (c[0].short == 1) {
                break
            }
            overwritten(c, ga[0].pd[k])
            c[0].temps = c[0].temps | d        // chargé : aucun temporaire ne le prend
            ga[0].loaded = ga[0].loaded | d
            continue
        }
        var first: u64 = NONE                  // un cycle : le premier, par un temporaire
        for (var j: u64 = 0; j < np && first == NONE; j += 1) {
            if (ga[0].done[j] == 0) {
                first = j
            }
        }
        ga[0].done[first] = 1
        left -= 1
        var targets: u64 = 0
        for (var j: u64 = 0; j < np; j += 1) {
            if (ga[0].done[j] == 0) {
                targets = targets | (1 << ga[0].pd[j])
            }
        }
        targets = targets & (c[0].temps ^ 0xFFFFFFFFFFFFFFFF)
        c[0].temps = c[0].temps | targets      // le temporaire : pas un registre encore à charger
        var tmp: u64 = temp(c)
        c[0].temps = c[0].temps & (targets ^ 0xFFFFFFFFFFFFFFFF)
        if (c[0].short == 1) {
            break
        }
        arg_typed(c, get(p, call, 2), first, pa[first], tmp)
        if (c[0].short == 1) {
            break
        }
        ga[0].dt[ga[0].nd] = tmp
        ga[0].dd[ga[0].nd] = ga[0].pd[first]
        ga[0].nd += 1
    }
    if (c[0].short == 0 && kernel == 1) {
        flush_args(c, ga)
        var smn: u64 = word_ref(p, "syscall")
        var sm: u64 = mark(p)
        put_ref(p, c[0].origin)
        put_str(p, "  [appel système : le noyau, que le simulateur ne voit pas ; rcx, r11 écrasés]")
        var sorigin: u64 = since(p, sm)
        var rd: u64 = node(p, O_READS, 0, 1, np, 0, 0, 0)
        c[0].out = append(p, c[0].out, node(p, I_INSTR, c[0].line, smn, smn, rd, sorigin, P_NONE))
    } else if (c[0].short == 0) {
        flush_args(c, ga)
        var cmn: u64 = word_ref(p, "call")
        var mk: u64 = mark(p)
        put_str(p, "call ")
        put_ref(p, get(p, call, 2))
        var lab: u64 = node(p, O_LABEL, 0, get(p, call, 2), 0, 0, 0, 0)
        if (g < m[0].n && ret_count(p, get(p, m[0].fnode[g], 3)) == 2) {
            set(p, lab, 5, 2)                  // results=["rax" "rdx"]
        }
        if (g >= m[0].n && g != m[0].cloneg) {   // cl_clone3 : du programme, pas de la libc (x86)
            set(p, lab, 3, 1)                  // un symbole C : (LabelOp "f" 1)
        }
        var ci: u64 = node(p, I_INSTR, c[0].line, cmn, since(p, mk), lab, stmt_origin, P_NONE)
        c[0].out = append(p, c[0].out, ci)
    }
    c[0].temps = c[0].temps & (ga[0].loaded ^ 0xFFFFFFFFFFFFFFFF)
    release_index_temps(c)                     // avant le résultat (le finally de lower_call)
    c[0].spare = 0
    if (c[0].short == 1 || tv == NONE) {
        return c[0].out
    }
    var rt: u64 = get(p, m[0].fnode[g], 3)    // la variable qui reçoit : pas plus large que le résultat (check)
    if (int_bits(p, c[0].vkind[tv]) > int_bits(p, rt)) {
        unsupported("une valeur plus large que sa destination, sans conversion")
    }
    if (c[0].slot[tv] != NONE) {
        emit2(c, "mov", slot_op(c, tv), reg_op(p, R_AX, 64))
    } else if (c[0].vreg[tv] != R_AX) {
        emit2(c, "mov", reg_op(p, c[0].vreg[tv], 64), reg_op(p, R_AX, 64))
    }
    return c[0].out
}

// un argument variadique de syscall : une constante (un i64) ou une variable entière, en registre ou non
fn sys_arg_checked(c: ptr<C>, k: u64, a: u64) {
    var p: ptr<P> = c[0].p
    if (k == 0 || get(p, a, 0) == N_IMM) {
        return
    }
    if (get(p, a, 0) != N_NAME || vindex(c, get(p, a, 2)) == NONE) {
        unsupported("un argument de syscall qui n'est ni une constante ni une variable")
    }
    if (int_bits(p, c[0].vkind[vindex(c, get(p, a, 2))]) == 0) {
        unsupported("un argument de syscall qui n'est pas un entier")
    }
}

// une autre en attente lit-elle ce registre ?
fn pending_reads(g: ptr<A>, k: u64, r: u64) -> bool {
    for (var j: u64 = 0; j < g[0].np; j += 1) {
        if (j != k && g[0].done[j] == 0 && (g[0].pr[j] & (1 << r)) != 0) {
            return 1
        }
    }
    return 0
}

// un argument différé va dans son registre dès qu'aucun en attente ne le lit
// l'argument k de fn dans d, calculé dans le type de son paramètre (exprs._load)
fn arg_typed(c: ptr<C>, fname: u64, k: u64, a: u64, d: u64) {
    var p: ptr<P> = c[0].p
    var kind: u64 = param_kind(p, c[0].m, fname, k)
    if (k > 0 && fn_index(c[0].m, p, fname) == c[0].m[0].sysg) {   // exprs._variadic_params
        if (get(p, a, 0) == N_IMM) {
            kind = c[0].m[0].i64_kind
        } else {
            kind = c[0].vkind[vindex(c, get(p, a, 2))]
        }
    }
    c[0].xty = kind
    x_check(c, a, kind)
    gen_typed(c, unspill(c, x_indexed(c, a)), d)
}

fn flush_args(c: ptr<C>, g: ptr<A>) {
    var p: ptr<P> = c[0].p
    var kept: u64 = 0
    for (var i: u64 = 0; i < g[0].nd; i += 1) {
        var d: u64 = g[0].dd[i]
        var tmp: u64 = g[0].dt[i]
        if (pending_reads(g, NONE, d)) {
            g[0].dt[kept] = tmp
            g[0].dd[kept] = d
            kept += 1
            continue
        }
        overwritten(c, d)
        emit2(c, "mov", reg_op(p, d, 64), reg_op(p, tmp, 64))
        release(c, tmp)
        c[0].temps = c[0].temps | (1 << d)
        g[0].loaded = g[0].loaded | (1 << d)
    }
    g[0].nd = kept
}

// return tail g(x) (exprs._tail_jump) : les arguments comme pour un appel, puis jmp g au lieu de
// call g + ret ; l'épilogue se met devant (before_rets), g revient directement à notre appelant.
// Refusés : g elle-même (tailcall.py en fait une boucle), une fonction hors du module, un autre
// résultat, des arguments sur la pile, une adresse en argument
fn lower_tail(c: ptr<C>, st: u64, call: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var m: ptr<M> = c[0].m
    var g: u64 = fn_index(m, p, get(p, call, 2))
    if (g == NONE || g >= m[0].n) {
        unsupported("return tail d'une fonction hors du module")
    }
    if (g == c[0].me) {
        unsupported("return tail de la fonction elle-même (une boucle)")
    }
    if (g == m[0].sysg) {
        unsupported("return tail d'un syscall")
    }
    if (c[0].nrets > 0) {                      // -> (a, b) : ses résultats sont déjà où vont les nôtres
        if (get(p, m[0].fnode[g], 3) == NONE || !same_text(p, get(p, m[0].fnode[g], 3), get(p, c[0].f, 3))) {
            unsupported("return tail d'une fonction qui ne rend pas les mêmes valeurs (une erreur pour exprs)")
        }
    } else if (m[0].has_ret[g] != c[0].has_ret) {
        unsupported("return tail d'une fonction qui ne rend pas la même chose")
    }
    if (c[0].has_ret == 1 && !same_text(p, get(p, m[0].fnode[g], 3), get(p, c[0].f, 3))) {
        unsupported("return tail d'une fonction qui ne rend pas le même type")
    }
    if (m[0].nparams[g] > 6) {
        unsupported("return tail : des arguments sur la pile")
    }
    var a: u64 = get(p, call, 4)
    while (a != NIL) {
        if (get(p, a, 0) == N_REF) {
            unsupported("return tail : une adresse en argument")
        }
        a = get(p, a, 7)
    }
    var out: u64 = lower_call(c, st, call, NONE)
    if (out == NIL) {
        return NIL
    }
    var last: u64 = out
    while (get(p, last, 7) != NIL) {
        last = get(p, last, 7)
    }
    if (!mnemonic_is(p, last, "call")) {
        unsupported("return tail : l'appel ne finit pas par call")
    }
    var lab: u64 = get(p, last, 4)
    set(p, lab, 6, 1 + m[0].nparams[g])        // tail=1, args : ses nparams registres
    set(p, last, 2, word_ref(p, "jmp"))
    var mk: u64 = mark(p)
    put_str(p, "jmp ")
    put_ref(p, get(p, call, 2))
    set(p, last, 3, since(p, mk))
    var so: u64 = stmt_text(p, st)
    var mo: u64 = mark(p)
    put_ref(p, so)
    put_str(p, "  [appel terminal : ")
    put_ref(p, get(p, call, 2))
    put_str(p, " revient directement à notre appelant]")
    set(p, last, 5, since(p, mo))
    return out
}

// le jmp (b) d'un return tail : marqué sur son étiquette (champ 6 : 1 + ses arguments)
fn is_tail(p: ptr<P>, n: u64) -> bool {
    if (get(p, n, 0) != I_INSTR) {
        return 0
    }
    var o: u64 = get(p, n, 4)
    if (o == NIL || get(p, o, 0) != O_LABEL) {
        return 0
    }
    return get(p, o, 6) != 0
}

fn lower_return(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    c[0].out = NIL
    c[0].line = get(p, st, 1)
    c[0].origin = stmt_text(p, st)
    var value: u64 = get(p, st, 4)
    if (value != NIL && get(p, value, 0) == N_FNCALL && il_mode(p, value) == 3) {
        return lower_tail(c, st, value)
    }
    if (c[0].nrets > 0 || (value != NIL && get(p, value, 0) == N_VALUES)) {
        if (c[0].nrets == 0 || value == NIL || get(p, value, 0) != N_VALUES) {
            unsupported("return d'un autre nombre de valeurs que la fonction (une erreur pour exprs)")
        }
        x_return_values(c, value)
        if (c[0].short == 1) {
            c[0].short = 0
            return NIL
        }
        c[0].origin = stmt_text(p, st)
        emit(c, "ret", NIL)
        return c[0].out
    }
    if (value != NIL && get(p, value, 0) == N_FNCALL) {
        if (c[0].has_ret == 0) {
            unsupported("return avec une valeur sans type rendu")
        }
        if (fn_index(c[0].m, p, get(p, value, 2)) == NONE) {
            unsupported("un appel d'une fonction hors du module")
        }
        if (c[0].m[0].has_ret[fn_index(c[0].m, p, get(p, value, 2))] == 0) {
            unsupported("le résultat d'une fonction qui ne rend rien")
        }
        var gi: u64 = fn_index(c[0].m, p, get(p, value, 2))
        if (gi != NONE && !same_text(p, get(p, c[0].m[0].fnode[gi], 3), get(p, c[0].f, 3))) {
            unsupported("return f(...) : f ne rend pas le type de la fonction")
        }
        var out: u64 = lower_call(c, st, value, NONE)
        if (out == NIL) {
            return NIL
        }
        c[0].out = out
        c[0].line = get(p, st, 1)
        c[0].origin = stmt_text(p, st)
        emit(c, "ret", NIL)
        return c[0].out
    }
    if (value != NIL) {
        if (c[0].has_ret == 0) {
            unsupported("return avec une valeur sans type rendu")
        }
        c[0].xty = get(p, c[0].f, 3)
        x_check(c, value, c[0].xty)
        c[0].nmem = 0
        narrow_pre(c, value)                   // exprs.Lowerer.narrow : la clé s.Mem de toute l'expression
        var ready: u64 = unspill(c, x_indexed(c, value))  // ses adresses d'abord : un temporaire peut y prendre rax
        ready = unspill(c, x_indexed(c, ready))  // _load repasse indexed : u64(i64(r)) n'est plus que r
        var busy: u64 = 0
        if ((c[0].temps & 1) == 0) {
            busy = 1
            c[0].temps = c[0].temps | 1
        }
        gen_typed(c, ready, R_AX)
        release_index_temps(c)
        if (busy == 1) {
            c[0].temps = c[0].temps & 0xFFFFFFFFFFFFFFFE
        }
        if (c[0].short == 1) {
            c[0].short = 0
            return NIL
        }
    }
    emit(c, "ret", NIL)
    return c[0].out
}

fn lower_block(c: ptr<C>, head: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var nxt: u64 = get(p, k, 7)
        var pos: u64 = vget(&c[0].pos, k)
        var tagpos: u64 = pos
        if (c[0].nolive == 1) {                // sans durées de vie : aucune position (-1)
            tagpos = P_LOOP
        }
        out = append(p, out, lower_stmt(c, k, pos, tagpos))
        k = nxt
    }
    return out
}

// une instruction : pos, sa position pour les registres (c.at) ; tagpos, celle de ses instructions
fn lower_stmt(c: ptr<C>, k: u64, pos: u64, tagpos: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, k, 0)
    c[0].at = pos
    c[0].xty = word_ref(p, "u64")          // chaque instruction : u64 sauf ce qu'elle déclare
    c[0].w32 = 0
    if (kd == N_LOOP) {
        c[0].at = NONE
    }
    c[0].returned = NONE
    if (kd == N_RETURN) {
        c[0].returned = reads(c, get(p, k, 4))
    }
    var got: u64 = NIL
    if (kd == N_INSTR) {
        got = x_instr(c, k)
    } else if (kd == N_VARDECL && c[0].raw == 1) {
        var av: u64 = vindex(c, get(p, k, 2))   // var i: rax : rien à faire, le nom montre le registre
        if (get(p, k, 4) != NIL) {
            unsupported("une variable épinglée avec une valeur")
        }
        if (c[0].vreg[av] < NREG) {
            c[0].owner[c[0].vreg[av]] = av
        }
    } else if (kd == N_VARDECL && arr_index(c, get(p, k, 2)) != NONE) {
        if (get(p, k, 4) != NIL) {
            unsupported("un tableau local avec une valeur")
        }
    } else if (kd == N_VARDECL) {
        var v: u64 = vindex(c, get(p, k, 2))
        if (c[0].vreg[v] != NONE) {
            c[0].owner[c[0].vreg[v]] = v      // declare : la variable prend son registre
        }
        if (call_of(p, k) != NIL) {
            got = lower_call(c, k, get(p, k, 4), v)
        } else if (div_of(p, k) != NIL) {
            var dname: u64 = node(p, N_NAME, get(p, k, 1), get(p, k, 2), 0, 0, 0, 0)
            var dv: u64 = get(p, k, 4)
            got = lower_divide(c, k, dname, get(p, dv, 2), get(p, dv, 4), get(p, dv, 5))
        } else if (get(p, k, 4) != NIL) {
            var name: u64 = node(p, N_NAME, get(p, k, 1), get(p, k, 2), 0, 0, 0, 0)
            got = lower_assign(c, k, name, word_ref(p, ""), get(p, k, 4))
        }
    } else if (kd == N_ASSIGN) {
        focus(c, get(p, k, 4))
        focus(c, get(p, k, 5))
        if (call_of(p, k) != NIL && is_kind(p, get(p, k, 4), N_VALUES)) {
            got = lower_call(c, k, get(p, k, 5), NONE)
            if (got != NIL) {
                got = x_receive(c, k, get(p, k, 5), get(p, k, 4), got)
            }
        } else if (call_of(p, k) != NIL) {
            got = lower_call(c, k, get(p, k, 5), var_of(c, get(p, k, 4)))
        } else if (div_of(p, k) != NIL) {
            var aop: slice<u8> = text_of(p, get(p, k, 2))
            if (aop.len > 0) {                   // x /= b
                got = lower_divide(c, k, get(p, k, 4), get(p, k, 2), get(p, k, 4), get(p, k, 5))
            } else {
                var av: u64 = get(p, k, 5)
                got = lower_divide(c, k, get(p, k, 4), get(p, av, 2), get(p, av, 4), get(p, av, 5))
            }
        } else {
            got = lower_assign(c, k, get(p, k, 4), get(p, k, 2), get(p, k, 5))
        }
    } else if (kd == N_CALLSTMT) {
        focus(c, get(p, k, 4))
        got = lower_call(c, k, get(p, k, 4), NONE)
    } else if (kd == N_RETURN) {
        focus_once(c, get(p, k, 4))
        if (c[0].has_ret == 1 || c[0].nrets > 0) {   // le registre du résultat se montre lui-même
            var o: u64 = c[0].owner[R_AX]
            if (o == NONE || o == SELF || (c[0].returned & (1 << o)) == 0) {
                c[0].owner[R_AX] = SELF
            }
        }
        if (c[0].nrets > 1) {                  // rax, rdx
            var o2: u64 = c[0].owner[R_DX]
            if (o2 == NONE || o2 == SELF || (c[0].returned & (1 << o2)) == 0) {
                c[0].owner[R_DX] = SELF
            }
        }
        got = lower_return(c, k)
    } else if (kd == N_IF) {
        focus(c, get(p, k, 4))
        got = lower_if(c, k)
    } else if (kd == N_MATCH) {
        focus(c, get(p, k, 4))
        got = lower_match(c, k)
    } else if (kd == N_GOTO) {
        focus(c, get(p, k, 4))
        got = lower_goto(c, k)
    } else if (kd == N_LABEL) {
        got = ir_label(c, user_label(c, get(p, k, 2)))
    } else if (kd == N_LOOP) {
        got = lower_loop(c, k)
    } else if (kd == N_MODE) {
        got = NIL                              // overflow(wrap) { } : le mode par défaut, aucune instruction
    } else {
        got = lower_break(c, k)
    }
    if (kd == N_LOOP) {
        tag(p, got, P_LOOP)
    } else {
        tag(p, got, tagpos)
    }
    return got
}

// --- mov d, s ; add d, k -> lea d, [s + k] (folds.fold_copies) ---------------------------------

fn instr_kind(p: ptr<P>, n: u64) -> bool {
    var kd: u64 = get(p, n, 0)
    return kd == I_INSTR || kd == I_BR0 || kd == I_BR1
}

fn mnemonic_is(p: ptr<P>, n: u64, w: slice<u8>) -> bool {
    var mn: slice<u8> = text_of(p, get(p, n, 2))
    return word_is(mn, w)
}

// aucune instruction à partir de n ne lit les drapeaux avant qu'une les écrive (dans la suite)
fn flags_dead(p: ptr<P>, n: u64) -> bool {
    var k: u64 = n
    while (k != NIL) {
        if (get(p, k, 0) != I_INSTR) {
            return 0                           // une étiquette, une boucle, un saut conditionnel
        }
        if (mnemonic_is(p, k, "jmp") || mnemonic_is(p, k, "ret") || mnemonic_is(p, k, "call")) {
            return 0
        }
        if (mnemonic_is(p, k, "add") || mnemonic_is(p, k, "sub") || mnemonic_is(p, k, "imul") || mnemonic_is(p, k, "cmp")) {
            return 1
        }
        if (mnemonic_is(p, k, "and") || mnemonic_is(p, k, "or") || mnemonic_is(p, k, "xor")) {
            return 1
        }
        if (mnemonic_is(p, k, "shl") || mnemonic_is(p, k, "shr") || mnemonic_is(p, k, "div") || mnemonic_is(p, k, "mul")) {
            return 1
        }
        if (mnemonic_is(p, k, "sar") || mnemonic_is(p, k, "neg") || mnemonic_is(p, k, "idiv")) {
            return 1
        }
        if (mnemonic_is(p, k, "lock add") || mnemonic_is(p, k, "lock xadd") || mnemonic_is(p, k, "lock cmpxchg")) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

fn reg64_of(p: ptr<P>, o: u64) -> u64 {
    if (o == NIL || get(p, o, 0) != O_REG || get(p, o, 3) != 64) {
        return NONE
    }
    return get(p, o, 2)
}

// "mov y, x" : y, puis x (les opérandes tels qu'écrits)
fn operand_text(p: ptr<P>, source: u64, second: u64) -> u64 {
    var s: slice<u8> = text_of(p, source)
    var a: u64 = 0
    while (s[a] != ' ') {
        a += 1
    }
    a += 1
    var comma: u64 = a
    while (s[comma] != ',') {
        comma += 1
    }
    var start: u64 = source >> 24
    if (second == 0) {
        return text_ref(start + a, comma - a)
    }
    return text_ref(start + comma + 2, s.len - comma - 2)
}

fn fold_copies(p: ptr<P>, head: u64) -> u64 {
    var out: u64 = head
    var prev: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        if (get(p, k, 0) == I_LOOP) {
            set(p, k, 4, fold_copies(p, get(p, k, 4)))
        }
        var nxt: u64 = get(p, k, 7)
        var folded: u64 = 0
        if (get(p, k, 0) == I_INSTR && get(p, k, 5) != NONE && mnemonic_is(p, k, "mov") && nxt != NIL && get(p, nxt, 0) == I_INSTR && get(p, nxt, 5) != NONE) {
            var dop: u64 = get(p, k, 4)
            var d: u64 = reg64_of(p, dop)
            var s: u64 = reg64_of(p, get(p, dop, 7))
            var add: u64 = 0
            if (mnemonic_is(p, nxt, "add")) {
                add = 1
            }
            var sub: u64 = 0
            if (mnemonic_is(p, nxt, "sub")) {
                sub = 1
            }
            var o1: u64 = get(p, nxt, 4)
            var o2: u64 = get(p, o1, 7)
            if (d != NONE && s != NONE && s != d && s != 4 && (add == 1 || sub == 1) && reg64_of(p, o1) == d && o2 != NIL && get(p, o2, 0) == O_IMM && flags_dead(p, get(p, nxt, 7))) {
                var v: u64 = get(p, o2, 2)
                if (sub == 1) {
                    v = 0 - v
                }
                var m: u64 = mark(p)
                put_str(p, "lea ")
                put_ref(p, operand_text(p, get(p, k, 3), 0))
                put_str(p, ", [")
                put_ref(p, operand_text(p, get(p, k, 3), 1))
                if ((v >> 63) == 1) {
                    put_str(p, " - ")
                    put_number(p, 0 - v)
                } else {
                    put_str(p, " + ")
                    put_number(p, v)
                }
                put_byte(p, ']')
                var lea_text: u64 = since(p, m)
                var dst: u64 = node(p, O_REG, 0, d, 64, 0, 0, 0)
                set(p, dst, 7, node(p, O_MEM, 0, s, v, 0, 0, 0))
                set(p, nxt, 2, word_ref(p, "lea"))
                set(p, nxt, 3, lea_text)
                set(p, nxt, 4, dst)
                if (prev == NIL) {             // le mov disparaît
                    out = nxt
                } else {
                    set(p, prev, 7, nxt)
                }
                folded = 1
            }
        }
        if (folded == 0 && get(p, k, 0) == I_INSTR && get(p, k, 5) != NONE && mnemonic_is(p, k, "mov")) {
            var md: u64 = reg64_of(p, get(p, k, 4))
            var ms: u64 = reg64_of(p, get(p, get(p, k, 4), 7))
            if (md != NONE && ms != NONE && md != ms && md != 4 && ms != 4) {
                var end: u64 = through(p, nxt, md, ms)
                if (end != NIL) {              // la copie meurt : ses accès passent par s
                    var dn: u64 = operand_text(p, get(p, k, 3), 0)
                    var sn: u64 = operand_text(p, get(p, k, 3), 1)
                    var j: u64 = nxt
                    while (j != get(p, end, 7)) {
                        set(p, j, 3, renamed_text(p, get(p, j, 3), dn, sn))
                        var o: u64 = get(p, j, 4)
                        while (o != NIL) {
                            if (get(p, o, 0) == O_MEM && get(p, o, 2) == md) {
                                set(p, o, 2, ms)
                            }
                            if (get(p, o, 0) == O_MEM && get(p, o, 6) != 0 && get(p, o, 5) == md) {
                                set(p, o, 5, ms)   // l'indice aussi (folds._moved)
                            }
                            o = get(p, o, 7)
                        }
                        j = get(p, j, 7)
                    }
                    if (prev == NIL) {
                        out = nxt
                    } else {
                        set(p, prev, 7, nxt)
                    }
                    folded = 1
                }
            }
        }
        if (folded == 0) {
            prev = k
        }
        k = nxt
    }
    return out
}

// --- boolflags.py : un bool lu une fois, juste après la comparaison qui l'a fait ---------------
//
// var neg: bool = b < 0 ; if (neg) : cmp b, 0 ; setl al ; cmp rax, 0 ; jne devient cmp b, 0 ; jl
// (aarch64 : cmp ; cset ; cbnz devient cmp ; b.lt). Tant que rien entre les deux ne touche aux
// drapeaux, ceux de la première tiennent ; la seconde comparaison s'en va, le bool aussi quand plus
// rien ne le lit. Seulement les instructions engendrées. Les registres : un masque de 64 bits (x86 :
// le numéro canonique ; aarch64 : xk au bit k, xzr 31, sp 32, les vecteurs ensemble au bit 40 : le
// flot est bit à bit, les vecteurs ne changent rien aux réponses sur les entiers), les drapeaux au bit 48.

const BF_FLAGS = 0x1000000000000
const BF_EVERY = 0xFFFFFFFFFFFFFFFF

struct BF {
    p: ptr<P>
    m: ptr<M>
    a64: u64
    results: u64
    items: Vec<u64>         // calls.flatten : une boucle donne son étiquette, puis son corps
    rd: Vec<u64>            // _Effect : lus
    kl: Vec<u64>            // écrits en entier
    wr: Vec<u64>            // écrits, peut-être en partie
    fw: Vec<u64>            // 1 : les drapeaux peuvent être écrits
    after: Vec<u64>         // _Live.after : lus plus tard
    s0: Vec<u64>            // les suivants de l'élément k : sv[s0[k]..s1[k]]
    s1: Vec<u64>
    sv: Vec<u64>
    lost: Vec<u64>          // 1 : il peut aller là où l'analyse ne voit pas
    newn: Vec<u64>          // _Block.new : NONE inchangé, NIL retiré, sinon ce qui le remplace
    ln: Vec<u64>            // le bloc en cours : ses nœuds
    lf: Vec<u64>            // ... et leur place dans items
}

// isa.TABLE, ses mnémoniques à préfixe (lock add...), que isa_table laisse
fn isa_table_lock() -> slice<u8> {
    return "lock add=807,lock xadd=907,lock cmpxchg=100010807,lock xchg=903,"
}

fn bf_sem(mn: slice<u8>) -> u64 {
    var s: u64 = isa_sem(mn)
    if (s != NONE) {
        return s
    }
    var t: slice<u8> = isa_table_lock()
    return isa_find(t, mn)
}

fn bf_bit(b: ptr<BF>, r: u64) -> u64 {
    if (r == NONE) {
        return 0
    }
    if (b[0].a64 == 1) {
        if (r >= AR && r <= AR + 30) {
            return 1 << (r - AR)
        }
        if (r == A_ZR) {
            return 1 << 31
        }
        if (r == A_SP) {
            return 1 << 32
        }
        return 1 << 40
    }
    if (r < 48) {
        return 1 << r
    }
    return 0
}

// le registre entier (canonique) d'un opérande, NONE sinon (_gpr)
fn bf_gpr(b: ptr<BF>, o: u64) -> u64 {
    var p: ptr<P> = b[0].p
    if (o == NIL || get(p, o, 0) != O_REG) {
        return NONE
    }
    var r: u64 = get(p, o, 2)
    if (b[0].a64 == 1 && r >= AR && r <= A_SP) {
        return r
    }
    if (b[0].a64 == 0 && r < 16) {
        return r
    }
    return NONE
}

// les registres de l'adresse d'un O_MEM (MemOp.address_regs)
fn bf_addr(b: ptr<BF>, o: u64) -> u64 {
    var p: ptr<P> = b[0].p
    var out: u64 = bf_bit(b, get(p, o, 2))
    if (get(p, o, 6) != 0 && get(p, o, 5) != NONE) {
        out = out | bf_bit(b, get(p, o, 5))
    }
    return out
}

// les registres nommés : opérandes registres, adresses
fn bf_named(b: ptr<BF>, i: u64) -> u64 {
    var p: ptr<P> = b[0].p
    var out: u64 = 0
    var o: u64 = get(p, i, 4)
    while (o != NIL) {
        if (get(p, o, 0) == O_REG) {
            out = out | bf_bit(b, get(p, o, 2))
        } else if (get(p, o, 0) == O_MEM) {
            out = out | bf_addr(b, o)
        }
        o = get(p, o, 7)
    }
    return out
}

fn bf_origin(p: ptr<P>, i: u64) -> bool {
    var o: u64 = get(p, i, 5)
    if (o == NONE || o == NIL) {
        return 0
    }
    var t: slice<u8> = text_of(p, o)
    return t.len > 0
}

fn bf_starts(t: slice<u8>, w: slice<u8>) -> bool {
    if (t.len < w.len) {
        return 0
    }
    for (var j: u64 = 0; j < w.len; j += 1) {
        if (t[j] != w[j]) {
            return 0
        }
    }
    return 1
}

// isa.BRANCHES : jcc, b.cc, cbz, cbnz
fn bf_branch(mn: slice<u8>) -> bool {
    if (mn.len >= 2 && mn[0] == 'j' && !word_is(mn, "jmp")) {
        return 1
    }
    return bf_starts(mn, "b.") || word_is(mn, "cbz") || word_is(mn, "cbnz")
}

// isa.CONTROL
fn bf_control(mn: slice<u8>) -> bool {
    if (bf_branch(mn) || word_is(mn, "jmp") || word_is(mn, "b") || word_is(mn, "br")) {
        return 1
    }
    return word_is(mn, "call") || word_is(mn, "bl") || word_is(mn, "blr") || word_is(mn, "ret")
}

// x86 : rdi rsi rdx rcx r8 r9 ; aarch64 : x0..x7 ; les n premiers
fn bf_arg_gpr(b: ptr<BF>, n: u64) -> u64 {
    var out: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        if (b[0].a64 == 1) {
            out = out | (1 << k)
        } else if (k == 0) {
            out = out | (1 << R_DI)
        } else if (k == 1) {
            out = out | (1 << R_SI)
        } else if (k == 2) {
            out = out | (1 << R_DX)
        } else if (k == 3) {
            out = out | (1 << R_CX)
        } else {
            out = out | (1 << (k + 4))         // r8, r9
        }
    }
    return out
}

// target.arg_regs : les entiers, rax (x86 : le nombre de vecteurs d'un variadique), les vecteurs
fn bf_arg_regs(b: ptr<BF>) -> u64 {
    if (b[0].a64 == 1) {
        return 0xFF | (1 << 40)
    }
    return bf_arg_gpr(b, 6) | 1 | (0xFF << 16)
}

// les registres d'arguments qu'un appel lit : ceux de sa signature ; tous quand elle n'est pas
// connue, variadique, ou que l'appel est écrit à la main (_passed)
fn bf_passed(b: ptr<BF>, i: u64) -> u64 {
    var p: ptr<P> = b[0].p
    var to: u64 = get(p, i, 4)
    if (to == NIL || get(p, to, 0) != O_LABEL || !bf_origin(p, i)) {
        return bf_arg_regs(b)
    }
    var g: u64 = fn_index(b[0].m, p, get(p, to, 2))
    if (g == NONE) {
        return bf_arg_regs(b)
    }
    var f: u64 = b[0].m[0].fnode[g]
    if (g >= b[0].m[0].n && (get(p, get(p, f, 6), 5) & F_VARIADIC) != 0) {
        return bf_arg_regs(b)
    }
    var n: u64 = 0
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        var kt: slice<u8> = text_of(p, get(p, prm, 3))
        if (int_bits(p, get(p, prm, 3)) != 0) {
            n += 1
        } else if (!word_is(kt, "f32") && !word_is(kt, "f64")) {
            return bf_arg_regs(b)              // _integers : un type sans Type (une struct)
        }
        prm = get(p, prm, 7)
    }
    return bf_arg_gpr(b, n)
}

// les entiers que rend un type : 1 pour un entier ou un pointeur, ceux d'un tuple (u64, bool)
fn bf_ints(p: ptr<P>, ret: u64) -> u64 {
    if (ret == NONE || ret == NIL) {
        return 0
    }
    var t: slice<u8> = text_of(p, ret)
    if (t.len > 0 && t[0] == '(') {
        var n: u64 = 0
        var start: u64 = 1
        for (var j: u64 = 1; j < t.len; j += 1) {
            if (t[j] == ',' || t[j] == ')') {
                var part: slice<u8> = t[start..j]
                while (part.len > 0 && part[0] == ' ') {
                    part = part[1..part.len]
                }
                if (part.len > 0 && !word_is(part, "f32") && !word_is(part, "f64")) {
                    n += 1
                }
                start = j + 1
            }
        }
        return n
    }
    if (int_bits(p, ret) != 0) {
        return 1
    }
    return 0
}

// rax (rdx), x0 (x1) : les n premiers
fn bf_pair(b: ptr<BF>, n: u64) -> u64 {
    var second: u64 = 1 << R_DX
    if (b[0].a64 == 1) {
        second = 2
    }
    if (n == 0) {
        return 0
    }
    if (n == 1) {
        return 1
    }
    return 1 | second
}

// les registres où un appel rend son résultat, quand sa signature le dit (_given)
fn bf_given(b: ptr<BF>, i: u64) -> u64 {
    var p: ptr<P> = b[0].p
    var to: u64 = get(p, i, 4)
    if (to == NIL || get(p, to, 0) != O_LABEL) {
        return 0
    }
    var g: u64 = fn_index(b[0].m, p, get(p, to, 2))
    if (g == NONE) {
        return 0
    }
    var n: u64 = bf_ints(p, get(p, b[0].m[0].fnode[g], 3))
    return bf_pair(b, n)
}

// les registres où la fonction rend son résultat à qui l'appelle (_results), et les callee-saved
// que son épilogue ne rendra pas (x86 : pas encore là ; aarch64 : tous)
fn bf_results(c: ptr<C>, b: ptr<BF>) -> u64 {
    var p: ptr<P> = b[0].p
    var f: u64 = c[0].f
    var ret: u64 = get(p, f, 3)
    var out: u64 = 0
    if (th_has(p, get(p, f, 5), N_INSTR)) {
        out = bf_pair(b, 2)
    } else if (ret != NONE && ret != NIL) {
        var t: slice<u8> = text_of(p, ret)
        if (int_bits(p, ret) != 0) {
            out = 1
        } else if (!word_is(t, "f32") && !word_is(t, "f64")) {
            out = bf_pair(b, 2)                // (u64, bool), une struct : type_of None
        }
    }
    if (b[0].a64 == 1) {
        return out | (0x7FF << 19)             // x19 .. x29
    }
    var callee: u64 = (1 << 3) | (1 << 4) | (1 << 5) | (0xF << 12)   // rbx rsp rbp r12 .. r15
    return out | (callee & (c[0].saved ^ BF_EVERY))
}

// x86 (calls.reads_writes, isa.semantics) ; eff : lus, écrits en entier, écrits, drapeaux
fn bf_effect_x86(b: ptr<BF>, i: u64, eff: ptr<u64>) {
    var p: ptr<P> = b[0].p
    var mn: slice<u8> = text_of(p, get(p, i, 2))
    var sem: u64 = bf_sem(mn)
    if (sem == NONE) {
        eff[0] = BF_EVERY
        eff[1] = 0
        eff[2] = BF_EVERY
        eff[3] = 1
        return
    }
    var nops: u64 = 0
    var nregs: u64 = 0
    var r1: u64 = NONE
    var r2: u64 = NONE
    var o: u64 = get(p, i, 4)
    while (o != NIL) {
        nops += 1
        if (get(p, o, 0) == O_REG) {
            nregs += 1
            r1 = r2
            r2 = get(p, o, 2)
        }
        o = get(p, o, 7)
    }
    var zero: u64 = 0
    if ((sem & (S_ZERO | S_ONES)) != 0 && nregs == nops && nops >= 2 && r1 == r2) {
        zero = 1
    }
    var reads: u64 = 0
    var writes: u64 = 0
    var at: u64 = 0
    o = get(p, i, 4)
    while (o != NIL) {
        var kd: u64 = get(p, o, 0)
        if (kd == O_MEM) {
            reads = reads | bf_addr(b, o)
        } else if (kd == O_REG && zero == 0) {
            var r: u64 = get(p, o, 2)
            var merges: u64 = 0
            if (r < 16 && get(p, o, 3) != 64 && get(p, o, 3) != 32) {
                merges = 1
            }
            if (at > 0 || (sem & S_DR) != 0 || merges == 1) {
                reads = reads | bf_bit(b, r)
            }
        }
        at += 1
        o = get(p, o, 7)
    }
    for (var r3: u64 = 0; r3 < 16; r3 += 1) {
        if (((sem >> (16 + r3)) & 1) == 1) {
            reads = reads | (1 << r3)
        }
        if (((sem >> (32 + r3)) & 1) == 1) {
            writes = writes | (1 << r3)
        }
    }
    var first: u64 = get(p, i, 4)
    if ((sem & S_DW) != 0 && first != NIL && get(p, first, 0) == O_REG) {
        writes = writes | bf_bit(b, get(p, first, 2))
    }
    reads = reads & ((1 << R_SP) ^ BF_EVERY)
    writes = writes & ((1 << R_SP) ^ BF_EVERY)
    if ((sem & S_RF) != 0) {
        reads = reads | BF_FLAGS
    }
    var kills: u64 = writes & (reads ^ BF_EVERY)
    if (word_is(mn, "cmp") || word_is(mn, "test") || word_is(mn, "add") || word_is(mn, "sub") || word_is(mn, "and") || word_is(mn, "or") || word_is(mn, "xor") || word_is(mn, "mul") || word_is(mn, "imul") || word_is(mn, "vucomiss") || word_is(mn, "vucomisd")) {
        kills = kills | BF_FLAGS
    }
    eff[0] = reads
    eff[1] = kills
    eff[2] = writes
    eff[3] = 0
    if ((sem & S_WF) != 0) {
        eff[3] = 1
    }
}

// _A64_RESULT : l'opérande 0 écrit, pas lu
fn bf_a64_result(mn: slice<u8>) -> bool {
    var t: slice<u8> = "add,sub,adds,subs,and,orr,eor,mvn,neg,mov,movz,movn,lsl,lsr,asr,ror,mul,madd,msub,umulh,smulh,sdiv,udiv,sxtb,sxth,sxtw,uxtb,uxth,ubfx,clz,rbit,rev,cset,csel,fmov,umov,adrp,"
    return bf_in(t, mn)
}

fn bf_a64_load(mn: slice<u8>) -> bool {
    var t: slice<u8> = "ldr,ldrb,ldrh,ldrsb,ldrsh,ldrsw,"
    return bf_in(t, mn)
}

// _A64_PLAIN : sans drapeaux (les lectures aussi)
fn bf_a64_plain(mn: slice<u8>) -> bool {
    var t: slice<u8> = "str,strb,strh,stp,ldp,movk,prfm,"
    return bf_in(t, mn) || bf_a64_load(mn)
}

fn bf_a64_flags(mn: slice<u8>) -> bool {
    var t: slice<u8> = "cmp,tst,fcmp,adds,subs,"
    return bf_in(t, mn)
}

// mn est l'un des mots de t (séparés par des virgules, une à la fin)
fn bf_in(t: slice<u8>, mn: slice<u8>) -> bool {
    var start: u64 = 0
    for (var j: u64 = 0; j < t.len; j += 1) {
        if (t[j] == ',') {
            var w: slice<u8> = t[start..j]
            if (word_is(mn, w)) {
                return 1
            }
            start = j + 1
        }
    }
    return 0
}

fn bf_effect_a64(b: ptr<BF>, i: u64, eff: ptr<u64>) {
    var p: ptr<P> = b[0].p
    var mn: slice<u8> = text_of(p, get(p, i, 2))
    var reads: u64 = 0
    var kills: u64 = 0
    var based: u64 = 0
    eff[3] = 0
    if (word_is(mn, "b") || word_is(mn, "jmp") || bf_branch(mn) || word_is(mn, "br")) {
        var o0: u64 = get(p, i, 4)
        while (o0 != NIL) {
            if (get(p, o0, 0) == O_REG) {
                reads = reads | bf_bit(b, get(p, o0, 2))
            }
            o0 = get(p, o0, 7)
        }
        if (bf_starts(mn, "b.")) {
            reads = reads | BF_FLAGS
        }
        eff[0] = reads
        eff[1] = 0
        eff[2] = 0
        return
    }
    if (!bf_a64_result(mn) && !bf_a64_plain(mn) && !bf_a64_flags(mn)) {
        var named: u64 = bf_named(b, i)        // sans modèle : tous lus, les drapeaux peut-être
        eff[0] = named | BF_FLAGS
        eff[1] = 0
        eff[2] = named
        eff[3] = 1
        return
    }
    var results: u64 = 0
    if (word_is(mn, "ldp")) {
        results = 2
    } else if (bf_a64_result(mn) || bf_a64_load(mn)) {
        results = 1
    }
    var k: u64 = 0
    var o: u64 = get(p, i, 4)
    while (o != NIL) {
        if (get(p, o, 0) == O_MEM) {
            reads = reads | bf_addr(b, o)
            var imm_after: u64 = 0             // [x, #16]! ou [x], #16 : la base bouge
            var q: u64 = get(p, o, 7)
            while (q != NIL) {
                if (get(p, q, 0) == O_IMM) {
                    imm_after = 1
                }
                q = get(p, q, 7)
            }
            if (get(p, o, 2) != NONE && (get(p, o, 4) == 2 || imm_after == 1)) {
                based = based | bf_bit(b, get(p, o, 2))
            }
        } else if (get(p, o, 0) == O_REG) {
            if (k < results) {
                kills = kills | bf_bit(b, get(p, o, 2))
            } else {
                reads = reads | bf_bit(b, get(p, o, 2))
            }
        }
        k += 1
        o = get(p, o, 7)
    }
    var first: u64 = get(p, i, 4)
    if (word_is(mn, "movk") && first != NIL) {
        based = based | bf_bit(b, get(p, first, 2))
    }
    var writes: u64 = kills | based
    if (word_is(mn, "cset") || word_is(mn, "csel")) {
        reads = reads | BF_FLAGS
    }
    if (bf_a64_flags(mn)) {
        kills = kills | BF_FLAGS
        eff[3] = 1
    }
    eff[0] = reads
    eff[1] = kills & (reads ^ BF_EVERY)
    eff[2] = writes
}

fn bf_effect(b: ptr<BF>, i: u64, eff: ptr<u64>) {
    var p: ptr<P> = b[0].p
    var mn: slice<u8> = text_of(p, get(p, i, 2))
    var kernel: u64 = 0
    if (word_is(mn, "syscall") || word_is(mn, "svc")) {
        kernel = 1
    }
    if (kernel == 1 || word_is(mn, "call") || word_is(mn, "bl") || word_is(mn, "blr") || is_tail(p, i)) {
        var passed: u64 = 0
        if (kernel == 1 && b[0].a64 == 1) {
            passed = 0x3F | (1 << 8)           // x0 .. x5, x8
        } else if (kernel == 1) {
            passed = 1 | (1 << R_DI) | (1 << R_SI) | (1 << R_DX) | (1 << 10) | (1 << 8) | (1 << 9)
        } else {
            passed = bf_passed(b, i)
        }
        var given: u64 = 0
        if (kernel == 0) {
            given = bf_given(b, i)
        }
        eff[0] = passed | bf_named(b, i)
        if (is_tail(p, i)) {
            eff[0] = eff[0] | b[0].results     // il revient à notre appelant
        }
        eff[1] = BF_FLAGS | given
        eff[2] = BF_EVERY
        eff[3] = 1
        return
    }
    if (word_is(mn, "ret")) {
        eff[0] = b[0].results
        eff[1] = 0
        eff[2] = 0
        eff[3] = 0
        return
    }
    if (b[0].a64 == 1) {
        bf_effect_a64(b, i, eff)
    } else {
        bf_effect_x86(b, i, eff)
    }
}

fn bf_push(b: ptr<BF>, v: ptr<Vec<u64>>, x: u64) {
    vec_push_or_exit(u64, v, &b[0].p[0].heap, x)
}

fn bf_flatten(b: ptr<BF>, head: u64) {
    var p: ptr<P> = b[0].p
    var k: u64 = head
    while (k != NIL) {
        bf_push(b, &b[0].items, k)
        if (get(p, k, 0) == I_LOOP) {
            bf_flatten(b, get(p, k, 4))
        }
        k = get(p, k, 7)
    }
}

// l'élément qui porte cette étiquette, NONE sinon
fn bf_label_at(b: ptr<BF>, name: u64) -> u64 {
    var p: ptr<P> = b[0].p
    var its: slice<u64> = vec_slice(u64, &b[0].items)
    var found: u64 = NONE
    for (var j: u64 = 0; j < its.len; j += 1) {
        var kd: u64 = get(p, its[j], 0)
        if ((kd == I_LABEL || kd == I_LOOP) && same_text(p, get(p, its[j], 2), name)) {
            found = j
        }
    }
    return found
}

// _Live._successors, puis les effets et le point fixe (de la fin vers le début)
fn bf_live(b: ptr<BF>) {
    var p: ptr<P> = b[0].p
    var its: slice<u64> = vec_slice(u64, &b[0].items)
    var n: u64 = its.len
    var eff: [u64; 4]
    for (var k: u64 = 0; k < n; k += 1) {
        var i: u64 = its[k]
        bf_push(b, &b[0].s0, b[0].sv.len)
        var falls: u64 = 1
        var lost: u64 = 0
        eff[0] = 0
        eff[1] = 0
        eff[2] = 0
        eff[3] = 0
        if (instr_kind(p, i)) {
            bf_effect(b, i, &eff[0])
            var mn: slice<u8> = text_of(p, get(p, i, 2))
            var first: u64 = get(p, i, 4)
            if (first != NIL && get(p, first, 0) == O_REG && get(p, first, 5) != 0 && (word_is(mn, "jmp") || word_is(mn, "br"))) {
                var t: u64 = get(p, get(p, first, 5), 4)
                while (t != NIL) {
                    var j: u64 = bf_label_at(b, get(p, t, 2))
                    if (j == NONE) {
                        lost = 1
                    } else {
                        bf_push(b, &b[0].sv, j)
                    }
                    t = get(p, t, 7)
                }
                falls = 0
            } else if (is_tail(p, i)) {
                falls = 0
            } else if (word_is(mn, "jmp") || word_is(mn, "b") || bf_branch(mn)) {
                var seen: u64 = 0
                var o: u64 = first
                while (o != NIL) {
                    if (get(p, o, 0) == O_LABEL) {
                        seen = 1
                        var j2: u64 = bf_label_at(b, get(p, o, 2))
                        if (j2 == NONE) {
                            lost = 1
                        } else {
                            bf_push(b, &b[0].sv, j2)
                        }
                    }
                    o = get(p, o, 7)
                }
                if (seen == 0) {
                    lost = 1
                }
                if (!bf_branch(mn)) {
                    falls = 0
                }
            } else if (word_is(mn, "ret") || word_is(mn, "ud2") || word_is(mn, "brk")) {
                falls = 0
            } else if (word_is(mn, "br")) {
                lost = 1
                falls = 0
            }
        }
        if (falls == 1) {
            bf_push(b, &b[0].sv, k + 1)
        }
        bf_push(b, &b[0].s1, b[0].sv.len)
        bf_push(b, &b[0].lost, lost)
        bf_push(b, &b[0].rd, eff[0])
        bf_push(b, &b[0].kl, eff[1])
        bf_push(b, &b[0].wr, eff[2])
        bf_push(b, &b[0].fw, eff[3])
        bf_push(b, &b[0].after, 0)
        bf_push(b, &b[0].newn, NONE)
    }
    bf_extended(b)
    var before: Vec<u64>
    vec_init(u64, &before)
    for (var k2: u64 = 0; k2 < n; k2 += 1) {
        bf_push(b, &before, 0)
    }
    bf_push(b, &before, BF_EVERY)               // au-delà de la fin : pas connu
    var bs: slice<u64> = vec_slice(u64, &before)
    var sv: slice<u64> = vec_slice(u64, &b[0].sv)
    var s0: slice<u64> = vec_slice(u64, &b[0].s0)
    var s1: slice<u64> = vec_slice(u64, &b[0].s1)
    var lo: slice<u64> = vec_slice(u64, &b[0].lost)
    var rd: slice<u64> = vec_slice(u64, &b[0].rd)
    var kl: slice<u64> = vec_slice(u64, &b[0].kl)
    var af: slice<u64> = vec_slice(u64, &b[0].after)
    var changed: u64 = 1
    while (changed == 1) {
        changed = 0
        for (var j3: u64 = n; j3 > 0; j3 -= 1) {
            var k3: u64 = j3 - 1
            var out: u64 = 0
            for (var q: u64 = s0[k3]; q < s1[k3]; q += 1) {
                out = out | bs[sv[q]]
            }
            if (lo[k3] == 1) {
                out = BF_EVERY
            }
            if (instr_kind(p, its[k3])) {
                af[k3] = out
                out = (out & (kl[k3] ^ BF_EVERY)) | rd[k3]
            }
            if (out != bs[k3]) {
                bs[k3] = out
                changed = 1
            }
        }
    }
}

// setl al puis movzx eax, al : les deux ensemble ne lisent rien de l'ancien rax (_extended)
fn bf_extended(b: ptr<BF>) {
    var p: ptr<P> = b[0].p
    var its: slice<u64> = vec_slice(u64, &b[0].items)
    var rd: slice<u64> = vec_slice(u64, &b[0].rd)
    var kl: slice<u64> = vec_slice(u64, &b[0].kl)
    for (var k: u64 = 0; k + 1 < its.len; k += 1) {
        var i: u64 = its[k]
        var nx: u64 = its[k + 1]
        if (!instr_kind(p, i) || !instr_kind(p, nx)) {
            continue
        }
        var mn: slice<u8> = text_of(p, get(p, i, 2))
        if (!bf_starts(mn, "set") || !mnemonic_is(p, nx, "movzx")) {
            continue
        }
        var reg: u64 = bf_gpr(b, get(p, i, 4))
        if (reg == NONE) {
            continue
        }
        var same: u64 = 1                      // {_gpr(o) for o in n.operands} == {reg}
        var o: u64 = get(p, nx, 4)
        while (o != NIL) {
            if (bf_gpr(b, o) != reg) {
                same = 0
            }
            o = get(p, o, 7)
        }
        if (same == 1) {
            var bit: u64 = bf_bit(b, reg)
            rd[k] = rd[k] & (bit ^ BF_EVERY)
            kl[k] = kl[k] | bit
        }
    }
}

// --- _Block : une liste de nœuds, ses changements appliqués ensemble à la fin ---------------------

fn bf_n(b: ptr<BF>) -> u64 {
    return b[0].ln.len
}

// l'instruction à la place k du bloc, NIL sinon
fn bf_instr(b: ptr<BF>, k: u64) -> u64 {
    if (k >= b[0].ln.len) {
        return NIL
    }
    var i: u64 = vget(&b[0].ln, k)
    if (!instr_kind(b[0].p, i)) {
        return NIL
    }
    return i
}

fn bf_flat(b: ptr<BF>, k: u64) -> u64 {
    return vget(&b[0].lf, k)
}

fn bf_changed(b: ptr<BF>, k: u64) -> bool {
    return vget(&b[0].newn, bf_flat(b, k)) != NONE
}

fn bf_set(b: ptr<BF>, k: u64, x: u64) {
    vput(&b[0].newn, bf_flat(b, k), x)
}

fn bf_dead(b: ptr<BF>, what: u64, k: u64) -> bool {
    return (vget(&b[0].after, bf_flat(b, k)) & what) == 0
}

fn bf_keeps(b: ptr<BF>, k: u64) -> bool {
    return vget(&b[0].fw, bf_flat(b, k)) == 0
}

fn bf_reads(b: ptr<BF>, what: u64, k: u64) -> bool {
    return (vget(&b[0].rd, bf_flat(b, k)) & what) != 0
}

fn bf_writes(b: ptr<BF>, what: u64, k: u64) -> bool {
    return (vget(&b[0].wr, bf_flat(b, k)) & what) != 0
}

// engendrée, pas écrite dans le source (_made)
fn bf_made(p: ptr<P>, i: u64) -> bool {
    if (!instr_kind(p, i)) {
        return 0
    }
    if (bf_origin(p, i)) {
        return 1
    }
    var mn: slice<u8> = text_of(p, get(p, i, 2))
    var src: slice<u8> = text_of(p, get(p, i, 3))
    if (!bf_branch(mn)) {
        return 0
    }
    for (var j: u64 = 0; j < src.len; j += 1) {
        if (src[j] == '<') {
            return 1
        }
    }
    return 0
}

// x86 : OPPOSITE (ses clés) ; _SAME ramène c, nc, nae, nb, z, nz à b, ae, b, ae, e, ne
fn bf_x86_cc(cc: slice<u8>) -> u64 {
    var keys: slice<u8> = "o,no,b,ae,e,ne,be,a,s,ns,p,np,l,ge,le,g,"
    if (bf_in(keys, cc)) {
        return 1
    }
    return 0
}

fn bf_same(p: ptr<P>, cc: slice<u8>) -> u64 {
    if (word_is(cc, "c") || word_is(cc, "nae")) {
        return word_ref(p, "b")
    }
    if (word_is(cc, "nc") || word_is(cc, "nb")) {
        return word_ref(p, "ae")
    }
    if (word_is(cc, "z")) {
        return word_ref(p, "e")
    }
    if (word_is(cc, "nz")) {
        return word_ref(p, "ne")
    }
    return word_ref(p, cc)
}

// (_condition) : 0 aucune ; 1 cset, 2 csel, 3 b., 4 cmov, 5 set, 6 j ; cc[0] : la condition (texte)
fn bf_cond(p: ptr<P>, i: u64, cc: ptr<u64>) -> u64 {
    var mn: slice<u8> = text_of(p, get(p, i, 2))
    if (word_is(mn, "cset") || word_is(mn, "csel")) {
        var last: u64 = get(p, i, 4)
        while (last != NIL && get(p, last, 7) != NIL) {
            last = get(p, last, 7)
        }
        if (last == NIL || get(p, last, 0) != O_LABEL) {
            return 0
        }
        cc[0] = get(p, last, 2)
        if (word_is(mn, "cset")) {
            return 1
        }
        return 2
    }
    if (bf_starts(mn, "b.")) {
        var rest: slice<u8> = mn[2..mn.len]
        cc[0] = word_ref(p, rest)
        return 3
    }
    if (bf_starts(mn, "cmov")) {
        var r4: slice<u8> = mn[4..mn.len]
        var s4: u64 = bf_same(p, r4)
        var t4: slice<u8> = text_of(p, s4)
        if (bf_x86_cc(t4) == 1) {
            cc[0] = s4
            return 4
        }
    }
    if (bf_starts(mn, "set")) {
        var r3: slice<u8> = mn[3..mn.len]
        var s3: u64 = bf_same(p, r3)
        var t3: slice<u8> = text_of(p, s3)
        if (bf_x86_cc(t3) == 1) {
            cc[0] = s3
            return 5
        }
    }
    if (bf_starts(mn, "j")) {
        var r1: slice<u8> = mn[1..mn.len]
        var s1: u64 = bf_same(p, r1)
        var t1: slice<u8> = text_of(p, s1)
        if (bf_x86_cc(t1) == 1) {
            cc[0] = s1
            return 6
        }
    }
    return 0
}

// la condition contraire (OPPOSITE, OPPOSITE_A64)
fn bf_opposite(p: ptr<P>, cc: u64, a64: u64) -> u64 {
    var t: slice<u8> = text_of(p, cc)
    var pairs: slice<u8> = "o,no,b,ae,e,ne,be,a,s,ns,p,np,l,ge,le,g,"
    if (a64 == 1) {
        pairs = "eq,ne,hs,lo,mi,pl,vs,vc,hi,ls,ge,lt,gt,le,"
    }
    var start: u64 = 0
    var idx: u64 = 0
    var prev: slice<u8> = pairs[0..0]
    for (var j: u64 = 0; j < pairs.len; j += 1) {
        if (pairs[j] == ',') {
            var w: slice<u8> = pairs[start..j]
            if ((idx & 1) == 1 && word_is(t, prev)) {
                return word_ref(p, w)
            }
            if ((idx & 1) == 1 && word_is(t, w)) {
                return word_ref(p, prev)
            }
            prev = w
            idx += 1
            start = j + 1
        }
    }
    unsupported("boolflags : une condition sans contraire")
    return cc
}

fn bf_copy(p: ptr<P>, n: u64) -> u64 {
    return node(p, get(p, n, 0), get(p, n, 1), get(p, n, 2), get(p, n, 3), get(p, n, 4), get(p, n, 5), get(p, n, 6))
}

// l'instruction i avec la condition cc (_with) ; start : 1 cset, 2 csel, 3 b., 4 cmov, 5 set, 6 j
fn bf_with(p: ptr<P>, i: u64, start: u64, cc: u64) -> u64 {
    var out: u64 = bf_copy(p, i)
    var src: slice<u8> = text_of(p, get(p, i, 3))
    var cct: slice<u8> = text_of(p, cc)
    if (start == 1 || start == 2) {
        var ops: u64 = NIL                     // les opérandes, la dernière remplacée
        var o: u64 = get(p, i, 4)
        var oldlab: u64 = NONE
        while (o != NIL) {
            if (get(p, o, 7) == NIL) {
                oldlab = get(p, o, 2)
                ops = append(p, ops, node(p, O_LABEL, 0, cc, 0, 0, 0, 0))
            } else {
                ops = append(p, ops, bf_copy(p, o))
            }
            o = get(p, o, 7)
        }
        set(p, out, 4, ops)
        var olt: slice<u8> = text_of(p, oldlab)
        var keep: u64 = src.len
        if (src.len >= olt.len) {
            var endpart: slice<u8> = src[src.len - olt.len..src.len]
            if (word_is(endpart, olt)) {
                keep = src.len - olt.len
            }
        }
        var head: slice<u8> = src[0..keep]
        var m: u64 = mark(p)
        put_str(p, head)
        put_str(p, cct)
        set(p, out, 3, since(p, m))
        return out
    }
    var pre: slice<u8> = "j"
    if (start == 3) {
        pre = "b."
    } else if (start == 4) {
        pre = "cmov"
    } else if (start == 5) {
        pre = "set"
    }
    var mn: slice<u8> = text_of(p, get(p, i, 2))
    var m2: u64 = mark(p)
    put_str(p, pre)
    put_str(p, cct)
    var newmn: u64 = since(p, m2)
    set(p, out, 2, newmn)
    var rest: slice<u8> = src
    if (bf_starts(src, mn)) {
        rest = src[mn.len..src.len]
    }
    var m3: u64 = mark(p)
    put_str(p, pre)
    put_str(p, cct)
    put_str(p, rest)
    set(p, out, 3, since(p, m3))
    return out
}

// r de xor r, r ou de mov r, 0 ; NONE sinon (_zeroed)
fn bf_zeroed(b: ptr<BF>, i: u64) -> u64 {
    var p: ptr<P> = b[0].p
    var a: u64 = get(p, i, 4)
    if (a == NIL) {
        return NONE
    }
    var c2: u64 = get(p, a, 7)
    if (c2 == NIL || get(p, c2, 7) != NIL) {
        return NONE
    }
    if (mnemonic_is(p, i, "xor") && bf_gpr(b, a) == bf_gpr(b, c2)) {
        return bf_gpr(b, a)
    }
    if (mnemonic_is(p, i, "mov") && get(p, c2, 0) == O_IMM && get(p, c2, 2) == 0) {
        return bf_gpr(b, a)
    }
    return NONE
}

fn bf_has(v: ptr<Vec<u64>>, x: u64) -> bool {
    var s: slice<u64> = vec_slice(u64, v)
    for (var j: u64 = 0; j < s.len; j += 1) {
        if (s[j] == x) {
            return 1
        }
    }
    return 0
}

// les lecteurs des drapeaux de la comparaison en at, tous pour == 0 ou != 0 ; vide sinon (readers)
fn bf_readers(b: ptr<BF>, at: u64, out: ptr<Vec<u64>>) -> bool {
    var p: ptr<P> = b[0].p
    var k: u64 = at
    var i: u64 = bf_instr(b, at)
    while (i != NIL && !bf_dead(b, BF_FLAGS, k)) {
        k += 1
        i = bf_instr(b, k)
        if (i == NIL || !bf_keeps(b, k)) {
            return 0
        }
        if (bf_reads(b, BF_FLAGS, k)) {
            var cc: [u64; 1]
            var st: u64 = bf_cond(p, i, &cc[0])
            if (st == 0) {
                return 0
            }
            var ct: slice<u8> = text_of(p, cc[0])
            if (!word_is(ct, "e") && !word_is(ct, "ne") && !word_is(ct, "eq")) {
                return 0
            }
            bf_push(b, out, k)
        }
    }
    return out[0].len > 0
}

// (le setcc / cset qui a donné sa valeur à reg, les movzx de reg après lui, les xor r, r entre) quand
// les drapeaux qu'il a lus sont encore là en at (maker) ; rend la place du setcc, NONE sinon
fn bf_maker(b: ptr<BF>, at: u64, reg: u64, ext: ptr<Vec<u64>>, zeros: ptr<Vec<u64>>) -> u64 {
    var p: ptr<P> = b[0].p
    var bit: u64 = bf_bit(b, reg)
    for (var j: u64 = at; j > 0; j -= 1) {
        var k: u64 = j - 1
        var i: u64 = bf_instr(b, k)
        if (i == NIL) {
            return NONE
        }
        var mn: slice<u8> = text_of(p, get(p, i, 2))
        if (bf_control(mn)) {
            return NONE
        }
        if ((bf_starts(mn, "set") || word_is(mn, "cset")) && bf_gpr(b, get(p, i, 4)) == reg) {
            if (bf_made(p, i) && !bf_changed(b, k)) {
                return k
            }
            return NONE
        }
        if (bf_writes(b, bit, k)) {
            var second: u64 = NIL
            if (get(p, i, 4) != NIL) {
                second = get(p, get(p, i, 4), 7)
            }
            if (!word_is(mn, "movzx") || bf_gpr(b, second) != reg || !bf_made(p, i)) {
                return NONE
            }
            bf_push(b, ext, k)
        } else if (!bf_keeps(b, k)) {
            if (bf_zeroed(b, i) == NONE || !bf_made(p, i)) {
                return NONE
            }
            if (!bf_changed(b, k)) {
                bf_push(b, zeros, k)
            }
        }
    }
    return NONE
}

// le bool en made n'est lu par rien après at : retiré, avec sa mise à zéro, sauf si quelque chose
// le lit avant (drop)
fn bf_drop(b: ptr<BF>, made: u64, ext: ptr<Vec<u64>>, at: u64, reg: u64) {
    var p: ptr<P> = b[0].p
    var bit: u64 = bf_bit(b, reg)
    for (var k: u64 = made + 1; k < at; k += 1) {
        var i: u64 = bf_instr(b, k)
        if (!bf_has(ext, k) && i != NIL && bf_reads(b, bit, k)) {
            return
        }
    }
    bf_set(b, made, NIL)
    var es: slice<u64> = vec_slice(u64, ext)
    for (var e: u64 = 0; e < es.len; e += 1) {
        bf_set(b, es[e], NIL)
    }
    for (var j: u64 = made; j > 0; j -= 1) {
        var k2: u64 = j - 1
        var i2: u64 = bf_instr(b, k2)
        if (i2 == NIL) {
            return
        }
        var mn: slice<u8> = text_of(p, get(p, i2, 2))
        if (bf_control(mn)) {
            return
        }
        if (bf_zeroed(b, i2) == reg) {
            if (bf_made(p, i2) && !bf_changed(b, k2) && (word_is(mn, "mov") || bf_dead(b, BF_FLAGS, k2))) {
                bf_set(b, k2, NIL)
            }
            return
        }
        if (bf_reads(b, bit, k2) || bf_writes(b, bit, k2)) {
            return
        }
    }
}

// la comparaison de reg avec 0 en at, retirée si reg est un bool que les drapeaux disent encore (reread)
fn bf_reread(b: ptr<BF>, at: u64, reg: u64) {
    var p: ptr<P> = b[0].p
    if (reg == NONE) {
        return
    }
    var test: u64 = bf_instr(b, at)
    var readers: Vec<u64>
    vec_init(u64, &readers)
    if (mnemonic_is(p, test, "cbz") || mnemonic_is(p, test, "cbnz")) {
        bf_push(b, &readers, at)
    } else if (!bf_readers(b, at, &readers)) {
        return
    }
    var ext: Vec<u64>
    vec_init(u64, &ext)
    var zeros: Vec<u64>
    vec_init(u64, &zeros)
    var made: u64 = bf_maker(b, at, reg, &ext, &zeros)
    if (made == NONE || readers.len == 0) {
        return
    }
    var rs: slice<u64> = vec_slice(u64, &readers)
    for (var r: u64 = 0; r < rs.len; r += 1) {
        if (!bf_made(p, vget(&b[0].ln, rs[r]))) {
            return
        }
    }
    var setter: u64 = bf_instr(b, made)
    var cc: [u64; 1]
    if (bf_cond(p, setter, &cc[0]) == 0) {
        return
    }
    var a64: u64 = 0
    if (mnemonic_is(p, setter, "cset")) {
        a64 = 1
    }
    for (var r2: u64 = 0; r2 < rs.len; r2 += 1) {
        var k: u64 = rs[r2]
        var i: u64 = bf_instr(b, k)
        if (mnemonic_is(p, i, "cbz") || mnemonic_is(p, i, "cbnz")) {
            var to: u64 = cc[0]
            if (mnemonic_is(p, i, "cbz")) {
                to = bf_opposite(p, cc[0], 1)
            }
            var lab: u64 = get(p, i, 4)
            var m: u64 = mark(p)
            put_str(p, "b.")
            put_ref(p, to)
            var tmn: u64 = since(p, m)
            var m2: u64 = mark(p)
            put_ref(p, tmn)
            put_str(p, " ")
            put_ref(p, get(p, lab, 2))
            var nw: u64 = bf_copy(p, i)
            set(p, nw, 2, tmn)
            set(p, nw, 3, since(p, m2))
            var lc: u64 = bf_copy(p, lab)
            set(p, nw, 4, lc)
            bf_set(b, k, nw)
            continue
        }
        var own: [u64; 1]
        own[0] = NONE
        var st: u64 = bf_cond(p, i, &own[0])
        var want: u64 = NONE
        var isne: u64 = 0
        if (own[0] != NONE) {
            var ot: slice<u8> = text_of(p, own[0])
            if (word_is(ot, "ne")) {
                isne = 1
            }
        }
        if (isne == 1) {
            want = cc[0]
        } else {
            want = bf_opposite(p, cc[0], a64)
        }
        bf_set(b, k, bf_with(p, i, st, want))
    }
    if (!bf_has(&readers, at)) {
        bf_set(b, at, NIL)
    }
    var zs: slice<u64> = vec_slice(u64, &zeros)
    for (var z: u64 = 0; z < zs.len; z += 1) {     // xor r, r écrit les drapeaux, mov non
        var zi: u64 = bf_instr(b, zs[z])
        var src: slice<u8> = text_of(p, get(p, zi, 3))
        var comma: u64 = src.len
        for (var q: u64 = 0; q < src.len; q += 1) {
            if (src[q] == ',' && comma == src.len) {
                comma = q
            }
        }
        var name: slice<u8> = src[0..comma]
        if (bf_starts(name, "xor")) {
            name = name[3..name.len]
        }
        while (name.len > 0 && name[0] == ' ') {
            name = name[1..name.len]
        }
        while (name.len > 0 && name[name.len - 1] == ' ') {
            name = name[0..name.len - 1]
        }
        var m3: u64 = mark(p)
        put_str(p, "mov ")
        put_str(p, name)
        put_str(p, ", 0")
        var ztext: u64 = since(p, m3)
        var zn: u64 = bf_copy(p, zi)
        set(p, zn, 2, word_ref(p, "mov"))
        set(p, zn, 3, ztext)
        var z0: u64 = bf_copy(p, get(p, zi, 4))
        set(p, z0, 7, imm_op(p, 0, 0))
        set(p, zn, 4, z0)
        bf_set(b, zs[z], zn)
    }
    if (bf_dead(b, bf_bit(b, reg), at)) {
        bf_drop(b, made, &ext, at, reg)
    }
}

// la liste a un setcc / cset engendré (_candidate)
fn bf_candidate(p: ptr<P>, head: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        if (instr_kind(p, k) && bf_origin(p, k)) {
            var mn: slice<u8> = text_of(p, get(p, k, 2))
            if (word_is(mn, "cset") || bf_starts(mn, "set")) {
                return 1
            }
        }
        k = get(p, k, 7)
    }
    return 0
}

fn bf_any(p: ptr<P>, head: u64) -> bool {
    if (bf_candidate(p, head)) {
        return 1
    }
    var k: u64 = head
    while (k != NIL) {
        if (get(p, k, 0) == I_LOOP && bf_any(p, get(p, k, 4))) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

// un bloc : ses places dans items (dans l'ordre), run, puis la liste refaite
fn bf_block(b: ptr<BF>, head: u64) -> u64 {
    var p: ptr<P> = b[0].p
    vec_init(u64, &b[0].ln)
    vec_init(u64, &b[0].lf)
    var its: slice<u64> = vec_slice(u64, &b[0].items)
    var at: u64 = 0
    var k: u64 = head
    while (k != NIL) {
        while (its[at] != k) {
            at += 1
        }
        bf_push(b, &b[0].ln, k)
        bf_push(b, &b[0].lf, at)
        k = get(p, k, 7)
    }
    var n: u64 = bf_n(b)
    for (var j: u64 = 0; j < n; j += 1) {     // run
        var i: u64 = bf_instr(b, j)
        if (i == NIL || bf_changed(b, j)) {
            continue
        }
        var ops: u64 = get(p, i, 4)
        if (mnemonic_is(p, i, "cmp") && ops != NIL && get(p, ops, 7) != NIL && get(p, get(p, ops, 7), 7) == NIL) {
            var second: u64 = get(p, ops, 7)
            if (get(p, second, 0) == O_IMM && get(p, second, 2) == 0) {
                bf_reread(b, j, bf_gpr(b, ops))
            }
        } else if ((mnemonic_is(p, i, "cbz") || mnemonic_is(p, i, "cbnz")) && ops != NIL) {
            bf_reread(b, j, bf_gpr(b, get(p, ops, 7)))
        }
    }
    var out: u64 = NIL                         // result
    var last: u64 = NIL
    for (var j2: u64 = 0; j2 < n; j2 += 1) {
        var x: u64 = vget(&b[0].ln, j2)
        var nw: u64 = vget(&b[0].newn, vget(&b[0].lf, j2))
        if (nw == NIL) {
            continue
        }
        if (nw != NONE) {
            x = nw
        }
        if (last == NIL) {
            out = x
        } else {
            set(p, last, 7, x)
        }
        last = x
    }
    if (last != NIL) {
        set(p, last, 7, NIL)
    }
    return out
}

// les listes (le corps, ceux des boucles), chacune refaite si elle a un setcc engendré
fn bf_lists(b: ptr<BF>, head: u64) -> u64 {
    var p: ptr<P> = b[0].p
    var out: u64 = head
    if (bf_candidate(p, head)) {
        out = bf_block(b, head)
    }
    var k: u64 = out
    while (k != NIL) {
        if (get(p, k, 0) == I_LOOP) {
            set(p, k, 4, bf_lists(b, get(p, k, 4)))
        }
        k = get(p, k, 7)
    }
    return out
}

// boolflags.reuse : le corps de la fonction, refait
fn bool_flags(c: ptr<C>, head: u64, a64: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (!bf_any(p, head)) {
        return head
    }
    var bf: BF
    var b: ptr<BF> = &bf
    b[0].p = p
    b[0].m = c[0].m
    b[0].a64 = a64
    vec_init(u64, &b[0].items)
    vec_init(u64, &b[0].rd)
    vec_init(u64, &b[0].kl)
    vec_init(u64, &b[0].wr)
    vec_init(u64, &b[0].fw)
    vec_init(u64, &b[0].after)
    vec_init(u64, &b[0].s0)
    vec_init(u64, &b[0].s1)
    vec_init(u64, &b[0].sv)
    vec_init(u64, &b[0].lost)
    vec_init(u64, &b[0].newn)
    b[0].results = bf_results(c, b)
    bf_flatten(b, head)
    bf_live(b)
    return bf_lists(b, head)
}

// la vue d'un registre plus étroite que 32 bits, ou le registre lu comme valeur (folds._register_reads)
fn reads_reg(p: ptr<P>, n: u64, r: u64) -> bool {
    var rd: u64 = reads_of(p, n)
    if (rd != NIL) {                           // syscall : rax, puis ses arguments (reads)
        if (r == R_AX) {
            return 1
        }
        for (var k: u64 = get(p, rd, 2); k < get(p, rd, 3); k += 1) {
            if (sys_reg_of(p, rd, k) == r) {
                return 1
            }
        }
        return 0
    }
    if (mnemonic_is(p, n, "lock cmpxchg") && r == R_AX) {
        return 1
    }
    if ((mnemonic_is(p, n, "div") || mnemonic_is(p, n, "idiv")) && (r == R_AX || r == R_DX)) {
        return 1                               // rdx:rax, implicites
    }
    if ((mnemonic_is(p, n, "cqo") || mnemonic_is(p, n, "cdq")) && r == R_AX) {
        return 1
    }
    if (mnemonic_is(p, n, "mul") && r == R_AX) {
        return 1
    }
    var dest_read: u64 = 1
    if (mnemonic_is(p, n, "mov") || mnemonic_is(p, n, "lea") || mnemonic_is(p, n, "movzx") || mnemonic_is(p, n, "rorx")) {
        dest_read = 0
    }
    if (mnemonic_is(p, n, "shlx") || mnemonic_is(p, n, "shrx") || mnemonic_is(p, n, "sarx")) {
        dest_read = 0
    }
    if (mnemonic_is(p, n, "movsx") || mnemonic_is(p, n, "movsxd")) {
        dest_read = 0
    }
    var o: u64 = get(p, n, 4)
    var at: u64 = 0
    while (o != NIL) {
        if (get(p, o, 0) == O_REG && get(p, o, 2) == r && (at > 0 || dest_read == 1)) {
            return 1
        }
        at += 1
        o = get(p, o, 7)
    }
    return 0
}

fn narrow_use(p: ptr<P>, n: u64, r: u64) -> bool {
    var o: u64 = get(p, n, 4)
    while (o != NIL) {
        if (get(p, o, 0) == O_REG && get(p, o, 2) == r && get(p, o, 3) != 64 && get(p, o, 3) != 32) {
            return 1
        }
        o = get(p, o, 7)
    }
    return 0
}

fn writes_reg(p: ptr<P>, n: u64, r: u64) -> bool {
    if (mnemonic_is(p, n, "lock xadd") || mnemonic_is(p, n, "lock xchg")) {   // src_written : l'ancienne valeur
        var src: u64 = get(p, get(p, n, 4), 7)
        return src != NIL && get(p, src, 0) == O_REG && get(p, src, 2) == r
    }
    if (mnemonic_is(p, n, "lock cmpxchg")) {
        return r == R_AX
    }
    if (mnemonic_is(p, n, "syscall")) {
        return r == R_AX || r == R_CX || r == 11
    }
    if (mnemonic_is(p, n, "div") || mnemonic_is(p, n, "idiv") || mnemonic_is(p, n, "mul")) {
        return r == R_AX || r == R_DX          // l'opérande est lu, rdx:rax écrits
    }
    if (mnemonic_is(p, n, "cqo") || mnemonic_is(p, n, "cdq")) {
        return r == R_DX
    }
    if (mnemonic_is(p, n, "cmp")) {
        return 0
    }
    var o: u64 = get(p, n, 4)
    return o != NIL && get(p, o, 0) == O_REG && get(p, o, 2) == r
}

// atomic=1 ou consume=1 (un opérande mémoire marqué)
fn atomic_marked(p: ptr<P>, n: u64) -> bool {
    var o: u64 = get(p, n, 4)
    while (o != NIL) {
        if (get(p, o, 0) == O_MEM && (get(p, o, 1) & 3) != 0) {
            return 1
        }
        o = get(p, o, 7)
    }
    return 0
}

// après mov d, s : l'instruction qui écrit d sans lire sa valeur, d lu seulement dans des adresses
// avant elle ; NIL s'il n'y en a pas, ou si s change avant (folds._through)
fn through(p: ptr<P>, from: u64, d: u64, s: u64) -> u64 {
    var k: u64 = from
    while (k != NIL) {
        if (get(p, k, 0) != I_INSTR || get(p, k, 5) == NONE || mnemonic_is(p, k, "jmp") || mnemonic_is(p, k, "ret") || mnemonic_is(p, k, "call")) {
            return NIL
        }
        if (atomic_marked(p, k)) {             // folds._plain : ni atomic ni consume
            return NIL
        }
        var rd: u64 = reads_of(p, k)
        if (rd != NIL && get(p, rd, 3) > get(p, rd, 2)) {   // ni reads (syscall)
            return NIL
        }
        if (reads_reg(p, k, d) || narrow_use(p, k, d)) {
            return NIL
        }
        if (writes_reg(p, k, d)) {
            return k
        }
        if (writes_reg(p, k, s)) {
            return NIL
        }
        k = get(p, k, 7)
    }
    return NIL
}

fn word_char(b: u8) -> bool {
    if ((b >= 'a' && b <= 'z') || (b >= 'A' && b <= 'Z')) {
        return 1
    }
    return (b >= '0' && b <= '9') || b == '_' || b == '.'
}

// le texte, chaque dn entier (ni lettre, chiffre, _ ou . autour) devenu sn
fn renamed_text(p: ptr<P>, text: u64, dn: u64, sn: u64) -> u64 {
    var m: u64 = mark(p)
    var t: slice<u8> = text_of(p, text)
    var d: slice<u8> = text_of(p, dn)
    var j: u64 = 0
    while (j < t.len) {
        var hit: u64 = 0
        if (j + d.len <= t.len && (j == 0 || !word_char(t[j - 1]))) {
            hit = 1
            for (var q: u64 = 0; q < d.len; q += 1) {
                if (t[j + q] != d[q]) {
                    hit = 0
                }
            }
            if (hit == 1 && j + d.len < t.len && word_char(t[j + d.len])) {
                hit = 0
            }
        }
        if (hit == 1) {
            put_ref(p, sn)
            j += d.len
        } else {
            put_byte(p, t[j])
            j += 1
        }
    }
    return since(p, m)
}

// --- l'IR en texte (irdump) ---------------------------------------------------------------------

// (Expect metric op value line word= uarch= arg= at= per=) : après un défaut, nommés (parse.cl)
fn expect_field(w: ptr<Writer>, named: ptr<u64>, value: u64, default: u64, name: slice<u8>) -> bool {
    if (value == default) {
        named[0] = 1
        return 0
    }
    write_byte(w, ' ')
    if (named[0] == 1) {
        write_str(w, name)
        write_byte(w, '=')
    }
    return 1
}

fn dump_expect(p: ptr<P>, w: ptr<Writer>, e: u64) {
    write_str(w, "(Expect ")
    quoted_ref(p, w, get(p, e, 2))
    write_byte(w, ' ')
    if (get(p, e, 3) == NONE) {
        write_str(w, "\"\"")
    } else {
        quoted_ref(p, w, get(p, e, 3))
    }
    write_byte(w, ' ')
    quoted_ref(p, w, get(p, e, 4))
    write_byte(w, ' ')
    write_u64(w, get(p, e, 1))
    var x: u64 = get(p, e, 6)
    var named: u64 = 0
    if (expect_field(w, &named, get(p, e, 5), NONE, "word")) {
        quoted_ref(p, w, get(p, e, 5))
    }
    if (expect_field(w, &named, get(p, x, 2), NONE, "uarch")) {
        quoted_ref(p, w, get(p, x, 2))
    }
    if (expect_field(w, &named, get(p, x, 3), NONE, "arg")) {
        quoted_ref(p, w, get(p, x, 3))
    }
    if (expect_field(w, &named, get(p, x, 5), 0, "at")) {
        write_u64(w, get(p, x, 5))
    }
    if (expect_field(w, &named, get(p, x, 4), NONE, "per")) {
        quoted_ref(p, w, get(p, x, 4))
    }
    write_byte(w, ')')
}

fn quoted_ref(p: ptr<P>, w: ptr<Writer>, r: u64) {
    write_byte(w, '"')
    var s: slice<u8> = text_of(p, r)
    for (var j: u64 = 0; j < s.len; j += 1) {
        var b8: u8 = s[j]
        if (b8 == '\\' || b8 == '"') {
            write_byte(w, '\\')
            write_byte(w, b8)
        } else if (b8 == '\n') {
            write_str(w, "\\n")
        } else {
            write_byte(w, b8)
        }
    }
    write_byte(w, '"')
}

// "rax", "ymm3" : un registre x86 (16 + k : xmm, ymm ou zmm k)
fn quoted_reg(w: ptr<Writer>, r: u64, bits: u64) {
    if (r >= 16 && r < 48) {
        write_byte(w, '"')
        if (bits == 128) {
            write_str(w, "xmm")
        } else if (bits == 256) {
            write_str(w, "ymm")
        } else {
            write_str(w, "zmm")
        }
        write_u64(w, r - 16)
        write_byte(w, '"')
        return
    }
    var name: slice<u8> = reg_name(r, bits)
    quoted_str(w, name)
}

fn quoted_str(w: ptr<Writer>, s: slice<u8>) {
    write_byte(w, '"')
    write_str(w, s)
    write_byte(w, '"')
}

fn signed_out(w: ptr<Writer>, v: u64) {
    if ((v >> 63) == 1) {
        write_byte(w, '-')
        write_u64(w, 0 - v)
    } else {
        write_u64(w, v)
    }
}

fn dump_operand(p: ptr<P>, w: ptr<Writer>, o: u64) {
    var kd: u64 = get(p, o, 0)
    if (kd == O_REG) {
        write_str(w, "(RegOp ")
        quoted_reg(w, get(p, o, 2), get(p, o, 3))
    } else if (kd == O_IMM) {
        write_str(w, "(ImmOp ")
        if (get(p, o, 3) != 0) {
            signed_out(w, get(p, o, 2))
        } else {
            write_u64(w, get(p, o, 2))
        }
    } else if (kd == O_LABEL) {
        write_str(w, "(LabelOp ")
        quoted_ref(p, w, get(p, o, 2))
        if (get(p, o, 3) == 1) {
            write_str(w, " 1")
        }
        if (get(p, o, 5) == 2) {
            write_str(w, " results=[\"rax\" \"rdx\"]")
        }
    } else if (get(p, o, 0) == O_MEM && get(p, o, 2) == G_RIP && get(p, o, 6) != 0) {
        write_str(w, "(MemOp \"rip\" nil disp=")  // [rip + G + k] (views.globals_at)
        signed_out(w, get(p, o, 6))
        var rs: u64 = get(p, o, 4)
        if (rs == 1) {
            write_str(w, " size=\"qword\"")
        } else if (rs == 3) {
            write_str(w, " size=\"dword\"")
        } else if (rs == 4) {
            write_str(w, " size=\"word\"")
        } else if (rs == 5) {
            write_str(w, " size=\"byte\"")
        }
        write_str(w, " symbol=")
        quoted_ref(p, w, get(p, o, 3))
    } else if (get(p, o, 6) != 0) {            // (MemOp base index scale disp size) : après un défaut, nommés
        write_str(w, "(MemOp ")
        if (get(p, o, 2) == NONE) {
            write_str(w, "nil")
        } else {
            var b2: slice<u8> = reg64(get(p, o, 2))
            quoted_str(w, b2)
        }
        if (get(p, o, 5) == NONE) {
            write_str(w, " nil")
        } else {
            write_byte(w, ' ')
            var i2: slice<u8> = reg64(get(p, o, 5))
            quoted_str(w, i2)
        }
        var named: u64 = 0
        if (get(p, o, 6) == 1) {
            named = 1
        } else {
            write_byte(w, ' ')
            write_u64(w, get(p, o, 6))
        }
        if (get(p, o, 3) == 0) {
            named = 1
        } else {
            write_byte(w, ' ')
            if (named == 1) {
                write_str(w, "disp=")
            }
            signed_out(w, get(p, o, 3))
        }
        var sz: u64 = get(p, o, 4)
        if (sz != 0) {
            write_byte(w, ' ')
            if (named == 1) {
                write_str(w, "size=")
            }
            if (sz == 1) {
                write_str(w, "\"qword\"")
            } else if (sz == 3) {
                write_str(w, "\"dword\"")
            } else if (sz == 4) {
                write_str(w, "\"word\"")
            } else if (sz == 7) {
                write_str(w, "\"xmmword\"")
            } else if (sz == 8) {
                write_str(w, "\"ymmword\"")
            } else {
                write_str(w, "\"byte\"")
            }
        }
    } else if (get(p, o, 2) == G_RIP) {       // (MemOp "rip" nil size="qword" symbol="nom")
        write_str(w, "(MemOp \"rip\" nil")
        if (get(p, o, 4) == 1) {
            write_str(w, " size=\"qword\"")
        } else if (get(p, o, 4) == 3) {
            write_str(w, " size=\"dword\"")
        } else if (get(p, o, 4) == 4) {
            write_str(w, " size=\"word\"")
        } else if (get(p, o, 4) == 5) {
            write_str(w, " size=\"byte\"")
        }
        write_str(w, " symbol=")
        quoted_ref(p, w, get(p, o, 3))
    } else {
        write_str(w, "(MemOp ")
        var base: slice<u8> = reg64(get(p, o, 2))
        quoted_str(w, base)
        write_str(w, " nil")
        if (get(p, o, 3) != 0 && get(p, o, 4) != A_SYM) {
            write_str(w, " disp=")
            signed_out(w, get(p, o, 3))
        }
        if (get(p, o, 4) == A_SYM) {           // (MemOp "x9" nil symbol="nom") : aarch64, :lo12:
            write_str(w, " symbol=")
            quoted_ref(p, w, get(p, o, 3))
        } else if (get(p, o, 4) == 1) {
            write_str(w, " size=\"qword\"")
        } else if (get(p, o, 4) == 2) {
            write_str(w, " size=\"!\"")
        } else if (get(p, o, 4) == 3) {
            write_str(w, " size=\"dword\"")
        }
    }
    write_byte(w, ')')
}

fn dump_nodes(p: ptr<P>, w: ptr<Writer>, head: u64) {
    write_byte(w, '[')
    var k: u64 = head
    while (k != NIL) {
        if (k != head) {
            write_byte(w, ' ')
        }
        dump_node(p, w, k)
        k = get(p, k, 7)
    }
    write_byte(w, ']')
}

fn dump_node(p: ptr<P>, w: ptr<Writer>, n: u64) {
    var kd: u64 = get(p, n, 0)
    if (kd == I_LABEL) {
        write_str(w, "(IrLabel ")
        quoted_ref(p, w, get(p, n, 2))
        write_byte(w, ')')
        return
    }
    if (kd == I_LOOP) {
        write_str(w, "(IrLoop ")
        quoted_ref(p, w, get(p, n, 2))
        write_byte(w, ' ')
        dump_nodes(p, w, get(p, n, 4))
        write_str(w, " [")
        var ex: u64 = get(p, n, 5)
        while (ex != NIL) {
            dump_expect(p, w, ex)
            ex = get(p, ex, 7)
            if (ex != NIL) {
                write_byte(w, ' ')
            }
        }
        write_str(w, "] ")
        write_u64(w, get(p, n, 1))
        if (get(p, n, 3) != 0 && get(p, n, 3) != NIL) {   // role : une boucle d'un verrou
            write_byte(w, ' ')
            quoted_ref(p, w, get(p, n, 3))
        }
        write_byte(w, ')')
        return
    }
    write_str(w, "(IrInstr ")
    quoted_ref(p, w, get(p, n, 2))
    write_str(w, " [")
    var o: u64 = get(p, n, 4)
    var rd: u64 = NIL
    while (o != NIL) {
        if (get(p, o, 0) == O_READS) {
            rd = o
        } else {
            if (o != get(p, n, 4)) {
                write_byte(w, ' ')
            }
            dump_operand(p, w, o)
        }
        o = get(p, o, 7)
    }
    write_str(w, "] ")
    write_u64(w, get(p, n, 1))
    write_byte(w, ' ')
    quoted_ref(p, w, get(p, n, 3))
    if (kd == I_BR0 || kd == I_BR1) {
        var prof: u64 = NIL
        if (get(p, n, 4) != NIL && get(p, get(p, n, 4), 0) == O_LABEL) {
            prof = get(p, get(p, n, 4), 4)
        }
        write_str(w, " (BranchInfo ")
        if (prof == NIL || prof == 0) {
            write_str(w, "nil")
        } else {                               // (BranchProfile "0.3"), (BranchProfile pattern="TTN")
            write_str(w, "(BranchProfile")
            if (get(p, prof, 2) != NONE) {
                write_byte(w, ' ')
                quoted_ref(p, w, get(p, prof, 2))
            }
            if (get(p, prof, 3) != NONE) {
                if (get(p, prof, 2) == NONE) {
                    write_str(w, " pattern=")
                } else {
                    write_byte(w, ' ')
                }
                quoted_ref(p, w, get(p, prof, 3))
            }
            write_byte(w, ')')
        }
        if (kd == I_BR0) {
            write_str(w, " 0)")
        } else {
            write_str(w, " 1)")
        }
    }
    if (get(p, n, 5) != NONE) {
        if (kd == I_BR0 || kd == I_BR1) {      // après branch : à sa place, sans nom
            write_byte(w, ' ')
        } else {
            write_str(w, " origin=")
        }
        quoted_ref(p, w, get(p, n, 5))
    }
    var first: u64 = get(p, n, 4)
    if (kd == I_INSTR && first != NIL && get(p, first, 0) == O_REG && get(p, first, 5) != 0 && (mnemonic_is(p, n, "jmp") || mnemonic_is(p, n, "br"))) {
        write_str(w, " table=")
        dump_table(p, w, get(p, first, 5))
        if (get(p, first, 6) == 1) {
            write_str(w, " dispatch=1")
        }
    }
    if (first != NIL && get(p, first, 0) == O_LABEL && get(p, first, 5) == 1) {
        write_str(w, " loop_test=1")
    }
    var pos: u64 = get(p, n, 6)
    var marked: bool = 0
    if (is_dispatch(p, n)) {
        marked = 1
    }
    if (pos == P_LOOP || pos == P_LOOP_D) {
        write_str(w, " pos=-1")
    } else if (pos != P_NONE && pos != P_NONE_D) {
        write_str(w, " pos=")
        write_u64(w, pos & (D_BIT ^ 0xFFFFFFFFFFFFFFFF))
    }
    var am: u64 = get(p, n, 4)                 // atomic=1, consume=1 : marqués sur l'opérande mémoire
    var sect: u64 = 0
    while (kd == I_INSTR && am != NIL) {
        if (get(p, am, 0) == O_MEM && (get(p, am, 1) & 3) == 1) {
            write_str(w, " atomic=1")
        } else if (get(p, am, 0) == O_MEM && (get(p, am, 1) & 3) == 2) {
            write_str(w, " consume=1")
        }
        if (get(p, am, 0) == O_MEM) {
            sect = sect | (get(p, am, 1) & 12)
        }
        am = get(p, am, 7)
    }
    if ((sect & 4) != 0) {
        write_str(w, " section=\"acquire\"")
    } else if ((sect & 8) != 0) {
        write_str(w, " section=\"release\"")
    }
    if (marked) {
        write_str(w, " dispatch_part=1")
    }
    if (kd == I_INSTR && is_tail(p, n)) {       // tail=1 args=["rdi" "rsi"]
        write_str(w, " tail=1")
        var na: u64 = get(p, get(p, n, 4), 6) - 1
        if (na > 0) {
            write_str(w, " args=[")
            for (var k: u64 = 0; k < na; k += 1) {
                if (k > 0) {
                    write_byte(w, ' ')
                }
                write_byte(w, '"')
                write_str(w, reg_name(abi_reg(k), 64))
                write_byte(w, '"')
            }
            write_byte(w, ']')
        }
    }
    var cm: u64 = get(p, n, 4)                 // copy=taille : marquée sur un opérande mémoire (champ 1 >> 16)
    while (kd == I_INSTR && cm != NIL) {
        if (get(p, cm, 0) == O_MEM && (get(p, cm, 1) >> 16) != 0) {
            write_str(w, " copy=")
            write_u64(w, get(p, cm, 1) >> 16)
        }
        cm = get(p, cm, 7)
    }
    if (rd != NIL && get(p, rd, 3) > get(p, rd, 2)) {
        write_str(w, " reads=[")
        for (var k: u64 = get(p, rd, 2); k < get(p, rd, 3); k += 1) {
            if (k > get(p, rd, 2)) {
                write_byte(w, ' ')
            }
            write_byte(w, '"')
            write_str(w, reg_name(sys_reg_of(p, rd, k), 64))
            write_byte(w, '"')
        }
        write_byte(w, ']')
    }
    write_byte(w, ')')
}

// le k-ième registre du noyau (O_READS : c, 1 sur aarch64)
fn sys_reg_of(p: ptr<P>, rd: u64, k: u64) -> u64 {
    if (get(p, rd, 4) == 1) {
        return a64_sys_reg(k)
    }
    return sys_reg(k)
}

// O_READS d'une instruction, ou NIL
fn reads_of(p: ptr<P>, n: u64) -> u64 {
    var o: u64 = get(p, n, 4)
    while (o != NIL) {
        if (get(p, o, 0) == O_READS) {
            return o
        }
        o = get(p, o, 7)
    }
    return NIL
}

// tables=[...] d'une fonction qui a des tables de sauts
fn dump_tables(c: ptr<C>, w: ptr<Writer>) {
    var p: ptr<P> = c[0].p
    if (c[0].tables == NIL) {
        return
    }
    write_str(w, " tables=[")
    var tb: u64 = c[0].tables
    while (tb != NIL) {
        if (tb != c[0].tables) {
            write_byte(w, ' ')
        }
        dump_table(p, w, get(p, tb, 2))
        tb = get(p, tb, 7)
    }
    write_byte(w, ']')
}

// (JumpTable ".Lf_match0_table" [".Lf_match0_arm0" ...] "rdi")
fn dump_table(p: ptr<P>, w: ptr<Writer>, tb: u64) {
    write_str(w, "(JumpTable ")
    quoted_ref(p, w, get(p, tb, 2))
    write_str(w, " [")
    var t: u64 = get(p, tb, 4)
    while (t != NIL) {
        if (t != get(p, tb, 4)) {
            write_byte(w, ' ')
        }
        quoted_ref(p, w, get(p, t, 2))
        t = get(p, t, 7)
    }
    write_str(w, "] ")
    var rn: slice<u8> = reg64(get(p, tb, 5))
    quoted_str(w, rn)
    write_byte(w, ')')
}

// --- une fonction ------------------------------------------------------------------------------

fn collect(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            add_var(c, get(p, k, 2), get(p, k, 3), 0)
        } else if (kd == N_IF) {
            collect(c, get(p, k, 5))
            collect(c, get(p, k, 6))
        } else if (kd == N_LOOP) {
            collect(c, get(p, k, 5))
            collect(c, get(p, k, 6))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                collect(c, get(p, am, 5))
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// N_FATTR sans rien : ni @data, ni @hot, ni drapeaux, ni N_FATTR2 rempli
// sans attribut qui change l'IR : @data (les valeurs du simulateur) n'en change rien
// @unsafe, @trusted, unsafe { } : rien dans l'IR (unsafes.py ne fait que les compter), sans @safety
fn plain_attrs(p: ptr<P>, a: u64) -> bool {
    var flags: u64 = get(p, a, 5)
    if ((flags & F_INLINE) != 0) {             // @inline : inline.py copie ses appels
        flags = flags - F_INLINE
    }
    if ((flags & F_UNSAFE) != 0) {
        flags = flags - F_UNSAFE
    }
    if ((flags & F_SAFE_PTR) != 0) {
        flags = flags - F_SAFE_PTR
    }
    if (get(p, a, 4) != NIL || flags != 0) {
        return 0
    }
    var more: u64 = get(p, a, 6)
    if (get(p, more, 2) != NONE || get(p, more, 3) != NONE) {
        return 0
    }
    return get(p, more, 5) == NIL
}

// --- comptime._literals : "texte" dans une expression, un tableau const anonyme .LstrN (ses octets,
// puis 0), un seul par texte ; pour toutes les fonctions du fichier et de ses imports, atteintes ou
// non (avant le tri de reached_only). Un genre de nœud que le parcours ne connaît pas : refusé (une
// chaîne cachée dedans changerait les numéros).

struct LS {
    texts: Vec<u64>
    names: Vec<u64>         // .LstrN de chaque texte
    unknown: u64
    swap: u64               // 1 : chaque N_STR devient N_ADDROF de son .LstrN
}

fn ls_expr(p: ptr<P>, ls: ptr<LS>, e: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_STR && ls[0].swap == 1) {
            for (var i: u64 = 0; i < ls[0].texts.len; i += 1) {
                if (same_text(p, vget(&ls[0].texts, i), get(p, k, 2))) {
                    set(p, k, 0, N_ADDROF)
                    set(p, k, 2, vget(&ls[0].names, i))
                    kd = N_ADDROF
                    break
                }
            }
        } else if (kd == N_STR) {
            if (!has_text(p, &ls[0].texts, get(p, k, 2))) {
                vec_push_or_exit(u64, &ls[0].texts, &p[0].heap, get(p, k, 2))
            }
        }
        var rr: u64 = walk_roles(kd)
        if (rr == NONE) {
            ls[0].unknown = kd
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                ls_expr(p, ls, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                ls_expr(p, ls, get(p, k, fd), 1)
            }
        }
        if (kd == N_MATCH) {                   // ses bras (N_ARM : valeurs, corps)
            ls_expr(p, ls, get(p, k, 5), 1)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

fn strings_all(p: ptr<P>, l: ptr<L>, km: u64) {
    var ls: LS
    vec_init(u64, &ls.texts)
    vec_init(u64, &ls.names)
    ls.unknown = 0
    ls.swap = 0
    for (var j: u64 = l[0].f0[km]; j < l[0].f1[km]; j += 1) {
        ls_expr(p, &ls, get(p, vget(&l[0].fns, j), 5), 1)
    }
    if (ls.texts.len == 0) {
        return
    }
    if (ls.unknown != 0) {
        unsupported("des chaînes, et une instruction que leur parcours ne connaît pas (comptime._literals)")
    }
    for (var i: u64 = 0; i < ls.texts.len; i += 1) {
        var text: u64 = vget(&ls.texts, i)
        var bytes: slice<u8> = text_of(p, text)
        var values: u64 = NIL
        for (var j: u64 = 0; j < bytes.len; j += 1) {
            values = append(p, values, node(p, N_IMM, 0, u64(bytes[j]), 0, 0, 0, 0))
        }
        values = append(p, values, node(p, N_IMM, 0, 0, 0, text + 1, 0, 0))
        var m: u64 = mark(p)
        put_str(p, ".Lstr")
        put_number(p, i)
        var name: u64 = since(p, m)
        var g: u64 = node(p, N_GLOBAL, 0, name, word_ref(p, "u8"), bytes.len + 1, values, 1)
        vec_push_or_exit(u64, &l[0].gls, &p[0].heap, g)
        vec_push_or_exit(u64, &l[0].gmod, &p[0].heap, NONE)
        vec_push_or_exit(u64, &ls.names, &p[0].heap, name)
    }
    l[0].g1[km] = l[0].gls.len
    for (var j: u64 = l[0].f0[km]; j < l[0].f1[km]; j += 1) {   // "texte" : &.LstrN
        ls.swap = 1
        ls_expr(p, &ls, get(p, vget(&l[0].fns, j), 5), 1)
    }
}

// --- comptime._with_globals : un tableau global lu par la fonction, un pointeur du même nom posé à
// l'entrée (var G: ptr<T> = &G) ; donné tel quel à une fonction, f(G), son adresse dans le registre
// de l'argument ; &G, le pointeur. Un paramètre ou une variable du même nom cache la globale.

fn wg_array(p: ptr<P>, name: u64) -> u64 {
    var g: u64 = global_named(p, name)
    if (g == NONE || get(p, g, 4) == NONE) {
        return NONE                            // pas un tableau (count None : un scalaire, une const)
    }
    return g
}

// les noms que la fonction déclare (paramètres, variables), hors le pointeur d'un tableau global
fn wg_local(p: ptr<P>, e: u64, name: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), name)) {
            var init: u64 = get(p, k, 4)
            if (init == NIL || get(p, init, 0) != N_ADDROF || !same_text(p, get(p, init, 2), name)) {
                return 1
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 4) | (1 << 5) | (1 << 14)
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (wg_local(p, get(p, k, fd), name, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (wg_local(p, get(p, k, fd), name, 1)) {
                    return 1
                }
            }
        }
        if (kd == N_MATCH && wg_local(p, get(p, k, 5), name, 1)) {
            return 1
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

fn wg_hidden(p: ptr<P>, f: u64, name: u64) -> bool {
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        if (same_text(p, get(p, prm, 2), name)) {
            return 1
        }
        prm = get(p, prm, 7)
    }
    return wg_local(p, get(p, f, 5), name, 1)
}

// un tableau global visible (pas caché) : son nœud, NONE sinon
fn wg_visible(p: ptr<P>, f: u64, name: u64) -> u64 {
    var g: u64 = wg_array(p, name)
    if (g == NONE || wg_hidden(p, f, name)) {
        return NONE
    }
    return g
}

// f(G) : &G dans l'argument ; puis &G : le pointeur G ; used : les tableaux nommés (comptime.used_names)
fn wg_walk(p: ptr<P>, f: u64, e: u64, chain: u64, used: ptr<Vec<u64>>) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_FNCALL) {
            var a: u64 = get(p, k, 4)
            while (a != NIL) {
                if (get(p, a, 0) == N_NAME && wg_visible(p, f, get(p, a, 2)) != NONE) {
                    set(p, a, 0, N_ADDROF)
                }
                a = get(p, a, 7)
            }
        }
        if (kd == N_REF && get(p, get(p, k, 4), 0) == N_NAME && wg_visible(p, f, get(p, get(p, k, 4), 2)) != NONE) {
            set(p, k, 0, N_NAME)               // &G : le nom du pointeur
            set(p, k, 2, get(p, get(p, k, 4), 2))
            set(p, k, 4, 0)
            kd = N_NAME
        }
        if ((kd == N_NAME || kd == N_INDEX) && wg_visible(p, f, get(p, k, 2)) != NONE) {
            if (!has_text(p, used, get(p, k, 2))) {
                vec_push_or_exit(u64, used, &p[0].heap, get(p, k, 2))
            }
        }
        var rr: u64 = walk_roles(kd)
        if (rr == NONE) {
            unsupported("un tableau global, et une instruction que son parcours ne connaît pas (comptime._with_globals)")
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                wg_walk(p, f, get(p, k, fd), 0, used)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                wg_walk(p, f, get(p, k, fd), 1, used)
            }
        }
        if (kd == N_MATCH) {
            wg_walk(p, f, get(p, k, 5), 1, used)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// un indice sans variable : des nombres, des const (views.globals_at le replie)
fn wg_constant(p: ptr<P>, e: u64) -> bool {
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM) {
        return 1
    }
    if (kd == N_NAME) {
        var g: u64 = global_named(p, get(p, e, 2))
        return g != NONE && const_value(p, g) != NIL
    }
    if (kd == N_BINOP) {
        return wg_constant(p, get(p, e, 4)) && wg_constant(p, get(p, e, 5))
    }
    return 0
}

// le pointeur x : lu tel quel (bare), lu à un indice variable (varying) ; les accès x[k] comptés
struct WG {
    bare: u64
    varying: u64
    seen: u64
}

fn wg_uses(p: ptr<P>, e: u64, x: u64, chain: u64, w: ptr<WG>) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_INDEX && same_text(p, get(p, k, 2), x)) {
            w[0].seen += 1
            if (get(p, k, 3) != NONE || !wg_constant(p, get(p, k, 4))) {
                w[0].varying = 1
            }
        } else if (kd == N_NAME && same_text(p, get(p, k, 2), x)) {
            w[0].bare = 1
        } else if (kd == N_VARDECL && same_text(p, get(p, k, 2), x) && get(p, get(p, k, 4), 0) != N_ADDROF) {
            w[0].bare = 1                      // redéclarée : pas repliée
        }
        var rr: u64 = walk_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                wg_uses(p, get(p, k, fd), x, 0, w)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                wg_uses(p, get(p, k, fd), x, 1, w)
            }
        }
        if (kd == N_MATCH) {
            wg_uses(p, get(p, k, 5), x, 1, w)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// x86 : views.globals_at, le pointeur X = &G d'un tableau global d'entiers lu seulement à des indices
// constants : X[k] devient u64@&G[octets], lu à [rip + G + octets] ; X, son lea et son registre partent
fn globals_at(p: ptr<P>, f: u64) {
    set(p, f, 5, ga_block(p, f, get(p, f, 5)))
}

// une liste d'instructions : chaque var X: ptr<T> = &G repliable retirée, X[k] récrit ; puis ses
// blocs (_statements : toute la fonction)
fn ga_block(p: ptr<P>, f: u64, head: u64) -> u64 {
    var out: u64 = head
    var prev: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var next: u64 = get(p, k, 7)
        var init: u64 = NIL
        if (get(p, k, 0) == N_VARDECL) {
            init = get(p, k, 4)
        }
        if (init != NIL && init != NONE && get(p, init, 0) == N_ADDROF && ga_foldable(p, f, k)) {
            var elem: u64 = ptr_elem(p, get(p, k, 3))
            var bm: u64 = mark(p)
            put_byte(p, '&')
            put_ref(p, get(p, init, 2))
            var root: u64 = since(p, bm)
            var fm: u64 = mark(p)
            put_byte(p, '@')
            put_ref(p, elem)
            var field: u64 = since(p, fm)
            ga_moved(p, next, get(p, k, 2), root, field, int_bits(p, elem) >> 3, 1)
            if (prev == NIL) {
                out = next
            } else {
                set(p, prev, 7, next)
            }
        } else {
            var rr: u64 = walk_roles(get(p, k, 0))
            if (rr == NONE) {
                rr = 0
            }
            for (var fd: u64 = 2; fd < 7; fd += 1) {
                if (((rr >> (fd + 8)) & 1) != 0) {
                    set(p, k, fd, ga_block(p, f, get(p, k, fd)))
                }
            }
            prev = k
        }
        k = next
    }
    return out
}

// views.globals_at : X = &G, G un tableau global d'entiers ; X déclarée une seule fois dans la
// fonction, jamais écrite ni nommée ailleurs (pas un paramètre), lue seulement à des indices constants
fn ga_foldable(p: ptr<P>, f: u64, k: u64) -> bool {
    var x: u64 = get(p, k, 2)
    var g: u64 = wg_array(p, get(p, get(p, k, 4), 2))
    if (g == NONE) {
        return 0                               // pas un tableau global
    }
    var elem: u64 = ptr_elem(p, get(p, k, 3))
    if (elem == NONE || int_bits(p, elem) == 0) {
        return 0
    }
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        if (same_text(p, get(p, prm, 2), x)) {
            return 0
        }
        prm = get(p, prm, 7)
    }
    if (ga_decls(p, get(p, f, 5), x, 1) != 1) {
        return 0
    }
    var w: WG
    w.bare = 0
    w.varying = 0
    w.seen = 0
    wg_uses(p, get(p, f, 5), x, 1, &w)
    return w.bare == 0 && w.varying == 0
}

// combien de fois x est déclarée dans e
fn ga_decls(p: ptr<P>, e: u64, x: u64, chain: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), x)) {
            n += 1
        }
        var rr: u64 = walk_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                n += ga_decls(p, get(p, k, fd), x, 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                n += ga_decls(p, get(p, k, fd), x, 1)
            }
        }
        if (chain == 0) {
            return n
        }
        k = get(p, k, 7)
    }
    return n
}

// x[k] -> champ@root[k * taille] (views._moved), dans e
fn ga_moved(p: ptr<P>, e: u64, x: u64, root: u64, field: u64, size: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_INDEX && same_text(p, get(p, k, 2), x)) {
            var names: [u64; 8]
            var coefs: [u64; 8]
            var nn: u64 = 0
            var at: u64 = 0
            if (!affine_of(p, get(p, k, 4), &names[0], &coefs[0], &nn, &at, 1)) {
                unsupported("views.globals_at : un indice qui n'est pas affine")
            }
            var bytes: u64 = at * size
            if (!(bytes < 0x80000000 || bytes >= 0xFFFFFFFF80000000)) {
                unsupported("views.globals_at : un déplacement hors de 32 bits")
            }
            set(p, k, 2, root)
            set(p, k, 3, field)
            set(p, k, 4, node(p, N_IMM, get(p, get(p, k, 4), 1), bytes, bytes >> 63, 0, 0, 0))
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 4) | (1 << 5) | (1 << 14)
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                ga_moved(p, get(p, k, fd), x, root, field, size, 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                ga_moved(p, get(p, k, fd), x, root, field, size, 1)
            }
        }
        if (kd == N_MATCH) {
            ga_moved(p, get(p, k, 5), x, root, field, size, 1)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// a[k].@T : un accès relatif à une autre base, son indice en octets (views.py, exprs.VIEW)
// une vue sur une globale (views.globals_at) : T@&G[octets]
fn is_gview(p: ptr<P>, e: u64) -> bool {
    if (!is_view(p, e)) {
        return 0
    }
    var bt: slice<u8> = text_of(p, get(p, e, 2))
    return bt.len > 0 && bt[0] == '&'
}

fn is_view(p: ptr<P>, e: u64) -> bool {
    if (get(p, e, 0) != N_INDEX || get(p, e, 3) == NONE) {
        return 0
    }
    var fv: slice<u8> = text_of(p, get(p, e, 3))
    return fv.len > 1 && fv[0] == '@'
}

// &f, f une fonction du programme (pas une variable) : son adresse, lea [rip + f] (adrp + :lo12:f)
fn fn_addrs(p: ptr<P>, m: ptr<M>, f: u64, e: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_REF && get(p, get(p, k, 4), 0) == N_NAME) {
            var name: u64 = get(p, get(p, k, 4), 2)
            if (fn_index(m, p, name) != NONE && !wg_hidden(p, f, name)) {
                set(p, k, 0, N_ADDROF)
                set(p, k, 2, name)
                set(p, k, 4, 0)
                kd = N_ADDROF
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 4) | (1 << 5) | (1 << 14)
            } else if (kd == N_GOTO || kd == N_MASKED || kd == N_TRY || kd == N_YIELD || kd == N_BIND || kd == N_SPAWN) {
                rr = 1 << 4
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                fn_addrs(p, m, f, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                fn_addrs(p, m, f, get(p, k, fd), 1)
            }
        }
        if (kd == N_MATCH) {
            fn_addrs(p, m, f, get(p, k, 5), 1)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// avant tout le reste (comptime.expand) : les pointeurs des tableaux globaux en tête du corps
fn with_globals(p: ptr<P>, f: u64) {
    var any: u64 = 0
    var gs: slice<u64> = vec_slice(u64, &p[0].globals)
    for (var j: u64 = 0; j < gs.len; j += 1) {
        if (get(p, gs[j], 4) != NONE) {
            any = 1
        }
    }
    var body: u64 = get(p, f, 5)
    if (any == 0 || body == NIL) {
        return
    }
    var used: Vec<u64>
    vec_init(u64, &used)
    wg_walk(p, f, body, 1, &used)
    var first: u64 = get(p, body, 1)
    var head: u64 = NIL
    for (var j: u64 = 0; j < gs.len; j += 1) {       // dans l'ordre des globales
        var name: u64 = get(p, gs[j], 2)
        var nt: slice<u8> = text_of(p, name)
        if (get(p, gs[j], 4) == NONE || !has_text(p, &used, name) || (nt.len > 1 && nt[0] == '.' && nt[1] == 'L')) {
            continue
        }
        if (global_named(p, name) != gs[j]) {
            continue                           // une autre du même nom, plus tôt
        }
        var m: u64 = mark(p)
        put_str(p, "ptr<")
        put_ref(p, get(p, gs[j], 3))
        put_byte(p, '>')
        var kind: u64 = since(p, m)
        var init: u64 = node(p, N_ADDROF, 0, name, 0, 0, 0, 0)
        head = append(p, head, node(p, N_VARDECL, first, name, kind, init, 0, 0))
    }
    if (head != NIL) {
        var last: u64 = head
        while (get(p, last, 7) != NIL) {
            last = get(p, last, 7)
        }
        set(p, last, 7, body)
        set(p, f, 5, head)
    }
}

// --- @safety(ptr) (unsafes.warnings) : un avertissement par opération brute hors de unsafe ---------
// Pas encore écrits : une fonction sous @safety où une opération pourrait en être une est refusée.

const F_SAFE_PTR = 1048576     // la fonction vient d'un fichier qui déclare @safety(ptr)
const F_CLOSURE = 2097152      // une closure (generics) : recopiée à chaque appel, rien à elle (inline.py)

// la ligne dans un bloc unsafe de la fonction (unsafes.inside)
fn sf_inside(p: ptr<P>, f: u64, ln: u64) -> bool {
    var k: u64 = get(p, get(p, get(p, f, 6), 6), 6)
    while (k != NIL) {
        if (get(p, k, 2) <= ln && ln <= get(p, k, 3)) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

// un appel qui pourrait être brut (unsafes._Raw) : slice(p, n), une fonction @unsafe, une
// fonction dont un paramètre ptr porte un contrat (p: ptr<T> { p.len >= n }) ; les autres non
fn sf_call(p: ptr<P>, m: ptr<M>, k: u64) -> bool {
    var name: slice<u8> = text_of(p, get(p, k, 2))
    if (word_is(name, "slice")) {
        return 1
    }
    var g: u64 = fn_index(m, p, get(p, k, 2))
    if (g == NONE) {
        return 0                               // un builtin (atomic_load, syscall...) : jamais @unsafe
    }
    var gf: u64 = m[0].fnode[g]
    var ga: u64 = get(p, gf, 6)
    if (ga != NIL && ga != NONE && (get(p, ga, 5) & F_UNSAFE) != 0) {
        return 1
    }
    var prm: u64 = get(p, gf, 4)
    while (prm != NIL) {
        if (get(p, prm, 6) != NIL && kt_starts(p, get(p, prm, 3), "ptr")) {
            return 1
        }
        prm = get(p, prm, 7)
    }
    return 0
}

// le nom avant le premier point vaut t (unsafes._written : x.split(".")[0])
fn sf_head_is(p: ptr<P>, name: u64, t: slice<u8>) -> bool {
    var w: slice<u8> = text_of(p, name)
    var n: u64 = 0
    while (n < w.len && w[n] != '.') {
        n += 1
    }
    if (n != t.len) {
        return 0
    }
    for (var j: u64 = 0; j < n; j += 1) {
        if (w[j] != t[j]) {
            return 0
        }
    }
    return 1
}

// un nom de la liste ops (N_NAME) dont la tête vaut t
fn sf_names_head(p: ptr<P>, ops: u64, t: slice<u8>) -> bool {
    var o: u64 = ops
    while (o != NIL && o != NONE) {
        if (is_kind(p, o, N_NAME) && sf_head_is(p, get(p, o, 2), t)) {
            return 1
        }
        o = get(p, o, 7)
    }
    return 0
}

// t peut-il changer dans e (unsafes._written : affectation, instruction, &t, for, réduction) ;
// un nœud que ce parcours ne connaît pas : oui, prudent
fn sf_written(p: ptr<P>, e: u64, t: slice<u8>, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_ASSIGN && is_kind(p, get(p, k, 4), N_NAME) && sf_head_is(p, get(p, get(p, k, 4), 2), t)) {
            return 1
        }
        if (kd == N_ASSIGN && is_kind(p, get(p, k, 4), N_VALUES) && sf_names_head(p, get(p, get(p, k, 4), 4), t)) {
            return 1
        }
        if (kd == N_INSTR && sf_names_head(p, get(p, k, 4), t)) {
            return 1
        }
        if (kd == N_REF && is_kind(p, get(p, k, 4), N_NAME) && sf_head_is(p, get(p, get(p, k, 4), 2), t)) {
            return 1
        }
        if (kd == N_FOREACH && get(p, k, 2) != NONE && sf_head_is(p, get(p, k, 2), t)) {
            return 1
        }
        if (kd == N_RED && (sf_head_is(p, get(p, k, 2), t) || sf_head_is(p, get(p, k, 3), t))) {
            return 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 4) | (1 << 5) | (1 << 14)
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            } else if (kd != N_MODE && kd != N_LABEL && kd != N_GOTO) {
                return 1
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (sf_written(p, get(p, k, fd), t, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (sf_written(p, get(p, k, fd), t, 1)) {
                    return 1
                }
            }
        }
        if (kd == N_MATCH && sf_written(p, get(p, k, 5), t, 1)) {
            return 1
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// les déclarations de t dans e : leur nombre, la dernière (pointers._declared) ; un nœud inconnu : 99
fn sf_decls(p: ptr<P>, e: u64, t: u64, chain: u64, last: ptr<u64>, n: ptr<u64>) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), t)) {
            last[0] = k
            n[0] += 1
        }
        if (kd == N_CLET && same_text(p, get(p, k, 2), t)) {
            n[0] += 99
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 4) | (1 << 5) | (1 << 14)
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            } else if (kd != N_MODE && kd != N_LABEL && kd != N_GOTO && kd != N_CLET) {
                n[0] += 99
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                sf_decls(p, get(p, k, fd), t, 0, last, n)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                sf_decls(p, get(p, k, fd), t, 1, last, n)
            }
        }
        if (kd == N_MATCH) {
            sf_decls(p, get(p, k, 5), t, 1, last, n)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// le type sûr de t : un paramètre jamais redéclaré, ou une seule déclaration ; NONE sinon
fn sf_kind(p: ptr<P>, f: u64, t: u64) -> u64 {
    var last: u64 = NIL
    var n: u64 = 0
    sf_decls(p, get(p, f, 5), t, 1, &last, &n)
    var prm: u64 = vw_param(p, f, t)
    var kind: u64 = NONE
    if (prm != NIL && n == 0 && get(p, prm, 5) == 0) {
        kind = get(p, prm, 3)
    } else if (prm == NIL && n == 1) {
        kind = get(p, last, 3)
    }
    if (kind == NIL || kt_starts(p, kind, "mut ")) {
        return NONE
    }
    return kind
}

// T d'une variable slice<T> (unsafes._slice) : son texte, NONE sinon
fn sf_slice_elem(p: ptr<P>, f: u64, a: u64) -> u64 {
    var kind: u64 = sf_kind(p, f, a)
    if (!kt_starts(p, kind, "slice<")) {
        return NONE
    }
    var w: slice<u8> = text_of(p, kind)
    if (w[w.len - 1] != '>') {
        return NONE
    }
    var end: u64 = 6
    while (end < w.len - 1 && w[end] != ',') {
        end += 1
    }
    var lo: u64 = 6
    while (lo < end && w[lo] == ' ') {
        lo += 1
    }
    while (end > lo && w[end - 1] == ' ') {
        end -= 1
    }
    return word_ref(p, w[lo..end])
}

// "a.ptr" : a, sinon NONE
fn sf_ptr_of(p: ptr<P>, name: u64) -> u64 {
    var w: slice<u8> = text_of(p, name)
    if (w.len < 5 || w[w.len - 4] != '.' || w[w.len - 3] != 'p' || w[w.len - 2] != 't' || w[w.len - 1] != 'r') {
        return NONE
    }
    return word_ref(p, w[0..w.len - 4])
}

// noms, constantes, + - * (unsafes._pure)
fn sf_pure(p: ptr<P>, k: u64) -> bool {
    if (is_kind(p, k, N_NAME) || is_kind(p, k, N_IMM)) {
        return 1
    }
    if (is_kind(p, k, N_BINOP) && (op_is(p, k, "+") || op_is(p, k, "-") || op_is(p, k, "*"))) {
        return sf_pure(p, get(p, k, 4)) && sf_pure(p, get(p, k, 5))
    }
    return 0
}

// un nom de k (sa tête) écrit dans le corps
fn sf_any_written(p: ptr<P>, f: u64, k: u64) -> bool {
    if (is_kind(p, k, N_NAME)) {
        var w: slice<u8> = text_of(p, get(p, k, 2))
        var n: u64 = 0
        while (n < w.len && w[n] != '.') {
            n += 1
        }
        return sf_written(p, get(p, f, 5), w[0..n], 1)
    }
    if (is_kind(p, k, N_BINOP)) {
        return sf_any_written(p, f, get(p, k, 4)) || sf_any_written(p, f, get(p, k, 5))
    }
    return 0
}

// &a[k], &a.ptr[k], a.ptr, a une slice jamais écrite, k pur et ses noms jamais écrits (unsafes.origin) :
// le T de a, NONE sinon
fn sf_origin(p: ptr<P>, f: u64, e: u64) -> u64 {
    var a: u64 = NONE
    if (is_kind(p, e, N_NAME)) {
        a = sf_ptr_of(p, get(p, e, 2))
    } else if (is_kind(p, e, N_REF) && is_kind(p, get(p, e, 4), N_INDEX)) {
        var ix: u64 = get(p, e, 4)
        if (get(p, ix, 3) != NONE || !sf_pure(p, get(p, ix, 4)) || sf_any_written(p, f, get(p, ix, 4))) {
            return NONE
        }
        a = sf_ptr_of(p, get(p, ix, 2))
        if (a == NONE) {
            a = get(p, ix, 2)
        }
    }
    if (a == NONE) {
        return NONE
    }
    var at: slice<u8> = text_of(p, a)
    if (sf_written(p, get(p, f, 5), at, 1)) {
        return NONE
    }
    return sf_slice_elem(p, f, a)
}

// les noms de n (leur tête) écrits dans le corps ; une autre forme que nom, constante, opération : oui
fn sf_names_written(p: ptr<P>, f: u64, n: u64) -> bool {
    if (is_kind(p, n, N_IMM)) {
        return 0
    }
    if (is_kind(p, n, N_NAME)) {
        return sf_any_written(p, f, n)
    }
    if (is_kind(p, n, N_BINOP)) {
        return sf_names_written(p, f, get(p, n, 4)) || sf_names_written(p, f, get(p, n, 5))
    }
    return 1
}

// p: ptr<T> { p.len >= n }, p et les noms de n jamais écrits (slices.contracted, unsafes._origins) :
// p vient de p.block
fn sf_contracted(p: ptr<P>, f: u64, prm: u64) -> bool {
    var c: u64 = get(p, prm, 6)
    if (c == NIL || c == 0 || get(p, c, 7) != NIL || !is_kind(p, c, N_COND) || get(p, prm, 5) != 0 || !kt_starts(p, get(p, prm, 3), "ptr<")) {
        return 0
    }
    var lm: u64 = mark(p)
    put_ref(p, get(p, prm, 2))
    put_str(p, ".len")
    var plen: u64 = since(p, lm)
    var n: u64 = NONE
    if (op_is(p, c, ">=") && is_kind(p, get(p, c, 4), N_NAME) && same_text(p, get(p, get(p, c, 4), 2), plen)) {
        n = get(p, c, 5)
    } else if (op_is(p, c, "<=") && is_kind(p, get(p, c, 5), N_NAME) && same_text(p, get(p, get(p, c, 5), 2), plen)) {
        n = get(p, c, 4)
    }
    if (n == NONE) {
        return 0
    }
    var pt: slice<u8> = text_of(p, get(p, prm, 2))
    return !sf_written(p, get(p, f, 5), pt, 1) && !sf_names_written(p, f, n)
}

// p vient d'une slice (unsafes.root) : a.ptr, ou var p: ptr<T> = &a[k] jamais écrite
fn sf_root(p: ptr<P>, f: u64, base: u64) -> bool {
    var a: u64 = sf_ptr_of(p, base)
    if (a != NONE) {
        return sf_slice_elem(p, f, a) != NONE
    }
    if (vw_param(p, f, base) != NIL) {
        return sf_contracted(p, f, vw_param(p, f, base))
    }
    var last: u64 = NIL
    var n: u64 = 0
    sf_decls(p, get(p, f, 5), base, 1, &last, &n)
    if (n != 1 || get(p, last, 4) == NIL || !kt_starts(p, get(p, last, 3), "ptr<")) {
        return 0
    }
    var bt: slice<u8> = text_of(p, base)
    if (sf_written(p, get(p, f, 5), bt, 1)) {
        return 0
    }
    var elem: u64 = sf_origin(p, f, get(p, last, 4))
    if (elem == NONE) {
        return 0
    }
    var kt: slice<u8> = text_of(p, get(p, last, 3))
    var et: slice<u8> = text_of(p, elem)
    if (kt.len != et.len + 5 || kt[kt.len - 1] != '>') {
        return 0
    }
    for (var j: u64 = 0; j < et.len; j += 1) {
        if (kt[4 + j] != et[j]) {
            return 0
        }
    }
    return 1
}

// t sûrement pas un ptr<...> : son type connu en est un autre (unsafes._Raw.pointer)
fn sf_not_ptr(p: ptr<P>, f: u64, t: u64) -> bool {
    if (sf_ptr_of(p, t) != NONE) {
        return 0
    }
    var kind: u64 = sf_kind(p, f, t)
    return kind != NONE && !kt_starts(p, kind, "ptr<")
}

// e déjà une adresse (unsafes._Raw.address) : &x, une chaîne, une variable ptr, slice, tableau, ?ptr
fn sf_address(p: ptr<P>, f: u64, e: u64) -> bool {
    if (is_kind(p, e, N_REF) || is_kind(p, e, N_STR)) {
        return 1
    }
    var kind: u64 = NONE
    if (is_kind(p, e, N_INDEX) && get(p, e, 3) != NONE && !is_view(p, e)) {   // m[0].slots : le type du champ
        var bk: u64 = sf_kind(p, f, get(p, e, 2))
        if (!kt_starts(p, bk, "ptr<")) {
            return 0
        }
        var st: u64 = struct_named(p, ptr_elem(p, bk))
        if (st == NONE) {
            return 0
        }
        var off: u64 = 0
        kind = field_of(p, st, get(p, e, 3), &off)
        if (kind == NONE) {
            return 0
        }
        var fk: slice<u8> = text_of(p, kind)
        return word_is(fk, "ptr") || kt_starts(p, kind, "ptr<") || kt_starts(p, kind, "slice<") || kt_starts(p, kind, "[") || kt_starts(p, kind, "?ptr")
    }
    if (!is_kind(p, e, N_NAME)) {
        return 0
    }
    if (sf_ptr_of(p, get(p, e, 2)) != NONE) {
        return sf_slice_elem(p, f, sf_ptr_of(p, get(p, e, 2))) != NONE
    }
    kind = sf_kind(p, f, get(p, e, 2))
    if (kind == NONE) {
        return 0
    }
    var w: slice<u8> = text_of(p, kind)
    return word_is(w, "ptr") || kt_starts(p, kind, "ptr<") || kt_starts(p, kind, "slice<") || kt_starts(p, kind, "[") || kt_starts(p, kind, "?ptr")
}

// la taille d'un type entier par son nom, 0 sinon
fn sf_int_size(p: ptr<P>, w: slice<u8>) -> u64 {
    if (word_is(w, "u8") || word_is(w, "i8")) {
        return 1
    }
    if (word_is(w, "u16") || word_is(w, "i16")) {
        return 2
    }
    if (word_is(w, "u32") || word_is(w, "i32")) {
        return 4
    }
    if (word_is(w, "u64") || word_is(w, "i64")) {
        return 8
    }
    return 0
}

// ptr<U>(q), q un ptr<T>, U plus large que T ou de taille inconnue (unsafes._Raw.widened) ; prudent :
// 1 quand ce n'est pas sûr
fn sf_widened(p: ptr<P>, f: u64, kind: u64, arg: u64) -> bool {
    var kw: slice<u8> = text_of(p, kind)
    if (!kt_starts(p, kind, "ptr<") || kw[kw.len - 1] != '>') {
        return 0                               // ptr, ?ptr : pas un ptr<U>
    }
    var nw: u64 = sf_int_size(p, kw[4..kw.len - 1])
    if (nw == 1) {
        return 0                               // des octets : jamais au-delà
    }
    if (is_kind(p, arg, N_STR)) {
        return 1
    }
    if (!is_kind(p, arg, N_NAME)) {
        return 1
    }
    var were: u64 = NONE
    if (sf_ptr_of(p, get(p, arg, 2)) != NONE) {
        var el: u64 = sf_slice_elem(p, f, sf_ptr_of(p, get(p, arg, 2)))
        if (el == NONE) {
            return 1
        }
        var em: u64 = mark(p)
        put_str(p, "ptr<")
        put_ref(p, el)
        put_byte(p, '>')
        were = since(p, em)
    } else {
        were = sf_kind(p, f, get(p, arg, 2))
    }
    if (were == NONE) {
        return 1
    }
    var ww: slice<u8> = text_of(p, were)
    if (!kt_starts(p, were, "ptr<") || ww[ww.len - 1] != '>') {
        return 0                               // une slice, un tableau : pas un ptr<T>
    }
    if (same_text(p, kind, were)) {
        return 0
    }
    var ow: u64 = sf_int_size(p, ww[4..ww.len - 1])
    return nw == 0 || ow == 0 || nw > ow
}

// slice(q, n) sûrement pas brut : q vient d'une slice, ou q n'est pas un ptr<T> pour pointers._Checker
// (s[0].v.data : un champ à points, inconnu) ; seulement slice(), pas une fonction @unsafe
fn sf_plain_slice(p: ptr<P>, f: u64, k: u64) -> bool {
    var name: slice<u8> = text_of(p, get(p, k, 2))
    var q: u64 = get(p, k, 4)
    if (!word_is(name, "slice") || q == NIL || get(p, q, 7) == NIL || get(p, get(p, q, 7), 7) != NIL) {
        return 0
    }
    if (sf_origin(p, f, q) != NONE) {
        return 1
    }
    if (is_kind(p, q, N_NAME) && sf_root(p, f, get(p, q, 2)) && sf_ptr_of(p, get(p, q, 2)) == NONE) {
        return 1                               // un nom des origins
    }
    if (is_kind(p, q, N_REF) && is_kind(p, get(p, q, 4), N_INDEX) && sf_ptr_of(p, get(p, get(p, q, 4), 2)) == NONE && sf_root(p, f, get(p, get(p, q, 4), 2))) {
        return 1                               // &p[k], p des origins
    }
    if (is_kind(p, q, N_INDEX) && get(p, q, 3) != NONE) {
        var fw: slice<u8> = text_of(p, get(p, q, 3))
        for (var j: u64 = 0; j < fw.len; j += 1) {
            if (fw[j] == '.') {
                return 1
            }
        }
    }
    return 0
}

// une opération qui pourrait être brute (unsafes._Raw), hors de unsafe
fn sf_raw(p: ptr<P>, m: ptr<M>, f: u64, e: u64, ln: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var at: u64 = ln
        if (get(p, k, 1) != 0) {
            at = get(p, k, 1)
        }
        var kd: u64 = get(p, k, 0)
        var raw: u64 = 0
        if (kd == N_INDEX || kd == N_CHAINED || kd == N_RANGE) {
            raw = 1                            // &x n'est pas brut : seul p[i] dedans compte (unsafes._Raw)
        }
        if (kd == N_INDEX && (imm_is(p, get(p, k, 4), 0) || is_view(p, k) || !sf_ptr_name(p, f, get(p, k, 2)))) {
            raw = 0                            // p[0], a[i] d'un tableau : jamais brut (unsafes._zero, pointer)
        }
        if ((kd == N_INDEX || kd == N_RANGE) && sf_root(p, f, get(p, k, 2))) {
            raw = 0                            // p = &a[k], a.ptr : p[i] est a[k + i] (unsafes.root)
        }
        if (kd == N_RANGE && sf_not_ptr(p, f, get(p, k, 2))) {
            raw = 0                            // t[..n] d'un tableau, d'une slice : pas un pointeur
        }
        if (kd == N_CHAINED && imm_is(p, get(p, k, 5), 0)) {
            raw = 0
        }
        if (kd == N_CONVERT && kt_starts(p, get(p, k, 2), "ptr")) {
            raw = 1
            if (imm_is(p, get(p, k, 4), 0) || (sf_address(p, f, get(p, k, 4)) && !sf_widened(p, f, get(p, k, 2), get(p, k, 4)))) {
                raw = 0                        // ptr<T>(0), ptr<u8>(q) d'une adresse : pas une adresse neuve
            }
        }
        if (kd == N_FNCALL && sf_call(p, m, k)) {
            raw = 1
            if (sf_plain_slice(p, f, k)) {
                raw = 0                        // slice(&a[k], n), slice(s[0].v.data, n) : longueur connue, ou pas un ptr<T>
            }
        }
        if (raw == 1 && !sf_inside(p, f, at)) {
            return 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (sf_raw(p, m, f, get(p, k, fd), at, 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (sf_raw(p, m, f, get(p, k, fd), at, 1)) {
                    return 1
                }
            }
        }
        if ((kd == N_FOREACH || kd == N_CFOR) && sf_raw(p, m, f, get(p, k, 6), at, 1)) {
            return 1
        }
        if ((kd == N_SCOPE || kd == N_DEFER) && sf_raw(p, m, f, get(p, k, 4), at, 1)) {
            return 1
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// une déclaration ou un paramètre nommé t est un ptr<...>, ou aucun (une globale) : peut-être un pointeur
fn sf_ptr_name(p: ptr<P>, f: u64, t: u64) -> bool {
    var prm: u64 = vw_param(p, f, t)
    var seen: u64 = 0
    if (prm != NIL) {
        seen = 1
        if (kt_starts(p, get(p, prm, 3), "ptr<")) {
            return 1
        }
    }
    var kinds: u64 = sf_decl_kinds(p, get(p, f, 5), t, 1)
    if ((kinds & 2) != 0) {
        return 1
    }
    if ((kinds & 1) != 0) {
        seen = 1
    }
    if (seen == 0 && global_named(p, t) != NONE && get(p, global_named(p, t), 4) != NONE) {
        return 0                               // un tableau global : a[i] n'est pas brut
    }
    return seen == 0
}

// les déclarations de t dans e : bit 0 une, bit 1 un ptr<...>
fn sf_decl_kinds(p: ptr<P>, e: u64, t: u64, chain: u64) -> u64 {
    var out: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_CLET && same_text(p, get(p, k, 2), t)) {
            out = out | 3                      // comptime N = v : prudent
        }
        var own: u64 = 0                       // var G: ptr<T> = &G (with_globals) : le tableau G du source
        if (kd == N_VARDECL && get(p, get(p, k, 4), 0) == N_ADDROF && same_text(p, get(p, get(p, k, 4), 2), t)) {
            own = 1
        }
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), t) && own == 1) {
            out = out | 1
        }
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), t) && own == 0) {
            out = out | 1
            if (get(p, k, 3) == NIL || get(p, k, 3) == NONE || kt_starts(p, get(p, k, 3), "ptr<")) {
                out = out | 2
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 4) | (1 << 5) | (1 << 14)
            } else if (kd == N_GOTO || kd == N_MASKED || kd == N_TRY || kd == N_YIELD || kd == N_BIND || kd == N_SPAWN) {
                rr = 1 << 4
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            } else {
                out = out | 2                  // un nœud inconnu : prudent
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                out = out | sf_decl_kinds(p, get(p, k, fd), t, 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                out = out | sf_decl_kinds(p, get(p, k, fd), t, 1)
            }
        }
        if (kd == N_MATCH) {
            out = out | sf_decl_kinds(p, get(p, k, 5), t, 1)
        }
        if (chain == 0) {
            return out
        }
        k = get(p, k, 7)
    }
    return out
}

fn safety_check(p: ptr<P>, m: ptr<M>, f: u64) {
    var a: u64 = get(p, f, 6)
    if ((get(p, a, 5) & F_SAFE_PTR) == 0 || (get(p, a, 5) & F_UNSAFE) != 0 || get(p, get(p, a, 6), 4) != NONE) {
        return                                 // pas sous @safety, ou admise (@unsafe, @trusted)
    }
    if (sf_raw(p, m, f, get(p, f, 5), get(p, f, 1), 1)) {
        unsupported("@safety(ptr) : une opération sur pointeur hors de unsafe, son avertissement (unsafes.py) : pas encore")
    }
}

fn ends(p: ptr<P>, head: u64) -> bool {
    var last: u64 = NIL                        // la dernière avant les fins de mode (sema._ends)
    var k: u64 = head
    while (k != NIL) {
        if (get(p, k, 0) != N_MODE) {
            last = k
        }
        k = get(p, k, 7)
    }
    return last != NIL && get(p, last, 0) == N_RETURN
}

// --- le cadre et les registres sauvegardés (sema._with_frame, _with_saved) ---

fn frame_instr(c: ptr<C>, m: slice<u8>) -> u64 {
    var p: ptr<P> = c[0].p
    var mt: u64 = mark(p)
    put_str(p, m)
    put_str(p, " rsp, ")
    put_number(p, c[0].frame)
    var text: u64 = since(p, mt)
    var mo: u64 = mark(p)
    put_str(p, "cadre de pile: ")
    put_number(p, c[0].frame)
    put_str(p, " o pour les variables en mémoire")
    var origin: u64 = since(p, mo)
    var ops: u64 = reg_op(p, 4, 64)
    set(p, ops, 7, imm_op(p, c[0].frame, 0))
    return node(p, I_INSTR, get(p, c[0].f, 1), word_ref(p, m), text, ops, origin, P_NONE)
}

fn save_instr(c: ptr<C>, m: slice<u8>, r: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var who: u64 = NONE
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vreg[v] == r) {
            who = v
        }
    }
    var rn: slice<u8> = reg64(r)
    var mt: u64 = mark(p)
    put_str(p, m)
    put_byte(p, ' ')
    put_str(p, rn)
    var text: u64 = since(p, mt)
    var mo: u64 = mark(p)
    put_str(p, rn)
    put_str(p, " est callee-saved (ABI System V), pris par '")
    put_ref(p, c[0].vname[who])
    put_str(p, "': sauvegardé à l'entrée")
    var origin: u64 = since(p, mo)
    return node(p, I_INSTR, get(p, c[0].f, 1), word_ref(p, m), text, reg_op(p, r, 64), origin, P_NONE)
}

fn is_ret(p: ptr<P>, n: u64) -> bool {
    if (get(p, n, 0) != I_INSTR) {
        return 0
    }
    var m: slice<u8> = text_of(p, get(p, n, 2))
    return word_is(m, "ret")
}

// what = 0 : add rsp avant chaque ret ; 1 : les pop, dans l'ordre inverse
fn before_rets(c: ptr<C>, head: u64, what: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var nxt: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        if (get(p, k, 0) == I_LOOP) {
            set(p, k, 4, before_rets(c, get(p, k, 4), what))
        } else if (is_ret(p, k) || is_tail(p, k)) {
            if (what == 0) {
                out = append(p, out, frame_instr(c, "add"))
            } else {
                var j: u64 = 6
                while (j > 0) {
                    j -= 1
                    if ((c[0].saved & (1 << callee_reg(j))) != 0) {
                        out = append(p, out, save_instr(c, "pop", callee_reg(j)))
                    }
                }
            }
        }
        out = append(p, out, k)
        k = nxt
    }
    return out
}

// les paramètres copiés hors de leur registre d'arrivée, après le prologue ; les copies ont lieu
// à la fois : l'une attend qu'aucune autre à faire ne lise sa destination, un cycle se casse par
// un xchg (sema._with_entry_moves, _parallel)
fn has_narrow_param(c: ptr<C>) -> bool {
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1 && int_bits(c[0].p, c[0].vkind[v]) < 64 && c[0].vreg[v] != NONE) {
            return 1
        }
    }
    return 0
}

fn with_entry_moves(c: ptr<C>, body: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var dst: [u64; 6]                          // la destination : un registre, ou NONE (la mémoire)
    var src: [u64; 6]
    var who: [u64; 6]
    var n: u64 = c[0].nmoves
    for (var i: u64 = 0; i < n; i += 1) {
        var v: u64 = c[0].moves[i]
        who[i] = v
        dst[i] = c[0].vreg[v]
        src[i] = c[0].abi[v]
    }
    var moves: u64 = NIL
    var done: u64 = 0                          // bits des copies faites
    while (done != (1 << n) - 1) {
        var ready: u64 = NONE
        for (var i: u64 = 0; i < n && ready == NONE; i += 1) {
            if ((done & (1 << i)) != 0) {
                continue
            }
            var free: u64 = 1
            if (dst[i] != NONE) {
                for (var j: u64 = 0; j < n; j += 1) {
                    if (j != i && (done & (1 << j)) == 0 && src[j] == dst[i]) {
                        free = 0
                    }
                }
            }
            if (free == 1) {
                ready = i
            }
        }
        if (ready != NONE) {
            moves = append(p, moves, entry_move(c, who[ready], dst[ready], src[ready], 0))
            done = done | (1 << ready)
            continue
        }
        var m: u64 = 0                         // un cycle : xchg, puis qui lisait sa destination lit sa source
        while ((done & (1 << m)) != 0) {
            m += 1
        }
        moves = append(p, moves, entry_move(c, who[m], dst[m], src[m], 1))
        done = done | (1 << m)
        for (var j: u64 = 0; j < n; j += 1) {
            if ((done & (1 << j)) == 0 && src[j] == dst[m]) {
                src[j] = src[m]
            }
        }
        for (var j: u64 = 0; j < n; j += 1) {
            if ((done & (1 << j)) == 0 && dst[j] == src[j]) {
                done = done | (1 << j)     // déjà en place
            }
        }
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) { // un paramètre étroit : étendu à 64 bits (System V)
        var kind: u64 = c[0].vkind[v]
        var w: u64 = int_bits(p, kind)
        if (c[0].vparam[v] == 0 || w == 64 || c[0].vreg[v] == NONE) {
            continue
        }
        moves = append(p, moves, entry_extend(c, v, kind, w))
    }
    if (moves == NIL) {
        return body
    }
    var skip: u64 = 0
    for (var k: u64 = 0; k < 6; k += 1) {
        if ((c[0].saved & (1 << callee_reg(k))) != 0) {
            skip += 1
        }
    }
    if (c[0].frame != 0) {
        skip += 1
    }
    if (skip == 0) {
        return append(p, moves, body)
    }
    var last: u64 = body
    for (var k: u64 = 1; k < skip; k += 1) {
        last = get(p, last, 7)
    }
    var after: u64 = get(p, last, 7)
    set(p, last, 7, NIL)
    return append(p, append(p, body, moves), after)
}

fn entry_extend(c: ptr<C>, v: u64, kind: u64, w: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var r: u64 = c[0].vreg[v]
    var m: slice<u8> = "movzx"
    var ops: u64 = reg_op(p, r, 32)
    var src: u64 = reg_op(p, r, w)
    if (x_signed(p, kind)) {
        m = "movsx"
        if (w == 32) {
            m = "movsxd"
        }
        ops = reg_op(p, r, 64)
    } else if (w == 32) {
        m = "mov"
        src = reg_op(p, r, 32)
    }
    set(p, ops, 7, src)
    var mt: u64 = mark(p)
    put_str(p, m)
    put_byte(p, ' ')
    put_ref(p, c[0].vname[v])
    put_str(p, ", ")
    put_ref(p, c[0].vname[v])
    var text: u64 = since(p, mt)
    var mo: u64 = mark(p)
    put_byte(p, '\'')
    put_ref(p, c[0].vname[v])
    put_str(p, ": ")
    put_ref(p, kind)
    put_str(p, "' : bits hauts indéfinis à l'appel (System V), étendu à 64 bits")
    var origin: u64 = since(p, mo)
    return node(p, I_INSTR, get(p, c[0].f, 1), word_ref(p, m), text, ops, origin, P_NONE)
}

fn entry_move(c: ptr<C>, v: u64, d: u64, s: u64, swap: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var sn: slice<u8> = reg64(s)
    var mt: u64 = mark(p)
    var ops: u64 = NIL
    if (swap == 1) {
        var dn: slice<u8> = reg64(d)
        put_str(p, "xchg ")
        put_str(p, dn)
        put_str(p, ", ")
        put_str(p, sn)
    } else {
        put_str(p, "mov ")
        put_ref(p, c[0].vname[v])
        put_str(p, ", ")
        put_str(p, sn)
    }
    var text: u64 = since(p, mt)
    if (d == NONE) {
        ops = slot_op(c, v)
    } else {
        ops = reg_op(p, d, 64)
    }
    set(p, ops, 7, reg_op(p, s, 64))
    var mo: u64 = mark(p)
    put_str(p, "'")
    put_ref(p, c[0].vname[v])
    var an: slice<u8> = reg64(c[0].abi[v])
    if (c[0].vaddr[v] == 1) {
        put_str(p, "' : son adresse est prise (&")
        put_ref(p, c[0].vname[v])
        put_str(p, ") : copié de ")
        put_str(p, an)
        put_str(p, " dans la pile")
    } else {
        put_str(p, "' : copié hors de ")
        put_str(p, an)
        put_str(p, ", écrit plus loin (appel ou div)")
    }
    var origin: u64 = since(p, mo)
    var m: slice<u8> = "mov"
    if (swap == 1) {
        m = "xchg"
    }
    return node(p, I_INSTR, get(p, c[0].f, 1), word_ref(p, m), text, ops, origin, P_NONE)
}

fn with_frame(c: ptr<C>, body: u64) -> u64 {
    var rest: u64 = before_rets(c, body, 0)
    return append(c[0].p, frame_instr(c, "sub"), rest)
}

fn with_saved(c: ptr<C>, body: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var rest: u64 = before_rets(c, body, 1)
    var pushes: u64 = NIL
    for (var k: u64 = 0; k < 6; k += 1) {
        if ((c[0].saved & (1 << callee_reg(k))) != 0) {
            pushes = append(p, pushes, save_instr(c, "push", callee_reg(k)))
        }
    }
    return append(p, pushes, rest)
}

fn debug_alloc(c: ptr<C>) {
    var p: ptr<P> = c[0].p
    var m: u64 = mark(p)
    put_str(p, "held=")
    put_number(p, c[0].held)
    put_str(p, " regional=")
    put_number(p, c[0].hungry_on)
    put_str(p, " :")
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        put_byte(p, ' ')
        put_ref(p, c[0].vname[v])
        put_byte(p, '=')
        if (c[0].vreg[v] != NONE) {
            var rn: slice<u8> = reg64(c[0].vreg[v])
            put_str(p, rn)
        } else {
            put_str(p, "mem")
        }
        put_byte(p, '/')
        put_number(p, c[0].weight[v])
    }
    put_byte(p, '\n')
    var s: slice<u8> = text_of(p, since(p, m))
    eprint(s)
}

// une tentative : les registres, avec held gardés libres, puis l'abaissement (sema.lower_function)
fn attempt(c: ptr<C>, body: u64, held: u64, regional: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var f: u64 = c[0].f
    c[0].ndg = 0                               // del diags[first_diag:] : une nouvelle tentative
    c[0].held = held
    c[0].hungry_on = regional
    c[0].greedy.len = 0
    if (held > 1 && regional == 1) {
        find_greedy(c, body)
    }
    allocate_all(c)
    if (c[0].debug == 1) {
        debug_alloc(c)
    }
    c[0].reserved = 0
    for (var r: u64 = 0; r < NREG; r += 1) {
        c[0].owner[r] = NONE
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vreg[v] == NONE) {
            continue
        }
        if (c[0].vparam[v] == 0 || c[0].vmoved[v] == 1) {
            c[0].reserved = c[0].reserved | (1 << c[0].vreg[v])
        }
        if (c[0].vparam[v] == 1) {
            c[0].owner[c[0].vreg[v]] = v
        }
    }
    c[0].temps = 0
    c[0].lent = 0
    c[0].itemps = 0
    c[0].nsc = 0
    c[0].nmem = 0
    c[0].tables = NIL
    c[0].thr_match = NONE
    c[0].if_count = 0
    c[0].loop_count = 0
    c[0].depth = 0
    c[0].short = 0
    c[0].nsl = 0
    var ir: u64 = lower_block(c, body)
    if (!ends(p, body)) {
        if (c[0].has_ret == 1) {
            unsupported("une fonction qui rend un u64 sans return à la fin")
        }
        var end: u64 = get(p, f, 1)
        var k: u64 = body
        while (k != NIL) {
            if (get(p, k, 1) > end) {
                end = get(p, k, 1)
            }
            k = get(p, k, 7)
        }
        var implicit: u64 = node(p, I_INSTR, end, word_ref(p, "ret"), word_ref(p, "ret"), NIL, word_ref(p, "fin de la fonction: ret implicite"), P_NONE)
        ir = append(p, ir, implicit)
    }
    if (c[0].uses_ymm == 1) {                  // @copy d'une struct de 32 octets ou plus (sema._with_vzeroupper)
        ir = with_vzeroupper(c, ir)
    }
    return ir
}

// --- les instructions écrites (sema._lower_instr, _Fn.track, isa.TABLE, registers.reg_info) ----

// isa.TABLE (x86-64) : nom=bits, (test_bootstrap_ir le vérifie) ; bits : 0 écrit son premier
// opérande, 1 le lit, 2 écrit les drapeaux, 3 les lit, 4 zero idiom, 5 ones idiom, 6 une adresse
// seule (lea), 7 un saut, 8 écrit le second ; 9 + a : a opérandes ; 16 + r lu, 32 + r écrit, sans
// être nommés (div : rdx:rax)
fn isa_table() -> slice<u8> {
    return "mov=801,movzx=801,movsx=801,movsxd=801,lea=841,add=807,sub=817,and=807,or=807,xor=817,adc=80f,inc=407,dec=407,neg=407,not=403,imul=807,popcnt=805,tzcnt=805,div=500050406,idiv=500050406,mul=500010406,cqo=400010200,cdq=400010200,shl=807,shr=807,sar=807,rol=807,ror=807,sbb=80f,bswap=403,lzcnt=805,bsf=807,bsr=807,bt=806,andn=1005,blsr=805,blsi=805,blsmsk=805,bzhi=1005,pdep=1001,pext=1001,shlx=1001,shrx=1001,sarx=1001,rorx=1001,prefetcht0=400,prefetcht1=400,prefetcht2=400,prefetchnta=400,pause=200,ud2=200,mfence=200,cmp=806,test=806,nop=200,ret=280,call=480,syscall=80300010200,push=400,pop=401,jmp=480,vmovups=801,vmovaps=801,vmovupd=801,vmovapd=801,vmovdqu=801,vmovdqa=801,vmovss=801,vmovsd=801,vmovshdup=801,vmovsldup=801,vbroadcastss=801,vbroadcastsd=801,vzeroupper=200,vaddps=1001,vaddpd=1001,vsubps=1001,vsubpd=1001,vmulps=1001,vmulpd=1001,vandps=1001,vorps=1001,vpand=1001,vpor=1001,vpaddd=1001,vpcmpgtd=1001,vpcmpeqd=1021,vpcmpgtq=1001,vpcmpeqb=1021,vpcmpgtb=1001,vpcmpeqq=1001,vpaddb=1001,vpsubb=1001,vpminub=1001,vpmaxub=1001,vpandn=1001,vandnps=1001,vpshufb=1001,vpalignr=2001,vpclmulqdq=2001,vpsadbw=1001,vpslld=1001,vpsllq=1001,vpsrld=1001,vpsrlq=1001,vpsrad=1001,vptest=806,vpblendvb=2001,vblendvps=2001,vblendvpd=2001,vsqrtps=801,vsqrtpd=801,vsqrtss=1001,vsqrtsd=1001,vroundps=1001,vroundpd=1001,vroundss=2001,vroundsd=2001,vcvtdq2ps=801,vcvttps2dq=801,vinsertf128=2001,vinserti128=2001,vperm2f128=2001,vpermps=1001,vpermd=1001,vpbroadcastb=801,vpbroadcastd=801,vpbroadcastq=801,vmaskmovps=1001,vmaskmovpd=1001,vpaddq=1001,vpsubd=1001,vpsubq=1001,vpshufd=1001,vmovd=801,vmovq=801,vpmulld=1001,vxorps=1011,vxorpd=1011,vpxor=1011,vhaddps=1001,vaddss=1001,vaddsd=1001,vsubss=1001,vsubsd=1001,vmulss=1001,vmulsd=1001,vdivss=1001,vdivsd=1001,vdivps=1001,vdivpd=1001,vcvtsi2ss=1001,vcvtsi2sd=1001,vcvtss2sd=1001,vcvtsd2ss=1001,vcvttss2si=801,vcvttsd2si=801,vmaxps=1001,vmaxpd=1001,vmaxss=1001,vmaxsd=1001,vminps=1001,vminpd=1001,vminss=1001,vminsd=1001,vucomiss=806,vucomisd=806,vmovhlps=1001,vcmpps=2001,vcmppd=2001,vcmpss=2001,vcmpsd=2001,vmovmskps=801,vmovmskpd=801,vpmovmskb=801,vunpckhps=1001,vunpckhpd=1001,vshufps=2001,vpermilps=1001,vextractf128=1001,vextracti128=1001,vfmadd132ps=1003,vfmadd132pd=1003,vfmadd132ss=1003,vfmadd132sd=1003,vfmadd213ps=1003,vfmadd213pd=1003,vfmadd213ss=1003,vfmadd213sd=1003,vfmadd231ps=1003,vfmadd231pd=1003,vfmadd231ss=1003,vfmadd231sd=1003,jnae=488,jo=488,jns=488,jne=488,jnb=488,jnge=488,jl=488,jg=488,jnl=488,js=488,jnle=488,jnc=488,jpo=488,jbe=488,je=488,ja=488,jng=488,jnp=488,jna=488,jpe=488,jno=488,jb=488,jp=488,jge=488,jz=488,jnz=488,jle=488,jnbe=488,jae=488,jc=488,setnae=409,seto=409,setns=409,setne=409,setnb=409,setnge=409,setl=409,setg=409,setnl=409,sets=409,setnle=409,setnc=409,setpo=409,setbe=409,sete=409,seta=409,setng=409,setnp=409,setna=409,setpe=409,setno=409,setb=409,setp=409,setge=409,setz=409,setnz=409,setle=409,setnbe=409,setae=409,setc=409,cmovnae=80b,cmovo=80b,cmovns=80b,cmovne=80b,cmovnb=80b,cmovnge=80b,cmovl=80b,cmovg=80b,cmovnl=80b,cmovs=80b,cmovnle=80b,cmovnc=80b,cmovpo=80b,cmovbe=80b,cmove=80b,cmova=80b,cmovng=80b,cmovnp=80b,cmovna=80b,cmovpe=80b,cmovno=80b,cmovb=80b,cmovp=80b,cmovge=80b,cmovz=80b,cmovnz=80b,cmovle=80b,cmovnbe=80b,cmovae=80b,cmovc=80b,"
}

const S_DW = 1
const S_DR = 2
const S_WF = 4
const S_RF = 8
const S_ZERO = 16
const S_ONES = 32
const S_BRANCH = 128
const S_SRCW = 256
const R_FLAGS = 48

// la sémantique d'une mnémonique (isa.semantics), NONE si le modèle ne la connaît pas
fn isa_sem(mn: slice<u8>) -> u64 {
    var t: slice<u8> = isa_table()
    return isa_find(t, mn)
}

fn isa_find(t: slice<u8>, mn: slice<u8>) -> u64 {
    var j: u64 = 0
    while (j < t.len) {
        var e: u64 = j
        while (t[e] != '=') {
            e += 1
        }
        var hit: u64 = 0
        if (e - j == mn.len) {
            hit = 1
            for (var k: u64 = 0; k < mn.len; k += 1) {
                if (t[j + k] != mn[k]) {
                    hit = 0
                }
            }
        }
        var v: u64 = 0
        var q: u64 = e + 1
        while (t[q] != ',') {
            v = (v << 4) | hex_digit(t[q])
            q += 1
        }
        if (hit == 1) {
            return v
        }
        j = q + 1
    }
    return NONE
}

fn lower_byte(x: u8) -> u8 {
    if (x >= 'A' && x <= 'Z') {
        return x + 32
    }
    return x
}

// t, en minuscules, est w (registers.reg_info : le nom, ou le nom en minuscules)
fn ci_is(t: slice<u8>, w: slice<u8>) -> bool {
    if (t.len != w.len) {
        return 0
    }
    for (var j: u64 = 0; j < t.len; j += 1) {
        if (lower_byte(t[j]) != w[j]) {
            return 0
        }
    }
    return 1
}

// un registre x86-64 (registers.reg_info) : r | bits << 8 | merges << 20, NONE sinon ; xmm, ymm et
// zmm k : r = 16 + k ; ah, ch, dh, bh : 9 bits (reg_name)
fn x86_reg(t: slice<u8>) -> u64 {
    for (var r: u64 = 0; r < 16; r += 1) {
        var n64: slice<u8> = reg64(r)
        if (ci_is(t, n64)) {
            return r | (64 << 8)
        }
        var n32: slice<u8> = reg32(r)
        if (ci_is(t, n32)) {
            return r | (32 << 8)
        }
        var n16: slice<u8> = reg16(r)
        if (ci_is(t, n16)) {
            return r | (16 << 8) | (1 << 20)
        }
        var n8: slice<u8> = reg8(r)
        if (ci_is(t, n8)) {
            return r | (8 << 8) | (1 << 20)
        }
    }
    var high: slice<u8> = "ahchdhbh"
    for (var h: u64 = 0; h < 4; h += 1) {
        if (ci_is(t, high[h * 2..h * 2 + 2])) {
            return h | (9 << 8) | (1 << 20)
        }
    }
    if (t.len < 4 || t.len > 5 || lower_byte(t[1]) != 'm' || lower_byte(t[2]) != 'm') {
        return NONE
    }
    var bits: u64 = 0
    var a: u8 = lower_byte(t[0])
    if (a == 'x') {
        bits = 128
    } else if (a == 'y') {
        bits = 256
    } else if (a == 'z') {
        bits = 512
    } else {
        return NONE
    }
    var k: u64 = 0
    for (var j: u64 = 3; j < t.len; j += 1) {
        if (t[j] < '0' || t[j] > '9') {
            return NONE
        }
        k = k * 10 + (u64(t[j]) - 48)
    }
    if ((t.len == 5 && t[3] == '0') || k >= 32) {
        return NONE
    }
    return (16 + k) | (bits << 8)
}

// une fonction écrite : un paramètre ou une variable sur un registre, ou une instruction écrite
fn raw_fn(p: ptr<P>, f: u64, body: u64) -> bool {
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        var pk: slice<u8> = text_of(p, get(p, prm, 3))
        if (x86_reg(pk) != NONE) {
            return 1
        }
        prm = get(p, prm, 7)
    }
    return has_instr(p, body) || pinned_decl(p, body)
}

fn pinned_decl(p: ptr<P>, head: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            var dk: slice<u8> = text_of(p, get(p, k, 3))
            if (x86_reg(dk) != NONE) {
                return 1
            }
        }
        if ((kd == N_IF || kd == N_LOOP) && (pinned_decl(p, get(p, k, 5)) || pinned_decl(p, get(p, k, 6)))) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

// le corps contient une instruction écrite
fn has_instr(p: ptr<P>, head: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_INSTR) {
            return 1
        }
        if ((kd == N_IF || kd == N_LOOP) && (has_instr(p, get(p, k, 5)) || has_instr(p, get(p, k, 6)))) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

// alloc.positions d'une fonction écrite : comme visit, sans variables à suivre
fn raw_visit(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        vput(&c[0].pos, k, c[0].npos)
        if (kd == N_LOOP || kd == N_IF) {
            c[0].npos += 1
            raw_visit(c, get(p, k, 5))
            raw_visit(c, get(p, k, 6))
        } else if (kd != N_INSTR && kd != N_VARDECL && kd != N_BREAK && kd != N_CONTINUE) {
            unsupported("une instruction hors du premier jalon (fonction écrite)")
        }
        c[0].npos += 1
        k = get(p, k, 7)
    }
}

// un nom d'une instruction écrite : une variable épinglée, sinon un registre (_Fn.resolve_reg)
fn raw_name(c: ptr<C>, name: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var v: u64 = vindex(c, name)
    if (v != NONE && c[0].valias[v] != 0) {
        return c[0].valias[v] & 0xFFFFFF
    }
    if (v != NONE && c[0].mixed == 1) {        // sema.resolve_reg : le registre que l'allocateur lui donne
        if (c[0].vreg[v] >= 16) {
            unsupported("une variable d'une instruction écrite en mémoire (une erreur pour sema)")
        }
        return (64 << 8) | c[0].vreg[v]
    }
    if (v != NONE) {
        unsupported("une variable typée dans une instruction écrite")
    }
    var nt: slice<u8> = text_of(p, name)
    var rc: u64 = x86_reg(nt)
    if (rc == NONE) {
        unsupported("un nom inconnu dans une instruction écrite")
    }
    if ((rc & 0xFF) >= 48 || ((rc >> 8) & 0xFFF) == 512) {
        unsupported("un registre zmm (AVX-512)")
    }
    return rc
}

// [a + i*4 + 32] (_Fn.resolve_mem) : une base, un indice, une échelle, un déplacement
fn raw_mem(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var base: u64 = NONE
    var idx: u64 = NONE
    var scale: u64 = 1
    var disp: u64 = 0
    var t: u64 = get(p, e, 4)
    while (t != NIL) {
        if (get(p, t, 2) == NONE) {
            disp = disp + get(p, t, 4)
        } else {
            var rc: u64 = raw_name(c, get(p, t, 2))
            if ((rc & 0xFF) >= 16 || ((rc >> 8) & 0xFFF) != 64) {
                unsupported("une adresse sur autre chose qu'un registre 64 bits")
            }
            if (get(p, t, 3) != 1 || base != NONE) {
                if (idx != NONE) {
                    unsupported("une adresse à deux indices")
                }
                var sc: u64 = get(p, t, 3)
                if (sc != 1 && sc != 2 && sc != 4 && sc != 8) {
                    unsupported("une échelle d'adresse invalide")
                }
                idx = rc & 0xFF
                scale = sc
            } else {
                base = rc & 0xFF
            }
        }
        t = get(p, t, 7)
    }
    var size: u64 = 0
    if (get(p, e, 2) != NONE) {
        var st: slice<u8> = text_of(p, get(p, e, 2))
        if (word_is(st, "qword")) {
            size = 1
        } else if (word_is(st, "dword")) {
            size = 3
        } else if (word_is(st, "word")) {
            size = 4
        } else if (word_is(st, "byte")) {
            size = 5
        } else if (word_is(st, "xmmword")) {
            size = 7
        } else if (word_is(st, "ymmword")) {
            size = 8
        } else {
            unsupported("une taille d'adresse hors de byte .. ymmword")
        }
    }
    return mem_op(p, base, idx, scale, disp, size)
}

// str(Instr) : l'instruction telle qu'écrite, ses noms, ses constantes, ses adresses (str(Mem))
fn instr_text(p: ptr<P>, st: u64) -> u64 {
    var mk: u64 = mark(p)
    put_ref(p, get(p, st, 2))
    var o: u64 = get(p, st, 4)
    var first: u64 = 1
    while (o != NIL) {
        if (first == 1) {
            put_byte(p, ' ')
        } else {
            put_str(p, ", ")
        }
        first = 0
        var kd: u64 = get(p, o, 0)
        if (kd == N_NAME) {
            put_ref(p, get(p, o, 2))
        } else if (kd == N_IMM) {
            put_signed(p, get(p, o, 2), get(p, o, 3))
        } else {
            if (get(p, o, 2) != NONE) {
                put_ref(p, get(p, o, 2))
                put_byte(p, ' ')
            }
            put_byte(p, '[')
            var t: u64 = get(p, o, 4)
            var parts: u64 = 0
            while (t != NIL) {
                if (get(p, t, 2) == NONE) {
                    var d: u64 = get(p, t, 4)
                    if ((d >> 63) == 1) {
                        put_str(p, " - ")
                        put_number(p, 0 - d)
                    } else {
                        if (parts > 0) {
                            put_str(p, " + ")
                        }
                        put_number(p, d)
                    }
                } else {
                    if (parts > 0) {
                        put_str(p, " + ")
                    }
                    put_ref(p, get(p, t, 2))
                    if (get(p, t, 3) != 1) {
                        put_byte(p, '*')
                        put_number(p, get(p, t, 3))
                    }
                }
                parts += 1
                t = get(p, t, 7)
            }
            put_byte(p, ']')
        }
        o = get(p, o, 7)
    }
    return since(p, mk)
}

// une instruction écrite (sema._lower_instr) : ses opérandes résolus, son texte tel qu'écrit
fn x_instr(c: ptr<C>, st: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var mn: slice<u8> = text_of(p, get(p, st, 2))
    var sem: u64 = isa_sem(mn)
    if (sem == NONE) {
        unsupported("une instruction écrite que le modèle ISA ne connaît pas")
    }
    if ((sem & S_BRANCH) != 0 && !word_is(mn, "ret")) {
        unsupported("un saut ou un appel écrit")
    }
    var n: u64 = 0
    var o: u64 = get(p, st, 4)
    var ops: u64 = NIL
    var vmovd: bool = word_is(mn, "vmovd")
    while (o != NIL) {
        var kd: u64 = get(p, o, 0)
        var op: u64 = NIL
        if (kd == N_NAME) {
            var rc: u64 = raw_name(c, get(p, o, 2))
            var bits: u64 = (rc >> 8) & 0xFFF
            if (vmovd && (rc & 0xFF) < 16) {   // 32 bits : avec rax, l'assembleur lirait vmovq
                bits = 32
            }
            op = reg_op(p, rc & 0xFF, bits)
            if (bits == 256) {
                c[0].uses_ymm = 1
            }
        } else if (kd == N_IMM) {
            op = imm_op(p, get(p, o, 2), get(p, o, 3))
        } else if (kd == N_MEM) {
            op = raw_mem(c, o)
        } else {
            unsupported("un opérande d'instruction écrite hors des registres, constantes et adresses")
        }
        ops = append(p, ops, op)
        n += 1
        o = get(p, o, 7)
    }
    if (n > 4 || ((sem >> (9 + n)) & 1) == 0) {
        unsupported("une instruction écrite au mauvais nombre d'opérandes")
    }
    if (n == 2 && (word_is(mn, "shl") || word_is(mn, "shr") || word_is(mn, "sar") || word_is(mn, "rol") || word_is(mn, "ror"))) {
        var cnt: u64 = get(p, ops, 7)
        if (get(p, cnt, 0) == O_MEM || (get(p, cnt, 0) == O_REG && (get(p, cnt, 2) != R_CX || get(p, cnt, 3) != 8))) {
            unsupported("un décalage par autre chose que cl ou une constante")
        }
    }
    return node(p, I_INSTR, get(p, st, 1), get(p, st, 2), instr_text(p, st), ops, NONE, P_NONE)
}

// l'IR d'une fonction écrite (sema.lower_function sans allocation) : ses instructions telles
// qu'écrites, les tests des boucles et des if, un ret à la fin s'il manque
fn raw_attempt(c: ptr<C>, body: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var f: u64 = c[0].f
    c[0].reserved = 0
    for (var r: u64 = 0; r < NREG; r += 1) {
        c[0].owner[r] = NONE
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1 && c[0].vreg[v] < NREG) {
            c[0].owner[c[0].vreg[v]] = v
        }
    }
    c[0].frame = 0
    c[0].saved = 0
    c[0].nmoves = 0
    c[0].held = 1
    c[0].temps = 0
    c[0].lent = 0
    c[0].itemps = 0
    c[0].nsc = 0
    c[0].nmem = 0
    c[0].tables = NIL
    c[0].thr_match = NONE
    c[0].if_count = 0
    c[0].loop_count = 0
    c[0].depth = 0
    c[0].short = 0
    c[0].nsl = 0
    var ir: u64 = lower_block(c, body)
    var last: u64 = last_of(p, body)
    var ended: u64 = 0
    if (last != NIL && get(p, last, 0) == N_INSTR) {
        var lm: slice<u8> = text_of(p, get(p, last, 2))
        if (word_is(lm, "ret") || word_is(lm, "jmp")) {
            ended = 1
        }
    }
    if (ended == 0) {
        var end: u64 = get(p, f, 1)
        var k: u64 = body
        while (k != NIL) {
            if (get(p, k, 1) > end) {
                end = get(p, k, 1)
            }
            k = get(p, k, 7)
        }
        var implicit: u64 = node(p, I_INSTR, end, word_ref(p, "ret"), word_ref(p, "ret"), NIL, word_ref(p, "fin de la fonction: ret implicite"), P_NONE)
        ir = append(p, ir, implicit)
    }
    if (c[0].uses_ymm == 1) {
        ir = with_vzeroupper(c, ir)
    }
    return ir
}

// ymm utilisés : vzeroupper devant chaque ret qui n'en a pas (sema._with_vzeroupper)
fn with_vzeroupper(c: ptr<C>, head: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = NIL
    var prev: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var nxt: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        if (get(p, k, 0) == I_LOOP) {
            set(p, k, 4, with_vzeroupper(c, get(p, k, 4)))
        } else if (instr_kind(p, k) && (mnemonic_is(p, k, "ret") || is_tail(p, k))) {
            if (prev == NIL || !mnemonic_is(p, prev, "vzeroupper")) {
                var vz: u64 = node(p, I_INSTR, get(p, k, 1), word_ref(p, "vzeroupper"), word_ref(p, "vzeroupper"), NIL, word_ref(p, "ymm utilisés: vzeroupper implicite"), P_NONE)
                out = append(p, out, vz)
            }
        }
        if (instr_kind(p, k)) {
            prev = k
        }
        out = append(p, out, k)
        k = nxt
    }
    return out
}

// le nom d'un registre canonique, tel qu'un avertissement le montre (rax, zmm3, flags)
fn put_canonical(p: ptr<P>, r: u64) {
    if (r == R_FLAGS) {
        put_str(p, "flags")
    } else if (r >= 16) {
        put_str(p, "zmm")
        put_number(p, r - 16)
    } else {
        var n: slice<u8> = reg64(r)
        put_str(p, n)
    }
}

fn warn_at(c: ptr<C>, line: u64, msg: u64) {
    if (c[0].ndg == 64) {
        unsupported("plus de 64 avertissements dans une fonction")
    }
    c[0].dgl[c[0].ndg] = line
    c[0].dgm[c[0].ndg] = msg
    c[0].ndg += 1
}

// le registre r est lu : avant d'avoir reçu une valeur, un avertissement (une fois par registre)
fn track_read(c: ptr<C>, line: u64, r: u64) {
    var p: ptr<P> = c[0].p
    if ((c[0].defined & (1 << r)) != 0) {
        return
    }
    c[0].defined = c[0].defined | (1 << r)
    if ((c[0].warned & (1 << r)) != 0) {
        return
    }
    c[0].warned = c[0].warned | (1 << r)
    var mk: u64 = mark(p)
    put_byte(p, '\'')
    var who: u64 = NONE
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].valias[v] != 0 && c[0].vreg[v] == r) {
            who = v
        }
    }
    if (who != NONE) {
        put_ref(p, c[0].vname[who])
    } else {
        put_canonical(p, r)
    }
    put_str(p, "' est lu avant d'avoir reçu une valeur")
    warn_at(c, line, since(p, mk))
}

// _Fn.track sur toute la fonction : à l'entrée rsp et les paramètres ont une valeur ; typed : une
// fonction typée, dont sema ajoute l'entrée après coup
fn track_function(c: ptr<C>, ir: u64, typed: u64) {
    c[0].defined = (1 << R_SP)
    c[0].warned = 0
    c[0].warned_cs = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1 && c[0].vreg[v] < 48) {
            c[0].defined = c[0].defined | (1 << c[0].vreg[v])
        }
    }
    var p: ptr<P> = c[0].p
    var k: u64 = ir                            // l'entrée ajoutée après coup (push, cadre, copies) : pas suivie
    while (typed == 1 && k != NIL && entry_added(p, k)) {
        k = get(p, k, 7)
    }
    raw_track(c, k)
}

// une instruction de l'entrée que sema ajoute après l'abaissement (_with_entry_moves, _with_saved,
// _with_frame) : _Fn.track ne la voit pas
fn entry_added(p: ptr<P>, k: u64) -> bool {
    if (!instr_kind(p, k)) {
        return 0
    }
    if (mnemonic_is(p, k, "push") || mnemonic_is(p, k, "sub")) {
        var first: u64 = get(p, k, 4)
        return mnemonic_is(p, k, "push") || (first != NIL && get(p, first, 0) == O_REG && canon(p, first) == R_SP)
    }
    if (get(p, k, 5) == NONE) {
        return 0
    }
    var o: slice<u8> = text_of(p, get(p, k, 5))
    return slice_has(o, "' : copié ") || slice_has(o, "' : son adresse est prise") || slice_has(o, "étendu à 64 bits")
}

fn slice_has(s: slice<u8>, needle: slice<u8>) -> bool {
    if (needle.len > s.len) {
        return 0
    }
    for (var i: u64 = 0; i + needle.len <= s.len; i += 1) {
        var same: u64 = 1
        for (var j: u64 = 0; j < needle.len; j += 1) {
            if (s[i + j] != needle[j]) {
                same = 0
                break
            }
        }
        if (same == 1) {
            return 1
        }
    }
    return 0
}

fn canon(p: ptr<P>, o: u64) -> u64 {
    return get(p, o, 2)
}

// _Fn.track, sur l'IR de la fonction dans l'ordre : ce qu'une instruction lit sans qu'on l'ait
// écrit, un callee-saved écrit sans être sauvegardé
fn raw_track(c: ptr<C>, head: u64) {
    var p: ptr<P> = c[0].p
    var k: u64 = head
    while (k != NIL) {
        if (get(p, k, 0) == I_LOOP) {
            raw_track(c, get(p, k, 4))
        } else if (instr_kind(p, k)) {
            var mn: slice<u8> = text_of(p, get(p, k, 2))
            var sem: u64 = isa_sem(mn)
            if (sem == NONE) {
                sem = S_DR | (1 << 9)
            }
            var line: u64 = get(p, k, 1)
            var nops: u64 = 0
            var nregs: u64 = 0
            var r1: u64 = NONE
            var r2: u64 = NONE
            var o: u64 = get(p, k, 4)
            while (o != NIL) {
                nops += 1
                if (get(p, o, 0) == O_REG) {
                    nregs += 1
                    r1 = r2
                    r2 = canon(p, o)
                }
                o = get(p, o, 7)
            }
            var zero: u64 = 0
            if ((sem & (S_ZERO | S_ONES)) != 0 && nregs == nops && nops >= 2 && r1 == r2) {
                zero = 1
            }
            var at: u64 = 0
            o = get(p, k, 4)
            while (o != NIL) {
                var kd: u64 = get(p, o, 0)
                if (kd == O_MEM) {
                    if (get(p, o, 2) != NONE && get(p, o, 2) < 48) {
                        track_read(c, line, get(p, o, 2))
                    }
                    if (get(p, o, 6) != 0 && get(p, o, 5) != NONE) {
                        track_read(c, line, get(p, o, 5))
                    }
                } else if (kd == O_REG && get(p, o, 4) == 1) {
                    c[0].defined = c[0].defined | (1 << canon(p, o))
                } else if (kd == O_REG && zero == 0) {
                    var merges: u64 = 0
                    if (get(p, o, 2) < 16 && get(p, o, 3) != 64 && get(p, o, 3) != 32) {
                        merges = 1
                    }
                    if (at > 0 || (sem & S_DR) != 0 || merges == 1) {
                        track_read(c, line, canon(p, o))
                    }
                }
                at += 1
                o = get(p, o, 7)
            }
            if ((sem & S_RF) != 0) {
                track_read(c, line, R_FLAGS)
            }
            for (var r: u64 = 0; r < 16; r += 1) {
                if (((sem >> (16 + r)) & 1) == 1) {
                    track_read(c, line, r)
                }
            }
            var first: u64 = get(p, k, 4)
            if (mnemonic_is(p, k, "call")) {       // le résultat : rax, ou xmm0
                c[0].defined = c[0].defined | 1 | (1 << 16)
                if (first != NIL && get(p, first, 0) == O_LABEL && get(p, first, 5) == 2) {
                    c[0].defined = c[0].defined | (1 << R_DX)   // -> (u64, u64) : rdx aussi
                }
            }
            if (mnemonic_is(p, k, "push") && first != NIL && get(p, first, 0) == O_REG) {
                c[0].pushed = c[0].pushed | (1 << canon(p, first))
            }
            if ((sem & S_DW) != 0 && first != NIL && get(p, first, 0) == O_REG) {
                var w: u64 = canon(p, first)
                c[0].defined = c[0].defined | (1 << w)
                var callee: u64 = 0
                if (w == 3 || w == 5 || w >= 12) {   // rbx rbp r12 .. r15
                    callee = 1
                }
                if (w >= 16) {
                    callee = 0
                }
                if (callee == 1 && (c[0].pushed & (1 << w)) == 0 && (c[0].warned_cs & (1 << w)) == 0) {
                    c[0].warned_cs = c[0].warned_cs | (1 << w)
                    var mk: u64 = mark(p)
                    put_canonical(p, w)
                    put_str(p, " est callee-saved (ABI System V): il doit être sauvegardé et restauré")
                    warn_at(c, line, since(p, mk))
                }
            }
            if ((sem & S_WF) != 0) {
                c[0].defined = c[0].defined | (1 << R_FLAGS)
            }
            for (var r: u64 = 0; r < 16; r += 1) {
                if (((sem >> (32 + r)) & 1) == 1) {
                    c[0].defined = c[0].defined | (1 << r)
                }
            }
        }
        k = get(p, k, 7)
    }
}

// les cellules d'un texte UTF-8 (un caractère : une cellule)
fn cells(s: slice<u8>) -> u64 {
    var n: u64 = 0
    for (var j: u64 = 0; j < s.len; j += 1) {
        if ((s[j] & 0xC0) != 0x80) {
            n += 1
        }
    }
    return n
}

// une ligne de diagnostic coupée comme rich la coupe à 80 colonnes (Text.wrap, divide_line) : les
// mots qui ne tiennent plus passent à la ligne, un mot plus long que la ligne est replié
fn eprint_wrapped(s: slice<u8>) {
    var width: u64 = 80
    var out: [u8; 4096]
    var n: u64 = 0
    var ls: u64 = 0                            // le début de la ligne en cours dans out
    var offset: u64 = 0
    var j: u64 = 0
    while (j < s.len && n < 3900) {
        var a: u64 = j                         // un mot : ses caractères, puis ses espaces
        while (j < s.len && s[j] != ' ') {
            j += 1
        }
        var b: u64 = j
        while (j < s.len && s[j] == ' ') {
            j += 1
        }
        var wl: u64 = cells(s[a..b])
        if (offset <= width && width - offset >= wl) {
            offset += cells(s[a..j])
            for (var x: u64 = a; x < j; x += 1) {
                out[n] = s[x]
                n += 1
            }
        } else if (wl > width) {
            var q: u64 = a                     // replié : des morceaux de 80 cellules
            while (q < j) {
                var r: u64 = q
                var got: u64 = 0
                while (r < j && (got < width || (s[r] & 0xC0) == 0x80)) {
                    if ((s[r] & 0xC0) != 0x80) {
                        got += 1
                    }
                    r += 1
                }
                if (q > 0) {
                    n = line_end(out[0..n], ls, width)
                    out[n] = '\n'
                    n += 1
                    ls = n
                }
                for (var x: u64 = q; x < r; x += 1) {
                    out[n] = s[x]
                    n += 1
                }
                offset = cells(s[q..r])
                q = r
            }
        } else {
            n = line_end(out[0..n], ls, width)
            out[n] = '\n'
            n += 1
            ls = n
            offset = cells(s[a..j])
            for (var x: u64 = a; x < j; x += 1) {
                out[n] = s[x]
                n += 1
            }
        }
    }
    n = line_end(out[0..n], ls, width)
    out[n] = '\n'
    n += 1
    eprint(out[0..n])
}

// rich, Text.rstrip_end(width) : les espaces de la fin ôtés seulement au-delà de width cellules
fn line_end(out: slice<u8>, ls: u64, width: u64) -> u64 {
    var n: u64 = out.len
    while (n > ls && out[n - 1] == ' ' && cells(out[ls..n]) > width) {
        n -= 1
    }
    return n
}

// les avertissements de la fonction, gardés dans le module (aarch64 : chacun une fois par fonction)
fn flush_warnings(c: ptr<C>) {
    var p: ptr<P> = c[0].p
    var m: ptr<M> = c[0].m
    for (var j: u64 = 0; j < c[0].ndg; j += 1) {
        var twice: u64 = 0
        if (m[0].a64 == 1) {                   // dict.fromkeys(warnings)
            for (var i: u64 = 0; i < j; i += 1) {
                if (c[0].dgl[i] == c[0].dgl[j] && same_text(p, c[0].dgm[i], c[0].dgm[j])) {
                    twice = 1
                }
            }
        }
        if (twice == 1) {
            continue
        }
        if (m[0].nmw == 512) {
            unsupported("plus de 512 avertissements")
        }
        m[0].mwl[m[0].nmw] = c[0].dgl[j]
        m[0].mwm[m[0].nmw] = c[0].dgm[j]
        m[0].mwf[m[0].nmw] = c[0].me
        m[0].nmw += 1
    }
}

// stacks.needs : la pile de g et de ce qu'il appelle ; ce que Python ne calcule pas (un appel par un
// registre, la libc, une récursion) est refusé plutôt qu'averti
fn stack_need(p: ptr<P>, m: ptr<M>, g: u64) -> u64 {
    if (g == NONE) {
        unsupported("spawn : la pile ne se calcule pas (un appel hors du programme)")
    }
    if (g == m[0].cloneg) {                    // stacks.OWN
        if (m[0].a64 == 1) {
            return 0
        }
        return 8
    }
    if (g >= m[0].n || m[0].x[0].scalls[g] == NONE) {
        unsupported("spawn : la pile ne se calcule pas (un extern, un appel par un registre)")
    }
    if (m[0].x[0].sneed[g] == NONE - 1) {
        unsupported("spawn : la pile ne se calcule pas (une récursion)")
    }
    if (m[0].x[0].sneed[g] != NONE) {
        return m[0].x[0].sneed[g]
    }
    m[0].x[0].sneed[g] = NONE - 1
    var deepest: u64 = 0
    var k: u64 = m[0].x[0].scalls[g]
    while (k != NIL) {
        var got: u64 = stack_need(p, m, fn_index(m, p, get(p, k, 2)))
        if (got > deepest) {
            deepest = got
        }
        k = get(p, k, 4)
    }
    m[0].x[0].sneed[g] = m[0].x[0].sown[g] + deepest
    return m[0].x[0].sneed[g]
}

// stacks.check : chaque spawn contre la pile de sa fonction ; après les avertissements triés
fn stack_check(p: ptr<P>, m: ptr<M>, l: ptr<L>) {
    m[0].nsort = m[0].nmw
    var sps: slice<u64> = vec_slice(u64, &l[0].sps)
    for (var j: u64 = 0; j < sps.len; j += 1) {
        var site: u64 = sps[j]
        var fname: u64 = get(p, site, 2)
        var wm: u64 = mark(p)
        put_str(p, "__spawn_")
        put_ref(p, fname)
        var wg: u64 = fn_index(m, p, since(p, wm))
        if (wg == NONE) {
            continue
        }
        var fg: u64 = fn_index(m, p, fname)
        if (fg != NONE && fg < m[0].n && m[0].x[0].scalls[fg] == NIL && m[0].x[0].sloop[fg] == 0) {
            var mk: u64 = mark(p)
            put_str(p, "spawn ")
            put_ref(p, fname)
            put_str(p, " : ")
            put_ref(p, fname)
            put_str(p, " n'a ni boucle ni appel, quelques cycles ; créer et attendre un thread en coûte environ 11 µs (mmap, clone3, futex, munmap ; i7-1260P, Golden Cove)")
            if (m[0].nmw == 512) {
                unsupported("plus de 512 avertissements")
            }
            m[0].mwl[m[0].nmw] = get(p, site, 1)
            m[0].mwm[m[0].nmw] = since(p, mk)
            m[0].mwf[m[0].nmw] = NONE
            m[0].nmw += 1
        }
        var need: u64 = stack_need(p, m, wg)
        var given: u64 = get(p, get(p, site, 3), 2)
        if (given < need + 64) {               // TOP : la fonction, six arguments, un mot vide
            unsupported("spawn : stack trop petit (stacks.check : une erreur)")
        }
    }
}

// avant l'IR, comme report.print_diagnostics : sur x86, triés par ligne (sema : diags.sort) ; sur
// aarch64, dans l'ordre des fonctions du module (lower_module)
fn print_warnings(p: ptr<P>, m: ptr<M>) {
    var order: [u64; 512]
    var n: u64 = m[0].nsort
    for (var j: u64 = n; j < m[0].nmw; j += 1) {
        order[j] = j                           // stacks.check : à la suite, dans l'ordre des spawns
    }
    for (var j: u64 = 0; j < n; j += 1) {
        var key: u64 = m[0].mwl[j]
        if (m[0].a64 == 1) {
            key = m[0].mwf[j]
        }
        var i: u64 = j
        while (i > 0) {
            var prev: u64 = m[0].mwl[order[i - 1]]
            if (m[0].a64 == 1) {
                prev = m[0].mwf[order[i - 1]]
            }
            if (prev <= key) {
                break
            }
            order[i] = order[i - 1]
            i -= 1
        }
        order[i] = j
    }
    for (var j: u64 = 0; j < m[0].nmw; j += 1) {
        var k: u64 = order[j]
        var mk: u64 = mark(p)
        put_str(p, p[0].path)
        put_byte(p, ':')
        put_number(p, m[0].mwl[k])
        put_str(p, ": avertissement: ")
        put_ref(p, m[0].mwm[k])
        var line: u64 = since(p, mk)
        var lt: slice<u8> = text_of(p, line)
        eprint_wrapped(lt)
    }
}

// une fonction : son IR ; écrite si shown, sinon seulement ce qu'un appel à elle écrit
fn lower_function(p: ptr<P>, m: ptr<M>, me: u64, w: ptr<Writer>, shown: u64, debug: u64) {
    var cs: C
    var c: ptr<C> = &cs
    var f: u64 = m[0].fnode[me]
    c[0].p = p
    c[0].m = m
    c[0].me = me
    c[0].spare = 0
    c[0].f = f
    c[0].nv = 0
    c[0].nla = 0
    c[0].fname = get(p, f, 2)
    c[0].debug = debug
    c[0].raw = 0
    c[0].profile = NIL
    c[0].ndg = 0
    c[0].uses_ymm = 0
    c[0].whole = 0
    c[0].warned = 0
    c[0].warned_cs = 0
    c[0].pushed = 0
    if (!plain_attrs(p, get(p, f, 6)) || loop_expects(p, get(p, f, 6)) != NIL) {
        unsupported("une fonction avec des attributs")   // un @expect de fonction change l'IR (vs_c, scaling)
    }
    var ret: u64 = get(p, f, 3)
    c[0].has_ret = 0
    c[0].nrets = 0
    if (ret != NONE && ret_count(p, ret) > 1) {
        c[0].nrets = ret_count(p, ret)         // -> (u64, u64) : rax, rdx (x0, x1)
        if (c[0].nrets > 2) {
            unsupported("plus de deux résultats (une erreur pour exprs.result_registers)")
        }
        for (var rk: u64 = 0; rk < c[0].nrets; rk += 1) {
            if (int_bits(p, ret_kind_at(p, ret, rk)) == 0) {
                unsupported("un résultat qui n'est pas un entier")
            }
        }
    } else if (ret != NONE) {
        var rt: slice<u8> = text_of(p, ret)
        if (int_bits(p, ret) == 0) {
            unsupported("une fonction qui ne rend pas un entier")
        }
        c[0].has_ret = 1
    }
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        add_var(c, get(p, prm, 2), get(p, prm, 3), 1)
        prm = get(p, prm, 7)
    }
    var body: u64 = get(p, f, 5)              // déjà récrit (prepare)
    collect(c, body)
    var typed: u64 = 0
    var pinned: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].valias[v] != 0) {
            pinned = 1
        } else {
            typed = 1
        }
    }
    c[0].hax = 0
    c[0].hdx = 0
    pair_hints(c, body)                        // exprs._return_hints : a, b = f(x), return (a, b)
    c[0].mixed = 0
    if (typed == 1 && pinned == 0 && has_instr(p, body)) {
        c[0].mixed = 1                         // sema : les instructions lisent les registres des variables
    }
    if (c[0].mixed == 0 && (pinned == 1 || has_instr(p, body))) {
        if (typed == 1) {
            unsupported("une fonction qui mêle des variables typées et des registres ou des instructions écrites")
        }
        if (m[0].a64 == 1) {
            unsupported("des instructions x86 écrites, sur aarch64")
        }
        if (c[0].has_ret == 1) {
            unsupported("une fonction écrite qui rend un type")
        }
        c[0].raw = 1
        vec_init(u64, &c[0].pos)
        var nodes_n: u64 = p[0].nodes.len / NW
        for (var j: u64 = 0; j < nodes_n; j += 1) {
            vec_push_or_exit(u64, &c[0].pos, &p[0].heap, NONE)
        }
        c[0].npos = 1
        raw_visit(c, body)
        var rir: u64 = raw_attempt(c, body)
        if (shown == 0) {
            c[0].defined = (1 << R_SP)         // l'entrée : rsp, les paramètres
            for (var v: u64 = 0; v < c[0].nv; v += 1) {
                if (c[0].vparam[v] == 1) {
                    c[0].defined = c[0].defined | (1 << c[0].vreg[v])
                }
            }
            track_function(c, rir, 0)
            flush_warnings(c)
            m[0].writes[me] = written_by(c, rir)
            return
        }
        dump_function(c, w, rir)
        return
    }
    globals_used(c, body)
    vec_init(u64, &c[0].calls)
    c[0].tails = 0
    c[0].atail = 0
    vec_init(u64, &c[0].divs)
    vec_init(u64, &c[0].turns)
    vec_init(u64, &c[0].pos)
    vec_init(u64, &c[0].loop_end)
    var count_nodes: u64 = p[0].nodes.len / NW
    for (var j: u64 = 0; j < count_nodes; j += 1) {
        vec_push_or_exit(u64, &c[0].pos, &p[0].heap, NONE)
        vec_push_or_exit(u64, &c[0].loop_end, &p[0].heap, NONE)
    }
    vec_init(u64, &c[0].use)
    vec_init(u64, &c[0].defs)
    vec_init(u64, &c[0].succ)
    c[0].npos = 1                              // 0 : l'entrée (les paramètres)
    grow(c, 0)
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1) {
            touch(c, 0, 1 << v, 1)
        }
    }
    visit(c, body)
    var cl: slice<u64> = vec_slice(u64, &c[0].calls)
    c[0].calling = 0
    c[0].aligned = 0
    c[0].kernel = 0
    c[0].clobbered = 0
    var plain: u64 = 0                         // les appels qui ne sont pas des syscalls, tail compris
    for (var j: u64 = 0; j < cl.len; j += 2) {
        if (cl[j + 1] != c[0].m[0].sysg) {
            plain += 1
        } else {
            c[0].kernel = 1
        }
        c[0].clobbered = c[0].clobbered | call_writes(c, cl[j + 1])
    }
    if (cl.len / 2 > c[0].tails) {             // strict : un appel qui n'est pas un return tail
        c[0].calling = 1
    }
    if (plain > c[0].tails) {
        c[0].aligned = 1
    }
    var nc: u64 = 0                            // ceux qu'aucun appel n'écrit d'abord (allocate : caller)
    for (var pass: u64 = 0; pass < 2; pass += 1) {
        for (var k: u64 = 0; k < NPOOL; k += 1) {
            var r: u64 = pool_reg(k)
            var hit: u64 = 0
            if ((c[0].clobbered & (1 << r)) != 0) {
                hit = 1
            }
            if (hit == pass) {
                c[0].caller[nc] = r
                nc += 1
            }
        }
    }
    var start: u64 = flow(c, body, NONE, NONE, NONE)
    edge(c, 0, start)
    liveness(c)
    c[0].nolive = 0
    if (has_goto(p, body)) {                   // live_ranges : None (un goto), plus de positions
        c[0].nolive = 1
        var pn: slice<u64> = vec_slice(u64, &c[0].pos)
        for (var j: u64 = 0; j < pn.len; j += 1) {
            pn[j] = NONE
        }
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        c[0].weight[v] = 0
    }
    usage(c, body, 1)
    if (m[0].a64 == 1) {
        a_function(c, w, shown)
        return
    }
    vec_init(u64, &c[0].greedy)
    c[0].nh = 0
    // sema : une première fois avec un registre gardé libre ; si des calculs en manquent, encore,
    // avec autant que les expressions en veulent, seulement autour des instructions qui en ont besoin
    var ir: u64 = attempt(c, body, 1, 0)
    var first: u64 = temp_need(p, body)
    if (first < 2) {
        first = 2
    }
    if (first > 4) {
        first = 4
    }
    var held: u64 = first
    var regional: u64 = 1
    while (c[0].nsl > 0 && held <= 9) {
        if (held > first && regional == 1) {
            for (var j: u64 = 0; j < c[0].nsl; j += 1) {
                note_hungry(c, c[0].sl[j], held)
            }
        }
        ir = attempt(c, body, held, regional)
        held += 1
        if (held > 9 && regional == 1 && c[0].nsl > 0) {
            regional = 0
            held = first
        }
    }
    if (c[0].nsl > 0) {
        unsupported("plus de registre libre pour un résultat intermédiaire")
    }
    ir = fold_copies(p, ir)
    ir = bool_flags(c, ir, 0)
    if (c[0].frame != 0) {
        ir = with_frame(c, ir)
    }
    if (c[0].saved != 0) {
        ir = with_saved(c, ir)
    }
    if (c[0].nmoves > 0 || has_narrow_param(c)) {
        ir = with_entry_moves(c, ir)
    }
    if (shown == 0) {
        stack_info(c, ir)
        m[0].writes[me] = written_by(c, ir)
        c[0].pushed = 0xFFFF                   // sema : fn.pushed |= alloc.saved, sauvés par le prologue
        track_function(c, ir, 1)
        flush_warnings(c)
        return
    }
    dump_function(c, w, ir)
}

// (IrFunction nom ligne [paramètres] ret= stack=(Frame ...) body=[...] module=)
fn dump_function(c: ptr<C>, w: ptr<Writer>, ir: u64) {
    var p: ptr<P> = c[0].p
    var m: ptr<M> = c[0].m
    var me: u64 = c[0].me
    var f: u64 = c[0].f
    var ret: u64 = get(p, f, 3)
    if (ret_count(p, ret) > 1) {                 // -> (a, b) : fn.ret est None (fn.rets)
        ret = NONE
    }
    write_str(w, "(IrFunction ")
    quoted_ref(p, w, c[0].fname)
    write_byte(w, ' ')
    write_u64(w, get(p, f, 1))
    var np: u64 = 0
    for (var pass: u64 = 0; pass < 2; pass += 1) {      // ceux en registre, puis ceux en mémoire
        for (var v: u64 = 0; v < c[0].nv; v += 1) {
            if (c[0].vparam[v] == 0) {
                continue
            }
            var in_reg: u64 = 0
            if (c[0].vreg[v] != NONE) {
                in_reg = 1
            }
            if (in_reg == pass) {
                continue
            }
            if (np == 0) {
                write_str(w, " [")
            } else {
                write_byte(w, ' ')
            }
            np += 1
            write_byte(w, '[')
            quoted_ref(p, w, c[0].vname[v])
            write_byte(w, ' ')
            if (pass == 0 && c[0].valias[v] != 0) {   // p: rdi : le registre nommé
                quoted_reg(w, c[0].vreg[v], (c[0].valias[v] >> 8) & 0xFFF)
            } else if (pass == 0) {
                var rn: slice<u8> = reg64(c[0].vreg[v])
                quoted_str(w, rn)
            } else {
                write_str(w, "\"qword [rsp")
                var d: u64 = c[0].slot[v]
                if ((d >> 63) == 1) {
                    write_str(w, " - ")
                    write_u64(w, 0 - d)
                } else if (d != 0) {
                    write_str(w, " + ")
                    write_u64(w, d)
                }
                write_str(w, "]\"")
            }
            write_byte(w, ']')
        }
    }
    if (np > 0) {
        write_byte(w, ']')
    }
    if (ret != NONE) {
        write_str(w, " ret=")
        quoted_ref(p, w, ret)
    }
    write_str(w, " stack=(Frame [")
    var ns: u64 = 0
    for (var k: u64 = 0; k < 6; k += 1) {
        if ((c[0].saved & (1 << callee_reg(k))) != 0) {
            if (ns > 0) {
                write_byte(w, ' ')
            }
            ns += 1
            var sn: slice<u8> = reg64(callee_reg(k))
            quoted_str(w, sn)
        }
    }
    write_str(w, "] ")
    write_u64(w, c[0].frame)
    write_str(w, " [")
    var byd: [u64; 64]                         // par déplacement croissant (sema._frame)
    var nslot: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].slot[v] != NONE && c[0].vglob[v] == NONE) {
            var j: u64 = nslot
            var key: u64 = c[0].slot[v] ^ 0x8000000000000000
            while (j > 0 && (c[0].slot[byd[j - 1]] ^ 0x8000000000000000) > key) {
                byd[j] = byd[j - 1]
                j -= 1
            }
            byd[j] = v
            nslot += 1
        }
    }
    var nout: u64 = 0
    var ai: u64 = 0                            // les tableaux, par déplacement croissant, mêlés aux cases
    var order_a: [u64; 8]
    for (var a: u64 = 0; a < c[0].nla; a += 1) {
        var j: u64 = a
        while (j > 0 && (c[0].lat[order_a[j - 1]] ^ 0x8000000000000000) > (c[0].lat[a] ^ 0x8000000000000000)) {
            order_a[j] = order_a[j - 1]
            j -= 1
        }
        order_a[j] = a
    }
    var sk: u64 = 0
    while (sk < nslot || ai < c[0].nla) {
        var take_a: u64 = 0
        if (sk == nslot) {
            take_a = 1
        } else if (ai < c[0].nla && (c[0].lat[order_a[ai]] ^ 0x8000000000000000) < (c[0].slot[byd[sk]] ^ 0x8000000000000000)) {
            take_a = 1
        }
        if (nout > 0) {
            write_byte(w, ' ')
        }
        nout += 1
        write_str(w, "(StackSlot ")
        if (take_a == 1) {
            var la: u64 = order_a[ai]
            var lsize: u64 = c[0].lesz[la]
            lsize = lsize * c[0].lcount[la]
            quoted_ref(p, w, c[0].lname[la])
            write_byte(w, ' ')
            signed_out(w, c[0].lat[la])
            write_byte(w, ' ')
            write_u64(w, lsize)
            write_str(w, " \"array\" ")
            quoted_ref(p, w, c[0].lkind[la])
            write_byte(w, ')')
            ai += 1
            continue
        }
        var sv: u64 = byd[sk]
        quoted_ref(p, w, c[0].vname[sv])
        write_byte(w, ' ')
        signed_out(w, c[0].slot[sv])
        write_str(w, " 8 \"spill\" ")
        quoted_ref(p, w, c[0].vkind[sv])
        write_byte(w, ')')
        sk += 1
    }
    write_str(w, "]) body=")
    dump_nodes(p, w, ir)
    dump_tables(c, w)
    fn_module(p, w, m[0].fmod[me])
    fn_instance(p, w, m[0].x[0].finst[me])
    write_str(w, ")\n")
}

// une fonction du module : son corps récrit une fois pour toutes (while, conditions finies par ||)
fn prepare(p: ptr<P>, m: ptr<M>, j: u64, f: u64) {
    m[0].fnode[j] = f
    m[0].x[0].alias[j] = NIL
    m[0].x[0].scalls[j] = NONE                      // pas encore lue (stack_info) : inconnue
    m[0].x[0].sown[j] = 0
    m[0].x[0].sloop[j] = 0
    m[0].x[0].sneed[j] = NONE
    m[0].state[j] = 0
    m[0].writes[j] = POOL_BITS
    var n: u64 = 0
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        n += 1
        prm = get(p, prm, 7)
    }
    m[0].nparams[j] = n
    m[0].has_ret[j] = 0
    if (get(p, f, 3) != NONE) {
        m[0].has_ret[j] = 1
    }
    if (m[0].a64 == 0 && mixed_fn(p, f)) {
        unsupported("deux variantes d'une union lues dans une instruction (exprs.Lowerer.mem_types)")
    }
    p[0].sized = 0
    p[0].fn_sized = 0
    p[0].known_ifs = 0
    p[0].clets = NIL
    with_globals(p, f)                         // comptime._with_globals : var G: ptr<T> = &G
    fn_addrs(p, m, f, get(p, f, 5), 1)         // &f : l'adresse de la fonction
    if (m[0].a64 == 0) {
        globals_at(p, f)
    }
    var body: u64 = front_block(p, get(p, f, 5))
    if (p[0].fn_sized > 0 && p[0].known_ifs > 0) {
        unsupported("un if décidé par une taille (exprs._decided)")
    }
    if (raw_fn(p, f, body)) {                  // écrite : ni types, ni hoisting
        set(p, f, 5, body)
        m[0].x[0].sraw[j] = 1
        return
    }
    var hs: H
    hs.n = 0
    hs.m = m
    hs.nk = 0
    hs.ret = get(p, f, 3)
    var pk: u64 = get(p, f, 4)
    while (pk != NIL) {
        kind_add(&hs, get(p, pk, 2), get(p, pk, 3))
        pk = get(p, pk, 7)
    }
    var gs: slice<u64> = vec_slice(u64, &p[0].globals)
    for (var g: u64 = 0; g < gs.len; g += 1) {
        if (mutable_global(p, gs[g])) {
            kind_add(&hs, get(p, gs[g], 2), get(p, gs[g], 3))
        }
    }
    kinds_collect(p, &hs, body)
    body = hoist_block(p, &hs, body)
    calls_checked(p, body)
    safety_check(p, m, f)                       // unsafes.warnings : avant views.fold (sema, puis l'abaissement)
    set(p, f, 5, body)
    m[0].x[0].sraw[j] = 0                       // la suite après inline.py (prepare_views)
}

// --- fields.promote, sa première partie : une fonction où @inline a recopié des instructions écrites ----
// (_map_same.1.m) : les copies de ses paramètres (var f.1.x = a) et de ses résultats (t = f.1.k)
// remplacées par les noms eux-mêmes, puis les déclarations que plus rien ne lit ôtées.

// les champs fils d'un nœud pour ces parcours (fields._children) ; un nœud inconnu : refusé
fn pf_roles(kd: u64) -> u64 {
    if (kd == N_LOOP) {
        return il_roles(kd)
    }
    var rr: u64 = child_roles(kd)
    if (rr != NONE) {
        return rr
    }
    if (kd == N_MODE || kd == N_LABEL || kd == N_BREAK || kd == N_CONTINUE || kd == N_OPTMODE) {
        return 0
    }
    unsupported("fields.promote : une instruction que ce port ne parcourt pas")
    return 0
}

// fields._tally / _count : les lectures et écritures de name (Name, la base de p[i], un terme d'adresse)
fn pf_count(p: ptr<P>, e: u64, chain: u64, name: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if ((kd == N_NAME || kd == N_INDEX || kd == N_RANGE) && same_text(p, get(p, k, 2), name)) {
            n += 1
        } else if (kd == N_MTERM && get(p, k, 2) != NONE && same_text(p, get(p, k, 2), name)) {
            n += 1
        }
        var rr: u64 = pf_roles(kd)
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                n += pf_count(p, get(p, k, fd), 0, name)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                n += pf_count(p, get(p, k, fd), 1, name)
            }
        }
        if (chain == 0) {
            return n
        }
        k = get(p, k, 7)
    }
    return n
}

// fields._substituted : y devient x partout dans e
fn pf_subst(p: ptr<P>, e: u64, chain: u64, y: u64, x: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if ((kd == N_NAME || kd == N_INDEX || kd == N_RANGE) && same_text(p, get(p, k, 2), y)) {
            set(p, k, 2, x)
        } else if (kd == N_MTERM && get(p, k, 2) != NONE && same_text(p, get(p, k, 2), y)) {
            set(p, k, 2, x)
        }
        var rr: u64 = pf_roles(kd)
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                pf_subst(p, get(p, k, fd), 0, y, x)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                pf_subst(p, get(p, k, fd), 1, y, x)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// fields._addressed : &name quelque part
fn pf_addressed(p: ptr<P>, e: u64, chain: u64, name: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_REF && is_kind(p, get(p, k, 4), N_NAME) && same_text(p, get(p, get(p, k, 4), 2), name)) {
            return 1
        }
        var rr: u64 = pf_roles(kd)
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (pf_addressed(p, get(p, k, fd), 0, name)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (pf_addressed(p, get(p, k, fd), 1, name)) {
                    return 1
                }
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// une déclaration fixée à un registre (var r: rax)
fn pf_pinned(p: ptr<P>, k: u64) -> bool {
    var dk: slice<u8> = text_of(p, get(p, k, 3))
    return x86_reg(dk) != NONE
}

fn pf_one_result(mn: slice<u8>) -> bool {
    if (word_is(mn, "vpcmpeqb") || word_is(mn, "vpmovmskb") || word_is(mn, "vmovd") || word_is(mn, "tzcnt")) {
        return 1
    }
    if (word_is(mn, "cmeq") || word_is(mn, "cmhs") || word_is(mn, "shrn") || word_is(mn, "fmov")) {
        return 1
    }
    return word_is(mn, "rbit") || word_is(mn, "clz") || word_is(mn, "rev")
}

// fields._written : st (une seule instruction) donne une valeur à name
fn pf_written(p: ptr<P>, k: u64, name: u64) -> bool {
    var kd: u64 = get(p, k, 0)
    if (kd == N_VARDECL) {
        return same_text(p, get(p, k, 2), name)
    }
    if (kd == N_INSTR) {                       // isa.ONE_RESULT : le premier seul, sinon tous (xchg)
        var mn: slice<u8> = text_of(p, get(p, k, 2))
        var one: bool = pf_one_result(mn)
        var o: u64 = get(p, k, 4)
        while (o != NIL) {
            if (is_kind(p, o, N_NAME) && same_text(p, get(p, o, 2), name)) {
                return 1
            }
            if (one) {
                return 0
            }
            o = get(p, o, 7)
        }
        return 0
    }
    if (kd != N_ASSIGN) {
        return 0
    }
    var t: u64 = get(p, k, 4)
    if (is_kind(p, t, N_VALUES)) {
        var it: u64 = get(p, t, 4)
        while (it != NIL) {
            if (is_kind(p, it, N_NAME) && same_text(p, get(p, it, 2), name)) {
                return 1
            }
            it = get(p, it, 7)
        }
        return 0
    }
    return is_kind(p, t, N_NAME) && same_text(p, get(p, t, 2), name)
}

// walk : une instruction de ces blocs (les corps des if, boucles, match aussi) écrit name
fn pf_written_any(p: ptr<P>, e: u64, chain: u64, name: u64, assigns: u64) -> bool {
    var k: u64 = e
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (assigns == 0 || kd == N_ASSIGN || kd == N_INSTR) {
            if (pf_written(p, k, name)) {
                return 1
            }
        }
        if (kd == N_IF || kd == N_LOOP) {
            if (pf_written_any(p, get(p, k, 5), 1, name, assigns) || pf_written_any(p, get(p, k, 6), 1, name, assigns)) {
                return 1
            }
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (pf_written_any(p, get(p, am, 5), 1, name, assigns)) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// fields._changed : x a peut-être changé après ces instructions (1), non (0), y lu après (2 : None)
fn pf_changed(p: ptr<P>, head: u64, x: u64, y: u64, changed: u64) -> u64 {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_IF || kd == N_MATCH) {
            if (changed == 1 && pf_count(p, get(p, k, 4), 0, y) != 0) {
                return 2
            }
            var any: u64 = 0
            if (kd == N_IF) {
                var e1: u64 = pf_changed(p, get(p, k, 5), x, y, changed)
                var e2: u64 = pf_changed(p, get(p, k, 6), x, y, changed)
                if (e1 == 2 || e2 == 2) {
                    return 2
                }
                any = e1 | e2
            } else {
                any = changed                  // [(), *arms] : le chemin sans bras
                var am: u64 = get(p, k, 5)
                while (am != NIL) {
                    var ea: u64 = pf_changed(p, get(p, am, 5), x, y, changed)
                    if (ea == 2) {
                        return 2
                    }
                    any = any | ea
                    am = get(p, am, 7)
                }
            }
            changed = any
        } else if (kd == N_LOOP) {
            var turns: u64 = 0
            if (pf_written_any(p, k, 0, x, 0)) {
                turns = 1
            }
            if (pf_count(p, k, 0, y) != 0 && (changed == 1 || turns == 1)) {
                return 2
            }
            changed = changed | turns
        } else {
            if (changed == 1 && pf_count(p, k, 0, y) != 0) {
                return 2
            }
            if (pf_written(p, k, x)) {
                changed = 1
            }
        }
        k = get(p, k, 7)
    }
    return changed
}

// les déclarations d'un nom (les paramètres compris) dans toute la fonction
fn pf_decl_count(p: ptr<P>, f: u64, e: u64, name: u64) -> u64 {
    var n: u64 = 0
    if (e == get(p, f, 5)) {
        var pr: u64 = get(p, f, 4)
        while (pr != NIL) {
            if (same_text(p, get(p, pr, 2), name)) {
                n += 1
            }
            pr = get(p, pr, 7)
        }
    }
    var k: u64 = e
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), name)) {
            n += 1
        }
        if (kd == N_IF || kd == N_LOOP) {
            n += pf_decl_count(p, f, get(p, k, 5), name)
            n += pf_decl_count(p, f, get(p, k, 6), name)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                n += pf_decl_count(p, f, get(p, am, 5), name)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return n
}

// kinds : le type d'un nom (le paramètre, puis la dernière déclaration rencontrée), NONE
fn pf_kind(p: ptr<P>, f: u64, name: u64) -> u64 {
    var found: u64 = NONE
    var pr: u64 = get(p, f, 4)
    while (pr != NIL) {
        if (same_text(p, get(p, pr, 2), name)) {
            found = get(p, pr, 3)
        }
        pr = get(p, pr, 7)
    }
    pk_decl(p, get(p, f, 5), name, 1, &found)
    return found
}

// _without_copies : once (déclaré une fois, adresse jamais prise), jamais écrit ensuite
fn pf_once(p: ptr<P>, f: u64, name: u64) -> bool {
    var body: u64 = get(p, f, 5)
    return pf_decl_count(p, f, body, name) == 1 && !pf_addressed(p, body, 1, name)
}

// fields._copied_instructions : des instructions écrites recopiées (un nom f.1.x), sans goto ni
// saut en arrière
fn pf_copied(p: ptr<P>, e: u64, placed: ptr<u64>, np: ptr<u64>, found: ptr<u64>) -> bool {
    var k: u64 = e
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_GOTO) {
            return 0
        }
        if (kd == N_LABEL && np[0] < 64) {
            placed[np[0]] = get(p, k, 2)
            np[0] += 1
        }
        if (kd == N_INSTR) {
            var mn: slice<u8> = text_of(p, get(p, k, 2))
            var o0: u64 = get(p, k, 4)
            if (mn.len > 0 && mn[0] == 'j') {
                if (!word_is(mn, "jmp") || o0 == NIL || !is_kind(p, o0, N_NAME)) {
                    return 0
                }
                for (var j: u64 = 0; j < np[0]; j += 1) {
                    if (same_text(p, placed[j], get(p, o0, 2))) {
                        return 0
                    }
                }
            } else {
                var o: u64 = o0
                while (o != NIL) {
                    if (is_kind(p, o, N_NAME) && pf_tagged(p, get(p, o, 2))) {
                        found[0] = 1
                    }
                    o = get(p, o, 7)
                }
            }
        }
        if (kd == N_IF || kd == N_LOOP) {
            if (!pf_copied(p, get(p, k, 5), placed, np, found) || !pf_copied(p, get(p, k, 6), placed, np, found)) {
                return 0
            }
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (!pf_copied(p, get(p, am, 5), placed, np, found)) {
                    return 0
                }
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
    return 1
}

// re.search(r"\.\d+\.", n)
fn pf_tagged(p: ptr<P>, name: u64) -> bool {
    var t: slice<u8> = text_of(p, name)
    for (var j: u64 = 0; j < t.len; j += 1) {
        if (t[j] == '.') {
            var e: u64 = j + 1
            while (e < t.len && t[e] >= '0' && t[e] <= '9') {
                e += 1
            }
            if (e > j + 1 && e < t.len && t[e] == '.') {
                return 1
            }
        }
    }
    return 0
}

// fields._without_copies, un bloc (owner.fd) : var y: T = x, y jamais réécrit ni lu une fois x changé :
// x à sa place. Les listes restent chaînées : les comptes lisent toute la fonction (current)
fn pf_without(p: ptr<P>, f: u64, owner: u64, fd: u64) {
    var prev: u64 = NONE
    var k: u64 = get(p, owner, fd)
    while (k != NIL) {
        var rest: u64 = get(p, k, 7)
        var kd: u64 = get(p, k, 0)
        var dropped: u64 = 0
        if (kd == N_VARDECL && get(p, k, 4) != NIL && is_kind(p, get(p, k, 4), N_NAME) && !pf_pinned(p, k)) {
            var y: u64 = get(p, k, 2)
            var x: u64 = get(p, get(p, k, 4), 2)
            if (pf_once(p, f, x) && pf_once(p, f, y) && !pf_written_any(p, get(p, f, 5), 1, y, 1)) {
                var xk: u64 = pf_kind(p, f, x)
                if (xk != NONE && same_text(p, xk, get(p, k, 3)) && pf_count(p, rest, 1, y) == pf_count(p, get(p, f, 5), 1, y)) {
                    if (pf_changed(p, rest, x, y, 0) != 2) {
                        pf_subst(p, get(p, f, 5), 1, y, x)
                        dropped = 1
                    }
                }
            }
        } else if (kd == N_IF || kd == N_LOOP) {
            pf_without(p, f, k, 5)
            pf_without(p, f, k, 6)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                pf_without(p, f, am, 5)
                am = get(p, am, 7)
            }
        }
        if (dropped == 1) {
            if (prev == NONE) {
                set(p, owner, fd, rest)
            } else {
                set(p, prev, 7, rest)
            }
        } else {
            prev = k
        }
        k = rest
    }
}

struct PF {
    out: [u64; 256]         // le bloc récrit jusqu'ici (fields._merged.block : out)
    n: u64
}

// fields._merged, un bloc (owner.fd) : t = f.1.k (ou var x = t), t lu nulle part ailleurs : x à la
// place de t ; c = a == b lu par le seul if suivant : if (a == b). owner.fd -> out -> k -> la suite :
// toujours chaînés (les comptes de total lisent la fonction telle qu'elle est)
fn pf_merged(p: ptr<P>, f: u64, owner: u64, fd: u64) {
    var pf: PF
    pf.n = 0
    var k: u64 = get(p, owner, fd)
    while (k != NIL) {
        var nk: u64 = get(p, k, 7)
        var kd: u64 = get(p, k, 0)
        var done: u64 = 0
        if (kd == N_IF && pf_always(p, get(p, k, 4))) {   // while (1 == 1) : son corps seul
            pf_merged(p, f, k, 5)
            var tb: u64 = get(p, k, 5)
            while (tb != NIL) {
                var nt: u64 = get(p, tb, 7)
                pf_push(&pf, tb)
                tb = nt
            }
            done = 1
        } else if (kd == N_IF || kd == N_LOOP) {
            pf_merged(p, f, k, 5)
            pf_merged(p, f, k, 6)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                pf_merged(p, f, am, 5)
                am = get(p, am, 7)
            }
        } else if (pf_copy_of(p, k) != NONE) {
            var x: u64 = pf_copy_target(p, k)
            var t: u64 = pf_copy_of(p, k)
            var at: u64 = pf_result_of(p, f, &pf, t, x)
            if (at != NONE) {
                pf_renamed(p, &pf, at, t, x, k)
                done = 1
            }
        }
        if (done == 0) {
            if (kd == N_IF && pf.n > 0) {
                var cond: u64 = pf_compared(p, f, pf_last(&pf), k)
                if (cond != NONE) {
                    set(p, k, 4, cond)
                    pf.n -= 1
                }
            }
            pf_push(&pf, k)
        }
        pf_relink(p, &pf, owner, fd, nk)
        k = nk
    }
}

fn pf_last(pf: ptr<PF>) -> u64 {
    return pf[0].out[pf[0].n - 1]
}

// owner.fd -> out[0] -> ... -> out[n - 1] -> tail
fn pf_relink(p: ptr<P>, pf: ptr<PF>, owner: u64, fd: u64, tail: u64) {
    var head: u64 = tail
    var j: u64 = pf[0].n
    while (j > 0) {
        j -= 1
        set(p, pf[0].out[j], 7, head)
        head = pf[0].out[j]
    }
    set(p, owner, fd, head)
}



fn pf_push(pf: ptr<PF>, k: u64) {
    if (pf[0].n >= 256) {
        unsupported("fields.promote : un bloc de plus de 256 instructions")
    }
    pf[0].out[pf[0].n] = k
    pf[0].n += 1
}

// If(cond=Cond(Imm a, "==", Imm b)), a == b
fn pf_always(p: ptr<P>, c: u64) -> bool {
    if (!is_kind(p, c, N_COND) || !op_is(p, c, "==")) {
        return 0
    }
    var l: u64 = get(p, c, 4)
    var r: u64 = get(p, c, 5)
    if (!is_kind(p, l, N_IMM) || !is_kind(p, r, N_IMM)) {
        return 0
    }
    return get(p, l, 2) == get(p, r, 2) && get(p, l, 3) == get(p, r, 3)
}

// x = t (une affectation simple) ou var x = t : t, NONE sinon
fn pf_copy_of(p: ptr<P>, k: u64) -> u64 {
    var kd: u64 = get(p, k, 0)
    if (kd == N_ASSIGN && pk_no_op(p, k) && is_kind(p, get(p, k, 4), N_NAME) && is_kind(p, get(p, k, 5), N_NAME)) {
        return get(p, get(p, k, 5), 2)
    }
    if (kd == N_VARDECL && get(p, k, 4) != NIL && is_kind(p, get(p, k, 4), N_NAME) && !pf_pinned(p, k)) {
        return get(p, get(p, k, 4), 2)
    }
    return NONE
}

fn pf_copy_target(p: ptr<P>, k: u64) -> u64 {
    if (get(p, k, 0) == N_ASSIGN) {
        return get(p, get(p, k, 4), 2)
    }
    return get(p, k, 2)
}

// fixed : l'adresse prise, ou déclaré deux fois (paramètres compris)
fn pf_fixed(p: ptr<P>, f: u64, name: u64) -> bool {
    var body: u64 = get(p, f, 5)
    return pf_addressed(p, body, 1, name) || pf_decl_count(p, f, body, name) > 1
}

// les mentions de name dans out[at..]
fn pf_window_count(p: ptr<P>, pf: ptr<PF>, at: u64, name: u64) -> u64 {
    var n: u64 = 0
    for (var j: u64 = at; j < pf[0].n; j += 1) {
        n += pf_count(p, pf[0].out[j], 0, name)
    }
    return n
}

// result_of : où t est déclaré dans out, si toutes ses autres mentions sont après et x n'y est pas
fn pf_result_of(p: ptr<P>, f: u64, pf: ptr<PF>, t: u64, x: u64) -> u64 {
    var at: u64 = NONE
    for (var j: u64 = 0; j < pf[0].n; j += 1) {
        var o: u64 = pf[0].out[j]
        if (at == NONE && get(p, o, 0) == N_VARDECL && same_text(p, get(p, o, 2), t)) {
            at = j
        }
    }
    if (at == NONE || pf_fixed(p, f, t) || pf_fixed(p, f, x)) {
        return NONE
    }
    var tk: u64 = pf_kind(p, f, t)
    var xk: u64 = pf_kind(p, f, x)
    if (tk == NONE || xk == NONE) {
        if (tk != xk) {
            return NONE
        }
    } else if (!same_text(p, tk, xk)) {
        return NONE
    }
    var total: u64 = pf_count(p, get(p, f, 5), 1, t)
    if (pf_window_count(p, pf, at, t) + 1 != total || pf_window_count(p, pf, at, x) != 0) {
        return NONE
    }
    for (var j: u64 = at; j < pf[0].n; j += 1) {
        var o: u64 = pf[0].out[j]
        if (get(p, o, 0) == N_VARDECL && same_text(p, get(p, o, 2), x) && get(p, o, 4) != NIL) {
            return NONE
        }
        if (pf_jumps(p, o, 0)) {
            return NONE
        }
    }
    return at
}

// une étiquette ou un saut écrit (walk : dans les corps aussi)
fn pf_jumps(p: ptr<P>, e: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_LABEL) {
            return 1
        }
        if (kd == N_INSTR) {
            var mn: slice<u8> = text_of(p, get(p, k, 2))
            if (mn.len > 0 && mn[0] == 'j') {
                return 1
            }
        }
        if (kd == N_IF || kd == N_LOOP) {
            if (pf_jumps(p, get(p, k, 5), 1) || pf_jumps(p, get(p, k, 6), 1)) {
                return 1
            }
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (pf_jumps(p, get(p, am, 5), 1)) {
                    return 1
                }
                am = get(p, am, 7)
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// renamed : x à la place de t dans out[at..] ; une déclaration de x entre les deux monte à celle de t
fn pf_renamed(p: ptr<P>, pf: ptr<PF>, at: u64, t: u64, x: u64, copy: u64) {
    var first: u64 = pf[0].out[at]
    var here: u64 = 0
    var keep: [u64; 256]
    var nk: u64 = 0
    for (var j: u64 = at + 1; j < pf[0].n; j += 1) {
        var o: u64 = pf[0].out[j]
        if (get(p, o, 0) == N_VARDECL && same_text(p, get(p, o, 2), x)) {
            here = 1
        } else {
            pf_subst(p, o, 0, t, x)
            keep[nk] = o
            nk += 1
        }
    }
    pf[0].n = at
    if (here == 1 || get(p, copy, 0) == N_VARDECL) {
        set(p, first, 2, x)
        pf_push(pf, first)
    } else if (get(p, first, 4) != NIL) {
        var target: u64 = node(p, N_NAME, get(p, first, 1), x, 0, 0, 0, 0)
        pf_push(pf, node(p, N_ASSIGN, get(p, first, 1), word_ref(p, ""), 0, target, get(p, first, 4), 0))
    }
    for (var j: u64 = 0; j < nk; j += 1) {
        pf_push(pf, keep[j])
    }
}

// compared : c = a == b (ou var c: bool = ...) lu par if (c != 0) seul : if (a == b), pour des entiers
// non signés
fn pf_compared(p: ptr<P>, f: u64, before: u64, st: u64) -> u64 {
    var uses: u64 = 1
    var c: u64 = NONE
    var value: u64 = NIL
    if (get(p, before, 0) == N_ASSIGN && pk_no_op(p, before) && is_kind(p, get(p, before, 4), N_NAME)) {
        c = get(p, get(p, before, 4), 2)
        value = get(p, before, 5)
        uses = 2
    } else if (get(p, before, 0) == N_VARDECL && !pf_pinned(p, before)) {
        c = get(p, before, 2)
        value = get(p, before, 4)
    }
    if (c == NONE || value == NIL || !is_kind(p, value, N_BINOP) || !is_cmp(p, value)) {
        return NONE
    }
    var a: u64 = get(p, value, 4)
    var b: u64 = get(p, value, 5)
    if (!is_kind(p, a, N_NAME) || !(is_kind(p, b, N_NAME) || is_kind(p, b, N_IMM))) {
        return NONE
    }
    var cd: u64 = get(p, st, 4)
    if (!is_kind(p, cd, N_COND) || !op_is(p, cd, "!=") || !is_kind(p, get(p, cd, 4), N_NAME)) {
        return NONE
    }
    var zero: u64 = get(p, cd, 5)
    if (!is_kind(p, zero, N_IMM) || get(p, zero, 2) != 0 || !same_text(p, get(p, get(p, cd, 4), 2), c)) {
        return NONE
    }
    if (pf_count(p, get(p, f, 5), 1, c) != uses) {
        return NONE
    }
    var ak: u64 = pf_kind(p, f, get(p, a, 2))
    if (pf_fixed(p, f, c) || ak == NONE) {
        return NONE
    }
    var at: slice<u8> = text_of(p, ak)
    if (!(word_is(at, "u64") || word_is(at, "u32") || word_is(at, "u16") || word_is(at, "u8"))) {
        return NONE
    }
    return node(p, N_COND, get(p, st, 1), get(p, value, 2), 0, a, b, 0)
}

// _declared_in : sans les déclarations sans valeur de ce que plus rien ne lit
fn pf_declared_in(p: ptr<P>, f: u64, owner: u64, fd: u64) {
    var prev: u64 = NONE
    var k: u64 = get(p, owner, fd)
    while (k != NIL) {
        var nk: u64 = get(p, k, 7)
        var kd: u64 = get(p, k, 0)
        var drop: u64 = 0
        if (kd == N_VARDECL && get(p, k, 4) == NIL && !pf_pinned(p, k)) {
            if (pf_count(p, get(p, f, 5), 1, get(p, k, 2)) == 0) {
                drop = 1
            }
        } else if (kd == N_IF || kd == N_LOOP) {
            pf_declared_in(p, f, k, 5)
            pf_declared_in(p, f, k, 6)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                pf_declared_in(p, f, am, 5)
                am = get(p, am, 7)
            }
        }
        if (drop == 1) {
            if (prev == NONE) {
                set(p, owner, fd, nk)
            } else {
                set(p, prev, 7, nk)
            }
        } else {
            prev = k
        }
        k = nk
    }
}

// fields.promote : _merged(_without_copies(f)) quand des instructions écrites ont été recopiées
fn promote_copies(p: ptr<P>, f: u64) {
    var placed: [u64; 64]
    var np: u64 = 0
    var found: u64 = 0
    if (!pf_copied(p, get(p, f, 5), &placed[0], &np, &found) || found == 0) {
        return
    }
    pf_without(p, f, f, 5)
    pf_merged(p, f, f, 5)
    pf_declared_in(p, f, f, 5)
}

// views.fold, après inline.py (sema.front, puis l'abaissement)
fn prepare_views(p: ptr<P>, m: ptr<M>, j: u64) {
    if (m[0].x[0].sraw[j] == 1) {
        return
    }
    var f: u64 = m[0].fnode[j]
    promote_copies(p, f)                       // fields.promote : après inline.py, avant views.fold
    var body: u64 = get(p, f, 5)
    var als: u64 = NIL                          // aarch64, views.aliases : d -> root, sans déclaration
    body = fold_views(p, f, body, m[0].a64)    // views.fold
    vw_scan(p, f, body, body, 1, m[0].a64, &als)  // ce que fold n'a pas décidé : refusé
    m[0].x[0].alias[j] = als
    if (als != NIL) {
        body = vw_undeclared(p, body, als)
    }
    set(p, f, 5, body)                         // la fonction telle que l'IR la voit (returned_names, same_value)
}

// --- inline.py : @inline f, inline f(x) : chaque appel remplacé par une copie du corps -------------
//
// Après le hoisting (les appels sont des instructions à eux : var t = f(a), x = f(a), f(a), return f(a)),
// avant views.fold : les paramètres deviennent des variables (f.1.x), les variables du corps renommées,
// chaque return e devient y = e (le reste du corps dans l'autre branche). Seule la forme typée ;
// refusés : un return qui demanderait un saut à f.1.end (dans une boucle, un match), les fonctions en
// registres (un registre nommé, une variable fixée, ret), return tail, les modes @overflow / @opt dans
// le corps, plusieurs résultats, des étiquettes ou un goto, une récursion. Des instructions écrites sur
// des variables typées : acceptées (fields.promote ôte ensuite les copies, prepare_views).

struct IS {
    done: [u64; 256]        // le corps de la fonction, ses propres appels copiés (NONE : pas encore)
    active: [u64; 256]      // 1 : en cours (un cycle : récursion)
    copies: [u64; 256]      // les copies faites dans chaque appelant (f.1, f.r.2, ...)
}

struct IR {
    names: [u64; 128]       // les noms renommés dans une copie
    n: u64
    tag: u64                // f.3
}

fn il_roles(kd: u64) -> u64 {
    if (kd == N_LOOP) {
        return (1 << 4) | (1 << 13) | (1 << 14)   // le latch aussi
    }
    return child_roles(kd)
}

fn il_flags(p: ptr<P>, f: u64) -> u64 {
    var a: u64 = get(p, f, 6)
    if (a == NIL) {
        return 0
    }
    return get(p, a, 5)
}

// l'indice de la fonction nommée r (avec un corps), ou NONE
fn il_index(p: ptr<P>, m: ptr<M>, r: u64) -> u64 {
    for (var j: u64 = 0; j < m[0].n; j += 1) {
        if (same_text(p, get(p, m[0].fnode[j], 2), r)) {
            return j
        }
    }
    return NONE
}

fn il_mode(p: ptr<P>, call: u64) -> u64 {     // 0 rien, 1 inline, 2 noinline, 3 tail
    var md: u64 = get(p, call, 3)
    if (md == 0 || md == NONE) {
        return 0
    }
    var ms: slice<u8> = text_of(p, md)
    if (word_is(ms, "inline")) {
        return 1
    }
    if (word_is(ms, "noinline")) {
        return 2
    }
    return 3
}

fn il_has(p: ptr<P>, e: u64, chain: u64, kind: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == kind) {
            return 1
        }
        if (kind == N_ATOMIC + 1000 && kd == N_ATOMIC) {
            var an: slice<u8> = text_of(p, get(p, k, 2))
            if (word_is(an, "stack_alloc")) {
                return 1
            }
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0 && il_has(p, get(p, k, fd), 0, kind)) {
                return 1
            }
            if (((rr >> (fd + 8)) & 1) != 0 && il_has(p, get(p, k, fd), 1, kind)) {
                return 1
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// _wanted : la fonction à copier à cet appel, ou NONE
fn il_wanted(p: ptr<P>, m: ptr<M>, call: u64) -> u64 {
    var j: u64 = il_index(p, m, get(p, call, 2))
    var md: u64 = il_mode(p, call)
    if (j == NONE) {
        if (md == 1) {
            unsupported("inline d'une fonction externe (une erreur pour inline.py)")
        }
        return NONE
    }
    var f: u64 = m[0].fnode[j]
    if (md == 1 || ((il_flags(p, f) & F_INLINE) != 0 && md != 2)) {
        if (il_has(p, get(p, f, 5), 1, N_ATOMIC + 1000)) {
            unsupported("inline d'une fonction à tableaux sur la pile (une erreur pour inline.py)")
        }
        return j
    }
    return NONE
}

// f.r.3, f.4 : un nom neuf dans l'appelant c
fn il_fresh(p: ptr<P>, st: ptr<IS>, c: u64, base: u64, r: u64) -> u64 {
    st[0].copies[c] += 1
    var mk: u64 = mark(p)
    put_ref(p, base)
    if (r == 1) {
        put_str(p, ".r")
    }
    put_byte(p, '.')
    put_number(p, st[0].copies[c])
    return since(p, mk)
}

// une copie neuve de e (et de la suite de sa liste si chain)
fn il_copy(p: ptr<P>, e: u64, chain: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            unsupported("@inline : un corps avec une instruction pas encore copiée")
        }
        var n: u64 = node(p, kd, get(p, k, 1), get(p, k, 2), get(p, k, 3), get(p, k, 4), get(p, k, 5), get(p, k, 6))
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                set(p, n, fd, il_copy(p, get(p, k, fd), 0))
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                set(p, n, fd, il_copy(p, get(p, k, fd), 1))
            }
        }
        out = append(p, out, n)
        if (chain == 0) {
            return out
        }
        k = get(p, k, 7)
    }
    return out
}

fn il_renamed(p: ptr<P>, rn: ptr<IR>, r: u64) -> u64 {
    for (var i: u64 = 0; i < rn[0].n; i += 1) {
        if (same_text(p, rn[0].names[i], r)) {
            var mk: u64 = mark(p)
            put_ref(p, rn[0].tag)
            put_byte(p, '.')
            put_ref(p, r)
            return since(p, mk)
        }
    }
    return r
}

fn il_add(p: ptr<P>, rn: ptr<IR>, r: u64) {
    for (var i: u64 = 0; i < rn[0].n; i += 1) {
        if (same_text(p, rn[0].names[i], r)) {
            return
        }
    }
    if (rn[0].n == 128) {
        unsupported("@inline : plus de 128 noms dans un corps copié")
    }
    rn[0].names[rn[0].n] = r
    rn[0].n += 1
}

// _declared : les variables et étiquettes que le corps déclare
fn il_declared(p: ptr<P>, rn: ptr<IR>, e: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL || kd == N_LABEL) {
            il_add(p, rn, get(p, k, 2))
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                il_declared(p, rn, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                il_declared(p, rn, get(p, k, fd), 1)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// _renamed, en place sur une copie
fn il_rename(p: ptr<P>, rn: ptr<IR>, e: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_NAME || kd == N_VARDECL || kd == N_LABEL || kd == N_INDEX || kd == N_RANGE || kd == N_FNCALL) {
            set(p, k, 2, il_renamed(p, rn, get(p, k, 2)))
        } else if (kd == N_MTERM && get(p, k, 2) != NONE) {
            set(p, k, 2, il_renamed(p, rn, get(p, k, 2)))
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                il_rename(p, rn, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                il_rename(p, rn, get(p, k, fd), 1)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// inline._typed_copy : des paramètres en registres, une variable fixée (_refuse_common), un registre
// nommé hors des déclarations, un ret ; une instruction écrite seule est recopiée, renommée
fn il_raw_refused(p: ptr<P>, f: u64, e: u64, chain: u64) -> bool {
    var prm: u64 = get(p, f, 4)
    while (prm != NIL && chain == 1 && e == get(p, f, 5)) {
        var pk: slice<u8> = text_of(p, get(p, prm, 3))
        if (x86_reg(pk) != NONE) {
            return 1
        }
        prm = get(p, prm, 7)
    }
    if (pinned_decl(p, get(p, f, 5))) {
        return 1
    }
    return il_raw_walk(p, e, chain)
}

fn il_raw_walk(p: ptr<P>, e: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_INSTR) {
            var mn: slice<u8> = text_of(p, get(p, k, 2))
            if (word_is(mn, "ret")) {
                return 1
            }
        }
        if (kd == N_NAME || (kd == N_MTERM && get(p, k, 2) != NONE)) {
            var t: slice<u8> = text_of(p, get(p, k, 2))
            if (x86_reg(t) != NONE || a64_reg_name(t)) {
                return 1                       // un nom de registre (_REGISTERS, des deux cibles)
            }
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (il_raw_walk(p, get(p, k, fd), 0)) {
                    return 1
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (il_raw_walk(p, get(p, k, fd), 1)) {
                    return 1
                }
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// un nom de registre aarch64 (x0, w3, v1, q2, d5, s7, h0, b4, sp, xzr, wzr, lr, fp) : refusé par prudence
fn a64_reg_name(t: slice<u8>) -> bool {
    if (word_is(t, "sp") || word_is(t, "xzr") || word_is(t, "wzr") || word_is(t, "lr") || word_is(t, "fp") || word_is(t, "wsp")) {
        return 1
    }
    if (t.len < 2 || t.len > 3) {
        return 0
    }
    var c0: u8 = t[0]
    if (c0 != 'x' && c0 != 'w' && c0 != 'v' && c0 != 'q' && c0 != 'd' && c0 != 's' && c0 != 'h' && c0 != 'b') {
        return 0
    }
    for (var j: u64 = 1; j < t.len; j += 1) {
        if (t[j] < '0' || t[j] > '9') {
            return 0
        }
    }
    return 1
}

// _one_return : un seul return, la dernière instruction, avec une valeur qui n'est pas un appel tail
fn il_one_return(p: ptr<P>, body: u64) -> bool {
    var count: u64 = il_count(p, body, 1, N_RETURN)
    var last: u64 = last_of(p, body)
    if (count != 1 || last == NIL || get(p, last, 0) != N_RETURN || get(p, last, 4) == NIL) {
        return 0
    }
    var v: u64 = get(p, last, 4)
    return !(get(p, v, 0) == N_FNCALL && il_mode(p, v) == 3)
}

fn il_count(p: ptr<P>, e: u64, chain: u64, kind: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == kind) {
            n += 1
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                n += il_count(p, get(p, k, fd), 0, kind)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                n += il_count(p, get(p, k, fd), 1, kind)
            }
        }
        if (chain == 0) {
            return n
        }
        k = get(p, k, 7)
    }
    return n
}

fn il_always(p: ptr<P>, stmts: u64) -> bool {
    var last: u64 = last_of(p, stmts)
    if (last == NIL) {
        return 0
    }
    if (get(p, last, 0) == N_RETURN) {
        return 1
    }
    return get(p, last, 0) == N_IF && il_always(p, get(p, last, 5)) && il_always(p, get(p, last, 6))
}

// la liste qui suit k (sans la toucher) : une copie de ses liens, les nœuds partagés (comme Python)
fn il_rest(p: ptr<P>, k: u64) -> u64 {
    var out: u64 = NIL
    var r: u64 = get(p, k, 7)
    while (r != NIL) {
        out = append(p, out, copy_node(p, r))
        r = get(p, r, 7)
    }
    return out
}

// la liste a puis la liste b, en nœuds neufs (les fils partagés)
fn il_join(p: ptr<P>, a: u64, b: u64) -> u64 {
    var out: u64 = NIL
    var r: u64 = a
    while (r != NIL) {
        out = append(p, out, copy_node(p, r))
        r = get(p, r, 7)
    }
    r = b
    while (r != NIL) {
        out = append(p, out, copy_node(p, r))
        r = get(p, r, 7)
    }
    return out
}

// _received : return e devenu sink = e ; sink NIL : le résultat ignoré (un appel rendu s'exécute)
fn il_received(p: ptr<P>, st: u64, sink: u64) -> u64 {
    var v: u64 = get(p, st, 4)
    if (v != NIL && get(p, v, 0) == N_FNCALL && il_mode(p, v) == 3) {
        v = copy_node(p, v)                    // recopié, un appel comme un autre : plus marqué tail
        set(p, v, 3, 0)
    }
    if (sink == NIL) {
        if (v != NIL && get(p, v, 0) == N_FNCALL) {
            return node(p, N_CALLSTMT, get(p, st, 1), 0, 0, v, 0, 0)
        }
        return NIL
    }
    if (v == NIL) {
        return NIL
    }
    if (get(p, sink, 0) == N_VALUES && get(p, v, 0) == N_VALUES) {
        var pairs: u64 = NIL                   // return (q, r) : une affectation chacune, dans l'ordre
        var t: u64 = get(p, sink, 4)
        var x: u64 = get(p, v, 4)
        while (t != NIL && x != NIL) {
            var tc: u64 = copy_node(p, t)
            var xc: u64 = copy_node(p, x)
            set(p, tc, 7, NIL)
            set(p, xc, 7, NIL)
            pairs = append(p, pairs, node(p, N_ASSIGN, get(p, st, 1), word_ref(p, ""), 0, tc, xc, 0))
            t = get(p, t, 7)
            x = get(p, x, 7)
        }
        if (t != NIL || x != NIL) {
            unsupported("@inline : return (a, b) d'un autre nombre de valeurs (une erreur pour inline.py)")
        }
        return pairs
    }
    return node(p, N_ASSIGN, get(p, st, 1), word_ref(p, ""), 0, sink, v, 0)
}

// _tail : chaque return e devenu sink = e, ce qui suit une branche qui sort dans celle qui ne sort pas ;
// 0 si un return est dans une boucle ou un match, ou si le reste déclarerait deux fois (_NeedJump)
fn il_tail(p: ptr<P>, stmts: u64, sink: u64, out: ptr<u64>) -> bool {
    var res: u64 = NIL
    var k: u64 = stmts
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_RETURN) {
            var got: u64 = il_received(p, k, sink)
            if (got != NIL) {
                res = append(p, res, got)
            }
            out[0] = res
            return 1
        }
        if (kd == N_IF && il_count(p, k, 0, N_RETURN) > 0) {
            var rest: u64 = il_rest(p, k)
            var a: u64 = NIL
            var b: u64 = NIL
            if (il_always(p, get(p, k, 5))) {
                a = get(p, k, 5)
                b = il_join(p, get(p, k, 6), rest)
            } else if (il_always(p, get(p, k, 6))) {
                a = il_join(p, get(p, k, 5), rest)
                b = get(p, k, 6)
            } else {
                var dn: IR
                dn.n = 0
                il_declared(p, &dn, rest, 1)
                if (dn.n > 0) {
                    return 0
                }
                a = il_join(p, get(p, k, 5), rest)
                b = il_join(p, get(p, k, 6), il_rest(p, k))
            }
            var ta: u64 = NIL
            var tb: u64 = NIL
            if (!il_tail(p, a, sink, &ta) || !il_tail(p, b, sink, &tb)) {
                return 0
            }
            var nif: u64 = copy_node(p, k)
            set(p, nif, 5, ta)
            set(p, nif, 6, tb)
            res = append(p, res, nif)
            out[0] = res
            return 1
        }
        if (il_count(p, k, 0, N_RETURN) > 0) {
            return 0
        }
        res = append(p, res, copy_node(p, k))
        k = get(p, k, 7)
    }
    out[0] = res
    return 1
}

// _acts : return g(x) + 1, plus qu'une valeur (un appel seul n'en est pas)
fn il_acts(p: ptr<P>, body: u64, chain: u64) -> bool {
    var k: u64 = body
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_RETURN) {
            var v: u64 = get(p, k, 4)
            if (v != NIL && get(p, v, 0) != N_FNCALL && il_has(p, v, 0, N_FNCALL)) {
                return 1
            }
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> (fd + 8)) & 1) != 0 && il_acts(p, get(p, k, fd), 1)) {
                return 1
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

fn il_int_kind(p: ptr<P>, k: u64) -> bool {
    return int_bits(p, k) != 0
}

// fold_constant (les k donnés écrits, u16(k) un nombre) : de 0 à 2^63, + - * / % << >> & | ; NONE sinon
fn il_fold(p: ptr<P>, e: u64, given: ptr<u64>, vals: ptr<u64>, ng: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_IMM) {
        if (get(p, e, 3) != 0) {
            return NONE
        }
        return get(p, e, 2)
    }
    if (kd == N_NAME) {
        for (var i: u64 = 0; i < ng; i += 1) {
            if (same_text(p, given[i], get(p, e, 2))) {
                return vals[i]
            }
        }
        return NONE
    }
    if (kd == N_CONVERT) {                     // u16(k), k donné : le nombre (la conversion d'un calcul reste)
        var inner: u64 = get(p, e, 4)
        var ik: u64 = get(p, inner, 0)
        if (!il_int_kind(p, get(p, e, 2)) || (ik != N_IMM && ik != N_NAME)) {
            return NONE
        }
        return il_fold(p, inner, given, vals, ng)
    }
    if (kd != N_BINOP) {
        return NONE
    }
    var a: u64 = il_fold(p, get(p, e, 4), given, vals, ng)
    var b: u64 = il_fold(p, get(p, e, 5), given, vals, ng)
    var op: slice<u8> = text_of(p, get(p, e, 2))
    var top: u64 = 1 << 63
    if (word_is(op, "*") && b == 1) {           // fold_constant : n * 1, x << 0... : x lui-même
        return a
    }
    if ((word_is(op, "<<") || word_is(op, ">>") || word_is(op, "-") || word_is(op, "+")) && b == 0) {
        return a
    }
    if (a == NONE || b == NONE || a >= top || b >= top) {
        return NONE
    }
    var r: u64 = NONE
    if (word_is(op, "+")) {
        r = a + b
    } else if (word_is(op, "-")) {
        if (b <= a) {
            r = a - b
        }
    } else if (word_is(op, "*")) {
        if (a == 0 || b <= (top - 1) / a) {
            r = a * b
        }
    } else if (word_is(op, "/")) {
        if (b != 0) {
            r = a / b
        }
    } else if (word_is(op, "%")) {
        if (b != 0) {
            r = a % b
        }
    } else if (word_is(op, "<<")) {
        if (b < 64 && (a == 0 || (b < 63 && a < (top >> b)))) {
            r = a << b
        }
    } else if (word_is(op, ">>")) {
        r = 0
        if (b < 64) {
            r = a >> b
        }
    } else if (word_is(op, "&")) {
        r = a & b
    } else if (word_is(op, "|")) {
        r = a | b
    }
    if (r >= top) {
        return NONE
    }
    return r
}

fn il_counts_walk(p: ptr<P>, e: u64, chain: u64, given: ptr<u64>, vals: ptr<u64>, ng: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_BINOP) {
            var op: slice<u8> = text_of(p, get(p, k, 2))
            if ((word_is(op, "<<") || word_is(op, ">>")) && il_reads(p, get(p, k, 5), given, ng)) {
                var v: u64 = il_fold(p, get(p, k, 5), given, vals, ng)
                if (v != NONE && v < 64) {
                    set(p, k, 5, node(p, N_IMM, get(p, get(p, k, 5), 1), v, 0, 0, 0, 0))
                }
            }
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                il_counts_walk(p, get(p, k, fd), 0, given, vals, ng)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                il_counts_walk(p, get(p, k, fd), 1, given, vals, ng)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

fn il_reads(p: ptr<P>, e: u64, given: ptr<u64>, ng: u64) -> bool {
    for (var i: u64 = 0; i < ng; i += 1) {
        if (dreads(p, e, given[i], 0)) {
            return 1
        }
    }
    return 0
}

// un nom écrit dans le corps (affecté, écrit par une instruction, son adresse prise) : une variable
fn il_written(p: ptr<P>, e: u64, chain: u64, r: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_REF) {
            var t: u64 = get(p, k, 4)
            if (t != NIL && get(p, t, 0) == N_NAME && same_text(p, get(p, t, 2), r)) {
                return 1
            }
        }
        if (kd == N_ADDROF && same_text(p, get(p, k, 2), r)) {
            return 1
        }
        if (kd == N_ASSIGN) {
            var tg: u64 = get(p, k, 4)
            if (get(p, tg, 0) == N_VALUES) {
                tg = get(p, tg, 4)
                while (tg != NIL) {
                    if (get(p, tg, 0) == N_NAME && same_text(p, get(p, tg, 2), r)) {
                        return 1
                    }
                    tg = get(p, tg, 7)
                }
            } else if (get(p, tg, 0) == N_NAME && same_text(p, get(p, tg, 2), r)) {
                return 1
            }
        }
        if (kd == N_INSTR) {
            var o: u64 = get(p, k, 4)
            while (o != NIL) {
                if (get(p, o, 0) == N_NAME && same_text(p, get(p, o, 2), r)) {
                    return 1
                }
                o = get(p, o, 7)
            }
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0 && il_written(p, get(p, k, fd), 0, r)) {
                return 1
            }
            if (((rr >> (fd + 8)) & 1) != 0 && il_written(p, get(p, k, fd), 1, r)) {
                return 1
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

// _typed_copy : la copie de f à l'appel call (ligne line) ; sink : où va son résultat (NIL : ignoré) ;
// last : la copie est le dernier acte de l'appelant (ses return restent)
fn il_typed(p: ptr<P>, m: ptr<M>, st: ptr<IS>, c: u64, j: u64, call: u64, line: u64, sink: u64) -> u64 {
    var last: u64 = 0
    if (sink == NONE) {
        last = 1
        sink = NIL
    }
    var f: u64 = m[0].fnode[j]
    var np: u64 = 0
    var na: u64 = 0
    if (raw_fn(p, f, get(p, f, 5)) && il_raw_refused(p, f, get(p, f, 5), 1)) {
        unsupported("@inline : une fonction en registres, un registre nommé, une variable fixée ou un ret (une erreur pour inline.py)")
    }
    var pr: u64 = get(p, f, 4)
    while (pr != NIL) {
        np += 1
        pr = get(p, pr, 7)
    }
    var a: u64 = get(p, call, 4)
    while (a != NIL) {
        na += 1
        a = get(p, a, 7)
    }
    if (na != np) {
        unsupported("@inline : un appel avec trop ou trop peu d'arguments (une erreur pour sema)")
    }
    var body: u64 = il_own(p, m, st, j)
    if (il_has(p, body, 1, N_GOTO) || il_has(p, body, 1, N_LABEL)) {
        unsupported("@inline : un corps avec des étiquettes ou un goto (pas encore)")
    }
    if (il_has(p, body, 1, N_MODE) || il_has(p, body, 1, N_OPTMODE)) {
        unsupported("@inline : un mode @overflow ou @opt dans le corps copié (pas encore)")
    }
    var unread: u64 = NIL
    if (last == 0 && sink == NIL && get(p, f, 3) != NONE && il_acts(p, body, 1)) {
        unread = il_results(p, st, c, f, line, &sink)
    }
    // _constant_counts : rotl(u64, x, 7) : 7 écrit dans les comptes de décalage de la copie
    var given: [u64; 8]
    var vals: [u64; 8]
    var ng: u64 = 0
    pr = get(p, f, 4)
    a = get(p, call, 4)
    while (pr != NIL) {
        if (get(p, a, 0) == N_IMM && get(p, a, 3) == 0 && get(p, a, 2) < 64 && il_int_kind(p, get(p, pr, 3)) && ng < 8) {
            if (!il_written(p, body, 1, get(p, pr, 2))) {
                given[ng] = get(p, pr, 2)
                vals[ng] = get(p, a, 2)
                ng += 1
            }
        }
        pr = get(p, pr, 7)
        a = get(p, a, 7)
    }
    var copied: u64 = il_copy(p, body, 1)
    var changed: u64 = 0
    if (ng > 0) {
        var before: u64 = p[0].nodes.len
        il_counts_walk(p, copied, 1, &given[0], &vals[0], ng)
        if (p[0].nodes.len != before) {
            changed = 1
        }
    }
    var tag: u64 = il_fresh(p, st, c, get(p, f, 2), 0)
    var rn: IR
    rn.n = 0
    rn.tag = tag
    il_declared(p, &rn, copied, 1)
    pr = get(p, f, 4)
    while (pr != NIL) {
        il_add(p, &rn, get(p, pr, 2))
        pr = get(p, pr, 7)
    }
    var params: u64 = NIL
    pr = get(p, f, 4)
    a = get(p, call, 4)
    while (pr != NIL) {
        var gone: u64 = 0
        if (changed == 1) {
            for (var i: u64 = 0; i < ng; i += 1) {
                if (same_text(p, given[i], get(p, pr, 2)) && !dreads(p, copied, given[i], 1)) {
                    gone = 1
                }
            }
        }
        var nxt: u64 = get(p, a, 7)
        if (gone == 0) {
            set(p, a, 7, NIL)
            params = append(p, params, node(p, N_VARDECL, line, il_renamed(p, &rn, get(p, pr, 2)), get(p, pr, 3), a, 0, 0))
        }
        pr = get(p, pr, 7)
        a = nxt
    }
    il_rename(p, &rn, copied, 1)
    if (last == 1) {
        return il_join(p, params, copied)
    }
    var tl: u64 = NIL
    if (!il_tail(p, copied, sink, &tl)) {       // _jumps : un saut à f.1.end, pas encore
        unsupported("@inline : un return dans une boucle ou un match, ou avant des déclarations (jmp f.1.end : pas encore)")
    }
    return il_join(p, unread, il_join(p, params, tl))
}

// _jumps_on : f finit par des appels tail que sa copie, dernier acte de l'appelant c, peut faire aussi :
// le même résultat, aucun argument sur la pile (MOST_IN_REGISTERS : 6)
fn il_jumps_on(p: ptr<P>, m: ptr<M>, st: ptr<IS>, c: u64, j: u64) -> bool {
    var f: u64 = m[0].fnode[j]
    var cf: u64 = m[0].fnode[c]
    if (get(p, f, 3) == NONE || get(p, cf, 3) == NONE) {
        if (get(p, f, 3) != get(p, cf, 3)) {
            return 0
        }
    } else if (!same_text(p, get(p, f, 3), get(p, cf, 3))) {
        return 0
    }
    var tails: u64 = 0
    if (!il_tails_fit(p, il_own(p, m, st, j), 1, &tails)) {
        return 0
    }
    return tails > 0
}

// les return tail g(y) de e : comptés ; 0 si l'un a plus de 6 arguments
fn il_tails_fit(p: ptr<P>, e: u64, chain: u64, tails: ptr<u64>) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_RETURN) {
            var v: u64 = get(p, k, 4)
            if (v != NIL && get(p, v, 0) == N_FNCALL && il_mode(p, v) == 3) {
                tails[0] += 1
                if (count(p, get(p, v, 4)) > 6) {
                    return 0
                }
            }
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                if (!il_tails_fit(p, get(p, k, fd), 0, tails)) {
                    return 0
                }
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                if (!il_tails_fit(p, get(p, k, fd), 1, tails)) {
                    return 0
                }
            }
        }
        if (chain == 0) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 1
}

// _results : la variable f.r.3 qui reçoit le résultat ; sink la nomme
fn il_results(p: ptr<P>, st: ptr<IS>, c: u64, f: u64, line: u64, sink: ptr<u64>) -> u64 {
    var ret: u64 = get(p, f, 3)
    var rs: slice<u8> = text_of(p, ret)
    var base: u64 = il_fresh(p, st, c, get(p, f, 2), 1)
    if (rs.len > 0 && rs[0] == '(') {          // -> (u64, u64) : une variable par valeur, f.r.3.0, f.r.3.1
        var decls: u64 = NIL
        var names: u64 = NIL
        var nr: u64 = ret_count(p, ret)
        for (var q: u64 = 0; q < nr; q += 1) {
            var kq: u64 = ret_kind_at(p, ret, q)
            var mq: u64 = mark(p)
            put_ref(p, base)
            put_byte(p, '.')
            put_number(p, q)
            var nq: u64 = since(p, mq)
            decls = append(p, decls, node(p, N_VARDECL, line, nq, kq, NIL, 0, 0))
            names = append(p, names, node(p, N_NAME, 0, nq, 0, 0, 0, 0))
        }
        sink[0] = node(p, N_VALUES, 0, 0, 0, names, 0, 0)
        return decls
    }
    sink[0] = node(p, N_NAME, 0, base, 0, 0, 0, 0)
    return node(p, N_VARDECL, line, base, ret, NIL, 0, 0)
}

// _statement : st (une instruction de l'appelant c) avec ses appels copiés
fn il_statement(p: ptr<P>, m: ptr<M>, st: ptr<IS>, c: u64, k: u64) -> u64 {
    var kd: u64 = get(p, k, 0)
    var line: u64 = get(p, k, 1)
    if (kd == N_INSTR) {                       // call f, f @inline : la forme en registres
        var mn: slice<u8> = text_of(p, get(p, k, 2))
        var o0: u64 = get(p, k, 4)
        if (word_is(mn, "call") && o0 != NIL && get(p, o0, 0) == N_NAME) {
            var rj: u64 = il_index(p, m, get(p, o0, 2))
            if (rj != NONE && (il_mode(p, k) == 1 || ((il_flags(p, m[0].fnode[rj]) & F_INLINE) != 0 && il_mode(p, k) != 2))) {
                unsupported("@inline : call f d'une fonction en registres (pas encore)")
            }
        }
    }
    var call: u64 = call_of(p, k)
    var j: u64 = NONE
    if (call != NIL) {
        j = il_wanted(p, m, call)
    }
    if (j != NONE) {
        if (kd == N_VARDECL) {
            var decl: u64 = copy_node(p, k)
            set(p, decl, 4, NIL)
            var sink: u64 = node(p, N_NAME, 0, get(p, k, 2), 0, 0, 0, 0)
            return il_join(p, decl, il_typed(p, m, st, c, j, call, line, sink))
        }
        if (kd == N_ASSIGN) {
            var op: slice<u8> = text_of(p, get(p, k, 2))
            var t: u64 = get(p, k, 4)
            if (op.len == 0 && (get(p, t, 0) == N_NAME || get(p, t, 0) == N_VALUES)) {
                return il_typed(p, m, st, c, j, call, line, t)
            }
        }
        if (kd == N_CALLSTMT) {
            return il_typed(p, m, st, c, j, call, line, NIL)
        }
        if (kd == N_RETURN && il_mode(p, call) == 3 && il_jumps_on(p, m, st, c, j)) {
            return il_typed(p, m, st, c, j, call, line, NONE)   // ses return tail g(y) gardés tels quels
        }
        if (kd == N_RETURN) {
            var f: u64 = m[0].fnode[j]
            var cf: u64 = m[0].fnode[c]
            var same: bool = 0
            if (get(p, f, 3) == NONE && get(p, cf, 3) == NONE) {
                same = 1
            } else if (get(p, f, 3) != NONE && get(p, cf, 3) != NONE && same_text(p, get(p, f, 3), get(p, cf, 3))) {
                same = 1
            }
            if (same && il_one_return(p, il_own(p, m, st, j))) {
                return il_typed(p, m, st, c, j, call, line, NONE)
            }
        }
        // ailleurs (a[i] = f(x), return f(x)) : par une variable à lui
        var f2: u64 = m[0].fnode[j]
        if (get(p, f2, 3) == NONE) {
            unsupported("@inline : l'appel d'une fonction sans résultat sert de valeur (une erreur pour inline.py)")
        }
        var sink2: u64 = NIL
        var decls: u64 = il_results(p, st, c, f2, line, &sink2)
        var copy: u64 = il_typed(p, m, st, c, j, call, line, sink2)
        var rebuilt: u64 = copy_node(p, k)
        if (kd == N_ASSIGN) {
            set(p, rebuilt, 5, sink2)
        } else {
            set(p, rebuilt, 4, sink2)
        }
        return il_join(p, decls, il_join(p, copy, rebuilt))
    }
    if (kd == N_LOOP || kd == N_IF || kd == N_MATCH) {
        var n: u64 = copy_node(p, k)
        if (kd == N_MATCH) {
            var arms: u64 = NIL
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                var na: u64 = copy_node(p, am)
                set(p, na, 5, il_block(p, m, st, c, get(p, am, 5)))
                arms = append(p, arms, na)
                am = get(p, am, 7)
            }
            set(p, n, 5, arms)
        } else {
            set(p, n, 5, il_block(p, m, st, c, get(p, k, 5)))
            set(p, n, 6, il_block(p, m, st, c, get(p, k, 6)))
        }
        return n
    }
    if (il_inline_call_inside(p, m, k)) {
        unsupported("@inline : un appel copié dans une autre place de l'instruction (pas encore)")
    }
    return copy_node(p, k)
}

// un appel à copier ailleurs que là où _statement le prend (argument, condition)
fn il_inline_call_inside(p: ptr<P>, m: ptr<M>, k: u64) -> bool {
    var kd: u64 = get(p, k, 0)
    var rr: u64 = il_roles(kd)
    if (rr == NONE) {
        return 0
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0 && il_calls_wanted(p, m, get(p, k, fd))) {
            return 1
        }
    }
    return 0
}

fn il_calls_wanted(p: ptr<P>, m: ptr<M>, e: u64) -> bool {
    if (e == NIL || e == NONE) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_FNCALL) {
        var j: u64 = il_index(p, m, get(p, e, 2))
        if (j != NONE && (il_mode(p, e) == 1 || ((il_flags(p, m[0].fnode[j]) & F_INLINE) != 0 && il_mode(p, e) != 2))) {
            return 1
        }
    }
    var rr: u64 = il_roles(kd)
    if (rr == NONE) {
        return 0
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0 && il_calls_wanted(p, m, get(p, e, fd))) {
            return 1
        }
        if (((rr >> (fd + 8)) & 1) != 0) {
            var x: u64 = get(p, e, fd)
            while (x != NIL) {
                if (il_calls_wanted(p, m, x)) {
                    return 1
                }
                x = get(p, x, 7)
            }
        }
    }
    return 0
}

fn il_block(p: ptr<P>, m: ptr<M>, st: ptr<IS>, c: u64, head: u64) -> u64 {
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        out = il_join(p, out, il_statement(p, m, st, c, k))
        k = get(p, k, 7)
    }
    return out
}

// _own : le corps de la fonction j, ses propres appels copiés (une fois)
fn il_own(p: ptr<P>, m: ptr<M>, st: ptr<IS>, j: u64) -> u64 {
    if (st[0].done[j] != NONE) {
        return st[0].done[j]
    }
    if (st[0].active[j] == 1) {
        unsupported("@inline récursif (une erreur pour inline.py)")
    }
    st[0].active[j] = 1
    var body: u64 = il_block(p, m, st, j, get(p, m[0].fnode[j], 5))
    st[0].active[j] = 0
    st[0].done[j] = body
    return body
}

fn copies_all(p: ptr<P>, m: ptr<M>) {
    var asked: u64 = 0
    for (var j: u64 = 0; j < m[0].n; j += 1) {
        var f: u64 = m[0].fnode[j]
        if ((il_flags(p, f) & F_INLINE) != 0 || il_count_inline_calls(p, get(p, f, 5), 1) > 0) {
            asked = 1
        }
    }
    if (asked == 0) {
        return
    }
    var sts: IS
    for (var j: u64 = 0; j < 256; j += 1) {
        sts.done[j] = NONE
        sts.active[j] = 0
        sts.copies[j] = 0
    }
    for (var j: u64 = 0; j < m[0].n; j += 1) {
        var body: u64 = il_own(p, m, &sts, j)
        set(p, m[0].fnode[j], 5, body)
    }
}

fn il_count_inline_calls(p: ptr<P>, e: u64, chain: u64) -> u64 {
    var n: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if ((kd == N_FNCALL || kd == N_INSTR) && il_mode(p, k) == 1) {
            n += 1
        }
        var rr: u64 = il_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                n += il_count_inline_calls(p, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                n += il_count_inline_calls(p, get(p, k, fd), 1)
            }
        }
        if (chain == 0) {
            return n
        }
        k = get(p, k, 7)
    }
    return n
}

// un extern : ses paramètres et son résultat ; un appel écrit tous les caller-saved
fn prepare_extern(p: ptr<P>, m: ptr<M>, j: u64, f: u64) {
    m[0].fnode[j] = f
    m[0].x[0].alias[j] = NIL
    m[0].x[0].scalls[j] = NONE
    m[0].x[0].sown[j] = 0
    m[0].x[0].sloop[j] = 0
    m[0].x[0].sneed[j] = NONE
    m[0].fmod[j] = NONE
    m[0].state[j] = 2
    m[0].writes[j] = POOL_BITS
    var n: u64 = 0
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        n += 1
        prm = get(p, prm, 7)
    }
    m[0].nparams[j] = n
    m[0].has_ret[j] = 0
    if (get(p, f, 3) != NONE) {
        m[0].has_ret[j] = 1
    }
}

// un appel à un extern variadique (printf : al, le nombre de registres vecteurs) ou noreturn (abort)
fn extern_call_checked(p: ptr<P>, m: ptr<M>, g: u64) {
    if (g == NONE || g < m[0].n) {
        return
    }
    var f: u64 = m[0].fnode[g]
    if ((get(p, get(p, f, 6), 5) & F_VARIADIC) != 0) {
        unsupported("un appel d'un extern variadique")
    }
    if (get(p, f, 3) != NONE) {
        var rt: slice<u8> = text_of(p, get(p, f, 3))
        if (word_is(rt, "noreturn")) {
            unsupported("un appel d'un extern noreturn")
        }
    }
}

// l'ordre d'abaissement : une fonction après celles qu'elle appelle (sauf récursion)
fn order_from(p: ptr<P>, m: ptr<M>, j: u64, rank: ptr<u64>) {
    if (m[0].state[j] != 0) {
        return
    }
    m[0].state[j] = 1
    order_calls(p, m, get(p, m[0].fnode[j], 5), rank)
    m[0].state[j] = 2
    m[0].rank[j] = rank[0]
    rank[0] += 1
}

fn order_calls(p: ptr<P>, m: ptr<M>, head: u64, rank: ptr<u64>) {
    var k: u64 = head
    while (k != NIL) {
        var call: u64 = call_of(p, k)
        if (call != NIL) {
            var g: u64 = fn_index(m, p, get(p, call, 2))
            if (g != NONE && g < m[0].n) {         // un extern : rien à abaisser
                order_from(p, m, g, rank)
            }
        }
        var kd: u64 = get(p, k, 0)
        if (kd == N_IF || kd == N_LOOP) {
            order_calls(p, m, get(p, k, 5), rank)
            order_calls(p, m, get(p, k, 6), rank)
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                order_calls(p, m, get(p, am, 5), rank)
                am = get(p, am, 7)
            }
        }
        k = get(p, k, 7)
    }
}

// les registres qu'un appel à la fonction écrit : ceux qu'elle écrit, ses appels compris, moins
// ceux qu'elle sauve par push et pop (calls.written_by)
// stacks.own_bytes, stacks._callees, une IrLoop : ce que stacks.check lit de l'IR d'une fonction
fn stack_scan(c: ptr<C>, head: u64, red: ptr<u64>) {
    var p: ptr<P> = c[0].p
    var m: ptr<M> = c[0].m
    var me: u64 = c[0].me
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == I_LOOP) {
            m[0].x[0].sloop[me] = 1
            stack_scan(c, get(p, k, 4), red)
        } else if (instr_kind(p, k)) {
            var o: u64 = get(p, k, 4)
            if (mnemonic_is(p, k, "call") || mnemonic_is(p, k, "bl") || mnemonic_is(p, k, "blr")) {
                if (o != NIL && get(p, o, 0) == O_LABEL && m[0].x[0].scalls[me] != NONE) {
                    m[0].x[0].scalls[me] = node(p, N_PAIR, 0, get(p, o, 2), 0, m[0].x[0].scalls[me], 0, 0)
                } else {
                    m[0].x[0].scalls[me] = NONE
                }
            }
            if (m[0].a64 == 1) {
                var o3: u64 = NIL
                if (o != NIL && get(p, o, 7) != NIL) {
                    o3 = get(p, get(p, o, 7), 7)
                }
                if (mnemonic_is(p, k, "stp") && o3 != NIL && get(p, o3, 7) == NIL && get(p, o3, 0) == O_MEM && get(p, o3, 4) == 2) {
                    m[0].x[0].sown[me] += 0 - get(p, o3, 3)
                } else if (mnemonic_is(p, k, "sub") && o != NIL && get(p, o, 0) == O_REG && get(p, o, 2) == A_SP) {
                    var last: u64 = o
                    while (get(p, last, 7) != NIL) {
                        last = get(p, last, 7)
                    }
                    if (get(p, last, 0) == O_IMM) {
                        m[0].x[0].sown[me] += get(p, last, 2)
                    }
                }
            } else {
                if (mnemonic_is(p, k, "push")) {
                    m[0].x[0].sown[me] += 8
                } else if (mnemonic_is(p, k, "sub") && o != NIL && get(p, o, 7) != NIL && get(p, get(p, o, 7), 7) == NIL && get(p, o, 0) == O_REG && get(p, o, 2) == R_SP) {
                    var o2: u64 = get(p, o, 7)
                    if (get(p, o2, 0) == O_IMM) {
                        m[0].x[0].sown[me] += get(p, o2, 2)
                    }
                }
                var op: u64 = o
                while (op != NIL) {           // la zone rouge sous rsp qu'elle écrit
                    if (get(p, op, 0) == O_MEM && get(p, op, 2) == R_SP && get(p, op, 5) == NONE && (get(p, op, 3) >> 63) != 0) {
                        var below: u64 = 0 - get(p, op, 3)
                        if (below > red[0]) {
                            red[0] = below
                        }
                    }
                    op = get(p, op, 7)
                }
            }
        }
        k = get(p, k, 7)
    }
}

fn stack_info(c: ptr<C>, ir: u64) {
    var m: ptr<M> = c[0].m
    var me: u64 = c[0].me
    m[0].x[0].sown[me] = 0
    if (m[0].a64 == 0) {
        m[0].x[0].sown[me] = 8                      // l'adresse de retour que l'appel a poussée
    }
    m[0].x[0].sloop[me] = 0
    m[0].x[0].scalls[me] = NIL
    var red: u64 = 0
    stack_scan(c, ir, &red)
    m[0].x[0].sown[me] += red
}

fn written_by(c: ptr<C>, head: u64) -> u64 {
    var pushed: u64 = 0
    var popped: u64 = 0
    var out: u64 = written_in(c, head, &pushed, &popped)
    return out & ((pushed & popped) ^ 0xFFFFFFFFFFFFFFFF) & ((1 << R_SP) ^ 0xFFFFFFFFFFFFFFFF)
}

fn written_in(c: ptr<C>, head: u64, pushed: ptr<u64>, popped: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = 0
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == I_LOOP) {
            out = out | written_in(c, get(p, k, 4), pushed, popped)
        } else if (instr_kind(p, k)) {
            var o: u64 = get(p, k, 4)
            if (mnemonic_is(p, k, "call") || is_tail(p, k)) {   // return tail g(x) : ce que g écrit
                out = out | written(c, fn_index(c[0].m, p, get(p, o, 2)))
            } else if (mnemonic_is(p, k, "div") || mnemonic_is(p, k, "idiv") || mnemonic_is(p, k, "mul")) {
                out = out | (1 << R_AX) | (1 << R_DX)   // rdx:rax, implicites
            } else if (mnemonic_is(p, k, "cqo") || mnemonic_is(p, k, "cdq")) {
                out = out | (1 << R_DX)
            } else if (mnemonic_is(p, k, "syscall")) {   // implicit_writes : rax, rcx, r11
                out = out | (1 << R_AX) | (1 << R_CX) | (1 << 11)
            } else if (o != NIL && get(p, o, 0) == O_REG) {
                var r: u64 = 1 << get(p, o, 2)
                if (mnemonic_is(p, k, "push")) {
                    pushed[0] = pushed[0] | r
                } else if (mnemonic_is(p, k, "pop")) {
                    popped[0] = popped[0] | r
                } else if (!mnemonic_is(p, k, "cmp") && !mnemonic_is(p, k, "test")) {
                    out = out | r
                }
            }
        }
        k = get(p, k, 7)
    }
    return out
}

// --- aarch64 (aarch64.lower, homes.assign) -----------------------------------------------------
//
// Une sélection à part, comme dans le compilateur Python : trois opérandes, cmp + b.cc, xzr pour
// zéro, les variables dans les registres que leurs durées de vie laissent (homes.assign), les
// temporaires x9-x15, x16 et x17 pour une division par une constante.

const AR = 64           // aarch64 : xk est le registre AR + k ; xzr AR + 31, sp AR + 32
const A_FP = 93
const A_LR = 94
const A_ZR = 95
const A_SP = 96
const A_X16 = 80
const A_X17 = 81
const A_T = 0x10000     // une valeur (_Val) : son registre, | A_T si c'est un temporaire à rendre

fn a64_reg(r: u64, bits: u64) -> slice<u8> {
    var xs: slice<u8> = "x0 x1 x2 x3 x4 x5 x6 x7 x8 x9 x10x11x12x13x14x15x16x17x18x19x20x21x22x23x24x25x26x27x28x29x30xzrxsp"
    var ws: slice<u8> = "w0 w1 w2 w3 w4 w5 w6 w7 w8 w9 w10w11w12w13w14w15w16w17w18w19w20w21w22w23w24w25w26w27w28w29w30wzrwsp"
    var names: slice<u8> = xs
    if (bits == 32) {
        names = ws
    }
    var k: u64 = (r - AR) * 3
    if (names[k + 2] == ' ') {
        return names[k..k + 2]
    }
    return names[k..k + 3]
}

// --- les instructions --------------------------------------------------------------------------

fn a_put_operand(p: ptr<P>, o: u64) {
    var kd: u64 = get(p, o, 0)
    if (kd == O_REG) {
        var r: u64 = get(p, o, 2)
        if (r == A_SP) {
            put_str(p, "sp")
        } else {
            var shown: slice<u8> = a64_reg(r, get(p, o, 3))
            put_str(p, shown)
        }
    } else if (kd == O_IMM) {
        put_byte(p, '#')
        put_signed(p, get(p, o, 2), get(p, o, 3))
    } else if (kd == O_LABEL) {
        put_ref(p, get(p, o, 2))
    } else if (get(p, o, 6) != 0) {            // [x8, x6, lsl #3], [x8, x9], [x8, #2]
        put_byte(p, '[')
        a_put_operand(p, reg_op(p, get(p, o, 2), 64))
        if (get(p, o, 5) != NONE) {
            put_str(p, ", ")
            a_put_operand(p, reg_op(p, get(p, o, 5), 64))
            var sc: u64 = get(p, o, 6)
            if (sc > 1) {
                put_str(p, ", lsl #")
                var lg: u64 = 0
                while ((1 << lg) < sc) {
                    lg += 1
                }
                put_number(p, lg)
            }
        } else if (get(p, o, 3) != 0) {
            put_str(p, ", #")
            put_signed(p, get(p, o, 3), get(p, o, 3) >> 63)
        }
        put_byte(p, ']')
    } else if (get(p, o, 4) == A_SYM) {        // [x9, :lo12:nom]
        put_byte(p, '[')
        a_put_operand(p, reg_op(p, get(p, o, 2), 64))
        put_str(p, ", :lo12:")
        put_ref(p, get(p, o, 3))
        put_byte(p, ']')
    } else {
        put_byte(p, '[')
        a_put_operand(p, reg_op(p, get(p, o, 2), 64))
        var d: u64 = get(p, o, 3)
        if (d != 0) {
            put_str(p, ", #")
            put_signed(p, d, d >> 63)
        }
        put_byte(p, ']')
        if (get(p, o, 4) == 2) {
            put_byte(p, '!')
        }
    }
}

fn a_instr(c: ptr<C>, kind: u64, mnemonic: slice<u8>, ops: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var mn: u64 = word_ref(p, mnemonic)
    var lsl: u64 = 0                           // movk x9, #43992, lsl #16
    if (word_is(mnemonic, "movz") || word_is(mnemonic, "movk") || word_is(mnemonic, "movn")) {
        lsl = 1
    }
    var m: u64 = mark(p)
    put_ref(p, mn)
    var o: u64 = ops
    var k: u64 = 0
    while (o != NIL) {
        if (k == 0) {
            put_byte(p, ' ')
        } else {
            put_str(p, ", ")
        }
        if (k == 2 && lsl == 1) {
            put_str(p, "lsl ")
        }
        a_put_operand(p, o)
        k += 1
        o = get(p, o, 7)
    }
    return node(p, kind, c[0].line, mn, since(p, m), ops, c[0].origin, P_NONE)
}

fn a_emit(c: ptr<C>, mnemonic: slice<u8>, ops: u64) {
    c[0].out = append(c[0].p, c[0].out, a_instr(c, I_INSTR, mnemonic, ops))
}

fn a_ops(p: ptr<P>, a: u64, b: u64, d: u64, e: u64) -> u64 {
    if (e != NIL) {
        set(p, d, 7, e)
    }
    if (d != NIL) {
        set(p, b, 7, d)
    }
    if (b != NIL) {
        set(p, a, 7, b)
    }
    return a
}

fn a_reg(c: ptr<C>, r: u64) -> u64 {
    return reg_op(c[0].p, r, 64)
}

fn a_imm(c: ptr<C>, v: u64) -> u64 {
    return imm_op(c[0].p, v, 0)
}

fn a_mem(c: ptr<C>, base: u64, disp: u64, size: u64) -> u64 {
    return node(c[0].p, O_MEM, 0, base, disp, size, 0, 0)
}

fn a_lab(c: ptr<C>, l: u64) -> u64 {
    return node(c[0].p, O_LABEL, 0, l, 0, 0, 0, 0)
}

fn a_emit2(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64) {
    a_emit(c, mnemonic, a_ops(c[0].p, a, b, NIL, NIL))
}

fn a_emit3(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64, d: u64) {
    a_emit(c, mnemonic, a_ops(c[0].p, a, b, d, NIL))
}

fn a_emit4(c: ptr<C>, mnemonic: slice<u8>, a: u64, b: u64, d: u64, e: u64) {
    a_emit(c, mnemonic, a_ops(c[0].p, a, b, d, e))
}

fn a_label(c: ptr<C>, what: slice<u8>) -> u64 {
    c[0].acount += 1
    return label_ref(c, what, c[0].acount)
}

fn a_place(c: ptr<C>, l: u64) {
    a_forget(c, NONE)
    c[0].out = append(c[0].p, c[0].out, ir_label(c, l))
}

// b LABEL, ou ret quand la fonction n'a pas de cadre (_direct_returns)
fn a_branch(c: ptr<C>, l: u64) {
    a_emit(c, "b", a_lab(c, l))
}

// --- les registres -----------------------------------------------------------------------------

fn a_temp(c: ptr<C>) -> u64 {
    if (c[0].nafree == 0) {
        c[0].short = 1                         // plus de temporaire : la tentative est abandonnée
        return AR + 9
    }
    var r: u64 = c[0].afree[0]
    for (var k: u64 = 1; k < c[0].nafree; k += 1) {
        c[0].afree[k - 1] = c[0].afree[k]
    }
    c[0].nafree -= 1
    return r
}

fn a_release(c: ptr<C>, v: u64) {
    if ((v & A_T) == 0 || c[0].nafree == 8) {
        return
    }
    var k: u64 = c[0].nafree
    while (k > 0) {
        c[0].afree[k] = c[0].afree[k - 1]
        k -= 1
    }
    c[0].afree[0] = v & 0xFFFF
    c[0].nafree += 1
}

fn a_dest(c: ptr<C>, dest: u64) -> u64 {
    if (dest != NONE) {
        return dest
    }
    return a_temp(c)
}

fn a_val(r: u64, dest: u64) -> u64 {
    if (dest == NONE) {
        return r | A_T
    }
    return r
}

fn a_slot(c: ptr<C>, k: u64) -> u64 {
    return 16 + 8 * c[0].nasaved + 8 * k
}

// --- les constantes ----------------------------------------------------------------------------

// un immédiat de orr / and : une suite de uns, tournée, répétée tous les 2, 4... 64 bits
fn a_logical(value: u64) -> bool {
    if (value == 0 || value == 0xFFFFFFFFFFFFFFFF) {
        return 0
    }
    var size: u64 = 64
    var v: u64 = value
    while (size > 2) {
        var half: u64 = size / 2
        var mask: u64 = (1 << half) - 1
        if ((v & mask) != ((v >> half) & mask)) {
            break
        }
        size = half
        v = v & mask
    }
    var top: u64 = 0
    if (size < 64) {
        top = (v & 1) << (size - 1)
    } else {
        top = (v & 1) << 63
    }
    var flips: u64 = v ^ ((v >> 1) | top)
    var count: u64 = 0
    while (flips != 0) {
        count += flips & 1
        flips = flips >> 1
    }
    return count == 2
}

fn a_chunk(value: u64, k: u64) -> u64 {
    return (value >> (16 * k)) & 0xFFFF
}

// movz, puis un movk par morceau de 16 bits non nul ; un orr pour un motif répété ; movn
fn a_constant(c: ptr<C>, value: u64, dest: u64) {
    if (value == 0) {
        a_emit2(c, "mov", a_reg(c, dest), a_reg(c, A_ZR))
        return
    }
    var nonzero: u64 = 0
    var notones: u64 = 0
    var first: u64 = NONE
    var lowone: u64 = NONE
    for (var k: u64 = 0; k < 4; k += 1) {
        var ck: u64 = a_chunk(value, k)
        if (ck != 0) {
            nonzero += 1
            if (first == NONE) {
                first = k
            }
        }
        if (ck != 0xFFFF) {
            notones += 1
            if (lowone == NONE) {
                lowone = k
            }
        }
    }
    if (nonzero > 1 && a_logical(value)) {
        a_emit3(c, "orr", a_reg(c, dest), a_reg(c, A_ZR), a_imm(c, value))
        return
    }
    if (notones < nonzero) {                   // -1, -16 : movn écrit des uns
        var low: u64 = 0
        if (lowone != NONE) {
            low = lowone
        }
        var inv: u64 = (a_chunk(value, low) ^ 0xFFFF) & 0xFFFF
        if (low == 0) {
            a_emit2(c, "movn", a_reg(c, dest), a_imm(c, inv))
        } else {
            a_emit3(c, "movn", a_reg(c, dest), a_imm(c, inv), a_imm(c, 16 * low))
        }
        for (var k: u64 = low + 1; k < 4; k += 1) {
            if (a_chunk(value, k) != 0xFFFF) {
                a_emit3(c, "movk", a_reg(c, dest), a_imm(c, a_chunk(value, k)), a_imm(c, 16 * k))
            }
        }
        return
    }
    if (first == 0) {
        a_emit2(c, "movz", a_reg(c, dest), a_imm(c, a_chunk(value, 0)))
    } else {
        a_emit3(c, "movz", a_reg(c, dest), a_imm(c, a_chunk(value, first)), a_imm(c, 16 * first))
    }
    for (var k: u64 = first + 1; k < 4; k += 1) {
        if (a_chunk(value, k) != 0) {
            a_emit3(c, "movk", a_reg(c, dest), a_imm(c, a_chunk(value, k)), a_imm(c, 16 * k))
        }
    }
}

// --- les expressions ---------------------------------------------------------------------------

fn a_small(p: ptr<P>, op: u64, rhs: u64) -> bool {
    if (!is_kind(p, rhs, N_IMM)) {
        return 0
    }
    var o: slice<u8> = text_of(p, op)
    if (word_is(o, "<<") || word_is(o, ">>")) {
        return 1
    }
    return (word_is(o, "+") || word_is(o, "-")) && get(p, rhs, 3) == 0 && get(p, rhs, 2) < 4096
}

// les temporaires qu'il faut pour calculer e (Sethi-Ullman) : le côté le plus gourmand d'abord
fn a_need(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = vindex(c, get(p, e, 2))
        if (v != NONE && c[0].vreg[v] != NONE) {
            return 0
        }
        return 1
    }
    if (kd == N_IMM) {
        if (get(p, e, 2) == 0) {
            return 0
        }
        return 1
    }
    if (kd == N_BINOP) {
        var left: u64 = a_need(c, get(p, e, 4))
        var right: u64 = 0
        if (!a_small(p, get(p, e, 2), get(p, e, 5))) {
            right = a_need(c, get(p, e, 5))
        }
        if (left == right) {
            return left + 1
        }
        var most: u64 = left
        if (right > most) {
            most = right
        }
        if (most < 1) {
            most = 1
        }
        return most
    }
    if (kd == N_INDEX) {
        return 1 + a_need(c, get(p, e, 4))
    }
    return 1
}

// la variable u64 (pas un drapeau) que nomme e, ou NONE
fn a_u64_name(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (!is_kind(p, e, N_NAME)) {
        return NONE
    }
    var v: u64 = vindex(c, get(p, e, 2))
    if (v == NONE || c[0].vflag[v] == 1) {
        return NONE
    }
    return v
}

fn a_value(c: ptr<C>, e: u64, t0: u64, dest: u64) -> u64 {
    var p: ptr<P> = c[0].p
    if (get(p, e, 0) == N_BINOP && is_cmp(p, e)) {   // un bool : cmp, puis cset
        cmp_simple(c, e)
        var rc: u64 = a_dest(c, dest)
        var sgn: u64 = a_compare(c, e)
        var cop: slice<u8> = text_of(p, get(p, e, 2))
        var cc: slice<u8> = a_cc(cop, sgn, 0)
        var cm: u64 = mark(p)
        put_str(p, cc[2..cc.len])
        a_emit2(c, "cset", reg_op(p, rc, 32), a_lab(c, since(p, cm)))
        return a_val(rc, dest)
    }
    if (get(p, e, 0) == N_ADDROF) {            // adrp pour sa page, add de :lo12:nom
        var ra: u64 = a_dest(c, dest)
        a_emit2(c, "adrp", a_reg(c, ra), a_lab(c, get(p, e, 2)))
        var lm: u64 = mark(p)
        put_str(p, ":lo12:")
        put_ref(p, get(p, e, 2))
        a_emit3(c, "add", a_reg(c, ra), a_reg(c, ra), a_lab(c, since(p, lm)))
        return a_val(ra, dest)
    }
    if (get(p, e, 0) == N_REF && get(p, get(p, e, 4), 0) == N_INDEX) {  // &p[i] : l'adresse elle-même (aarch64.lea)
        return a_lea(c, get(p, e, 4), dest)
    }
    if ((get(p, e, 0) == N_REF && get(p, get(p, e, 4), 0) == N_NAME && arr_index(c, get(p, get(p, e, 4), 2)) != NONE) || (get(p, e, 0) == N_NAME && arr_index(c, get(p, e, 2)) != NONE)) {
        var an: u64 = get(p, e, 2)             // t, &t d'un tableau local : son adresse, x29 + son décalage
        if (get(p, e, 0) == N_REF) {
            an = get(p, get(p, e, 4), 2)
        }
        var rt: u64 = a_dest(c, dest)
        a_emit3(c, "add", a_reg(c, rt), a_reg(c, A_FP), a_imm(c, c[0].lat[arr_index(c, an)]))
        return a_val(rt, dest)
    }
    if (get(p, e, 0) == N_REF && get(p, get(p, e, 4), 0) == N_NAME) {   // &x : sa case, x29 + son décalage
        var xv: u64 = vindex(c, get(p, get(p, e, 4), 2))
        if (xv == NONE || c[0].slot[xv] == NONE || c[0].vglob[xv] != NONE) {
            unsupported("&x d'une variable sans case (aarch64)")
        }
        var rx: u64 = a_dest(c, dest)
        a_emit3(c, "add", a_reg(c, rx), a_reg(c, AR + 29), a_imm(c, a_slot(c, c[0].slot[xv])))
        return a_val(rx, dest)
    }
    var t: u64 = t0
    if (t == NONE) {
        t = a_type(c, e)
    }
    if (t == NONE) {
        t = a_u64(c)
    }
    a_check(c, e, t)
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = vindex(c, get(p, e, 2))
        if (v == NONE) {
            unsupported("un nom qui n'est pas une variable")
        }
        var home: u64 = c[0].vreg[v]
        if (home != NONE) {
            if (dest != NONE && dest != home) {
                a_emit2(c, "mov", a_reg(c, dest), a_reg(c, home))
                return dest
            }
            return home
        }
        if (c[0].vglob[v] != NONE) {           // global_value : adrp pour sa page, ldr à :lo12:
            var rg: u64 = a_dest(c, dest)
            a_emit2(c, "adrp", a_reg(c, rg), a_lab(c, c[0].vname[v]))
            a_emit2(c, "ldr", a_reg(c, rg), a_mem(c, rg, c[0].vname[v], A_SYM))
            return a_val(rg, dest)
        }
        var r: u64 = a_dest(c, dest)
        a_emit2(c, "ldr", a_reg(c, r), a_mem(c, A_FP, a_slot(c, c[0].slot[v]), 0))
        return a_val(r, dest)
    }
    if (kd == N_IMM) {
        var value: u64 = a_fit(c, get(p, e, 2), t)
        if (value == 0 && dest == NONE) {
            return A_ZR
        }
        var r2: u64 = a_dest(c, dest)
        a_constant(c, value, r2)
        return a_val(r2, dest)
    }
    if (kd == N_BINOP) {
        var o: slice<u8> = text_of(p, get(p, e, 2))
        if (!plain_op(o)) {
            unsupported("une opération hors du premier jalon")
        }
        var out: u64 = a_binop(c, get(p, e, 2), get(p, e, 4), get(p, e, 5), t, dest)
        if (a_carry(c, get(p, e, 2))) {
            a_normalize(c, out & 0xFFFF, t)
        }
        return out
    }
    if (kd == N_CONVERT) {
        return a_convert(c, get(p, e, 2), get(p, e, 4), dest)
    }
    if (kd == N_INDEX) {
        var ri: u64 = a_dest(c, dest)
        a_load(c, e, ri)
        return a_val(ri, dest)
    }
    if (kd == N_FNCALL) {                      // le résultat arrive dans x0
        var cg: u64 = fn_index(c[0].m, p, get(p, e, 2))
        if (cg != NONE && cg < c[0].m[0].n && ret_count(p, get(p, c[0].m[0].fnode[cg], 3)) > 1) {
            unsupported("un seul résultat reçu d'une fonction qui en rend plusieurs (aarch64.one_result)")
        }
        a_call(c, e)
        var r3: u64 = a_dest(c, dest)
        a_emit2(c, "mov", a_reg(c, r3), a_reg(c, AR))
        var ret: u64 = a_type(c, e)
        if (ret != NONE && a_bits(c, ret) < 64) {   // l'appelée laisse les bits du haut indéfinis
            a_normalize(c, r3, ret)
        }
        return a_val(r3, dest)
    }
    unsupported("une expression hors du premier jalon (aarch64)")
    return A_ZR
}

// une variable que lit un des arguments à partir de from vit dans r (_Fn._still_read)
fn a_still_read(c: ptr<C>, args: u64, from: u64, r: u64) -> bool {
    var p: ptr<P> = c[0].p
    var reads_bits: u64 = 0
    var a: u64 = args
    var k: u64 = 0
    while (a != NIL) {
        if (k >= from) {
            reads_bits = reads_bits | reads(c, a)
        }
        k += 1
        a = get(p, a, 7)
    }
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if ((reads_bits & (1 << v)) != 0 && c[0].vreg[v] == r) {
            return 1
        }
    }
    return 0
}

// les arguments dans x0-x7, chacun calculé dans son registre ; celui où vit encore une
// variable lue plus loin attend dans un temporaire (_Fn.call) ; puis bl
fn a_call(c: ptr<C>, call: u64) {
    var p: ptr<P> = c[0].p
    a_forget(c, NONE)
    var g: u64 = fn_index(c[0].m, p, get(p, call, 2))
    if (g == NONE) {                           // syscall, ou une fonction inconnue (l'erreur de Python)
        unsupported("un appel d'une fonction hors du module")
    }
    var kernel: u64 = 0
    if (g == c[0].m[0].sysg) {
        kernel = 1
    } else {
        extern_call_checked(p, c[0].m, g)
    }
    var args: u64 = get(p, call, 4)
    var pend_dest: [u64; 8]
    var pend_val: [u64; 8]
    var np: u64 = 0
    var ints: u64 = 0
    var a: u64 = args
    while (a != NIL) {
        if (is_kind(p, a, N_FNCALL)) {
            unsupported("un appel en argument")
        }
        if (ints == 8) {
            unsupported("plus de 8 arguments entiers (la pile)")
        }
        if (kernel == 1 && ints == 7) {
            unsupported("syscall : le numéro et au plus 6 arguments")
        }
        var dest: u64 = AR + ints
        if (kernel == 1) {                     // syscall : x8, puis x0...
            dest = a64_sys_reg(ints)
            sys_arg_checked(c, ints, a)
        }
        var at: u64 = param_kind(p, c[0].m, get(p, call, 2), ints)
        if (at == NONE) {
            at = a_type(c, a)
        }
        var lives: u64 = 0
        var la: u64 = a                        // _lives_in : un pointeur vu comme un autre type aussi
        while (is_kind(p, la, N_CONVERT) && kt_starts(p, get(p, la, 2), "ptr<")) {
            la = get(p, la, 4)
        }
        if (is_kind(p, la, N_NAME)) {
            var v: u64 = vindex(c, get(p, la, 2))
            if (v != NONE && c[0].vreg[v] == dest) {
                lives = 1
            }
        }
        if (lives == 1) {                      // déjà là où il arrive
            ints += 1
            a = get(p, a, 7)
            continue
        }
        if (a_still_read(c, args, ints, dest)) {   // une variable vit là : la valeur attend
            var got: u64 = a_value(c, a, at, NONE)
            if ((got & A_T) == 0) {
                var copy: u64 = a_temp(c)
                a_emit2(c, "mov", a_reg(c, copy), a_reg(c, got & 0xFFFF))
                got = copy | A_T
            }
            pend_dest[np] = dest
            pend_val[np] = got
            np += 1
            ints += 1
            a = get(p, a, 7)
            continue
        }
        var put: u64 = a_value(c, a, at, dest)
        if ((put & 0xFFFF) != dest) {
            a_emit2(c, "mov", a_reg(c, dest), a_reg(c, put & 0xFFFF))
        }
        ints += 1
        a = get(p, a, 7)
    }
    for (var k: u64 = 0; k < np; k += 1) {     // tous calculés : leurs registres peuvent être écrits
        a_emit2(c, "mov", a_reg(c, pend_dest[k]), a_reg(c, pend_val[k] & 0xFFFF))
        a_release(c, pend_val[k])
    }
    if (kernel == 1) {                         // le numéro dans x8, les arguments dans x0-x5 : lus par svc
        if (ints == 0) {
            unsupported("un appel avec trop peu d'arguments")
        }
        var sv: u64 = a_instr(c, I_INSTR, "svc", a_imm(c, 0))
        set(p, get(p, sv, 4), 7, node(p, O_READS, 0, 0, ints, 1, 0, 0))
        var sm: u64 = mark(p)
        put_ref(p, c[0].origin)
        put_str(p, "  [appel système : le noyau, que le simulateur ne voit pas]")
        set(p, sv, 5, since(p, sm))
        c[0].out = append(p, c[0].out, sv)
        return
    }
    var lab: u64 = a_lab(c, get(p, call, 2))
    if (g != NONE && g >= c[0].m[0].n) {
        set(p, lab, 3, 1)                      // un symbole C : (LabelOp "f" 1)
    }
    if (c[0].atail == 1) {                     // return tail g(x) : b g, l'épilogue mis devant ensuite
        set(p, lab, 6, 1)
        a_emit(c, "b", lab)
        return
    }
    a_emit(c, "bl", lab)
    a_forget(c, NONE)                          // une adresse gardée par les arguments : x9-x15, écrits par l'appel (#792)
}

fn a_mnemonic(c: ptr<C>, op: u64) -> slice<u8> {
    var o: slice<u8> = text_of(c[0].p, op)
    var names: slice<u8> = "addsubmuland"
    if (word_is(o, "+")) {
        return names[0..3]
    }
    if (word_is(o, "-")) {
        return names[3..6]
    }
    if (word_is(o, "*")) {
        return names[6..9]
    }
    if (word_is(o, "&")) {
        return names[9..12]
    }
    var more: slice<u8> = "orreorlsllsrudiv"
    if (word_is(o, "|")) {
        return more[0..3]
    }
    if (word_is(o, "^")) {
        return more[3..6]
    }
    if (word_is(o, "<<")) {
        return more[6..9]
    }
    if (word_is(o, ">>")) {
        return more[9..12]
    }
    return more[12..16]
}

// un nom de self.types : une variable de la fonction, pas une globale
fn a_local(c: ptr<C>, e: u64) -> bool {
    var v: u64 = vindex(c, get(c[0].p, e, 2))
    return v != NONE && c[0].vglob[v] == NONE
}

// (x << a) | (x >> b), a + b = la largeur : x tourné à droite de b (exprs.rotation)
fn a_rotation(c: ptr<C>, lhs: u64, rhs: u64, width: u64, count: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    var left: u64 = lhs
    var right: u64 = rhs
    if (is_kind(p, left, N_BINOP) && op_is(p, left, ">>")) {
        left = rhs
        right = lhs
    }
    if (!is_kind(p, left, N_BINOP) || !op_is(p, left, "<<") || !is_kind(p, right, N_BINOP) || !op_is(p, right, ">>")) {
        return NONE
    }
    var x: u64 = get(p, left, 4)
    var y: u64 = get(p, right, 4)
    var a: u64 = get(p, left, 5)
    var b: u64 = get(p, right, 5)
    if (!is_kind(p, x, N_NAME) || !is_kind(p, y, N_NAME) || !is_kind(p, a, N_IMM) || !is_kind(p, b, N_IMM)) {
        return NONE
    }
    if (!same_text(p, get(p, x, 2), get(p, y, 2)) || get(p, a, 3) != 0 || get(p, b, 3) != 0) {
        return NONE
    }
    var av: u64 = get(p, a, 2)
    var bv: u64 = get(p, b, 2)
    if (av == 0 || bv == 0 || av >= width || bv >= width || av + bv != width) {
        return NONE
    }
    count[0] = bv
    return x
}

fn a_binop(c: ptr<C>, op: u64, lhs: u64, rhs: u64, t: u64, dest: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var o: slice<u8> = text_of(p, op)
    var width: u64 = a_bits(c, t)
    var sgn: bool = a_signed(c, t)
    var narrow: u64 = 0                        // un entier étroit décale comme sur x86 (en 32 bits)
    if ((word_is(o, "<<") || word_is(o, ">>")) && width < 64) {
        narrow = 1
    }
    if (word_is(o, "*")) {                     // x * 2^k : lsl
        var k: u64 = log2_of(p, rhs)
        if (k > 0 && k < width) {
            return a_binop(c, word_ref(p, "<<"), lhs, imm_node(p, k, 0), t, dest)
        }
        k = log2_of(p, lhs)
        if (k > 0 && k < width) {
            return a_binop(c, word_ref(p, "<<"), rhs, imm_node(p, k, 0), t, dest)
        }
    }
    var divides: u64 = 0
    if (word_is(o, "/") || word_is(o, "%")) {
        divides = 1
    }
    if (divides == 1 && is_kind(p, rhs, N_IMM)) {
        var dv: u64 = get(p, rhs, 2)
        var dneg: u64 = get(p, rhs, 3)
        if (!sgn && dneg == 0 && dv != 0 && (width == 64 || dv < (1 << width))) {
            return a_divide_by_constant(c, op, lhs, dv, t, dest)
        }
        var size: u64 = dv
        if (dneg != 0) {
            size = 0 - dv
        }
        if (sgn && dv != 0 && (size >> 63) == 0) {
            return a_divide_signed_by_constant(c, op, lhs, dv, dneg, t, dest)
        }
    }
    if (word_is(o, "&") && !sgn && width == 64 && is_kind(p, rhs, N_IMM) && get(p, rhs, 3) == 0) {   // ubfx
        var mask: u64 = get(p, rhs, 2)
        var n: u64 = 0
        while (n < 64 && (mask >> n) != 0) {
            n += 1
        }
        if (mask != 0 && n < 64 && mask == (1 << n) - 1) {
            var src: u64 = lhs
            var from: u64 = 0
            var ok: u64 = 1
            if (is_kind(p, lhs, N_BINOP) && op_is(p, lhs, ">>") && is_kind(p, get(p, lhs, 5), N_IMM)) {
                var by: u64 = get(p, lhs, 5)
                var kv: u64 = get(p, by, 2)
                if (get(p, by, 3) != 0 || kv == 0 || kv >= 64 || kv + n > 64) {
                    ok = 0
                } else {
                    src = get(p, lhs, 4)
                    from = kv
                }
            }
            if (ok == 1) {
                var a: u64 = a_value(c, src, t, NONE)
                a_release(c, a)
                var out: u64 = a_dest(c, dest)
                a_emit4(c, "ubfx", a_reg(c, out), a_reg(c, a & 0xFFFF), a_imm(c, from), a_imm(c, n))
                return a_val(out, dest)
            }
        }
    }
    var turns: u64 = 0
    if (word_is(o, "|") && !sgn && (width == 32 || width == 64)) {
        turns = 1
    }
    var half: u64 = 0                          // 32 bits : un registre w (la moitié haute effacée)
    if (width == 32) {
        half = 1
    }
    if (turns == 1) {
        var bv: u64 = 0
        var x: u64 = a_rotation(c, lhs, rhs, width, &bv)
        if (x != NONE && a_local(c, x) && a_same_kind(c, a_type(c, x), t)) {
            var rx: u64 = a_value(c, x, t, NONE)
            a_release(c, rx)
            var out2: u64 = a_dest(c, dest)
            a_emit3(c, "ror", a_view(p, out2, half), a_view(p, rx & 0xFFFF, half), a_imm(c, bv))
            return a_val(out2, dest)
        }
        var tk: u64 = NIL
        var main: u64 = a_turning(p, lhs, rhs, width, &tk)
        if (main != NIL) {                     // une rotation par une variable : ror (rorv)
            var tx: u64 = get(p, main, 4)
            var kt: u64 = a_type(c, tk)
            if (a_local(c, tx) && a_local(c, tk) && a_same_kind(c, a_type(c, tx), t) && kt != NONE) {
                var ta: u64 = a_value(c, tx, t, NONE)
                var tb: u64 = a_value(c, tk, kt, NONE)
                var count: u64 = tb & 0xFFFF
                if (op_is(p, main, "<<")) {    // à gauche : de l'opposé
                    count = a_temp(c)
                    a_emit3(c, "sub", a_view(p, count, half), a_view(p, A_ZR, half), a_view(p, tb & 0xFFFF, half))
                    a_release(c, count | A_T)
                }
                a_release(c, ta)
                a_release(c, tb)
                var out3: u64 = a_dest(c, dest)
                a_emit3(c, "ror", a_view(p, out3, half), a_view(p, ta & 0xFFFF, half), a_view(p, count, half))
                return a_val(out3, dest)
            }
        }
    }
    var shift_op: u64 = 0
    if (word_is(o, "<<") || word_is(o, ">>")) {
        shift_op = 1
    }
    if (a_small(p, op, rhs)) {                 // add x9, x19, #1 / lsl x9, x19, #3
        var sa: u64 = a_value(c, lhs, t, NONE)
        a_release(c, sa)
        var out4: u64 = a_dest(c, dest)
        var amount: u64 = get(p, rhs, 2)
        if (shift_op == 1) {
            if (narrow == 1) {
                amount = amount & 31
            } else {
                amount = amount & 63
            }
        }
        var mn: slice<u8> = a_mnemonic(c, op)
        if (word_is(o, ">>") && sgn) {
            mn = "asr"
        }
        a_emit3(c, mn, a_view(p, out4, narrow), a_view(p, sa & 0xFFFF, narrow), a_imm(c, amount))
        if (narrow == 1) {
            a_normalize(c, out4, t)
        }
        return a_val(out4, dest)
    }
    var va: u64 = 0
    var vb: u64 = 0
    if (a_need(c, rhs) > a_need(c, lhs)) {
        vb = a_value(c, rhs, t, NONE)
        va = a_value(c, lhs, t, NONE)
    } else {
        va = a_value(c, lhs, t, NONE)
        vb = a_value(c, rhs, t, NONE)
    }
    a_release(c, va)
    a_release(c, vb)
    var out5: u64 = a_dest(c, dest)
    var ra: u64 = va & 0xFFFF
    var rb: u64 = vb & 0xFFFF
    var div: slice<u8> = "udiv"
    if (sgn) {
        div = "sdiv"
    }
    if (shift_op == 1 && narrow == 1) {
        var smn: slice<u8> = a_mnemonic(c, op)
        if (word_is(o, ">>") && sgn) {
            smn = "asr"
        }
        a_emit3(c, smn, reg_op(p, out5, 32), reg_op(p, ra, 32), reg_op(p, rb, 32))
        a_normalize(c, out5, t)
    } else if (word_is(o, ">>") && sgn) {
        a_emit3(c, "asr", a_reg(c, out5), a_reg(c, ra), a_reg(c, rb))
    } else if (word_is(o, "/")) {
        a_emit3(c, div, a_reg(c, out5), a_reg(c, ra), a_reg(c, rb))
        if (sgn) {                          // le plus petit i8, i16, i32 divisé par -1
            a_normalize(c, out5, t)
        }
    } else if (word_is(o, "%")) {              // a - (a / b) * b
        a_emit3(c, div, a_reg(c, A_X16), a_reg(c, ra), a_reg(c, rb))
        a_emit4(c, "msub", a_reg(c, out5), a_reg(c, A_X16), a_reg(c, rb), a_reg(c, ra))
    } else {
        var mn2: slice<u8> = a_mnemonic(c, op)
        a_emit3(c, mn2, a_reg(c, out5), a_reg(c, ra), a_reg(c, rb))
    }
    return a_val(out5, dest)
}

// a / d, a % d sans udiv : lsr et and par une puissance de deux, sinon le nombre magique
fn a_divide_by_constant(c: ptr<C>, op: u64, lhs: u64, d: u64, t: u64, dest: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var rem: u64 = 0
    var o: slice<u8> = text_of(p, op)
    if (word_is(o, "%")) {
        rem = 1
    }
    var pow2: u64 = 0
    if ((d & (d - 1)) == 0) {
        pow2 = 1
    }
    if (pow2 == 1 && rem == 1) {
        return a_binop(c, word_ref(p, "&"), lhs, imm_node(p, d - 1, 0), t, dest)
    }
    var a: u64 = a_value(c, lhs, t, NONE)
    a_release(c, a)
    var out: u64 = a_dest(c, dest)
    var ra: u64 = a & 0xFFFF
    if (pow2 == 1) {
        var k: u64 = 0
        while ((d >> k) != 1) {
            k += 1
        }
        a_emit3(c, "lsr", a_reg(c, out), a_reg(c, ra), a_imm(c, k))
        return a_val(out, dest)
    }
    var q: u64 = out
    if (rem == 1) {
        q = A_X16
    }
    var m: u64 = 0
    var shift: u64 = 0
    var short: bool = 0
    if (a_bits(c, t) <= 32) {
        short = a_magic32(d, &m, &shift)
    }
    if (short) {                               // un produit sur 64 bits par un nombre de 32 bits
        a_constant(c, m, A_X16)
        a_emit3(c, "mul", a_reg(c, q), a_reg(c, ra), a_reg(c, A_X16))
        a_emit3(c, "lsr", a_reg(c, q), a_reg(c, q), a_imm(c, 32 + shift))
    } else {
        var fixup: u64 = magic_divisor(d, &m, &shift)
        a_constant(c, m, A_X16)
        if (fixup == 1) {                      // t = high(a * m), q = (((a - t) >> 1) + t) >> (p - 1)
            a_emit3(c, "umulh", a_reg(c, A_X16), a_reg(c, ra), a_reg(c, A_X16))
            a_emit3(c, "sub", a_reg(c, A_X17), a_reg(c, ra), a_reg(c, A_X16))
            a_emit3(c, "lsr", a_reg(c, A_X17), a_reg(c, A_X17), a_imm(c, 1))
            a_emit3(c, "add", a_reg(c, q), a_reg(c, A_X17), a_reg(c, A_X16))
            shift -= 1
        } else {
            a_emit3(c, "umulh", a_reg(c, q), a_reg(c, ra), a_reg(c, A_X16))
        }
        if (shift != 0) {
            a_emit3(c, "lsr", a_reg(c, q), a_reg(c, q), a_imm(c, shift))
        }
    }
    if (rem == 1) {                            // a - q * d
        a_constant(c, d, A_X17)
        a_emit4(c, "msub", a_reg(c, out), a_reg(c, q), a_reg(c, A_X17), a_reg(c, ra))
    }
    return a_val(out, dest)
}

// --- les conditions ----------------------------------------------------------------------------

// b.cc d'une comparaison ; sgn (signée) : lt le gt ge ; inverse : la condition contraire
fn a_cc(op: slice<u8>, sgn: u64, inverse: u64) -> slice<u8> {
    var ops: slice<u8> = "==!=< <=> >="
    var direct: slice<u8> = "b.eqb.neb.lob.lsb.hib.hs"
    var inverted: slice<u8> = "b.neb.eqb.hsb.hib.lsb.lo"
    if (sgn == 1) {
        direct = "b.eqb.neb.ltb.leb.gtb.ge"
        inverted = "b.neb.eqb.geb.gtb.leb.lt"
    }
    var names: slice<u8> = direct
    if (inverse == 1) {
        names = inverted
    }
    for (var k: u64 = 0; k < 6; k += 1) {
        var n: u64 = 2
        if (ops[k * 2 + 1] == ' ') {
            n = 1
        }
        if (op.len == n && op[0] == ops[k * 2] && (n == 1 || op[1] == ops[k * 2 + 1])) {
            return names[k * 4..k * 4 + 4]
        }
    }
    unsupported("une comparaison inconnue")
    return names[0..4]
}

// cmp des deux côtés ; rend 1 si la comparaison est signée
fn a_compare(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    var left: u64 = a_type(c, lhs)
    var right: u64 = a_type(c, rhs)
    var t: u64 = left
    if (t == NONE) {
        t = right
    }
    if (t == NONE) {
        t = a_u64(c)
    }
    var sgn: u64 = 0
    if (get(p, e, 6) != 0 || (left != NONE && a_signed(c, left)) || (right != NONE && a_signed(c, right))) {
        sgn = 1
    }
    if (left != NONE && right != NONE && a_signed(c, left) != a_signed(c, right)) {
        mixed_signs(c, c[0].line, e)
    }
    var a: u64 = a_value(c, lhs, t, NONE)
    if (is_kind(p, rhs, N_IMM) && get(p, rhs, 3) == 0 && get(p, rhs, 2) < 4096) {
        if ((a & 0xFFFF) == A_ZR) {            // le registre 31 est sp dans cmp #imm
            a = a_temp(c) | A_T
            a_emit2(c, "mov", a_reg(c, a & 0xFFFF), a_reg(c, A_ZR))
        }
        a_emit2(c, "cmp", a_reg(c, a & 0xFFFF), a_imm(c, get(p, rhs, 2)))
        a_release(c, a)
        return sgn
    }
    var rt: u64 = right
    if (rt == NONE) {
        rt = t
    }
    var b: u64 = a_value(c, rhs, rt, NONE)
    a_emit2(c, "cmp", a_reg(c, a & 0xFFFF), a_reg(c, b & 0xFFFF))
    a_release(c, a)
    a_release(c, b)
    return sgn
}

fn a_text(p: ptr<P>, e: u64) -> u64 {
    var m: u64 = mark(p)
    put_expr(p, e)
    return since(p, m)
}

// saute à target quand e vaut when ; && et || s'arrêtent dès que le résultat est connu
fn a_jump(c: ptr<C>, e: u64, target: u64, when: u64, branch: u64) {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NOT) {
        a_jump(c, get(p, e, 4), target, 1 - when, branch)
        return
    }
    if (kd == N_BOOLOP) {
        var both: u64 = 0
        if (op_is(p, e, "&&")) {
            both = 1
        }
        if (both == when) {                    // les deux doivent tenir (&& vrai, || faux)
            var skip: u64 = a_label(c, "skip")
            a_jump(c, get(p, e, 4), skip, 1 - when, branch)
            a_jump(c, get(p, e, 5), target, when, branch)
            a_place(c, skip)
        } else {
            a_jump(c, get(p, e, 4), target, when, branch)
            a_jump(c, get(p, e, 5), target, when, branch)
        }
        return
    }
    if (kd != N_COND) {
        unsupported("une condition hors du premier jalon")
    }
    c[0].line = get(p, e, 1)
    c[0].origin = a_text(p, e)
    var kind: u64 = I_INSTR
    if (branch == 1) {
        kind = I_BR0
        if (when == 1) {
            kind = I_BR1
        }
    }
    var op: slice<u8> = text_of(p, get(p, e, 2))
    var lhs: u64 = get(p, e, 4)
    var rhs: u64 = get(p, e, 5)
    var zero: u64 = 0
    if ((word_is(op, "==") || word_is(op, "!=")) && is_kind(p, rhs, N_IMM) && get(p, rhs, 2) == 0) {
        zero = 1
    }
    if (zero == 1 && !is_kind(p, lhs, N_IMM)) {  // cbz / cbnz : ni cmp, ni drapeaux
        var a: u64 = a_value(c, lhs, NONE, NONE)
        a_release(c, a)
        var eq: u64 = 0
        if (word_is(op, "==")) {
            eq = 1
        }
        var mnemonic: slice<u8> = "cbnz"
        if (eq == when) {
            mnemonic = "cbz"
        }
        var mn: u64 = word_ref(p, mnemonic)
        var m: u64 = mark(p)
        put_ref(p, mn)
        put_byte(p, ' ')
        a_put_operand(p, a_reg(c, a & 0xFFFF))
        put_str(p, ", ")
        put_ref(p, target)
        var text: u64 = since(p, m)
        var clab: u64 = a_lab(c, target)
        set(p, clab, 4, c[0].profile)
        var ops: u64 = a_ops(p, clab, a_reg(c, a & 0xFFFF), NIL, NIL)
        c[0].out = append(p, c[0].out, node(p, kind, c[0].line, mn, text, ops, c[0].origin, P_NONE))
        return
    }
    var sgn: u64 = a_compare(c, e)
    var inverse: u64 = 1 - when
    var bname: slice<u8> = a_cc(op, sgn, inverse)
    var blab: u64 = a_lab(c, target)
    set(p, blab, 4, c[0].profile)
    c[0].out = append(p, c[0].out, a_instr(c, kind, bname, blab))
}

// une comparaison de deux constantes qui tient (syntax.is_always)
fn a_always(p: ptr<P>, e: u64) -> bool {
    if (get(p, e, 0) != N_COND || !is_kind(p, get(p, e, 4), N_IMM) || !is_kind(p, get(p, e, 5), N_IMM)) {
        return 0
    }
    var l: u64 = get(p, e, 4)
    var r: u64 = get(p, e, 5)
    var lneg: u64 = get(p, l, 3)
    var rneg: u64 = get(p, r, 3)
    var less: u64 = 0                          // l < r
    if (lneg != rneg) {
        less = lneg
    } else if (get(p, l, 2) < get(p, r, 2)) {
        less = 1
    }
    var equal: u64 = 0
    if (lneg == rneg && get(p, l, 2) == get(p, r, 2)) {
        equal = 1
    }
    var op: slice<u8> = text_of(p, get(p, e, 2))
    if (word_is(op, "==")) {
        return equal == 1
    }
    if (word_is(op, "!=")) {
        return equal == 0
    }
    if (word_is(op, "<")) {
        return less == 1
    }
    if (word_is(op, "<=")) {
        return less == 1 || equal == 1
    }
    if (word_is(op, ">")) {
        return less == 0 && equal == 0
    }
    return less == 0
}

fn a_u64(c: ptr<C>) -> u64 {
    return word_ref(c[0].p, "u64")
}

fn a_bits(c: ptr<C>, t: u64) -> u64 {
    var b: u64 = int_bits(c[0].p, t)
    if (b == 0) {
        return 64
    }
    return b
}

fn a_signed(c: ptr<C>, t: u64) -> bool {
    if (t == NONE) {
        return 0
    }
    var k: slice<u8> = text_of(c[0].p, t)
    return k[0] == 'i'
}

fn a_same_kind(c: ptr<C>, a: u64, b: u64) -> bool {
    if (a == NONE || b == NONE) {
        return a == b
    }
    return same_text(c[0].p, a, b)
}

// le type d'une expression, ou NONE (une constante)
fn a_type(c: ptr<C>, e: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var v: u64 = vindex(c, get(p, e, 2))
        if (v == NONE) {
            return NONE
        }
        return c[0].vkind[v]
    }
    if (kd == N_CONVERT) {
        return get(p, e, 2)
    }
    if (kd == N_INDEX) {
        return index_elem(c, e)
    }
    if (kd == N_FNCALL) {
        var f: u64 = fn_node(p, c[0].m, get(p, e, 2))
        if (f == NIL) {
            return NONE
        }
        return get(p, f, 3)
    }
    if (kd == N_BINOP) {
        var a: u64 = a_type(c, get(p, e, 4))
        var b: u64 = a_type(c, get(p, e, 5))
        var o: slice<u8> = text_of(p, get(p, e, 2))
        if (word_is(o, "<<") || word_is(o, ">>") || a == NONE || b == NONE) {
            if (a != NONE) {
                return a
            }
            return b
        }
        if (a_bits(c, a) < a_bits(c, b)) {
            return b
        }
        return a
    }
    return NONE
}

// rien de plus large que t n'est lu sans conversion (_Fn.check)
fn a_check(c: ptr<C>, e: u64, t: u64) {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, e, 0)
    if (kd != N_NAME && kd != N_CONVERT && kd != N_FNCALL && kd != N_INDEX) {
        return
    }
    var src: u64 = a_type(c, e)
    if (src == NONE) {
        return
    }
    if (a_bits(c, src) > a_bits(c, t)) {
        unsupported("une valeur plus large que sa destination, sans conversion")
    }
}

// une constante comme une valeur de t la tient : sa largeur, étendue à 64 bits (_fit)
fn a_fit(c: ptr<C>, v: u64, t: u64) -> u64 {
    var w: u64 = a_bits(c, t)
    if (w == 64) {
        return v
    }
    var x: u64 = v & ((1 << w) - 1)
    if (a_signed(c, t) && (x >> (w - 1)) == 1) {
        x = x | (0xFFFFFFFFFFFFFFFF << w)
    }
    return x
}

// ramené à la largeur de t, étendu à 64 bits : ce qu'une valeur étroite est au repos
fn a_normalize(c: ptr<C>, r: u64, t: u64) {
    var w: u64 = a_bits(c, t)
    if (w == 64 || r == A_ZR) {
        return
    }
    var p: ptr<P> = c[0].p
    if (t != NONE) {
        var tk: slice<u8> = text_of(p, t)
        if (word_is(tk, "bool")) {             // 0 ou 1 : rien à étendre
            return
        }
    }
    if (a_signed(c, t)) {
        var mn: slice<u8> = "sxtw"
        if (w == 8) {
            mn = "sxtb"
        } else if (w == 16) {
            mn = "sxth"
        }
        a_emit2(c, mn, a_reg(c, r), reg_op(p, r, 32))
    } else if (w == 32) {
        a_emit2(c, "mov", reg_op(p, r, 32), reg_op(p, r, 32))
    } else {
        var un: slice<u8> = "uxth"
        if (w == 8) {
            un = "uxtb"
        }
        a_emit2(c, un, reg_op(p, r, 32), reg_op(p, r, 32))
    }
}

// une variable étroite écrite d'une valeur d'un autre type : étendue à nouveau (narrowed)
fn a_narrowed(c: ptr<C>, r: u64, t: u64, e: u64) {
    var src: u64 = a_type(c, e)
    if (a_bits(c, t) < 64 && src != NONE && !a_same_kind(c, src, t)) {
        a_normalize(c, r, t)
    }
}

fn a_carry(c: ptr<C>, op: u64) -> bool {
    var o: slice<u8> = text_of(c[0].p, op)
    return word_is(o, "+") || word_is(o, "-") || word_is(o, "*") || word_is(o, "<<")
}

fn a_convert(c: ptr<C>, to: u64, arg: u64, dest: u64) -> u64 {
    if (int_bits(c[0].p, to) == 0) {
        unsupported("une conversion hors des entiers")
    }
    var src: u64 = a_type(c, arg)
    if (src == NONE) {
        src = a_u64(c)
    }
    var v: u64 = a_value(c, arg, src, dest)
    var tw: u64 = a_bits(c, to)
    var other_sign: u64 = 0
    if (a_signed(c, to) != a_signed(c, src)) {
        other_sign = 1
    }
    if (tw < 64 && (tw < a_bits(c, src) || other_sign == 1)) {
        if ((v & A_T) == 0 && (v & 0xFFFF) != dest) {  // le registre d'une variable : étendue dans un autre
            var out: u64 = a_dest(c, dest)
            a_emit2(c, "mov", a_reg(c, out), a_reg(c, v & 0xFFFF))
            v = a_val(out, dest)
        }
        a_normalize(c, v & 0xFFFF, to)
    }
    return v
}

fn a_masked(p: ptr<P>, e: u64, mask: u64) -> u64 {
    if (is_kind(p, e, N_BINOP) && op_is(p, e, "&") && imm_is(p, get(p, e, 5), mask)) {
        return get(p, e, 4)
    }
    return NIL
}

// k, de k ou u32(k) : ses bits bas sont ceux de k (exprs.turning.count), ou NIL
fn a_count(p: ptr<P>, e: u64) -> u64 {
    var x: u64 = e
    while (x != NIL && is_kind(p, x, N_CONVERT) && int_bits(p, get(p, x, 2)) != 0) {
        x = get(p, x, 4)
    }
    if (x != NIL && is_kind(p, x, N_NAME)) {
        return x
    }
    return NIL
}

// (x << (k & w-1)) | (x >> ((w - k) & w-1)), dans un sens ou l'autre (exprs.turning) :
// le côté de k (main), son compte dans count ; NIL sinon
fn a_turning(p: ptr<P>, lhs: u64, rhs: u64, width: u64, count: ptr<u64>) -> u64 {
    for (var turn: u64 = 0; turn < 2; turn += 1) {
        var main: u64 = lhs
        var other: u64 = rhs
        if (turn == 1) {
            main = rhs
            other = lhs
        }
        if (!is_kind(p, main, N_BINOP) || !is_kind(p, other, N_BINOP)) {
            continue
        }
        var mo: slice<u8> = text_of(p, get(p, main, 2))
        var oo: slice<u8> = text_of(p, get(p, other, 2))
        var ml: u64 = 0
        if (word_is(mo, "<<")) {
            ml = 1
        } else if (!word_is(mo, ">>")) {
            continue
        }
        var ol: u64 = 0
        if (word_is(oo, "<<")) {
            ol = 1
        } else if (!word_is(oo, ">>")) {
            continue
        }
        var a: u64 = get(p, main, 4)
        var b: u64 = get(p, other, 4)
        if (ml == ol || !is_kind(p, a, N_NAME) || !is_kind(p, b, N_NAME) || !same_text(p, get(p, a, 2), get(p, b, 2))) {
            continue
        }
        var k: u64 = a_masked(p, get(p, main, 5), width - 1)
        var left: u64 = a_masked(p, get(p, other, 5), width - 1)
        if (k == NIL || left == NIL || !is_kind(p, left, N_BINOP) || !op_is(p, left, "-") || !imm_is(p, get(p, left, 4), width)) {
            continue
        }
        var inner: u64 = a_masked(p, get(p, left, 5), width - 1)
        if (inner == NIL) {
            inner = get(p, left, 5)
        }
        var n: u64 = a_count(p, k)
        var n2: u64 = a_count(p, inner)
        if (n != NIL && n2 != NIL && same_text(p, get(p, n, 2), get(p, n2, 2))) {
            count[0] = n
            return main
        }
    }
    return NIL
}

fn a_view(p: ptr<P>, r: u64, narrow: u64) -> u64 {
    if (narrow == 1) {
        return reg_op(p, r, 32)
    }
    return reg_op(p, r, 64)
}

// (m, p) d'une division sur 32 bits au plus : n / d == (n * m) >> (32 + p), m < 2^32 (magic_divisor_32)
fn a_magic32(d: u64, m: ptr<u64>, shift: ptr<u64>) -> bool {
    for (var k: u64 = 0; k < 32; k += 1) {
        var top: u64 = 1 << (32 + k)
        var q: u64 = top / d
        var r: u64 = top - q * d
        var mm: u64 = q
        if (r != 0) {
            mm = q + 1
        }
        if ((mm >> 32) != 0) {
            return 0
        }
        if (mm * d - top <= (1 << k)) {
            m[0] = mm
            shift[0] = k
            return 1
        }
    }
    return 0
}

// (m, p) d'une division signée par d >= 3, pas une puissance de deux (magic_divisor_signed)
fn a_magic_signed(d: u64, width: u64, m: ptr<u64>, shift: ptr<u64>) {
    for (var k: u64 = 0; k < width; k += 1) {
        var qh: u64 = 0
        var ql: u64 = 0
        var r: u64 = 0
        if (width == 32) {
            var top: u64 = 1 << (32 + k)
            ql = top / d
            r = top - ql * d
        } else {
            r = udiv128(1 << k, 0, d, &qh, &ql)    // 2^(64+k) / d
        }
        // m = q + 1 ; m * d - 2^(w+k) = d - r
        if (d - r <= (1 << (k + 1))) {
            m[0] = ql + 1
            shift[0] = k
            return
        }
    }
    unsupported("un diviseur signé sans nombre magique")
}

// a / d, a % d signés, tronqués comme sdiv, sans lui (divide_signed_by_constant)
fn a_divide_signed_by_constant(c: ptr<C>, op: u64, lhs: u64, dv: u64, dneg: u64, t: u64, dest: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var rem: u64 = 0
    var o: slice<u8> = text_of(p, op)
    if (word_is(o, "%")) {
        rem = 1
    }
    var a: u64 = a_value(c, lhs, t, NONE)
    a_release(c, a)
    var out: u64 = a_dest(c, dest)
    var ra: u64 = a & 0xFFFF
    var size: u64 = dv
    if (dneg != 0) {
        size = 0 - dv
    }
    if (size == 1) {
        if (rem == 1) {
            a_emit2(c, "mov", a_reg(c, out), a_reg(c, A_ZR))
        } else if (dneg != 0) {
            a_emit3(c, "sub", a_reg(c, out), a_reg(c, A_ZR), a_reg(c, ra))
            a_normalize(c, out, t)             // -(-128)
        } else if (out != ra) {
            a_emit2(c, "mov", a_reg(c, out), a_reg(c, ra))
        }
        return a_val(out, dest)
    }
    if ((size & (size - 1)) == 0) {
        var k: u64 = 0
        while ((size >> k) != 1) {
            k += 1
        }
        var from: u64 = ra
        if (k > 1) {
            a_emit3(c, "asr", a_reg(c, A_X16), a_reg(c, ra), a_imm(c, 63))
            from = A_X16
        }
        a_emit3(c, "lsr", a_reg(c, A_X16), a_reg(c, from), a_imm(c, 64 - k))
        a_emit3(c, "add", a_reg(c, A_X16), a_reg(c, ra), a_reg(c, A_X16))
        if (rem == 1) {                        // a - (a arrondi vers 0 à un multiple de d)
            a_emit3(c, "lsr", a_reg(c, A_X16), a_reg(c, A_X16), a_imm(c, k))
            a_emit3(c, "lsl", a_reg(c, A_X16), a_reg(c, A_X16), a_imm(c, k))
            a_emit3(c, "sub", a_reg(c, out), a_reg(c, ra), a_reg(c, A_X16))
        } else {
            a_emit3(c, "asr", a_reg(c, out), a_reg(c, A_X16), a_imm(c, k))
            if (dneg != 0) {
                a_emit3(c, "sub", a_reg(c, out), a_reg(c, A_ZR), a_reg(c, out))
            }
        }
        return a_val(out, dest)
    }
    var m: u64 = 0
    var shift: u64 = 0
    if (a_bits(c, t) <= 32 && size < (1 << 31)) {
        a_magic_signed(size, 32, &m, &shift)
        a_constant(c, m, A_X16)
        a_emit3(c, "mul", a_reg(c, A_X16), a_reg(c, ra), a_reg(c, A_X16))
        shift += 32
    } else {
        a_magic_signed(size, 64, &m, &shift)
        a_constant(c, m, A_X16)
        a_emit3(c, "smulh", a_reg(c, A_X16), a_reg(c, ra), a_reg(c, A_X16))
        if ((m >> 63) == 1) {                  // lu comme m - 2^64 : un a de moins
            a_emit3(c, "add", a_reg(c, A_X16), a_reg(c, A_X16), a_reg(c, ra))
        }
    }
    if (shift != 0) {
        a_emit3(c, "asr", a_reg(c, A_X16), a_reg(c, A_X16), a_imm(c, shift))
    }
    a_emit3(c, "asr", a_reg(c, A_X17), a_reg(c, ra), a_imm(c, 63))
    if (rem == 0) {
        if (dneg == 0) {
            a_emit3(c, "sub", a_reg(c, out), a_reg(c, A_X16), a_reg(c, A_X17))
        } else {
            a_emit3(c, "sub", a_reg(c, out), a_reg(c, A_X17), a_reg(c, A_X16))
        }
        return a_val(out, dest)
    }
    a_emit3(c, "sub", a_reg(c, A_X16), a_reg(c, A_X16), a_reg(c, A_X17))
    a_constant(c, size, A_X17)
    a_emit4(c, "msub", a_reg(c, out), a_reg(c, A_X16), a_reg(c, A_X17), a_reg(c, ra))
    return a_val(out, dest)
}

// --- les instructions du langage ---------------------------------------------------------------

// str(stmt)
fn a_stmt_text(p: ptr<P>, st: u64) -> u64 {
    if (get(p, st, 0) == N_INSTR) {            // str(Instr) : rbit k, x
        return instr_text(p, st)
    }
    var m: u64 = mark(p)
    var kd: u64 = get(p, st, 0)
    if (kd == N_VARDECL) {
        put_str(p, "var ")
        put_ref(p, get(p, st, 2))
        put_str(p, ": ")
        put_ref(p, get(p, st, 3))
        if (get(p, st, 4) != NIL) {
            put_str(p, " = ")
            put_expr(p, get(p, st, 4))
        }
    } else if (kd == N_ASSIGN && is_kind(p, get(p, st, 4), N_VALUES) && get(p, get(p, st, 4), 4) != NIL) {
        var vi: u64 = get(p, get(p, st, 4), 4)     // q, r = divmod(a, b) : sans parenthèses
        while (vi != NIL) {
            put_expr(p, vi)
            if (get(p, vi, 7) != NIL) {
                put_str(p, ", ")
            }
            vi = get(p, vi, 7)
        }
        put_str(p, " = ")
        put_expr(p, get(p, st, 5))
    } else if (kd == N_ASSIGN && is_kind(p, get(p, st, 4), N_VALUES) && get(p, get(p, st, 4), 4) == NIL) {
        put_expr(p, get(p, st, 5))             // atomic_add(c[i], 1), fence() : str(Assign)
    } else if (kd == N_ASSIGN && copy_assign(p, st)) {
        put_str(p, "@copy ")
        put_expr(p, get(p, st, 4))
        put_str(p, " = ")
        put_expr(p, get(p, st, 5))
    } else if (kd == N_ASSIGN) {
        put_expr(p, get(p, st, 4))
        put_byte(p, ' ')
        put_ref(p, get(p, st, 2))
        put_str(p, "= ")
        put_expr(p, get(p, st, 5))
    } else if (kd == N_RETURN) {
        if (get(p, st, 4) == NIL) {
            put_str(p, "return")
        } else {
            put_str(p, "return ")
            put_expr(p, get(p, st, 4))
        }
    } else if (kd == N_BREAK) {
        put_str(p, "break")
    } else if (kd == N_CONTINUE) {
        put_str(p, "continue")
    } else if (kd == N_CALLSTMT) {
        put_expr(p, get(p, st, 4))
    } else if (kd == N_MODE) {                 // repr(OverflowMode) : str() d'une dataclass
        put_ref(p, get(p, st, 2))
        put_str(p, "(mode='")
        put_ref(p, get(p, st, 3))
        put_str(p, "', line=")
        put_number(p, get(p, st, 1))
        put_byte(p, ')')
    }
    return since(p, m)
}

// &p[i], &p[i].f : l'adresse elle-même, dans un registre (aarch64.lea : add, le décalage dedans)
fn a_lea(c: ptr<C>, idx: u64, dest: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var held: [u64; 4]
    var at: u64 = a_address(c, idx, &held[0], 1)
    a_release(c, held[0])
    a_release(c, held[1])
    a_release(c, held[2])
    a_release(c, held[3])
    var ro: u64 = a_dest(c, dest)
    var ab: u64 = get(p, at, 2)
    if (get(p, at, 5) != NONE) {
        var sc: u64 = get(p, at, 6)
        if (sc > 1) {
            var lg: u64 = 0
            while ((1 << lg) < sc) {
                lg += 1
            }
            var lm2: u64 = mark(p)
            put_str(p, "lsl #")
            put_number(p, lg)
            a_emit4(c, "add", a_reg(c, ro), a_reg(c, ab), a_reg(c, get(p, at, 5)), node(p, O_LABEL, 0, since(p, lm2), 0, 0, 0, 0))
        } else {
            a_emit3(c, "add", a_reg(c, ro), a_reg(c, ab), a_reg(c, get(p, at, 5)))
        }
    } else if (get(p, at, 3) != 0) {
        a_emit3(c, "add", a_reg(c, ro), a_reg(c, ab), a_imm(c, get(p, at, 3)))
    } else if (ab != ro) {
        a_emit2(c, "mov", a_reg(c, ro), a_reg(c, ab))
    }
    return a_val(ro, dest)
}

// @copy p[i] = q[j] : la struct 16 octets à la fois (ldp / stp par x16, x17), puis 8 / 4 / 2 / 1
// (aarch64.copy) ; les adresses d'abord, la source puis la cible ; la première lecture : copy=taille
fn a_struct_copy(c: ptr<C>, target: u64, value: u64) {
    var p: ptr<P> = c[0].p
    var st: u64 = copied_struct(c, target)
    if (copied_struct(c, value) != st) {
        unsupported("@copy entre deux structs différentes")
    }
    var size: u64 = struct_size(p, st)
    c[0].whole = 1
    var src: u64 = a_lea(c, value, NONE)
    var dst: u64 = a_lea(c, target, NONE)
    c[0].whole = 0
    var off: u64 = 0
    var first: u64 = 1
    var k: u64 = 0
    var n: u64 = copy_piece(size, 0, &off)
    while (n != 0) {
        var j: u64 = 0
        while (j < n) {
            var w: u64 = n
            if (w > 16) {
                w = 16
            }
            var sm: u64 = node(p, O_MEM, 0, src & 0xFFFF, off + j, 0, NONE, 1)
            if (first == 1) {
                set(p, sm, 1, size << 16)      // copy=taille (copies_per_iter)
                first = 0
            }
            var dm: u64 = node(p, O_MEM, 0, dst & 0xFFFF, off + j, 0, NONE, 1)
            if (w == 16) {
                a_emit3(c, "ldp", a_reg(c, A_X16), a_reg(c, A_X17), sm)
                a_emit3(c, "stp", a_reg(c, A_X16), a_reg(c, A_X17), dm)
            } else {
                var ld: slice<u8> = "ldr"
                var sd: slice<u8> = "str"
                var bits: u64 = 32
                if (w == 8) {
                    bits = 64
                } else if (w == 2) {
                    ld = "ldrh"
                    sd = "strh"
                } else if (w == 1) {
                    ld = "ldrb"
                    sd = "strb"
                }
                a_emit2(c, ld, reg_op(p, A_X16, bits), sm)
                a_emit2(c, sd, reg_op(p, A_X16, bits), dm)
            }
            j += w
        }
        k += 1
        n = copy_piece(size, k, &off)
    }
    a_release(c, src)
    a_release(c, dst)
}

// l'adresse de p[i] (aarch64.address) : [base, #k] pour une constante, sinon [base, i, lsl #k] ;
// held[0], held[1] : la base et l'indice, à rendre après l'accès
fn a_address(c: ptr<C>, idx: u64, held: ptr<u64>, acc: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var size: u64 = 0                          // le pas d'un élément
    var offset: u64 = 0                        // le déplacement du champ
    var kind: u64 = index_place(c, idx, &size, &offset)
    var access: u64 = int_bits(p, kind) >> 3   // les octets lus ou écrits là (acc : imposés, 0 sinon)
    if (acc != 0) {
        access = acc
    }
    var bn: u64 = node(p, N_NAME, get(p, idx, 1), get(p, idx, 2), 0, 0, 0, 0)
    var base: u64 = A_FP                       // un tableau local : x29, son décalage au déplacement
    var la: u64 = arr_index(c, get(p, idx, 2))
    if (la != NONE) {
        offset += c[0].lat[la]
    } else {
        base = a_value(c, bn, a_u64(c), NONE)
    }
    held[0] = base
    held[1] = A_ZR
    held[2] = A_ZR
    held[3] = A_ZR
    var ix: u64 = get(p, idx, 4)
    if (is_kind(p, ix, N_IMM)) {
        var v: u64 = get(p, ix, 2)
        if (get(p, ix, 3) != 0) {
            v = 0 - v
        }
        var disp: u64 = v * size + offset
        if ((disp >> 63) == 0 && disp < 4096 * access && (disp & (access - 1)) == 0) {
            return node(p, O_MEM, 0, base & 0xFFFF, disp, 0, NONE, 1)
        }
        var k: u64 = a_value(c, imm_node(p, disp, disp >> 63), a_u64(c), NONE)
        held[1] = k
        return node(p, O_MEM, 0, base & 0xFFFF, 0, 0, k & 0xFFFF, 1)
    }
    if ((size == access || size == 1) && offset == 0) {  // l'indice mis à l'échelle de l'accès, ou pas du tout
        var i: u64 = a_value(c, ix, a_u64(c), NONE)
        held[1] = i
        return node(p, O_MEM, 0, base & 0xFFFF, 0, 0, i & 0xFFFF, size)
    }
    if (is_kind(p, ix, N_BINOP) && op_is(p, ix, "+") && is_kind(p, get(p, ix, 5), N_IMM)) {
        var n: u64 = get(p, get(p, ix, 5), 2)  // a[i + 4] : la constante va au déplacement
        if (get(p, get(p, ix, 5), 3) != 0) {
            n = 0 - n
        }
        var d: u64 = n * size + offset
        if ((d >> 63) == 0 && d < 4096 * access && (d & (access - 1)) == 0) {
            ix = get(p, ix, 4)
            offset = d
        }
    }
    var pow2: bool = (size & (size - 1)) == 0
    var keyed: bool = 0
    if (is_kind(p, ix, N_NAME)) {
        keyed = a_local(c, bn)
        if (la != NONE) {                      // un tableau local est dans fn.types aussi
            keyed = 1
        }
    }
    if (keyed) {                               // a[i + 4] après a[i] : la même base + i * 4
        for (var j: u64 = 0; j < c[0].nak; j += 1) {
            if (same_text(p, c[0].akb[j], get(p, idx, 2)) && same_text(p, c[0].aki[j], get(p, ix, 2)) && c[0].aks[j] == size) {
                return a_reach(c, c[0].akr[j], offset, access, held)
            }
        }
    }
    var i2: u64 = a_value(c, ix, a_u64(c), NONE)
    held[1] = i2
    var addr: u64 = a_temp(c)
    var lg: u64 = 0
    while ((1 << lg) < size) {
        lg += 1
    }
    if (pow2) {
        var m: u64 = mark(p)
        put_str(p, "lsl #")
        put_number(p, lg)
        var shift: u64 = node(p, O_LABEL, 0, since(p, m), 0, 0, 0, 0)
        a_emit4(c, "add", a_reg(c, addr), a_reg(c, base & 0xFFFF), a_reg(c, i2 & 0xFFFF), shift)
        if (keyed && (i2 & A_T) == 0 && c[0].nafree > 3 && c[0].nak < 8) {  // gardée pour la suite
            c[0].akb[c[0].nak] = get(p, idx, 2)
            c[0].aki[c[0].nak] = get(p, ix, 2)
            c[0].aks[c[0].nak] = size
            c[0].akr[c[0].nak] = addr
            c[0].nak += 1
            return a_reach(c, addr, offset, access, held)
        }
    } else {
        a_constant(c, size, A_X16)
        a_emit4(c, "madd", a_reg(c, addr), a_reg(c, i2 & 0xFFFF), a_reg(c, A_X16), a_reg(c, base & 0xFFFF))
    }
    held[2] = addr | A_T
    return a_reach(c, addr, offset, access, held)
}

// [reg, #offset] quand une instruction le tient (ldr : 0 à 4095 accès, ldur : -256 à 255) ; sinon
// l'adresse dans un registre à elle, add puis [x11] (un champ au-delà de 32 Kio, #794 ; aarch64._reach)
fn a_reach(c: ptr<C>, reg: u64, offset: u64, access: u64, held: ptr<u64>) -> u64 {
    var p: ptr<P> = c[0].p
    if ((offset >> 63) == 0 && (offset < 256 || (offset < 4096 * access && (offset & (access - 1)) == 0))) {
        return node(p, O_MEM, 0, reg, offset, 0, NONE, 1)
    }
    if ((offset >> 63) != 0) {
        if (0 - offset <= 256) {
            return node(p, O_MEM, 0, reg, offset, 0, NONE, 1)
        }
        unsupported("un déplacement négatif au-delà de -256 (add #-n)")
    }
    var far: u64 = a_temp(c)
    if (offset > 4095 && (offset & 4095) != 0) {   // 12 bits, ou 12 bits décalés de 12 (aarch64.emit)
        a_emit3(c, "add", a_reg(c, far), a_reg(c, reg), a_imm(c, offset & (0 - 4096)))
        a_emit3(c, "add", a_reg(c, far), a_reg(c, far), a_imm(c, offset & 4095))
    } else {
        a_emit3(c, "add", a_reg(c, far), a_reg(c, reg), a_imm(c, offset))
    }
    held[3] = far | A_T
    return node(p, O_MEM, 0, far, 0, 0, NONE, 1)
}

// p[i] dans dest, étendu à 64 bits par la lecture elle-même (aarch64.load)
fn a_load(c: ptr<C>, idx: u64, dest: u64) {
    var p: ptr<P> = c[0].p
    var t: u64 = index_elem(c, idx)
    var held: [u64; 4]
    var at: u64 = a_address(c, idx, &held[0], 0)
    var size: u64 = int_bits(p, t) / 8
    var sgn: bool = a_signed(c, t)
    if (size == 8) {
        a_emit2(c, "ldr", a_reg(c, dest), at)
    } else if (size == 4 && !sgn) {
        a_emit2(c, "ldr", reg_op(p, dest, 32), at)   // u32 : une lecture de 32 bits vide le haut
    } else {
        var mn: slice<u8> = "ldrb"
        if (size == 1 && sgn) {
            mn = "ldrsb"
        } else if (size == 2 && !sgn) {
            mn = "ldrh"
        } else if (size == 2) {
            mn = "ldrsh"
        } else if (size == 4) {
            mn = "ldrsw"
        }
        if (sgn) {
            a_emit2(c, mn, a_reg(c, dest), at)
        } else {
            a_emit2(c, mn, reg_op(p, dest, 32), at)
        }
    }
    a_release(c, held[0])
    a_release(c, held[1])
    a_release(c, held[2])
    a_release(c, held[3])
}

// p[i] = e : la valeur, puis l'adresse, str / strb / strh (aarch64.store_index)
fn a_store_index(c: ptr<C>, idx: u64, e: u64) {
    var p: ptr<P> = c[0].p
    var t: u64 = index_elem(c, idx)
    var v: u64 = a_value(c, e, t, NONE)
    var held: [u64; 4]
    var at: u64 = a_address(c, idx, &held[0], 0)
    var size: u64 = int_bits(p, t) / 8
    if (size == 8) {
        a_emit2(c, "str", a_reg(c, v & 0xFFFF), at)
    } else {
        var mn: slice<u8> = "str"
        if (size == 1) {
            mn = "strb"
        } else if (size == 2) {
            mn = "strh"
        }
        a_emit2(c, mn, reg_op(p, v & 0xFFFF, 32), at)
    }
    a_release(c, v)
    a_release(c, held[0])
    a_release(c, held[1])
    a_release(c, held[2])
    a_release(c, held[3])
}

fn a_store(c: ptr<C>, v: u64, e: u64) {
    var t: u64 = c[0].vkind[v]
    if (c[0].vglob[v] != NONE) {               // une globale : la valeur, puis adrp x17 et str à :lo12:
        var g: u64 = a_value(c, e, t, NONE)
        a_emit2(c, "adrp", a_reg(c, A_X17), a_lab(c, c[0].vname[v]))
        a_emit2(c, "str", a_reg(c, g & 0xFFFF), a_mem(c, A_X17, c[0].vname[v], A_SYM))
        a_release(c, g)
        return
    }
    var home: u64 = c[0].vreg[v]
    if (home != NONE) {
        var got: u64 = a_value(c, e, t, home)
        if ((got & 0xFFFF) != home) {
            a_emit2(c, "mov", a_reg(c, home), a_reg(c, got & 0xFFFF))
        }
        a_narrowed(c, home, t, e)
        return
    }
    var r: u64 = a_temp(c)
    a_value(c, e, t, r)
    a_narrowed(c, r, t, e)
    a_emit2(c, "str", a_reg(c, r), a_mem(c, A_FP, a_slot(c, c[0].slot[v]), 0))
    a_release(c, r | A_T)
}

// --- les opérations atomiques (aarch64.atomic) : LSE ----------------------------------------------

// aarch64.ORDERED : l'instruction de chaque opération, par ordre ; "" s'il n'y en a pas
fn a_ordered(fname: slice<u8>, ord: slice<u8>) -> slice<u8> {
    var seq: bool = word_is(ord, "seq_cst")
    var acq: bool = word_is(ord, "acquire")
    var rel: bool = word_is(ord, "release")
    var rlx: bool = word_is(ord, "relaxed")
    if (word_is(fname, "atomic_add")) {
        if (rlx) {
            return "ldadd"
        } else if (acq) {
            return "ldadda"
        } else if (rel) {
            return "ldaddl"
        } else if (seq) {
            return "ldaddal"
        }
    } else if (word_is(fname, "atomic_swap")) {
        if (rlx) {
            return "swp"
        } else if (acq) {
            return "swpa"
        } else if (rel) {
            return "swpl"
        } else if (seq) {
            return "swpal"
        }
    } else if (word_is(fname, "cas")) {
        if (rlx) {
            return "cas"
        } else if (acq) {
            return "casa"
        } else if (rel) {
            return "casl"
        } else if (seq) {
            return "casal"
        }
    } else if (word_is(fname, "atomic_load")) {
        if (rlx || word_is(ord, "consume")) {
            return "ldr"
        } else if (acq) {
            return "ldapr"
        } else if (seq) {
            return "ldar"
        }
    } else if (word_is(fname, "atomic_store")) {
        if (rlx) {
            return "str"
        } else if (rel || seq) {
            return "stlr"
        }
    }
    return ""
}

fn a_atomic(c: ptr<C>, target: u64, op: u64, e: u64) {
    var p: ptr<P> = c[0].p
    var fname: slice<u8> = text_of(p, get(p, e, 2))
    var ord: slice<u8> = text_of(p, get(p, e, 3))
    var result: u64 = NIL
    if (is_kind(p, target, N_NAME)) {
        result = target
    } else if (!is_kind(p, target, N_VALUES) || get(p, target, 4) != NIL) {
        unsupported("le résultat d'une opération atomique ailleurs que dans une variable")
    }
    var o: slice<u8> = text_of(p, op)
    if (o.len > 0) {
        unsupported("le résultat d'une opération atomique dans x op= ...")
    }
    if (word_is(fname, "fence")) {
        if (result != NIL) {
            unsupported("fence() qui rend quelque chose")
        }
        if (word_is(ord, "acquire")) {         // ishld : les lectures avant les lectures et les écritures
            a_emit(c, "dmb", a_lab(c, word_ref(p, "ishld")))
        } else {
            a_emit(c, "dmb", a_lab(c, word_ref(p, "ish")))
        }
        return
    }
    if (word_is(fname, "pause")) {
        if (result != NIL) {
            unsupported("pause() qui rend quelque chose")
        }
        a_emit(c, "yield", NIL)
        return
    }
    var mn: slice<u8> = a_ordered(fname, ord)
    if (mn.len == 0) {
        unsupported("cette opération atomique, ou cet ordre (cas, rc_inc, rc_dec, stack_*)")
    }
    if (word_is(fname, "atomic_store") && result != NIL) {
        unsupported("atomic_store qui rend quelque chose")
    }
    if (word_is(fname, "atomic_load") && result == NIL) {
        unsupported("atomic_load sans variable pour son résultat")
    }
    var cell: u64 = get(p, e, 4)
    if (!is_kind(p, cell, N_INDEX)) {
        unsupported("une opération atomique sur autre chose qu'un élément c[i]")
    }
    var t: u64 = index_elem(c, cell)
    var et: slice<u8> = text_of(p, t)
    if (!word_is(et, "u64") && !word_is(et, "i64")) {
        unsupported("une opération atomique sur un élément qui n'est pas u64 / i64")
    }
    var arg: u64 = get(p, cell, 7)
    while (arg != NIL) {
        if (!is_kind(p, arg, N_NAME) && !is_kind(p, arg, N_IMM)) {
            unsupported("un argument d'opération atomique qui n'est ni une variable ni une constante")
        }
        arg = get(p, arg, 7)
    }
    var rv: u64 = NONE
    if (result != NIL) {
        rv = vindex(c, get(p, result, 2))
        var rk: slice<u8> = text_of(p, c[0].vkind[rv])
        if (word_is(fname, "cas")) {
            if (!word_is(rk, "bool")) {
                unsupported("le résultat de cas dans une variable qui n'est pas un bool")
            }
        } else if (!word_is(rk, "u64") && !word_is(rk, "i64")) {
            unsupported("le résultat d'une opération atomique dans une variable qui n'est pas u64 / i64")
        }
    }
    var held: [u64; 4]
    var at: u64 = a_address(c, cell, &held[0], 1)
    var addr: u64 = NONE
    if (get(p, at, 5) == NONE && get(p, at, 3) == 0) {   // déjà dans un registre : [x9]
        var keep: u64 = NONE
        for (var j: u64 = 0; j < 3; j += 1) {
            if (keep == NONE && held[j] != A_ZR && (held[j] & 0xFFFF) == get(p, at, 2)) {
                keep = j
            }
        }
        if (keep != NONE) {
            addr = held[keep]
            held[keep] = A_ZR
        } else {
            addr = get(p, at, 2)
        }
    } else {                                   // [x9, x10, lsl #3], [x9, #8] : la somme d'abord ([xn] seul)
        a_release(c, held[0])
        a_release(c, held[1])
        a_release(c, held[2])
        a_release(c, held[3])
        held[0] = A_ZR
        held[1] = A_ZR
        held[2] = A_ZR
        held[3] = A_ZR
        var sum: u64 = a_temp(c)
        addr = sum | A_T
        if (get(p, at, 5) != NONE) {
            var sc: u64 = get(p, at, 6)
            if (sc > 1) {
                var lg: u64 = 0
                while ((1 << lg) < sc) {
                    lg += 1
                }
                var m: u64 = mark(p)
                put_str(p, "lsl #")
                put_number(p, lg)
                a_emit4(c, "add", a_reg(c, sum), a_reg(c, get(p, at, 2)), a_reg(c, get(p, at, 5)), node(p, O_LABEL, 0, since(p, m), 0, 0, 0, 0))
            } else {
                a_emit3(c, "add", a_reg(c, sum), a_reg(c, get(p, at, 2)), a_reg(c, get(p, at, 5)))
            }
        } else {
            a_emit3(c, "add", a_reg(c, sum), a_reg(c, get(p, at, 2)), a_imm(c, get(p, at, 3)))
        }
    }
    var vals: [u64; 2]
    var nv: u64 = 0
    var a2: u64 = get(p, cell, 7)
    while (a2 != NIL && nv < 2) {
        vals[nv] = a_value(c, a2, t, NONE)
        nv += 1
        a2 = get(p, a2, 7)
    }
    var home: u64 = NONE
    if (rv != NONE && c[0].vglob[rv] == NONE) {
        home = c[0].vreg[rv]
    }
    var out: u64 = home
    if (out != NONE && (out == (addr & 0xFFFF) || (nv > 0 && out == (vals[0] & 0xFFFF)) || (nv > 1 && out == (vals[1] & 0xFFFF)))) {
        out = NONE
    }
    var mem: u64 = a_mem(c, addr & 0xFFFF, 0, 0)
    var dest: u64 = A_ZR
    if (word_is(fname, "atomic_add") || word_is(fname, "atomic_swap")) {
        if (result != NIL) {
            dest = out
            if (dest == NONE) {
                dest = a_temp(c) | A_T
            }
        }
        a_emit3(c, mn, a_reg(c, vals[0] & 0xFFFF), a_reg(c, dest & 0xFFFF), mem)
        set(p, mem, 1, 1)
    } else if (word_is(fname, "atomic_load")) {
        dest = out
        if (dest == NONE) {
            dest = a_temp(c) | A_T
        }
        a_emit2(c, mn, a_reg(c, dest & 0xFFFF), mem)
        if (word_is(ord, "consume")) {
            set(p, mem, 1, 2)
        } else {
            set(p, mem, 1, 1)
        }
    } else if (word_is(fname, "cas")) {        // x16 : l'attendu entre, l'ancienne valeur sort
        a_emit2(c, "mov", a_reg(c, A_X16), a_reg(c, vals[0] & 0xFFFF))
        a_emit3(c, mn, a_reg(c, A_X16), a_reg(c, vals[1] & 0xFFFF), mem)
        set(p, mem, 1, 1)
        if (result != NIL) {
            dest = out
            if (dest == NONE) {
                dest = a_temp(c) | A_T
            }
            a_emit2(c, "cmp", a_reg(c, A_X16), a_reg(c, vals[0] & 0xFFFF))
            a_emit2(c, "cset", reg_op(p, dest & 0xFFFF, 32), a_lab(c, word_ref(p, "eq")))
        }
    } else {
        a_emit2(c, mn, a_reg(c, vals[0] & 0xFFFF), mem)
        set(p, mem, 1, 1)
    }
    a_release(c, addr)
    a_release(c, held[0])
    a_release(c, held[1])
    a_release(c, held[2])
    a_release(c, held[3])
    for (var k: u64 = 0; k < nv; k += 1) {
        a_release(c, vals[k])
    }
    if (result != NIL && (dest & 0xFFFF) != home) {   // store(result, _InReg(dest))
        a_store_reg(c, rv, dest & 0xFFFF)
        a_release(c, dest | A_T)
    }
}

// la variable v reçoit le registre r (aarch64.store d'un _InReg) : mov, ou par un temporaire vers sa place
fn a_store_reg(c: ptr<C>, v: u64, r: u64) {
    if (c[0].vglob[v] != NONE) {
        unsupported("le résultat d'une opération atomique dans une globale")
    }
    var home: u64 = c[0].vreg[v]
    if (home != NONE) {
        if (r != home) {
            a_emit2(c, "mov", a_reg(c, home), a_reg(c, r))
        }
        return
    }
    var tr: u64 = a_temp(c)
    a_emit2(c, "mov", a_reg(c, tr), a_reg(c, r))
    a_emit2(c, "str", a_reg(c, tr), a_mem(c, A_FP, a_slot(c, c[0].slot[v]), 0))
    a_release(c, tr | A_T)
}

fn a_block(c: ptr<C>, head: u64) {
    var k: u64 = head
    while (k != NIL) {
        a_statement(c, k)
        k = get(c[0].p, k, 7)
    }
}

fn a_statement(c: ptr<C>, st: u64) {
    var p: ptr<P> = c[0].p
    var kd: u64 = get(p, st, 0)
    c[0].line = get(p, st, 1)
    // les adresses gardées ne survivent qu'aux affectations d'autres variables
    if (kd == N_ASSIGN && is_kind(p, get(p, st, 4), N_NAME)) {
        a_forget(c, get(p, get(p, st, 4), 2))
    } else if (kd != N_ASSIGN || !is_kind(p, get(p, st, 4), N_INDEX)) {
        a_forget(c, NONE)
    }
    if (kd == N_IF || kd == N_LOOP || kd == N_GOTO || kd == N_LABEL) {
        c[0].origin = word_ref(p, "")
    } else {
        c[0].origin = a_stmt_text(p, st)
    }
    if (kd == N_VARDECL && arr_index(c, get(p, st, 2)) != NONE) {
        if (get(p, st, 4) != NIL) {
            unsupported("un tableau local avec une valeur")
        }
    } else if (kd == N_VARDECL) {
        if (get(p, st, 4) != NIL) {
            a_store(c, vindex(c, get(p, st, 2)), get(p, st, 4))
        }
    } else if (kd == N_ASSIGN && is_kind(p, get(p, st, 4), N_VALUES) && is_kind(p, get(p, st, 5), N_FNCALL)) {
        a_receive(c, get(p, st, 4), get(p, st, 5))
    } else if (kd == N_ASSIGN && is_kind(p, get(p, st, 5), N_ATOMIC)) {
        a_atomic(c, get(p, st, 4), get(p, st, 2), get(p, st, 5))
        section_mark(c, get(p, st, 5))
    } else if (kd == N_ASSIGN) {
        var target: u64 = get(p, st, 4)
        var aop: slice<u8> = text_of(p, get(p, st, 2))
        if (word_is(aop, "copy")) {
            a_struct_copy(c, target, get(p, st, 5))
            return
        }
        if (is_kind(p, target, N_INDEX)) {    // p[i] = e, p[i] op= e (store_index)
            if (aop.len == 0) {
                a_store_index(c, target, get(p, st, 5))
            } else {
                a_store_index(c, target, node(p, N_BINOP, get(p, st, 1), get(p, st, 2), 0, target, get(p, st, 5), 0))
            }
            return
        }
        if (!is_kind(p, target, N_NAME)) {
            unsupported("une affectation hors du premier jalon")
        }
        var v: u64 = vindex(c, get(p, target, 2))
        if (aop.len == 0) {
            a_store(c, v, get(p, st, 5))
        } else {
            a_store(c, v, node(p, N_BINOP, get(p, st, 1), get(p, st, 2), 0, target, get(p, st, 5), 0))
        }
    } else if (kd == N_RETURN) {
        var tv: u64 = get(p, st, 4)
        if (tv != NIL && get(p, tv, 0) == N_FNCALL && il_mode(p, tv) == 3) {
            a_tail_checked(c, st, tv)
            c[0].atail = 1
            a_call(c, tv)
            c[0].atail = 0
            return
        }
        if (c[0].nrets > 0 || (get(p, st, 4) != NIL && is_kind(p, get(p, st, 4), N_VALUES))) {
            a_return_values(c, get(p, st, 4))  // x0, x1
        } else if (get(p, st, 4) != NIL) {
            var rt: u64 = get(p, c[0].f, 3)
            if (rt == NONE) {
                rt = a_u64(c)
            }
            a_value(c, get(p, st, 4), rt, AR)
            a_narrowed(c, AR, rt, get(p, st, 4))
        }
        if (c[0].aframe == 0) {                // pas d'épilogue à partager : ret sur place
            a_emit(c, "ret", NIL)
        } else {
            a_branch(c, label_ret(c))
        }
    } else if (kd == N_IF && get(p, st, 3) == 4 && get(p, st, 6) == NIL) {
        a_block(c, get(p, st, 5))              // un bloc à part : sans test, sans étiquette
    } else if (kd == N_IF) {
        var other: u64 = a_label(c, "else")
        var end: u64 = a_label(c, "end")
        var orelse: u64 = get(p, st, 6)
        var target2: u64 = end
        if (orelse != NIL) {
            target2 = other
        }
        branch_checked(c, st, normalize(p, get(p, st, 4), 0))
        c[0].profile = get(p, st, 2)
        a_jump(c, get(p, st, 4), target2, 0, 1)
        c[0].profile = NIL
        a_block(c, get(p, st, 5))
        if (orelse != NIL) {
            a_branch(c, end)
            a_place(c, other)
            a_block(c, orelse)
        }
        a_place(c, end)
    } else if (kd == N_LOOP) {
        a_loop(c, st)
    } else if (kd == N_MATCH) {
        a_match(c, st)
    } else if (kd == N_LABEL) {
        a_place(c, user_label(c, get(p, st, 2)))
    } else if (kd == N_GOTO) {
        a_goto(c, st)
    } else if (kd == N_CALLSTMT) {
        a_call(c, get(p, st, 4))
    } else if (kd == N_INSTR && c[0].mixed == 1) {
        a_raw_spilled(c, st)
    } else if (kd == N_MODE) {
        return                                 // overflow(wrap) { } : aucune instruction
    } else if (kd == N_BREAK || kd == N_CONTINUE) {
        if (c[0].depth == 0) {
            unsupported("break hors d'une boucle")
        }
        if (kd == N_BREAK) {
            a_branch(c, c[0].aend[c[0].depth - 1])
        } else {
            a_branch(c, c[0].astep[c[0].depth - 1])
        }
    } else {
        unsupported("une instruction hors du premier jalon (aarch64)")
    }
}

// aarch64.raw_spilled : rbit / clz / rev sur des variables entières ; celles du cadre chargées avant
// dans un temporaire (pas le premier opérande, seulement écrit), le premier rangé après
fn a_raw_spilled(c: ptr<C>, st: u64) {
    var p: ptr<P> = c[0].p
    var mn: slice<u8> = text_of(p, get(p, st, 2))
    if (!(word_is(mn, "rbit") || word_is(mn, "clz") || word_is(mn, "rev"))) {
        unsupported("aarch64 : une instruction écrite autre que rbit, clz, rev (pas encore)")
    }
    var o0: u64 = get(p, st, 4)
    if (o0 == NIL || get(p, o0, 7) == NIL || get(p, get(p, o0, 7), 7) != NIL) {
        unsupported("aarch64 : rbit, clz, rev à deux opérandes (pas encore)")
    }
    var o1: u64 = get(p, o0, 7)
    if (!is_kind(p, o0, N_NAME) || !is_kind(p, o1, N_NAME)) {
        unsupported("aarch64 : une instruction écrite hors des variables (pas encore)")
    }
    var v0: u64 = vindex(c, get(p, o0, 2))
    var v1: u64 = vindex(c, get(p, o1, 2))
    if (v0 == NONE || v1 == NONE || c[0].vglob[v0] != NONE || c[0].vglob[v1] != NONE) {
        unsupported("aarch64 : une instruction écrite hors des variables (pas encore)")
    }
    if (c[0].vaddr[v0] == 1 || c[0].vaddr[v1] == 1) {
        unsupported("aarch64 : une variable dont l'adresse est prise dans une instruction écrite (pas encore)")
    }
    var r0: u64 = c[0].vreg[v0]
    var r1: u64 = c[0].vreg[v1]
    var t0: u64 = NONE                         // waiting : le temporaire de chaque variable du cadre
    var t1: u64 = NONE
    if (r0 == NONE) {
        t0 = a_temp(c)
        r0 = t0
        if (v0 == v1) {
            a_value(c, o1, c[0].vkind[v1], t0)
        }
    }
    if (v1 == v0) {
        r1 = r0
    } else if (r1 == NONE) {
        t1 = a_temp(c)
        r1 = t1
        a_value(c, o1, c[0].vkind[v1], t1)
    }
    a_emit2(c, mn, a_reg(c, r0), a_reg(c, r1))
    if (t0 != NONE) {
        a_emit2(c, "str", a_reg(c, t0), a_mem(c, A_FP, a_slot(c, c[0].slot[v0]), 0))
        a_release(c, t0 | A_T)
    }
    if (t1 != NONE) {
        a_release(c, t1 | A_T)
    }
}

// les registres des résultats : x0 (-> u64), x0 et x1 (-> (a, b))
fn a_nres(c: ptr<C>) -> u64 {
    if (c[0].nrets > 0) {
        return c[0].nrets
    }
    return c[0].has_ret
}

// return (a, b) : chaque valeur dans son registre, x0, x1 (aarch64 : value(item, dest=reg))
fn a_return_values(c: ptr<C>, values: u64) {
    var p: ptr<P> = c[0].p
    if (c[0].nrets == 0 || values == NIL || !is_kind(p, values, N_VALUES)) {
        unsupported("return d'un autre nombre de valeurs que la fonction")
    }
    var ret: u64 = get(p, c[0].f, 3)
    var it: u64 = get(p, values, 4)
    if (count(p, it) != c[0].nrets) {
        unsupported("return (...) d'un autre nombre de valeurs")
    }
    for (var k: u64 = 0; k < c[0].nrets; k += 1) {
        var kt: u64 = ret_kind_at(p, ret, k)
        a_value(c, it, kt, AR + k)
        a_narrowed(c, AR + k, kt, it)
        it = get(p, it, 7)
    }
}

// q, r = f(x) : les résultats sortent d'abord de x0, x1 (en ranger un peut les demander), puis rangés
fn a_receive(c: ptr<C>, target: u64, call: u64) {
    var p: ptr<P> = c[0].p
    var m: ptr<M> = c[0].m
    var g: u64 = fn_index(m, p, get(p, call, 2))
    if (g == NONE || g >= m[0].n) {
        unsupported("a, b = f(x) d'une fonction hors du module")
    }
    var ret: u64 = get(p, m[0].fnode[g], 3)
    var items: u64 = get(p, target, 4)
    var nk: u64 = ret_count(p, ret)
    if (nk < 2 || count(p, items) != nk || nk > 2) {
        unsupported("a, b = f(x) : f n'en rend pas autant")
    }
    var it: u64 = items
    for (var k: u64 = 0; k < nk; k += 1) {
        if (!is_kind(p, it, N_NAME)) {
            unsupported("a, b = f(x) hors des variables (pas encore)")
        }
        var v: u64 = vindex(c, get(p, it, 2))
        if (v == NONE || c[0].vglob[v] != NONE) {
            unsupported("a, b = f(x) dans une globale (pas encore)")
        }
        var kt: u64 = ret_kind_at(p, ret, k)
        if (!same_text(p, c[0].vkind[v], kt)) {
            unsupported("a, b = f(x) : une variable d'un autre type que son résultat (une erreur pour aarch64)")
        }
        it = get(p, it, 7)
    }
    a_call(c, call)
    var held: [u64; 2]
    for (var k: u64 = 0; k < nk; k += 1) {
        held[k] = a_temp(c)
        a_emit2(c, "mov", a_reg(c, held[k]), a_reg(c, AR + k))
    }
    it = items
    for (var k: u64 = 0; k < nk; k += 1) {
        var v: u64 = vindex(c, get(p, it, 2))
        var home: u64 = c[0].vreg[v]
        if (home != NONE) {
            if (home != held[k]) {
                a_emit2(c, "mov", a_reg(c, home), a_reg(c, held[k]))
            }
        } else {
            var r: u64 = a_temp(c)
            a_emit2(c, "mov", a_reg(c, r), a_reg(c, held[k]))
            a_emit2(c, "str", a_reg(c, r), a_mem(c, A_FP, a_slot(c, c[0].slot[v]), 0))
            a_release(c, r | A_T)
        }
        a_release(c, held[k] | A_T)
        it = get(p, it, 7)
    }
}

fn label_ret(c: ptr<C>) -> u64 {
    var p: ptr<P> = c[0].p
    var m: u64 = mark(p)
    put_str(p, ".L")
    put_ref(p, c[0].fname)
    put_str(p, "_ret")
    return since(p, m)
}

// l'aiguillage d'un match (aarch64.py dispatch) ; shared : la table déjà faite (@threaded), NIL
// sinon ; rend la table du br, NIL pour des comparaisons
fn a_dispatch(c: ptr<C>, st: u64, ar: ptr<Arms>, origin: u64, shared: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var vals: ptr<u64> = ar[0].vals
    var varm: ptr<u64> = ar[0].varm
    var nv: u64 = ar[0].nv
    var arm_labels: ptr<u64> = ar[0].labels
    var default: u64 = ar[0].default
    var value: u64 = get(p, st, 4)
    c[0].origin = origin
    var tb: u64 = NIL
    var t: u64 = a_type(c, value)
    if (t == NONE) {
        t = a_u64(c)
    }
    var v: u64 = a_value(c, value, t, NONE)
    var lo: u64 = 0
    var hi: u64 = 0
    var span: u64 = 0
    if (nv > 0) {
        lo = get(p, vals[0], 2)
        hi = get(p, vals[nv - 1], 2)
        span = hi - lo + 1
    }
    var sparse: u64 = 0
    if (nv < MIN_TABLE || span > 2 * nv) {
        sparse = 1
    }
    if (sparse == 1) {
        for (var x: u64 = 0; x < nv; x += 1) {
            var kv: u64 = vals[x]
            if (get(p, kv, 3) == 0 && get(p, kv, 2) < 4096) {
                a_emit2(c, "cmp", a_reg(c, v & 0xFFFF), a_imm(c, get(p, kv, 2)))
            } else {
                var cv: u64 = a_value(c, kv, t, NONE)
                a_emit2(c, "cmp", a_reg(c, v & 0xFFFF), a_reg(c, cv & 0xFFFF))
                a_release(c, cv)
            }
            a_emit(c, "b.eq", a_lab(c, arm_labels[varm[x]]))
        }
        a_emit(c, "b", a_lab(c, default))
        a_release(c, v)
    } else {
        var entries: u64 = masked_entries(p, value)
        var bounded: u64 = 0
        if (entries != 0 && (lo >> 63) == 0 && (hi < entries || (lo == 0 && entries <= span))) {
            bounded = 1
            if (hi < entries) {
                lo = 0
                span = entries
            }
        }
        var idx: u64 = v
        if (lo != 0) {
            a_release(c, v)
            idx = a_temp(c) | A_T
            if ((lo >> 63) == 0 && lo < 4096) {
                a_emit3(c, "sub", a_reg(c, idx & 0xFFFF), a_reg(c, v & 0xFFFF), a_imm(c, lo))
            } else {
                a_constant(c, 0 - lo, A_X16)
                a_emit3(c, "add", a_reg(c, idx & 0xFFFF), a_reg(c, v & 0xFFFF), a_reg(c, A_X16))
            }
        }
        if (bounded == 1) {                    // x & (2^n - 1) : chaque valeur a son entrée
        } else if (span - 1 < 4096) {
            a_emit2(c, "cmp", a_reg(c, idx & 0xFFFF), a_imm(c, span - 1))
            a_emit(c, "b.hi", a_lab(c, default))   // non signé : sous lo, c'est au-dessus de la table aussi
        } else {
            a_constant(c, span - 1, A_X16)
            a_emit2(c, "cmp", a_reg(c, idx & 0xFFFF), a_reg(c, A_X16))
            a_emit(c, "b.hi", a_lab(c, default))
        }
        var targets: u64 = NIL
        var at: u64 = 0
        for (var x: u64 = 0; x < span; x += 1) {
            var goes: u64 = default
            if (at < nv && get(p, vals[at], 2) == lo + x) {
                goes = arm_labels[varm[at]]
                at += 1
            }
            targets = append(p, targets, node(p, O_LABEL, 0, goes, 0, 0, 0, 0))
        }
        var tlabel: u64 = NIL
        if (shared == NIL) {
            tlabel = a_label(c, "table")
            tb = node(p, I_TABLE, 0, tlabel, 0, targets, idx & 0xFFFF, 0)
            c[0].tables = append(p, c[0].tables, node(p, N_NAME, 0, tb, 0, 0, 0, 0))
        } else {                               // @threaded : la même table, lue par un autre br
            tlabel = get(p, shared, 2)
            tb = node(p, I_TABLE, 0, tlabel, 0, get(p, shared, 4), idx & 0xFFFF, 0)
        }
        var lm: u64 = mark(p)
        put_str(p, ":lo12:")
        put_ref(p, tlabel)
        var lo12: u64 = since(p, lm)
        a_emit2(c, "adrp", a_reg(c, A_X16), a_lab(c, tlabel))
        a_emit3(c, "add", a_reg(c, A_X16), a_reg(c, A_X16), a_lab(c, lo12))
        a_emit2(c, "ldrsw", a_reg(c, A_X16 + 1), mem_op(p, A_X16, idx & 0xFFFF, 4, 0, 0))
        a_emit3(c, "add", a_reg(c, A_X16), a_reg(c, A_X16), a_reg(c, A_X16 + 1))
        var jop: u64 = a_reg(c, A_X16)
        set(p, jop, 5, tb)
        set(p, jop, 6, ar[0].jump)
        c[0].out = append(p, c[0].out, node(p, I_INSTR, c[0].line, word_ref(p, "br"), word_ref(p, "br x16"), jop, c[0].origin, P_NONE))
        a_release(c, idx)
    }
    return tb
}

// match (aarch64.py) : l'aiguillage (dispatch), puis chaque bras sous son label, b vers la fin
fn a_match(c: ptr<C>, st: u64) {
    var p: ptr<P> = c[0].p
    var thr: u64 = 0
    var tloop: u64 = NONE
    var tend: u64 = NIL
    if (c[0].thr_match == st) {                // @threaded (aarch64.py threads)
        thr = 1
        tloop = c[0].thr_loop
        tend = c[0].thr_k
        c[0].thr_match = NONE
    }
    var end: u64 = a_label(c, "endmatch")
    var arms: [u64; 256]
    var arm_labels: [u64; 256]
    var na: u64 = 0
    var default: u64 = end
    var a: u64 = get(p, st, 5)
    while (a != NIL) {
        if (na == 256) {
            unsupported("un match de plus de 256 bras")
        }
        arms[na] = a
        arm_labels[na] = a_label(c, "arm")
        if (get(p, a, 4) == NIL && default == end) {
            default = arm_labels[na]
        }
        na += 1
        a = get(p, a, 7)
    }
    var vals: [u64; 1024]
    var varm: [u64; 1024]
    var nv: u64 = 0
    for (var j: u64 = 0; j < na; j += 1) {
        var x: u64 = get(p, arms[j], 4)
        while (x != NIL) {
            if (nv == 1024) {
                unsupported("un match de plus de 1024 valeurs")
            }
            var i: u64 = nv
            while (i > 0 && imm_key(p, vals[i - 1]) > imm_key(p, x)) {
                vals[i] = vals[i - 1]
                varm[i] = varm[i - 1]
                i -= 1
            }
            if (i > 0 && imm_key(p, vals[i - 1]) == imm_key(p, x)) {
                unsupported("un match dont une valeur apparaît deux fois")
            }
            vals[i] = x
            varm[i] = j
            nv += 1
            x = get(p, x, 7)
        }
    }
    var start: u64 = last_of(p, c[0].out)
    var value: u64 = get(p, st, 4)
    var om: u64 = mark(p)
    put_str(p, "match (")
    put_expr(p, value)
    put_byte(p, ')')
    var ar: Arms
    ar.vals = &vals[0]
    ar.varm = &varm[0]
    ar.nv = nv
    ar.labels = &arm_labels[0]
    ar.default = default
    ar.what = 0
    ar.jump = 0
    var shared: u64 = a_dispatch(c, st, &ar, since(p, om), NIL)
    if (start == NIL) {
        mark_dispatch(p, c[0].out, NIL)
    } else {
        mark_dispatch(p, get(p, start, 7), NIL)
    }
    for (var j: u64 = 0; j < na; j += 1) {
        a_place(c, arm_labels[j])
        a_block(c, get(p, arms[j], 5))
        var before: u64 = last_of(p, c[0].out)
        if (thr == 1) {
            a_thread(c, st, tloop, tend, &ar, shared, j)
        } else {
            a_branch(c, end)
        }
        mark_dispatch(p, get(p, before, 7), NIL)
    }
    a_place(c, end)
}

// @threaded, après le bras j (aarch64.py thread) : le latch, le test (sortie s'il est faux, son
// dernier saut loop_test), les instructions avant le match, puis le dispatch par la même table
fn a_thread(c: ptr<C>, st: u64, loop: u64, exit: u64, ar: ptr<Arms>, shared: u64, j: u64) {
    var p: ptr<P> = c[0].p
    a_block(c, get(p, loop, 6))
    var start: u64 = last_of(p, c[0].out)
    a_jump(c, get(p, loop, 4), exit, 0, 0)
    var lastj: u64 = NIL
    var x: u64 = c[0].out
    if (start != NIL) {
        x = get(p, start, 7)
    }
    while (x != NIL) {
        var o: u64 = get(p, x, 4)
        if (get(p, x, 0) != I_LABEL && o != NIL && get(p, o, 0) == O_LABEL && !mnemonic_is(p, x, "b")) {
            lastj = x
        }
        x = get(p, x, 7)
    }
    if (lastj != NIL) {
        set(p, get(p, lastj, 4), 5, 1)         // loop_test
    }
    var s: u64 = get(p, loop, 5)
    while (s != NIL && s != st) {
        if (get(p, s, 0) == N_VARDECL) {
            if (get(p, s, 4) != NIL) {
                var name: u64 = node(p, N_NAME, get(p, s, 1), get(p, s, 2), 0, 0, 0, 0)
                a_statement(c, node(p, N_ASSIGN, get(p, s, 1), word_ref(p, ""), 0, name, get(p, s, 4), 0))
            }
        } else {
            a_statement(c, s)
        }
        s = get(p, s, 7)
    }
    var om: u64 = mark(p)
    put_str(p, "match (")
    put_expr(p, get(p, st, 4))
    put_str(p, ") ; copie après le bras ")
    put_number(p, j)
    a_dispatch(c, st, ar, since(p, om), shared)
}

// goto (v) [a, b] (aarch64.py) : l'aiguillage vers des étiquettes ; une valeur hors de la liste continue après
fn a_goto(c: ptr<C>, st: u64) {
    var p: ptr<P> = c[0].p
    var after: u64 = a_label(c, "goto")
    var vals: [u64; 256]
    var varm: [u64; 256]
    var targets: [u64; 256]
    var n: u64 = 0
    var x: u64 = get(p, st, 5)
    while (x != NIL) {
        if (n == 256) {
            unsupported("un goto vers plus de 256 étiquettes")
        }
        vals[n] = node(p, N_IMM, 0, n, 0, 0, 0, 0)
        varm[n] = n
        targets[n] = user_label(c, get(p, x, 2))
        n += 1
        x = get(p, x, 7)
    }
    var ar: Arms
    ar.vals = &vals[0]
    ar.varm = &varm[0]
    ar.nv = n
    ar.labels = &targets[0]
    ar.default = after
    ar.what = 1
    ar.jump = 0
    if (c[0].depth > 0) {
        ar.jump = 1
    }
    var start: u64 = last_of(p, c[0].out)
    var om: u64 = mark(p)
    put_str(p, "goto (")
    put_expr(p, get(p, st, 4))
    put_byte(p, ')')
    a_dispatch(c, st, &ar, since(p, om), NIL)
    if (start == NIL) {
        mark_dispatch(p, c[0].out, NIL)
    } else {
        mark_dispatch(p, get(p, start, 7), NIL)
    }
    a_place(c, after)
}

// un IrLoop : son corps, puis le test qui revient à son début
fn a_loop(c: ptr<C>, st: u64) {
    var p: ptr<P> = c[0].p
    var top: u64 = a_label(c, "loop")
    var step: u64 = a_label(c, "next")
    var end: u64 = a_label(c, "done")
    var outer: u64 = c[0].out
    c[0].out = NIL
    if (c[0].depth == 32) {
        unsupported("plus de 32 boucles imbriquées")
    }
    c[0].aend[c[0].depth] = end
    c[0].astep[c[0].depth] = step
    c[0].depth += 1
    var src_last: u64 = last_of(p, get(p, st, 5))
    var threaded: u64 = 0
    var saved_m: u64 = c[0].thr_match
    var saved_l: u64 = c[0].thr_loop
    var saved_k: u64 = c[0].thr_k
    if (get(p, st, 3) == 1 && src_last != NIL && get(p, src_last, 0) == N_MATCH) {
        threaded = 1                           // @threaded : le match recopie son dispatch après chaque bras
        c[0].thr_match = src_last
        c[0].thr_loop = st
        c[0].thr_k = end
    }
    a_block(c, get(p, st, 5))
    c[0].thr_match = saved_m
    c[0].thr_loop = saved_l
    c[0].thr_k = saved_k
    c[0].depth -= 1
    var switch: u64 = 0
    if (threaded == 0 && src_last != NIL && get(p, src_last, 0) == N_MATCH) {
        switch = 1
        var first: u64 = c[0].out
        while (first != NIL && !(instr_kind(p, first) && is_dispatch(p, first))) {
            first = get(p, first, 7)
        }
        if (first != NIL) {
            mark_dispatch(p, c[0].out, first)
        }
    }
    var tail_from: u64 = last_of(p, c[0].out)
    a_place(c, step)
    a_block(c, get(p, st, 6))
    var cond: u64 = get(p, st, 4)
    if (a_always(p, cond)) {                   // quitté par return ou break : un saut sans condition
        var at: u64 = get(p, cond, 1)
        if (at == 0) {
            at = get(p, st, 1)
        }
        if (at != 0) {
            c[0].line = at
        }
        c[0].origin = word_ref(p, "début de boucle")
        a_branch(c, top)
    } else {
        a_jump(c, cond, top, 1, 0)
    }
    if (switch == 1) {                         // ... et le latch et le test
        if (tail_from == NIL) {
            mark_dispatch(p, c[0].out, NIL)
        } else {
            mark_dispatch(p, get(p, tail_from, 7), NIL)
        }
    }
    var inner: u64 = c[0].out
    c[0].out = outer
    var line: u64 = get(p, st, 1)
    if (line == 0) {
        line = c[0].line
    }
    check_expects(p, st)
    c[0].out = append(p, c[0].out, node(p, I_LOOP, line, top, loop_role(p, st), inner, loop_expects(p, st), 0))
    a_place(c, end)
}

// --- les registres des variables (homes.assign) ------------------------------------------------

// vivantes quelque part en même temps ; `var b = a`, a morte là : le même registre
fn a_meet(c: ptr<C>, a: u64, b: u64) -> bool {
    if (c[0].nolive == 1) {                    // sans durées de vie (un goto) : chacune son registre
        return 1
    }
    var lo: u64 = 0
    var hi: u64 = 0
    var n: u64 = pieces_meet(c, a, b, &lo, &hi)
    if (n == 1 && lo == hi) {
        if (ends_at(c, a, lo) && starts_at(c, b, lo) && c[0].acopy[b] == a) {
            return 0
        }
        if (ends_at(c, b, lo) && starts_at(c, a, lo) && c[0].acopy[a] == b) {
            return 0
        }
    }
    return n != 0
}

fn a_taken(c: ptr<C>, r: u64) -> bool {
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vreg[v] == r) {
            return 1
        }
    }
    return 0
}

fn a_arrives(c: ptr<C>, r: u64) -> bool {
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 1 && c[0].aarr[v] == r) {
            return 1
        }
    }
    return 0
}

// les registres que v peut prendre, le moins cher d'abord (homes.assign : choices)
fn a_choices(c: ptr<C>, v: u64, out: slice<u64>) -> u64 {
    var n: u64 = 0
    if (a_across(c, v)) {                      // vivante à travers un appel : x19 à x28 seulement
    } else if (c[0].vparam[v] == 1) {                 // déplacé à l'entrée : les autres sont encore où ils arrivent
        var own: u64 = c[0].aarr[v]
        for (var k: u64 = 0; k < c[0].naints; k += 1) {
            if (c[0].aints[k] == own) {
                out[n] = own
                n += 1
            }
        }
        for (var k: u64 = 0; k < c[0].naints; k += 1) {
            var r: u64 = c[0].aints[k]
            if (r != own && !a_arrives(c, r)) {
                out[n] = r
                n += 1
            }
        }
    } else {
        for (var k: u64 = 0; k < c[0].naints; k += 1) {
            out[n] = c[0].aints[k]
            n += 1
        }
    }
    for (var pass: u64 = 0; pass < 2; pass += 1) {   // un registre déjà sauvé avant un nouveau
        for (var k: u64 = 19; k < 29; k += 1) {
            var used: u64 = 0
            if (a_taken(c, AR + k)) {
                used = 1
            }
            if (used == 1 - pass) {
                out[n] = AR + k
                n += 1
            }
        }
    }
    return n
}

// vivante avant et après un appel (par le flot)
fn a_across(c: ptr<C>, v: u64) -> bool {
    if (c[0].nolive == 1) {
        return c[0].calling == 1
    }
    var s: slice<u64> = vec_slice(u64, &c[0].calls)
    for (var j: u64 = 0; j < s.len; j += 2) {
        if ((vget(&c[0].came, s[j]) & vget(&c[0].goes, s[j]) & (1 << v)) != 0) {
            return 1
        }
    }
    return 0
}

// sans durées de vie (aarch64.py declare, fn.shared None) : dans l'ordre des déclarations, une feuille
// prend le registre d'arrivée d'un paramètre, puis x8, x7... (leaf_pool), puis x15, x14 (spare) ;
// sinon x19, x20... ; trop de variables : les plus utilisées d'abord (_register_choice), la pile
fn a_fallback(c: ptr<C>, spare: u64) {
    var leaf: u64 = 1 - c[0].calling
    var home: [u64; 64]
    var pool: [u64; 16]
    var npool: u64 = 0
    var nhome: u64 = 0
    var taken: u64 = 0
    var np: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        home[v] = NONE
        c[0].vreg[v] = NONE
        if (leaf == 1 && c[0].vparam[v] == 1 && np < 8) {
            taken = taken | (1 << np)
            if (np >= a_nres(c) && c[0].vaddr[v] == 0) {
                home[v] = AR + np
                nhome += 1
            }
            np += 1
        }
    }
    var spare_left: u64 = 0
    if (leaf == 1) {
        for (var r: u64 = 0; r < 9; r += 1) {  // arg_gpr puis x8, sans ceux des paramètres ni du résultat
            if ((taken & (1 << r)) == 0 && r >= a_nres(c)) {
                pool[npool] = AR + r
                npool += 1
            }
        }
        spare_left = spare
    }
    var gprs: u64 = 10
    if (leaf == 1) {
        gprs = 10 + nhome + npool + spare
    }
    var count: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vglob[v] == NONE && c[0].vaddr[v] == 0) {
            count += 1
        }
    }
    var allowed: u64 = 0xFFFFFFFFFFFFFFFF
    if (count > gprs) {                        // les plus utilisées, les premières déclarées à égalité
        var ranked: [u64; 64]
        var nr: u64 = 0
        for (var v: u64 = 0; v < c[0].nv; v += 1) {
            if (c[0].vglob[v] != NONE || c[0].vaddr[v] == 1) {
                continue
            }
            var i: u64 = nr
            while (i > 0 && c[0].weight[ranked[i - 1]] < c[0].weight[v]) {
                ranked[i] = ranked[i - 1]
                i -= 1
            }
            ranked[i] = v
            nr += 1
        }
        allowed = 0
        for (var i: u64 = 0; i < gprs && i < nr; i += 1) {
            allowed = allowed | (1 << ranked[i])
        }
    }
    var saved_next: u64 = 19
    var temps_next: u64 = 15
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vglob[v] != NONE || c[0].vaddr[v] == 1 || ((allowed >> v) & 1) == 0) {
            continue
        }
        if (leaf == 1) {
            var reg: u64 = home[v]
            if (reg == NONE && npool > 0) {
                npool -= 1
                reg = pool[npool]
            } else if (reg == NONE && spare_left > 0) {
                spare_left -= 1
                reg = AR + temps_next
                temps_next -= 1
            }
            if (reg != NONE) {
                c[0].vreg[v] = reg
                continue
            }
        }
        if (saved_next < 29) {
            c[0].vreg[v] = AR + saved_next
            saved_next += 1
        }
    }
}

// un registre à chacune, dans cet ordre ; les variables qui n'en ont pas eu (bits)
fn a_color(c: ptr<C>, names: slice<u64>) -> u64 {
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        c[0].vreg[v] = NONE
    }
    var failed: u64 = 0
    var ch: [u64; 64]
    for (var i: u64 = 0; i < names.len; i += 1) {
        var v: u64 = names[i]
        if (c[0].vglob[v] != NONE || c[0].vaddr[v] == 1) {   // une globale, &x : en mémoire, jamais dans un registre
            continue
        }
        var busy: u64 = 0
        for (var o: u64 = 0; o < c[0].nv; o += 1) {
            if (c[0].vreg[o] != NONE && a_meet(c, o, v)) {
                busy = busy | (1 << (c[0].vreg[o] - AR))
            }
        }
        var n: u64 = a_choices(c, v, ch[..])
        var hint: u64 = NONE
        if (c[0].acopy[v] != NONE) {
            hint = c[0].vreg[c[0].acopy[v]]
        }
        var chosen: u64 = NONE
        for (var k: u64 = 0; k < n; k += 1) {
            if ((busy & (1 << (ch[k] - AR))) == 0) {
                if (chosen == NONE) {
                    chosen = ch[k]
                }
                if (ch[k] == hint) {
                    chosen = hint
                    break
                }
            }
        }
        if (chosen == NONE) {
            failed = failed | (1 << v)
        } else {
            c[0].vreg[v] = chosen
        }
    }
    return failed
}

fn a_assign(c: ptr<C>, spare: u64) {
    var p: ptr<P> = c[0].p
    var body: u64 = get(p, c[0].f, 5)
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        var last: u64 = NONE
        var all: u64 = 0
        copy_of(c, body, v, &last, &all)
        c[0].acopy[v] = last
    }
    // une feuille : les paramètres restent où ils arrivent, sauf dans x0 qui rend le résultat
    var taken: u64 = 0                         // les registres d'arrivée (bits sur k)
    var np: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        c[0].aarr[v] = NONE
        if (c[0].vparam[v] == 1) {
            if (np == 8) {
                unsupported("plus de 8 paramètres entiers (la pile)")
            }
            c[0].aarr[v] = AR + np
            taken = taken | (1 << np)
            np += 1
        }
    }
    var results: u64 = (1 << a_nres(c)) - 1   // x0, x1 : les résultats
    c[0].naints = 0
    if (c[0].calling == 1) {                   // x8, x7..x2 : x0 et x1, les résultats arrivent là
        c[0].aints[0] = AR + 8
        c[0].naints = 1
        if (c[0].kernel == 1) {                // un syscall : x8 en dernier, son numéro y va
            c[0].naints = 0
        }
        for (var j: u64 = 7; j >= 2; j -= 1) {
            c[0].aints[c[0].naints] = AR + j
            c[0].naints += 1
        }
        if (c[0].kernel == 1) {
            c[0].aints[c[0].naints] = AR + 8
            c[0].naints += 1
        }
    } else {
        var k: u64 = 9
        while (k > 0) {                        // leaf_pool (x0..x7, x8) à l'envers
            k -= 1
            if ((taken & (1 << k)) == 0 && (results & (1 << k)) == 0) {
                c[0].aints[c[0].naints] = AR + k
                c[0].naints += 1
            }
        }
        for (var v: u64 = 0; v < c[0].nv; v += 1) { // arg_homes
            if (c[0].aarr[v] != NONE && (results & (1 << (c[0].aarr[v] - AR))) == 0 && c[0].vaddr[v] == 0) {
                c[0].aints[c[0].naints] = c[0].aarr[v]
                c[0].naints += 1
            }
        }
    }
    if (spare == 2) {                          // x15, x14 : des temporaires sinon
        c[0].aints[c[0].naints] = AR + 15
        c[0].aints[c[0].naints + 1] = AR + 14
        c[0].naints += 2
    }
    var order: [u64; 64]
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        order[v] = v
    }
    var failed: u64 = 0
    if (c[0].nolive == 1) {                    // sans durées de vie (un goto) : fn.shared None, declare
        a_fallback(c, spare)
    } else {
        failed = a_color(c, order[0..c[0].nv])
    }
    if (failed != 0) {                         // les plus utilisées d'abord
        for (var i: u64 = 1; i < c[0].nv; i += 1) {
            var x: u64 = order[i]
            var j: u64 = i
            while (j > 0 && c[0].weight[order[j - 1]] < c[0].weight[x]) {
                order[j] = order[j - 1]
                j -= 1
            }
            order[j] = x
        }
        failed = a_color(c, order[0..c[0].nv])
    }
    c[0].aslots = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        c[0].slot[v] = NONE
        if (c[0].vreg[v] == NONE && c[0].vglob[v] == NONE) {
            c[0].slot[v] = c[0].aslots
            c[0].aslots += 1
        }
    }
    c[0].nasaved = 0
    for (var r: u64 = 19; r < 29; r += 1) {
        if (a_taken(c, AR + r)) {
            c[0].asaved[c[0].nasaved] = AR + r
            c[0].nasaved += 1
        }
    }
    c[0].nafree = 0
    for (var r: u64 = 9; r < 16; r += 1) {
        if (!a_taken(c, AR + r)) {
            c[0].afree[c[0].nafree] = AR + r
            c[0].nafree += 1
        }
    }
    c[0].nak = 0
}

// forget_addresses : les adresses gardées dont name est la base ou l'indice (NONE : toutes), leur
// registre rendu en tête des libres
fn a_forget(c: ptr<C>, name: u64) {
    var p: ptr<P> = c[0].p
    var kept: u64 = 0
    for (var j: u64 = 0; j < c[0].nak; j += 1) {
        if (name == NONE || same_text(p, c[0].akb[j], name) || same_text(p, c[0].aki[j], name)) {
            a_release(c, c[0].akr[j] | A_T)
        } else {
            c[0].akb[kept] = c[0].akb[j]
            c[0].aki[kept] = c[0].aki[j]
            c[0].aks[kept] = c[0].aks[j]
            c[0].akr[kept] = c[0].akr[j]
            kept += 1
        }
    }
    c[0].nak = kept
}

// --- une fonction ------------------------------------------------------------------------------

fn a_attempt(c: ptr<C>, spare: u64) {
    var p: ptr<P> = c[0].p
    var f: u64 = c[0].f
    c[0].ndg = 0                               // ceux d'une tentative manquée ne restent pas
    c[0].tables = NIL
    c[0].thr_match = NONE
    a_assign(c, spare)
    var end: u64 = a_slot(c, c[0].aslots)
    for (var la: u64 = 0; la < c[0].nla; la += 1) {   // les tableaux locaux au-dessus des cases, alignés sur 16
        end = (end + 15) / 16 * 16
        c[0].lat[la] = end
        var lsz: u64 = c[0].lesz[la]
        end += lsz * c[0].lcount[la]
    }
    var frame: u64 = (end + 15) / 16 * 16
    if (end == 16 && c[0].calling == 0) {      // une feuille sans rien dans le cadre : pas de cadre
        frame = 0
    }
    c[0].aframe = frame
    c[0].acount = 0
    c[0].depth = 0
    c[0].short = 0
    c[0].out = NIL
    c[0].line = get(p, f, 1)
    c[0].origin = word_ref(p, "")
    if (frame != 0 && frame <= 504) {
        a_emit3(c, "stp", a_reg(c, A_FP), a_reg(c, A_LR), a_mem(c, A_SP, 0 - frame, 2))
    } else if (frame != 0) {
        a_emit3(c, "sub", a_reg(c, A_SP), a_reg(c, A_SP), a_imm(c, frame))
        a_emit3(c, "stp", a_reg(c, A_FP), a_reg(c, A_LR), a_mem(c, A_SP, 0, 0))
    }
    if (frame != 0) {
        a_emit2(c, "mov", a_reg(c, A_FP), a_reg(c, A_SP))
    }
    a_saves(c, "stp", "str")
    for (var v: u64 = 0; v < c[0].nv; v += 1) { // chaque paramètre chez lui
        if (c[0].vparam[v] == 0) {
            continue
        }
        var src: u64 = c[0].aarr[v]
        if (c[0].vreg[v] != NONE) {
            if (c[0].vreg[v] != src) {
                a_emit2(c, "mov", a_reg(c, c[0].vreg[v]), a_reg(c, src))
            }
            a_normalize(c, c[0].vreg[v], c[0].vkind[v])  // AAPCS64 : le haut d'un argument étroit est indéfini
        } else {
            a_normalize(c, src, c[0].vkind[v])
            a_emit2(c, "str", a_reg(c, src), a_mem(c, A_FP, a_slot(c, c[0].slot[v]), 0))
        }
    }
    a_block(c, get(p, f, 5))
    a_place(c, label_ret(c))
    c[0].line = get(p, f, 1)
    c[0].origin = word_ref(p, "")
    a_saves(c, "ldp", "ldr")
    if (frame != 0 && frame <= 504) {
        a_emit4(c, "ldp", a_reg(c, A_FP), a_reg(c, A_LR), a_mem(c, A_SP, 0, 0), a_imm(c, frame))
    } else if (frame != 0) {
        a_emit3(c, "ldp", a_reg(c, A_FP), a_reg(c, A_LR), a_mem(c, A_SP, 0, 0))
        a_emit3(c, "add", a_reg(c, A_SP), a_reg(c, A_SP), a_imm(c, frame))
    }
    a_emit(c, "ret", NIL)
    if (c[0].tails > 0 && frame != 0) {        // _tail_epilogues : l'épilogue devant chaque b d'un return tail
        c[0].out = a_tail_epilogues(c, c[0].out, frame)
    }
    c[0].out = bool_flags(c, c[0].out, 1)
}

// return tail g(x) sur aarch64 (aarch64.tail_call) : les refus de lower_tail
fn a_tail_checked(c: ptr<C>, st: u64, call: u64) {
    var p: ptr<P> = c[0].p
    var m: ptr<M> = c[0].m
    var g: u64 = fn_index(m, p, get(p, call, 2))
    if (g == NONE || g >= m[0].n || g == m[0].sysg) {
        unsupported("return tail d'une fonction hors du module")
    }
    if (g == c[0].me) {
        unsupported("return tail de la fonction elle-même (une boucle)")
    }
    if (c[0].nrets > 0) {
        if (get(p, m[0].fnode[g], 3) == NONE || !same_text(p, get(p, m[0].fnode[g], 3), get(p, c[0].f, 3))) {
            unsupported("return tail d'une fonction qui ne rend pas les mêmes valeurs")
        }
    } else if (m[0].has_ret[g] != c[0].has_ret) {
        unsupported("return tail d'une fonction qui ne rend pas la même chose")
    }
    if (c[0].has_ret == 1 && !same_text(p, get(p, m[0].fnode[g], 3), get(p, c[0].f, 3))) {
        unsupported("return tail d'une fonction qui ne rend pas le même type")
    }
    var a: u64 = get(p, call, 4)
    while (a != NIL) {
        if (get(p, a, 0) == N_REF) {
            unsupported("return tail : une adresse en argument")
        }
        a = get(p, a, 7)
    }
}

// l'épilogue (les callee-saved, x29 et x30, le cadre) avant chaque b d'un return tail, à sa ligne
fn a_tail_epilogues(c: ptr<C>, head: u64, frame: u64) -> u64 {
    var p: ptr<P> = c[0].p
    var out: u64 = NIL
    var k: u64 = head
    while (k != NIL) {
        var nxt: u64 = get(p, k, 7)
        set(p, k, 7, NIL)
        if (get(p, k, 0) == I_LOOP) {
            set(p, k, 4, a_tail_epilogues(c, get(p, k, 4), frame))
        } else if (is_tail(p, k)) {
            var kept: u64 = c[0].out
            c[0].out = NIL
            c[0].line = get(p, k, 1)
            c[0].origin = word_ref(p, "")
            a_saves(c, "ldp", "ldr")
            if (frame <= 504) {
                a_emit4(c, "ldp", a_reg(c, A_FP), a_reg(c, A_LR), a_mem(c, A_SP, 0, 0), a_imm(c, frame))
            } else {
                a_emit3(c, "ldp", a_reg(c, A_FP), a_reg(c, A_LR), a_mem(c, A_SP, 0, 0))
                a_emit3(c, "add", a_reg(c, A_SP), a_reg(c, A_SP), a_imm(c, frame))
            }
            var e: u64 = c[0].out
            c[0].out = kept
            while (e != NIL) {
                var en: u64 = get(p, e, 7)
                set(p, e, 7, NIL)
                out = append(p, out, e)
                e = en
            }
        }
        out = append(p, out, k)
        k = nxt
    }
    return out
}

// les callee-saved par paires : stp x19, x20, [sp, #16]
fn a_saves(c: ptr<C>, pair: slice<u8>, one: slice<u8>) {
    for (var k: u64 = 0; k < c[0].nasaved; k += 2) {
        var at: u64 = a_mem(c, A_SP, 16 + 8 * k, 0)
        if (k + 1 < c[0].nasaved) {
            a_emit3(c, pair, a_reg(c, c[0].asaved[k]), a_reg(c, c[0].asaved[k + 1]), at)
        } else {
            a_emit2(c, one, a_reg(c, c[0].asaved[k]), at)
        }
    }
}

fn a_function(c: ptr<C>, w: ptr<Writer>, shown: u64) {
    var p: ptr<P> = c[0].p
    var f: u64 = c[0].f
    var body: u64 = get(p, f, 5)
    if (!ends(p, body) && c[0].has_ret == 1) {
        unsupported("une fonction qui rend un u64 sans return à la fin")
    }
    a_attempt(c, 2)                            // aarch64.lower_module : spare 2, puis 0
    if (c[0].short == 1) {
        a_attempt(c, 0)
    }
    if (c[0].short == 1) {
        unsupported("plus de registre libre pour un résultat intermédiaire")
    }
    if (shown == 0) {                          // la première passe : les avertissements seulement
        stack_info(c, c[0].out)
        flush_warnings(c)
        return
    }
    write_str(w, "(IrFunction ")
    quoted_ref(p, w, c[0].fname)
    write_byte(w, ' ')
    write_u64(w, get(p, f, 1))
    var np: u64 = 0
    for (var v: u64 = 0; v < c[0].nv; v += 1) {
        if (c[0].vparam[v] == 0) {
            continue
        }
        if (np == 0) {
            write_str(w, " [")
        } else {
            write_byte(w, ' ')
        }
        np += 1
        write_byte(w, '[')
        quoted_ref(p, w, c[0].vname[v])
        write_byte(w, ' ')
        var home: u64 = c[0].vreg[v]
        if (home == NONE) {
            home = c[0].aarr[v]
        }
        var rn: slice<u8> = a64_reg(home, 64)
        quoted_str(w, rn)
        write_byte(w, ']')
    }
    if (np > 0) {
        write_byte(w, ']')
    }
    var ret: u64 = get(p, f, 3)
    if (ret != NONE) {
        write_str(w, " ret=")
        quoted_ref(p, w, ret)
    }
    write_str(w, " body=")
    dump_nodes(p, w, c[0].out)
    dump_tables(c, w)
    fn_module(p, w, c[0].m[0].fmod[c[0].me])
    fn_instance(p, w, c[0].m[0].x[0].finst[c[0].me])
    write_str(w, ")\n")
}

// un argument (terminé par 0) vaut-il word ?
fn arg_is(a: ptr<u8>, word: slice<u8>) -> bool {
    for (var k: u64 = 0; k < word.len; k += 1) {
        if (a[k] != word[k]) {
            return 0
        }
    }
    return a[word.len] == 0
}

// --- les imports (modules.resolve, modules._merge, modules.reached) ---------------------------------

// chaque fichier lu, le programme compris : ses fonctions et ses globales à la suite dans fns et
// gls (avec leur module, NONE pour celles du fichier), celles de ses imports fusionnées après
struct L {
    lib: u64                // --lib : le dossier de la bibliothèque (un texte, / au bout), ou NONE
    a64: u64                // 1 : la cible aarch64, connue avant les imports (variants.select)
    gen: Vec<u64>           // les structs et unions génériques (leurs instances sont faites à l'usage)
    made: u64               // les instances faites
    fns: Vec<u64>
    fmod: Vec<u64>
    gls: Vec<u64>
    gmod: Vec<u64>
    tst: Vec<u64>           // les tests de chaque fichier (ses globales de test restent chez lui)
    sts: Vec<u64>           // les structs de chaque fichier, celles de ses imports fusionnées après
    exs: Vec<u64>           // les externs, dans l'ordre de modules._merge (le fichier, puis ses imports)
    ens: Vec<u64>           // les enums de tous les fichiers (N_ENUM)
    s0: [u64; 64]
    s1: [u64; 64]
    path: [u64; 64]         // les fichiers lus : leur chemin, leurs plages dans fns, gls et tst
    f0: [u64; 64]
    f1: [u64; 64]
    ims: Vec<u64>           // les impls (N_IMPL), en vues comme fns : le fichier, puis ses imports
    imod: Vec<u64>          // le module de chacun, NONE pour le fichier
    i0: [u64; 64]
    i1: [u64; 64]
    ifs: Vec<u64>           // les interfaces de tous les fichiers (N_IFACE)
    mfns: Vec<u64>          // generics._impls : les méthodes de la vue du fichier, renommées Type__f
    mmod: Vec<u64>          // leur module
    mkeys: Vec<u64>         // "u64.hash" de chacune
    cls: Vec<u64>           // generics : chaque closure, une fonction g__closureN__f (F_CLOSURE)
    clshown: Vec<u64>       // son texte, |x, y| [k] x * k + y
    clused: Vec<u64>        // 1 si un appel la nomme (les autres ne restent pas)
    clcaps: Vec<u64>        // son nombre de captures
    gfpart: [u64; 4]        // gen_call -> gen_instance : la part du nom de chaque fonction comptime
    gfshow: [u64; 4]        // son texte dans instance=
    gfcl: [u64; 4]          // l'indice de sa closure dans cls, ou NONE
    gcaps: u64              // gen_call -> gen_walk : les captures ajoutées à l'appel (N_NAME), ou NIL
    gfpre: [u64; 4]         // le préfixe des captures de chaque fonction comptime ("" ou g__)
    alnode: Vec<u64>        // une closure repassée (N_NAME remplacé) : le nœud...
    alpre: Vec<u64>         // ...et le préfixe de ses captures (g__k : _Passed)
    bclosure: u64           // bool_all : la fonction en cours est une closure
    g0: [u64; 64]
    g1: [u64; 64]
    t0: [u64; 64]
    t1: [u64; 64]
    nm: u64
    stack: [u64; 64]        // ceux en cours de lecture : un import circulaire
    ns: u64
    sps: Vec<u64>           // les spawns récrits (threads.rewrite : module.spawns) : N_PAIR a fonction, b stack, c ligne
    names: Vec<u64>         // ce que nomme une fonction (mentions)
    calls: Vec<u64>
    locals: Vec<u64>
    gfns: Vec<u64>          // generics.instantiate : les fonctions génériques de la vue du fichier
    gfmod: Vec<u64>         // leur module
    insts: Vec<u64>         // les instances, dans l'ordre où elles sont faites
    imods: Vec<u64>         // leur module (celui de la générique)
    ishown: Vec<u64>        // instance="sum(T = u32)"
    gpoison: Vec<u64>       // les fonctions refusées si elles sont atteintes (une instance pas encore faite)
    gpwhy: Vec<u64>         // pourquoi (gen_poison)
    urets: Vec<u64>         // regunions : le type rendu de chaque fonction, d'avant la récriture
    gbad: u64
    gtypes: u64                                // generics : combien de names sont des types
    gkm: u64                                   // la vue du fichier (generics : ses fonctions)
    gorig: u64                                 // la générique dont gen_sub récrit la copie (one_value)
}

fn has_text(p: ptr<P>, v: ptr<Vec<u64>>, r: u64) -> bool {
    var s: slice<u64> = vec_slice(u64, v)
    for (var j: u64 = 0; j < s.len; j += 1) {
        if (same_text(p, s[j], r)) {
            return 1
        }
    }
    return 0
}

// les noms, les bases de a[i] et les appels d'un morceau de syntaxe ; les variables déclarées à part
fn mention_list(p: ptr<P>, l: ptr<L>, head: u64) {
    var k: u64 = head
    while (k != NIL && k != NONE) {
        mention(p, l, k)
        k = get(p, k, 7)
    }
}

fn mention(p: ptr<P>, l: ptr<L>, e: u64) {
    if (e == NIL || e == NONE) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        vec_push_or_exit(u64, &l[0].names, &p[0].heap, get(p, e, 2))
    } else if (kd == N_INDEX || kd == N_RANGE) {
        vec_push_or_exit(u64, &l[0].names, &p[0].heap, get(p, e, 2))
        mention(p, l, get(p, e, 4))
        if (kd == N_RANGE) {
            mention(p, l, get(p, e, 5))
        }
    } else if (kd == N_FNCALL) {
        vec_push_or_exit(u64, &l[0].calls, &p[0].heap, get(p, e, 2))
        mention_list(p, l, get(p, e, 4))
    } else if (kd == N_ATOMIC) {
        mention_list(p, l, get(p, e, 4))
    } else if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP || kd == N_ASSIGN) {
        mention(p, l, get(p, e, 4))
        mention(p, l, get(p, e, 5))
    } else if (kd == N_CONVERT || kd == N_NOT || kd == N_REF || kd == N_RETURN || kd == N_CALLSTMT || kd == N_ASSERT) {
        mention(p, l, get(p, e, 4))
    } else if (kd == N_VALUES) {
        mention_list(p, l, get(p, e, 4))
    } else if (kd == N_VARDECL) {
        vec_push_or_exit(u64, &l[0].locals, &p[0].heap, get(p, e, 2))
        mention(p, l, get(p, e, 4))
    } else if (kd == N_IF) {
        mention(p, l, get(p, e, 4))
        mention_list(p, l, get(p, e, 5))
        mention_list(p, l, get(p, e, 6))
    } else if (kd == N_MATCH) {
        mention(p, l, get(p, e, 4))
        var am: u64 = get(p, e, 5)
        while (am != NIL) {
            mention_list(p, l, get(p, am, 4))
            mention_list(p, l, get(p, am, 5))
            am = get(p, am, 7)
        }
    } else if (kd == N_WHILE || kd == N_LOOP) {
        mention(p, l, get(p, e, 4))
        mention_list(p, l, get(p, e, 5))
    } else if (kd == N_FOR) {
        mention_list(p, l, get(p, e, 2))
        mention(p, l, get(p, e, 4))
        mention_list(p, l, get(p, e, 5))
        mention_list(p, l, get(p, e, 6))
    } else if (kd == N_TEST) {
        mention_list(p, l, get(p, e, 5))
    } else if (kd == N_INSTR) {                // ses noms, ceux de ses adresses
        var o: u64 = get(p, e, 4)
        while (o != NIL) {
            if (get(p, o, 0) == N_NAME) {
                vec_push_or_exit(u64, &l[0].names, &p[0].heap, get(p, o, 2))
            } else if (get(p, o, 0) == N_MEM) {
                var tm: u64 = get(p, o, 4)
                while (tm != NIL) {
                    if (get(p, tm, 2) != NONE) {
                        vec_push_or_exit(u64, &l[0].names, &p[0].heap, get(p, tm, 2))
                    }
                    tm = get(p, tm, 7)
                }
            }
            o = get(p, o, 7)
        }
    }
}

fn mentions_init(p: ptr<P>, l: ptr<L>) {
    vec_init(u64, &l[0].names)
    vec_init(u64, &l[0].calls)
    vec_init(u64, &l[0].locals)
}

// une globale qui a une adresse (pas une const entière, remplacée par son nombre : Global.symbol)
fn global_symbol(p: ptr<P>, g: u64) -> bool {
    if ((get(p, g, 6) & 1) == 0 || get(p, g, 4) != NONE) {
        return 1
    }
    var k: slice<u8> = text_of(p, get(p, g, 3))
    return word_is(k, "f32") || word_is(k, "f64")
}

// le dossier d'un chemin, / au bout ("" : le répertoire courant)
fn dir_of(p: ptr<P>, path: u64) -> u64 {
    var s: slice<u8> = text_of(p, path)
    var end: u64 = 0
    for (var j: u64 = 0; j < s.len; j += 1) {
        if (s[j] == '/') {
            end = j + 1
        }
    }
    return text_ref(path >> 24, end)
}

// modules.find : dir + a/b.cl pour import a.b
fn module_file(p: ptr<P>, dir: u64, name: u64) -> u64 {
    var m: u64 = mark(p)
    put_ref(p, dir)
    var n: slice<u8> = text_of(p, name)
    for (var j: u64 = 0; j < n.len; j += 1) {
        var t: slice<u8> = text_of(p, name)
        if (t[j] == '.') {
            put_byte(p, '/')
        } else {
            put_byte(p, t[j])
        }
    }
    put_str(p, ".cl")
    return since(p, m)
}

// le chemin, fini par un 0, dans buf (4096 octets)
fn c_path(p: ptr<P>, path: u64, buf: ptr<u8>) {
    var s: slice<u8> = text_of(p, path)
    if (s.len >= 4096) {
        unsupported("un chemin de plus de 4095 octets")
    }
    for (var j: u64 = 0; j < s.len; j += 1) {
        buf[j] = s[j]
    }
    buf[s.len] = 0
}

fn import_error(p: ptr<P>, ln: u64, name: u64, what: slice<u8>) {
    eprint(p[0].path)
    eprint(":")
    var out: [u8; 32]
    var w: Writer
    writer_init(&w, 2, out[..])
    write_u64(&w, ln)
    writer_flush(&w)
    eprint(": erreur: import ")
    eprint(text_of(p, name))
    eprint(" : ")
    eprint(what)
    eprint("\n")
    sys_exit_group(2)
}

// modules._merge : le fichier c (lu par l'import name) dans le fichier k, dont la liste est au bout
// modules._merge : les impls de l'import c après ceux de k, chacun une fois (le module de ses méthodes)
fn merge_impls(p: ptr<P>, l: ptr<L>, k: u64, c: u64, name: u64) {
    for (var j: u64 = l[0].i0[c]; j < l[0].i1[c]; j += 1) {
        var im: u64 = vget(&l[0].ims, j)
        var origin: u64 = vget(&l[0].imod, j)
        if (origin == NONE) {
            origin = name
        }
        var have: u64 = 0
        for (var i: u64 = l[0].i0[k]; i < l[0].ims.len; i += 1) {
            if (vget(&l[0].ims, i) == im) {
                have = 1
            }
        }
        if (have == 0) {
            vec_push_or_exit(u64, &l[0].ims, &p[0].heap, im)
            vec_push_or_exit(u64, &l[0].imod, &p[0].heap, origin)
        }
    }
}

fn merge_into(p: ptr<P>, l: ptr<L>, k: u64, c: u64, name: u64, ln: u64) {
    for (var j: u64 = l[0].s0[c]; j < l[0].s1[c]; j += 1) {
        var st: u64 = vget(&l[0].sts, j)
        var have: u64 = 0
        var ns: u64 = l[0].sts.len
        for (var i: u64 = l[0].s0[k]; i < ns; i += 1) {
            var o: u64 = vget(&l[0].sts, i)
            if (same_text(p, get(p, o, 2), get(p, st, 2))) {
                if (o != st) {
                    import_error(p, ln, name, "une struct déjà définie")
                }
                have = 1
            }
        }
        if (have == 0) {
            vec_push_or_exit(u64, &l[0].sts, &p[0].heap, st)
        }
    }
    for (var j: u64 = l[0].f0[c]; j < l[0].f1[c]; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        var origin: u64 = vget(&l[0].fmod, j)
        if (origin == NONE) {
            origin = name
        }
        var skip: u64 = 0
        var n: u64 = l[0].fns.len
        for (var i: u64 = l[0].f0[k]; i < n; i += 1) {
            if (same_text(p, get(p, vget(&l[0].fns, i), 2), get(p, f, 2))) {
                var other: u64 = vget(&l[0].fmod, i)
                if (other == NONE || !same_text(p, other, origin)) {
                    import_error(p, ln, name, "une fonction déjà définie")
                }
                skip = 1
            }
        }
        if (skip == 0) {
            vec_push_or_exit(u64, &l[0].fns, &p[0].heap, f)
            vec_push_or_exit(u64, &l[0].fmod, &p[0].heap, origin)
        }
    }
    // les globales que seuls ses tests nomment restent chez lui
    mentions_init(p, l)
    for (var j: u64 = l[0].f0[c]; j < l[0].f1[c]; j += 1) {
        mention_list(p, l, get(p, vget(&l[0].fns, j), 5))
    }
    for (var j: u64 = l[0].g0[c]; j < l[0].g1[c]; j += 1) {
        var size: u64 = get(p, vget(&l[0].gls, j), 4)
        if (size != NONE && is_kind(p, size, N_NAME)) {
            vec_push_or_exit(u64, &l[0].names, &p[0].heap, get(p, size, 2))
        }
    }
    var used: Vec<u64>
    @copy
    used = l[0].names
    mentions_init(p, l)
    for (var j: u64 = l[0].t0[c]; j < l[0].t1[c]; j += 1) {
        mention(p, l, vget(&l[0].tst, j))
    }
    for (var j: u64 = l[0].g0[c]; j < l[0].g1[c]; j += 1) {
        var g: u64 = vget(&l[0].gls, j)
        if (has_text(p, &l[0].names, get(p, g, 2)) && !has_text(p, &used, get(p, g, 2)) && !type_tag(p, l, c, get(p, g, 2))) {
            continue
        }
        var skip2: u64 = 0
        var n2: u64 = l[0].gls.len
        for (var i: u64 = l[0].g0[k]; i < n2; i += 1) {
            var h: u64 = vget(&l[0].gls, i)
            if (same_text(p, get(p, h, 2), get(p, g, 2))) {
                if (h != g) {
                    import_error(p, ln, name, "une globale déjà définie")
                }
                skip2 = 1
            }
        }
        if (skip2 == 0) {
            var gm: u64 = vget(&l[0].gmod, j)
            if (gm == NONE) {
                gm = name
            }
            vec_push_or_exit(u64, &l[0].gls, &p[0].heap, g)
            vec_push_or_exit(u64, &l[0].gmod, &p[0].heap, gm)
        }
    }
}

// deux externs : le même symbole C, les mêmes types de paramètres, variadique ou non, le même
// résultat ; ni les noms ni les lignes des paramètres (modules._c_signature, #756)
fn same_signature(p: ptr<P>, a: u64, b: u64) -> bool {
    if (get(p, a, 3) == NONE || get(p, b, 3) == NONE) {
        if (get(p, a, 3) != get(p, b, 3)) {
            return 0
        }
    } else if (!same_text(p, get(p, a, 3), get(p, b, 3))) {
        return 0
    }
    if ((get(p, get(p, a, 6), 5) & F_VARIADIC) != (get(p, get(p, b, 6), 5) & F_VARIADIC)) {
        return 0
    }
    var x: u64 = get(p, a, 4)
    var y: u64 = get(p, b, 4)
    while (x != NIL && y != NIL) {
        if (!same_text(p, get(p, x, 3), get(p, y, 3))) {
            return 0
        }
        x = get(p, x, 7)
        y = get(p, y, 7)
    }
    return x == NIL && y == NIL
}

// le fichier que p vient de lire (son chemin path) : ses imports lus, puis sa liste fusionnée
// fn f() for x86_64 : les variantes de la fonction, ou NIL
fn variant_of(p: ptr<P>, f: u64) -> u64 {
    var k: u64 = p[0].only
    while (k != NIL) {
        if (get(p, k, 2) == get(p, f, 6)) {
            return get(p, k, 3)
        }
        k = get(p, k, 7)
    }
    return NIL
}

// 1 : une variante pour la cible, -1 : pour l'autre, 0 : sans for (variants._score, sans les cœurs)
fn variant_score(p: ptr<P>, f: u64, a64: u64) -> u64 {
    var v: u64 = variant_of(p, f)
    if (v == NIL) {
        return 0
    }
    var out: u64 = 0 - 1
    while (v != NIL) {
        var w: slice<u8> = text_of(p, get(p, v, 2))
        if ((a64 == 1 && word_is(w, "aarch64")) || (a64 == 0 && word_is(w, "x86_64"))) {
            out = 1
        }
        v = get(p, v, 7)
    }
    return out
}

// variants.select : pour chaque nom, la définition que la cible compile
fn select_variants(p: ptr<P>, l: ptr<L>) {
    if (p[0].only == NIL) {
        return
    }
    var k: u64 = p[0].only
    while (k != NIL) {
        var v: u64 = get(p, k, 3)
        var seen: u64 = 0
        while (v != NIL) {
            var w: slice<u8> = text_of(p, get(p, v, 2))
            var bit: u64 = 0
            if (word_is(w, "x86_64")) {
                bit = 1
            } else if (word_is(w, "aarch64")) {
                bit = 2
            } else {
                unsupported("une variante pour un cœur (fn f() for golden_cove), ou un nom inconnu")
            }
            if ((seen & bit) != 0) {
                unsupported("deux fois la même cible dans un for")
            }
            seen = seen | bit
            v = get(p, v, 7)
        }
        k = get(p, k, 7)
    }
    var fs: slice<u64> = vec_slice(u64, &p[0].functions)
    var keep: Vec<u64>
    vec_init(u64, &keep)
    for (var j: u64 = 0; j < fs.len; j += 1) {
        var name: u64 = get(p, fs[j], 2)
        var variants: u64 = 0
        var generic: u64 = 0
        var best: u64 = NONE                   // le premier au meilleur score
        var bscore: u64 = 0 - 2
        for (var i: u64 = 0; i < fs.len; i += 1) {
            if (same_text(p, get(p, fs[i], 2), name)) {
                var sc: u64 = variant_score(p, fs[i], l[0].a64)
                if (sc == 0) {
                    generic += 1
                } else {
                    variants += 1
                }
                if (!same_signature(p, fs[i], fs[j])) {
                    unsupported("des variantes de signatures différentes")
                }
                if (((sc + 2) & 0xFF) > ((bscore + 2) & 0xFF)) {
                    bscore = sc
                    best = i
                }
            }
        }
        if (generic > 1 && variants > 0) {
            unsupported("une fonction définie deux fois sans for")
        }
        if (variants == 0 || (best == j && bscore != 0 - 1)) {
            vec_push_or_exit(u64, &keep, &p[0].heap, fs[j])
        }
    }
    var ks: slice<u64> = vec_slice(u64, &keep)
    for (var j: u64 = 0; j < ks.len; j += 1) {
        fs[j] = ks[j]
    }
    p[0].functions.len = ks.len
    p[0].only = NIL
}

// T.x, T une struct, une union ou une enum du module c (ses imports fusionnés) : le tag suit son type
// (modules._merge : Option.Some(x) est un appel, pas un nom)
fn type_tag(p: ptr<P>, l: ptr<L>, c: u64, t: u64) -> bool {
    var tt: slice<u8> = text_of(p, t)
    var dot: u64 = NONE
    for (var i: u64 = 0; i < tt.len; i += 1) {
        if (tt[i] == '.') {
            dot = i
        }
    }
    if (dot == NONE) {
        return 0
    }
    var head: slice<u8> = tt[0..dot]
    for (var j: u64 = l[0].s0[c]; j < l[0].s1[c]; j += 1) {
        var sn: slice<u8> = text_of(p, get(p, vget(&l[0].sts, j), 2))
        if (word_is(sn, head)) {
            return 1
        }
    }
    var es: slice<u64> = vec_slice(u64, &l[0].ens)
    for (var j: u64 = 0; j < es.len; j += 1) {
        var en: slice<u8> = text_of(p, get(p, es[j], 2))
        if (word_is(en, head)) {
            return 1
        }
    }
    var gs: slice<u64> = vec_slice(u64, &l[0].gen)   // Option(comptime T: type) : générique
    for (var j: u64 = 0; j < gs.len; j += 1) {
        var gn: slice<u8> = text_of(p, get(p, gs[j], 2))
        if (word_is(gn, head)) {
            return 1
        }
    }
    return 0
}

// le fichier vient du dossier --lib
fn from_lib(p: ptr<P>, l: ptr<L>, path: u64) -> bool {
    if (l[0].lib == NONE) {
        return 0
    }
    var lt: slice<u8> = text_of(p, l[0].lib)
    var pt: slice<u8> = text_of(p, path)
    if (pt.len < lt.len) {
        return 0
    }
    for (var i: u64 = 0; i < lt.len; i += 1) {
        if (pt[i] != lt[i]) {
            return 0
        }
    }
    return 1
}

fn gather_module(p: ptr<P>, l: ptr<L>, path: u64) -> u64 {
    if (p[0].schedules.len != 0) {
        unsupported("des schedules")
    }
    // les interfaces et les impls d'un import : leurs méthodes renommées Type__f (generics._impls,
    // gen_methods) ; celles du fichier : refusées
    if (p[0].impls.len + p[0].interfaces.len != 0) {   // generics._impls les vérifie, atteintes ou non :
        if (l[0].ns == 0 || !from_lib(p, l, path)) {   // celles de la bibliothèque le sont (ses tests)
            unsupported("des interfaces hors de la bibliothèque (std)")
        }
    }
    select_variants(p, l)
    var ens: slice<u64> = vec_slice(u64, &p[0].enums)
    for (var j: u64 = 0; j < ens.len; j += 1) {    // modules._merge : ceux des imports après
        vec_push_or_exit(u64, &l[0].ens, &p[0].heap, ens[j])
    }
    var es: slice<u64> = vec_slice(u64, &p[0].externs)
    for (var j: u64 = 0; j < es.len; j += 1) {     // avant ceux des imports ; le même nom : une fois
        var twice: u64 = 0
        for (var i: u64 = 0; i < l[0].exs.len; i += 1) {
            var e: u64 = vget(&l[0].exs, i)
            if (same_text(p, get(p, e, 2), get(p, es[j], 2))) {
                if (!same_signature(p, e, es[j])) {
                    unsupported("deux externs du même nom, des signatures différentes")   // l'erreur d'import de Python
                }
                twice = 1
            }
        }
        if (twice == 0) {
            vec_push_or_exit(u64, &l[0].exs, &p[0].heap, es[j])
        }
    }
    var own_i: Vec<u64>                        // ses impls, mis de côté : un import relit p
    vec_init(u64, &own_i)
    var ips: slice<u64> = vec_slice(u64, &p[0].impls)
    for (var j: u64 = 0; j < ips.len; j += 1) {
        vec_push_or_exit(u64, &own_i, &p[0].heap, ips[j])
    }
    var ifc: slice<u64> = vec_slice(u64, &p[0].interfaces)
    for (var j: u64 = 0; j < ifc.len; j += 1) {
        vec_push_or_exit(u64, &l[0].ifs, &p[0].heap, ifc[j])
    }
    var own_s: Vec<u64>
    vec_init(u64, &own_s)
    var ss: slice<u64> = vec_slice(u64, &p[0].structs)
    for (var j: u64 = 0; j < ss.len; j += 1) {
        if (get(p, ss[j], 5) != NIL) {         // générique : des instances à l'usage (generics.py)
            var tp: u64 = get(p, ss[j], 5)
            while (tp != NIL) {
                if (get(p, tp, 3) != NONE) {
                    unsupported("une struct générique à paramètre numérique (comptime N: u64)")
                }
                tp = get(p, tp, 7)
            }
            vec_push_or_exit(u64, &l[0].gen, &p[0].heap, ss[j])
            continue
        }
        if (get(p, ss[j], 3) == 1 && union_niche(p, ss[j], get(p, ss[j], 2))) {
            niche_mark(p, ss[j])
        }
        vec_push_or_exit(u64, &own_s, &p[0].heap, ss[j])
    }
    var fs: slice<u64> = vec_slice(u64, &p[0].functions)
    var gs: slice<u64> = vec_slice(u64, &p[0].globals)
    var ts: slice<u64> = vec_slice(u64, &p[0].tests)
    var ims: slice<u64> = vec_slice(u64, &p[0].imports)
    if (p[0].safety == 1) {                    // @safety(ptr) : chaque fonction du fichier
        for (var j: u64 = 0; j < fs.len; j += 1) {
            var fa: u64 = get(p, fs[j], 6)
            set(p, fa, 5, get(p, fa, 5) | F_SAFE_PTR)
        }
    }
    if (ims.len > 64) {
        unsupported("plus de 64 imports")
    }
    var imps: [u64; 64]
    for (var j: u64 = 0; j < ims.len; j += 1) {
        imps[j] = ims[j]
    }
    var nimp: u64 = ims.len
    var t0: u64 = l[0].tst.len
    for (var j: u64 = 0; j < ts.len; j += 1) {
        vec_push_or_exit(u64, &l[0].tst, &p[0].heap, ts[j])
    }
    var t1: u64 = l[0].tst.len
    // ses fonctions et ses globales, mises de côté : un import relit p
    var own: Vec<u64>
    vec_init(u64, &own)
    for (var j: u64 = 0; j < fs.len; j += 1) {
        vec_push_or_exit(u64, &own, &p[0].heap, fs[j])
    }
    var nf: u64 = fs.len
    for (var j: u64 = 0; j < gs.len; j += 1) {
        vec_push_or_exit(u64, &own, &p[0].heap, gs[j])
    }
    if (l[0].ns == 64) {
        unsupported("plus de 64 imports imbriqués")
    }
    l[0].stack[l[0].ns] = path
    l[0].ns += 1
    var kids: [u64; 64]
    var base: u64 = dir_of(p, path)
    for (var j: u64 = 0; j < nimp; j += 1) {
        kids[j] = load_module(p, l, imps[j], base)
    }
    l[0].ns -= 1
    if (l[0].nm == 64) {
        unsupported("plus de 64 modules")
    }
    var k: u64 = l[0].nm
    l[0].nm += 1
    l[0].path[k] = path
    l[0].t0[k] = t0
    l[0].t1[k] = t1
    l[0].f0[k] = l[0].fns.len
    l[0].i0[k] = l[0].ims.len
    for (var j: u64 = 0; j < own_i.len; j += 1) {
        vec_push_or_exit(u64, &l[0].ims, &p[0].heap, vget(&own_i, j))
        vec_push_or_exit(u64, &l[0].imod, &p[0].heap, NONE)
    }
    l[0].g0[k] = l[0].gls.len
    l[0].s0[k] = l[0].sts.len
    for (var j: u64 = 0; j < own_s.len; j += 1) {
        vec_push_or_exit(u64, &l[0].sts, &p[0].heap, vget(&own_s, j))
    }
    for (var j: u64 = 0; j < own.len; j += 1) {
        if (j < nf) {
            vec_push_or_exit(u64, &l[0].fns, &p[0].heap, vget(&own, j))
            vec_push_or_exit(u64, &l[0].fmod, &p[0].heap, NONE)
        } else {
            vec_push_or_exit(u64, &l[0].gls, &p[0].heap, vget(&own, j))
            vec_push_or_exit(u64, &l[0].gmod, &p[0].heap, NONE)
        }
    }
    for (var j: u64 = 0; j < nimp; j += 1) {
        var twice: u64 = 0                     // le même module deux fois : une seule
        for (var i: u64 = 0; i < j; i += 1) {
            if (kids[i] == kids[j]) {
                twice = 1
            }
        }
        if (twice == 0) {
            merge_into(p, l, k, kids[j], get(p, imps[j], 2), get(p, imps[j], 1))
            merge_impls(p, l, k, kids[j], get(p, imps[j], 2))
        }
    }
    l[0].i1[k] = l[0].ims.len
    l[0].f1[k] = l[0].fns.len
    l[0].g1[k] = l[0].gls.len
    l[0].s1[k] = l[0].sts.len
    return k
}

// --- generics._union_instances : Pair<u32> écrit dans un type devient l'instance Pair__u32 ----

// la struct générique dont le nom commence s en i, suivi de '<' (pas précédé de [A-Za-z0-9_])
fn generic_head(p: ptr<P>, l: ptr<L>, s: slice<u8>, i: u64) -> u64 {
    if (i > 0 && (word_char(s[i - 1]) && s[i - 1] != '.')) {
        return NONE
    }
    for (var j: u64 = 0; j < l[0].gen.len; j += 1) {
        var g: u64 = vget(&l[0].gen, j)
        var name: slice<u8> = text_of(p, get(p, g, 2))
        var end: u64 = i + name.len
        if (end < s.len && s[end] == '<' && bytes_same(s[i..end], name)) {
            return g
        }
    }
    return NONE
}

// un nom générique seul (pas précédé de [\w.], pas suivi de [\w<.]) : Python le refuse
fn bare_generic(p: ptr<P>, l: ptr<L>, s: slice<u8>) -> bool {
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (i > 0 && (word_char(s[i - 1]) || s[i - 1] == '.')) {
            continue
        }
        for (var j: u64 = 0; j < l[0].gen.len; j += 1) {
            var g: u64 = vget(&l[0].gen, j)
            var name: slice<u8> = text_of(p, get(p, g, 2))
            var end: u64 = i + name.len
            if (end <= s.len && bytes_same(s[i..end], name)) {
                if (end == s.len || !(word_char(s[end]) || s[end] == '<' || s[end] == '.')) {
                    return 1
                }
            }
        }
    }
    return 0
}

// le texte r où chaque G<args> (le plus intérieur d'abord) est remplacé par son instance
fn inst_kind(p: ptr<P>, l: ptr<L>, r: u64, ln: u64) -> u64 {
    var cur: u64 = r
    var rounds: u64 = 0
    while (1 == 1) {
        var s: slice<u8> = text_of(p, cur)
        var at: u64 = NONE
        var g: u64 = NONE
        for (var i: u64 = 0; i < s.len && at == NONE; i += 1) {
            g = generic_head(p, l, s, i)
            if (g != NONE) {
                at = i
            }
        }
        if (at == NONE) {
            if (bare_generic(p, l, s)) {
                unsupported("une struct générique nommée sans ses types (une erreur pour generics)")
            }
            return cur
        }
        rounds += 1
        if (rounds > 64) {
            unsupported("un type générique trop imbriqué")
        }
        var gname: slice<u8> = text_of(p, get(p, g, 2))
        var open: u64 = at + gname.len + 1
        var depth: u64 = 1
        var end: u64 = open
        while (depth > 0) {
            if (end >= s.len) {
                unsupported("un '<' sans '>' (une erreur pour generics)")
            }
            if (s[end] == '<') {
                depth += 1
            } else if (s[end] == '>') {
                depth -= 1
            }
            end += 1
        }
        var args: [u64; 8]
        var na: u64 = 0
        var d: u64 = 0
        var start: u64 = open
        for (var k: u64 = open; k < end; k += 1) {
            var c: u8 = ','
            if (k < end - 1) {
                c = s[k]
            }
            if (c == '<') {
                d += 1
            } else if (c == '>') {
                d -= 1
            }
            if (c == ',' && d == 0) {
                if (na == 8) {
                    unsupported("plus de 8 types à une struct générique")
                }
                var a0: u64 = start
                var a1: u64 = k
                while (a0 < a1 && s[a0] == ' ') {
                    a0 += 1
                }
                while (a1 > a0 && s[a1 - 1] == ' ') {
                    a1 -= 1
                }
                var am: u64 = mark(p)
                for (var q: u64 = a0; q < a1; q += 1) {
                    put_byte(p, s[q])
                }
                args[na] = inst_kind(p, l, since(p, am), ln)
                na += 1
                start = k + 1
            }
        }
        var made: u64 = instance_of(p, l, g, &args[0], na, ln)
        s = text_of(p, cur)
        var m: u64 = mark(p)
        for (var q: u64 = 0; q < at; q += 1) {
            put_byte(p, s[q])
        }
        put_ref(p, made)
        for (var q: u64 = end; q < s.len; q += 1) {
            put_byte(p, s[q])
        }
        cur = since(p, m)
    }
    return cur
}

// un argument de type : un mot connu (entier, bool, f32, f64, ptr, une struct, une enum), ou composé
fn type_arg(p: ptr<P>, l: ptr<L>, a: u64) -> bool {
    var s: slice<u8> = text_of(p, a)
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (!word_char(s[i])) {
            return 1
        }
    }
    if (int_bits(p, a) != 0 || struct_named(p, a) != NONE) {
        return 1
    }
    if (word_is(s, "bool") || word_is(s, "f32") || word_is(s, "f64") || word_is(s, "ptr")) {
        return 1
    }
    for (var j: u64 = 0; j < l[0].ens.len; j += 1) {
        if (same_text(p, get(p, vget(&l[0].ens, j), 2), a)) {
            return 1
        }
    }
    return 0
}

// les mots P (paramètres de g) du texte k remplacés par leurs types (ni précédés de [\w.] ni suivis de \w)
fn substituted(p: ptr<P>, g: u64, args: ptr<u64>, k: u64) -> u64 {
    var s: slice<u8> = text_of(p, k)
    var m: u64 = mark(p)
    var i: u64 = 0
    while (i < s.len) {
        var hit: u64 = NONE
        var hlen: u64 = 0
        if (i == 0 || !(word_char(s[i - 1]) || s[i - 1] == '.')) {
            var pn: u64 = get(p, g, 5)
            var r: u64 = 0
            while (pn != NIL) {
                var name: slice<u8> = text_of(p, get(p, pn, 2))
                var end: u64 = i + name.len
                if (end <= s.len && bytes_same(s[i..end], name) && (end == s.len || !word_char(s[end]))) {
                    hit = r
                    hlen = name.len
                }
                r += 1
                pn = get(p, pn, 7)
            }
        }
        if (hit != NONE) {
            put_ref(p, args[hit])
            i += hlen
        } else {
            put_byte(p, s[i])
            i += 1
        }
    }
    return since(p, m)
}

// l'instance G__a_b de g (faite une fois) : ses champs, les paramètres remplacés
fn instance_of(p: ptr<P>, l: ptr<L>, g: u64, args: ptr<u64>, na: u64, ln: u64) -> u64 {
    var np: u64 = 0
    var pn: u64 = get(p, g, 5)
    while (pn != NIL) {
        np += 1
        pn = get(p, pn, 7)
    }
    if (np != na) {
        unsupported("une struct générique avec trop ou trop peu de types (une erreur pour generics)")
    }
    var m: u64 = mark(p)
    put_ref(p, get(p, g, 2))
    put_str(p, "__")
    for (var j: u64 = 0; j < na; j += 1) {
        if (!type_arg(p, l, args[j])) {
            unsupported("un argument de struct générique qui n'est pas un type (une erreur pour generics)")
        }
        if (j > 0) {
            put_byte(p, '_')
        }
        var a: slice<u8> = text_of(p, args[j])
        var lo: u64 = 0
        var hi: u64 = a.len
        while (lo < hi && (!word_char(a[lo]) || a[lo] == '_')) {
            lo += 1
        }
        while (hi > lo && (!word_char(a[hi - 1]) || a[hi - 1] == '_')) {
            hi -= 1
        }
        var gap: bool = 0
        for (var q: u64 = lo; q < hi; q += 1) {
            if (word_char(a[q])) {
                if (gap) {
                    put_byte(p, '_')
                }
                gap = 0
                put_byte(p, a[q])
            } else {
                gap = 1
            }
        }
    }
    var name: u64 = since(p, m)
    var have: u64 = struct_named(p, name)
    if (have != NONE) {
        return name
    }
    if (l[0].made == 64) {
        unsupported("plus de 64 instances de structs génériques")
    }
    l[0].made += 1
    var st: u64 = node(p, N_STRUCT, get(p, g, 1), name, get(p, g, 3), NIL, NIL, g + 1)   // e : la générique + 1
    vec_push_or_exit(u64, &p[0].structs, &p[0].heap, st)   // déjà là : une union qui se contient
    vec_push_or_exit(u64, &l[0].sts, &p[0].heap, st)
    var fields: u64 = NIL
    var f: u64 = get(p, g, 4)
    while (f != NIL) {
        var k: u64 = get(p, f, 3)
        var fname: slice<u8> = text_of(p, get(p, f, 2))
        if (!word_is(fname, "tag")) {
            k = inst_kind(p, l, substituted(p, g, args, k), ln)
        }
        fields = append(p, fields, node(p, N_PARAM, 0, get(p, f, 2), k, 0, 0, 0))
        f = get(p, f, 7)
    }
    set(p, st, 4, fields)
    if (get(p, st, 3) == 1 && union_niche(p, st, get(p, g, 2))) {
        niche_mark(p, st)
    }
    return name
}

fn template_field(p: ptr<P>, l: ptr<L>, k: u64) -> bool {
    for (var j: u64 = 0; j < l[0].gen.len; j += 1) {
        var f: u64 = get(p, vget(&l[0].gen, j), 4)
        while (f != NIL) {
            if (f == k) {
                return 1
            }
            f = get(p, f, 7)
        }
    }
    return 0
}

fn has_angle(p: ptr<P>, r: u64) -> bool {
    var s: slice<u8> = text_of(p, r)
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] == '<') {
            return 1
        }
    }
    return 0
}

// generics._union_instances : chaque type du module (paramètres, variables, conversions, résultats,
// globales, champs, comptime) et chaque nom avec '<' (size_of(Pair<u32>)) récrits
fn instantiate_all(p: ptr<P>, l: ptr<L>, km: u64) {
    l[0].made = 0
    if (l[0].gen.len == 0) {
        return
    }
    if (l[0].s1[km] != l[0].sts.len) {
        unsupported("des structs génériques et des imports dans cet ordre")
    }
    var n: u64 = p[0].nodes.len / NW
    for (var k: u64 = 0; k < n; k += 1) {
        var kd: u64 = get(p, k, 0)
        var at: u64 = 0
        if (kd == N_VARDECL || kd == N_PARAM || kd == N_FUNCTION || kd == N_GLOBAL) {
            at = 3
        } else if (kd == N_CONVERT) {
            at = 2
        } else if (kd == N_CLET) {
            at = 5
        } else if (kd == N_NAME && has_angle(p, get(p, k, 2))) {
            at = 2
        }
        if (at != 0 && get(p, k, at) != NONE && !(kd == N_PARAM && template_field(p, l, k))) {
            set(p, k, at, inst_kind(p, l, get(p, k, at), get(p, k, 1)))
        }
    }
    l[0].s1[km] = l[0].sts.len                 // les instances : des structs du module principal
}

// --- pointers.check : p + k sur un pointeur typé, un ptr<A> donné où un ptr<B> est voulu (#352, #479) ---
// Les messages de Python (PointerError, une erreur du parseur : FICHIER:L:1: erreur: ...) ; ce que ce
// port ne sait pas écrire pareil (un nom d'instance, un appel par une variable) : refusé.

// la ligne d'un nœud qui en porte une (les expressions de Python n'en ont pas, sauf Cond)
fn pk_line(p: ptr<P>, k: u64, line: u64) -> u64 {
    var kd: u64 = get(p, k, 0)
    if (kd == N_NAME || kd == N_IMM || kd == N_STR || kd == N_BINOP || kd == N_FNCALL || kd == N_CONVERT || kd == N_REF || kd == N_INDEX || kd == N_RANGE || kd == N_VALUES || kd == N_BOOLOP || kd == N_NOT || kd == N_CHAINED) {
        return line
    }
    if (get(p, k, 1) != 0) {
        return get(p, k, 1)
    }
    return line
}

// le type d'un nom (pointers.check : kinds = globales | paramètres | déclarations, la dernière gagne)
fn pk_decl(p: ptr<P>, e: u64, t: u64, chain: u64, found: ptr<u64>) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), t)) {
            found[0] = get(p, k, 3)
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
            if (kd == N_FOREACH || kd == N_CFOR) {
                rr = (1 << 4) | (1 << 5) | (1 << 14)
            } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
                rr = 1 << 12
            }
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                pk_decl(p, get(p, k, fd), t, 0, found)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                pk_decl(p, get(p, k, fd), t, 1, found)
            }
        }
        if (kd == N_MATCH) {
            pk_decl(p, get(p, k, 5), t, 1, found)
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

fn pk_name_kind(p: ptr<P>, f: u64, t: u64) -> u64 {
    var found: u64 = NONE
    pk_decl(p, get(p, f, 5), t, 1, &found)
    if (found != NONE) {
        return found
    }
    var prm: u64 = vw_param(p, f, t)
    if (prm != NIL) {
        return get(p, prm, 3)
    }
    var g: u64 = global_named(p, t)
    if (g != NONE) {
        if (get(p, g, 4) != NONE) {
            var m: u64 = mark(p)
            put_byte(p, '[')
            put_ref(p, get(p, g, 3))
            put_byte(p, ']')
            return since(p, m)
        }
        return get(p, g, 3)
    }
    return NONE
}

// le texte de k sans son préfixe w et son dernier caractère (ptr<T> -> T), NONE si k n'a pas ce préfixe
fn pk_inner(p: ptr<P>, k: u64, w: slice<u8>) -> u64 {
    if (!kt_starts(p, k, w)) {
        return NONE
    }
    var t: slice<u8> = text_of(p, k)
    if (t[t.len - 1] != '>') {
        return NONE
    }
    return word_ref(p, t[w.len..t.len - 1])
}

// slice<T> -> T (slices.elem : slice<T> ou slice<T, n>)
fn pk_slice_elem(p: ptr<P>, k: u64) -> u64 {
    var inner: u64 = pk_inner(p, k, "slice<")
    if (inner == NONE) {
        return NONE
    }
    var t: slice<u8> = text_of(p, inner)
    var end: u64 = 0
    while (end < t.len && t[end] != ',') {
        end += 1
    }
    return word_ref(p, t[0..end])
}

fn pk_ptr_of(p: ptr<P>, elem: u64) -> u64 {
    var m: u64 = mark(p)
    put_str(p, "ptr<")
    if (elem == NONE) {
        put_byte(p, '?')
    } else {
        put_ref(p, elem)
    }
    put_byte(p, '>')
    return since(p, m)
}

// le type d'un champ de la struct nommée sk (pointers._Checker : structs.get(...).get(field)), NONE
fn pk_field(p: ptr<P>, sk: u64, field: u64) -> u64 {
    if (sk == NONE) {
        return NONE
    }
    var ft: slice<u8> = text_of(p, field)
    for (var j: u64 = 0; j < ft.len; j += 1) {
        if (ft[j] == '.' || ft[j] == '@') {
            return NONE                        // v.data, un champ à points : aucune entrée chez Python
        }
    }
    var st: u64 = struct_named(p, sk)
    if (st == NONE) {
        return NONE
    }
    var fl: u64 = get(p, st, 4)
    while (fl != NIL) {
        if (same_text(p, get(p, fl, 2), field)) {
            return get(p, fl, 3)
        }
        fl = get(p, fl, 7)
    }
    return NONE
}

// pointers._Checker.pointee : T d'un ptr<T> ou d'un tableau [T; n], NONE sinon
fn pk_pointee(p: ptr<P>, l: ptr<L>, f: u64, e: u64) -> u64 {
    var kind: u64 = pk_kind(p, l, f, e)
    if (kind == NONE) {
        return NONE
    }
    var inner: u64 = pk_inner(p, kind, "ptr<")
    if (inner != NONE) {
        return inner
    }
    var t: slice<u8> = text_of(p, kind)
    if (t.len >= 2 && t[0] == '[') {
        var end: u64 = 1
        while (end < t.len - 1 && t[end] != ';') {
            end += 1
        }
        var lo: u64 = 1
        while (lo < end && t[lo] == ' ') {
            lo += 1
        }
        while (end > lo && t[end - 1] == ' ') {
            end -= 1
        }
        return word_ref(p, t[lo..end])
    }
    return NONE
}

// la signature d'une fonction ou d'un extern de ce nom, NONE
fn pk_sig(p: ptr<P>, l: ptr<L>, name: u64) -> u64 {
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        if (same_text(p, get(p, vget(&l[0].fns, j), 2), name)) {
            return vget(&l[0].fns, j)
        }
    }
    for (var j: u64 = 0; j < l[0].exs.len; j += 1) {
        if (same_text(p, get(p, vget(&l[0].exs, j), 2), name)) {
            return vget(&l[0].exs, j)
        }
    }
    return NONE
}

// pointers._Checker.kind : le type d'une expression, NONE s'il est inconnu
fn pk_kind(p: ptr<P>, l: ptr<L>, f: u64, e: u64) -> u64 {
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var nt: slice<u8> = text_of(p, get(p, e, 2))
        var dot: u64 = nt.len
        for (var j: u64 = 0; j < nt.len; j += 1) {
            if (nt[j] == '.') {
                dot = j
            }
        }
        if (dot < nt.len) {
            var part: slice<u8> = nt[dot + 1..nt.len]
            if (word_is(part, "ptr")) {        // slices.split : a.ptr, a une slice<T> : ptr<T>
                var el: u64 = pk_slice_elem(p, pk_name_kind(p, f, word_ref(p, nt[0..dot])))
                if (el != NONE) {
                    return pk_ptr_of(p, el)
                }
            }
            if (pk_name_kind(p, f, get(p, e, 2)) == NONE) {   // v.data, v une struct locale : son chemin
                var first: u64 = 0
                while (first < nt.len && nt[first] != '.') {
                    first += 1
                }
                var kind: u64 = pk_name_kind(p, f, word_ref(p, nt[0..first]))
                var at: u64 = first + 1
                while (at <= nt.len) {
                    var end: u64 = at
                    while (end < nt.len && nt[end] != '.') {
                        end += 1
                    }
                    kind = pk_field(p, kind, word_ref(p, nt[at..end]))
                    at = end + 1
                }
                return kind
            }
        }
        return pk_name_kind(p, f, get(p, e, 2))
    }
    if (kd == N_INDEX) {
        var bn: u64 = node(p, N_NAME, 0, get(p, e, 2), 0, 0, 0, 0)
        var elem: u64 = pk_pointee(p, l, f, bn)
        if (get(p, e, 3) == NONE) {
            return elem
        }
        return pk_field(p, elem, get(p, e, 3))
    }
    if (kd == N_CHAINED) {
        var ce: u64 = pk_pointee(p, l, f, get(p, e, 4))
        if (get(p, e, 2) == NONE) {
            return ce
        }
        return pk_field(p, ce, get(p, e, 2))
    }
    if (kd == N_REF) {
        return pk_ptr_of(p, pk_kind(p, l, f, get(p, e, 4)))
    }
    if (kd == N_STR) {
        return word_ref(p, "ptr<u8>")
    }
    if (kd == N_FNCALL) {
        var g: u64 = pk_sig(p, l, get(p, e, 2))
        if (g == NONE) {
            return NONE
        }
        return get(p, g, 3)
    }
    if (kd == N_CONVERT) {
        return get(p, e, 2)
    }
    return NONE
}

// pointers._address : ptr<T>, slice<T> ; un tableau [T; n] comme ptr<T> ; NONE pour le reste
fn pk_address(p: ptr<P>, kind: u64) -> u64 {
    if (kind == NONE) {
        return NONE
    }
    var t: slice<u8> = text_of(p, kind)
    if (t.len >= 2 && t[0] == '[') {
        var semi: u64 = t.len
        for (var j: u64 = 1; j < t.len - 1; j += 1) {
            if (t[j] == ';') {
                semi = j
            }
        }
        var lo: u64 = 1
        var hi: u64 = t.len - 1
        if (semi < t.len) {
            hi = semi
            while (hi > lo && t[hi - 1] == ' ') {
                hi -= 1
            }
            while (lo < hi && t[lo] == ' ') {
                lo += 1
            }
            if (hi == lo) {
                lo = 1
                hi = t.len - 1
            }
        }
        return pk_ptr_of(p, word_ref(p, t[lo..hi]))
    }
    if (kt_starts(p, kind, "ptr<[")) {
        return pk_address(p, word_ref(p, t[4..t.len - 1]))
    }
    if (!kt_starts(p, kind, "ptr<") && !kt_starts(p, kind, "slice<")) {
        return NONE
    }
    for (var j: u64 = 0; j < t.len; j += 1) {
        if (t[j] == '?') {
            return NONE
        }
        if (j + 6 <= t.len && t[j] == 'i' && t[j + 1] == 'n' && t[j + 2] == 'd' && t[j + 3] == 'e' && t[j + 4] == 'x' && t[j + 5] == '<') {
            return NONE
        }
    }
    return kind
}

// un nom d'instance (Ring__u64_4) : Python le montrerait Ring<u64, 4> (shown) ; pas encore
fn pk_plain(p: ptr<P>, k: u64) {
    var t: slice<u8> = text_of(p, k)
    for (var j: u64 = 0; j + 1 < t.len; j += 1) {
        if (t[j] == '_' && t[j + 1] == '_') {
            unsupported("pointers.check : un message qui nommerait une instance générique")
        }
    }
}

// have et wanted : deux adresses de même genre et de types différents (la faute de pk_same)
fn pk_differs(p: ptr<P>, have: u64, wanted: u64) -> bool {
    var a: u64 = pk_address(p, have)
    var b: u64 = pk_address(p, wanted)
    if (a == NONE || b == NONE || same_text(p, a, b)) {
        return 0
    }
    if (kt_starts(p, a, "ptr<") != kt_starts(p, b, "ptr<")) {
        return 0
    }
    return 1
}

// pointers._Given.same : have et wanted, deux adresses de même genre et de types différents
fn pk_same(p: ptr<P>, have: u64, wanted: u64, where: u64, what: u64, line: u64, hint: u64) {
    var a: u64 = pk_address(p, have)
    var b: u64 = pk_address(p, wanted)
    if (a == NONE || b == NONE || same_text(p, a, b)) {
        return
    }
    if (kt_starts(p, a, "ptr<") != kt_starts(p, b, "ptr<")) {
        return                                 // ptr et slice : a.split("<")[0] != b.split("<")[0]
    }
    pk_plain(p, a)
    pk_plain(p, b)
    var m: u64 = mark(p)
    put_str(p, "types incompatibles : ")
    put_ref(p, what)
    put_str(p, " est un ")
    put_ref(p, a)
    put_str(p, ", ")
    put_ref(p, where)
    put_byte(p, ' ')
    put_ref(p, b)
    if (hint != NONE && kt_starts(p, b, "ptr<")) {
        put_str(p, " ; la même adresse lue autrement : ")
        put_ref(p, b)
        put_byte(p, '(')
        put_ref(p, hint)
        put_byte(p, ')')
    }
    pk_refuse(p, line, since(p, m))
}

// PointerError, montrée comme une erreur du parseur sur stderr, coupée comme rich la coupe
fn pk_refuse(p: ptr<P>, line: u64, msg: u64) {
    var mk: u64 = mark(p)
    put_str(p, p[0].path)
    put_byte(p, ':')
    put_number(p, line)
    put_str(p, ":1: erreur: ")
    put_ref(p, msg)
    var lt: slice<u8> = text_of(p, since(p, mk))
    eprint_wrapped(lt)
    sys_exit_group(2)                          // typer.Exit(2), comme la CLI sur une ParseError
}

fn pk_text(p: ptr<P>, e: u64) -> u64 {
    var m: u64 = mark(p)
    put_expr(p, e)
    return since(p, m)
}

// pointers._Given.given : e donné où wanted est voulu
fn pk_given(p: ptr<P>, l: ptr<L>, f: u64, wanted: u64, e: u64, where: u64, line: u64) {
    var have: u64 = pk_kind(p, l, f, e)
    if (!pk_differs(p, have, wanted)) {
        return                                 // les textes seulement pour une faute
    }
    if (get(p, e, 0) == N_REF && wanted != NONE) {
        var wt: slice<u8> = text_of(p, wanted)
        if (word_is(wt, "ptr<u8>")) {
            return                             // &x donné comme ptr<u8> : ses octets
        }
    }
    var again: u64 = e
    if (get(p, e, 0) == N_CONVERT) {
        again = get(p, e, 4)
    }
    pk_same(p, have, wanted, where, pk_text(p, e), line, pk_text(p, again))
}

// le k-ième type de -> (A, B) (exprs.ret_kinds), NONE
fn pk_ret_at(p: ptr<P>, ret: u64, k: u64) -> u64 {
    if (ret == NONE || !kt_starts(p, ret, "(")) {
        return NONE
    }
    var t: slice<u8> = text_of(p, ret)
    var at: u64 = 1
    var j: u64 = 0
    while (at < t.len - 1) {
        var end: u64 = at
        while (end < t.len - 1 && t[end] != ',') {
            end += 1
        }
        if (j == k) {
            var lo: u64 = at
            var hi: u64 = end
            while (lo < hi && t[lo] == ' ') {
                lo += 1
            }
            while (hi > lo && t[hi - 1] == ' ') {
                hi -= 1
            }
            return word_ref(p, t[lo..hi])
        }
        j += 1
        at = end + 1
    }
    return NONE
}

fn pk_where(p: ptr<P>, a: slice<u8>, name: u64, b: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    put_str(p, a)
    put_ref(p, name)
    put_str(p, b)
    return since(p, m)
}

// generics._fn_kind : fn(A,B)->R, ses paramètres un à un contre les arguments ; « f prend un »
fn pk_call_through(p: ptr<P>, l: ptr<L>, f: u64, c: u64, fk: u64, line: u64) {
    if (!kt_starts(p, fk, "fn(")) {
        return
    }
    var t: slice<u8> = text_of(p, fk)
    var close: u64 = 3
    while (close < t.len && t[close] != ')') {   // la première ), comme (.*?)
        close += 1
    }
    if (close >= t.len) {
        return
    }
    var a: u64 = get(p, c, 4)
    var at: u64 = 3
    while (at < close) {
        var end: u64 = at
        while (end < close && t[end] != ',') {
            end += 1
        }
        if (end > at) {                        // [k for k in split(",") if k]
            if (a == NIL) {
                return
            }
            var kind: u64 = word_ref(p, t[at..end])
            pk_given(p, l, f, kind, a, pk_where(p, "", get(p, c, 2), " prend un"), line)
            a = get(p, a, 7)
            t = text_of(p, fk)                 // word_ref a pu agrandir le texte
        }
        at = end + 1
    }
}

// pointers._Given.call : chaque argument contre le paramètre qu'il remplit
fn pk_call(p: ptr<P>, l: ptr<L>, f: u64, c: u64, line: u64) {
    var args: u64 = get(p, c, 4)
    var nargs: u64 = 0
    var a0: u64 = args
    while (a0 != NIL) {
        nargs += 1
        a0 = get(p, a0, 7)
    }
    var fk: u64 = pk_name_kind(p, f, get(p, c, 2))
    if (fk != NONE) {                          // par une variable : fn(ptr<A>, u64) -> u64
        pk_call_through(p, l, f, c, fk, line)
        return
    }
    var g: u64 = pk_sig(p, l, get(p, c, 2))
    if (g == NONE) {
        return
    }
    var nw: u64 = 0
    var pc: u64 = get(p, g, 4)
    while (pc != NIL) {
        nw += 1
        pc = get(p, pc, 7)
    }
    var prm: u64 = get(p, g, 4)
    var a: u64 = args
    while (prm != NIL) {
        if (a == NIL) {
            return
        }
        var kind: u64 = get(p, prm, 3)
        var where: u64 = pk_where(p, "", get(p, c, 2), "")
        var wm: u64 = mark(p)
        put_ref(p, get(p, c, 2))
        put_str(p, "(... ")
        put_ref(p, get(p, prm, 2))
        put_str(p, " ...) prend un")
        where = since(p, wm)
        var have: u64 = pk_address(p, pk_kind(p, l, f, a))
        var pair: bool = 0
        if (kt_starts(p, kind, "slice<") && have != NONE) {
            if (kt_starts(p, have, "ptr<")) {
                pair = 1
            }
        }
        var next: u64 = get(p, a, 7)
        if (pair) {
            var kt: slice<u8> = text_of(p, kind)
            var pw: u64 = pk_ptr_of(p, word_ref(p, kt[6..kt.len - 1]))
            pk_given(p, l, f, pw, a, where, line)
            if (get(p, a, 0) != N_STR || nargs > nw) {
                if (next != NIL) {
                    next = get(p, next, 7)
                }
            }
        } else {
            pk_given(p, l, f, kind, a, where, line)
        }
        a = next
        prm = get(p, prm, 7)
    }
}

// une affectation simple (=, pas +=)
fn pk_no_op(p: ptr<P>, k: u64) -> bool {
    var t: slice<u8> = text_of(p, get(p, k, 2))
    return t.len == 0
}

// pointers._Given.visit : avant les enfants
fn pk_given_walk(p: ptr<P>, l: ptr<L>, f: u64, e: u64, line: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        var ln: u64 = pk_line(p, k, line)
        if (kd == N_FNCALL) {
            pk_call(p, l, f, k, ln)
        } else if (kd == N_VARDECL && get(p, k, 4) != NIL) {
            pk_given(p, l, f, get(p, k, 3), get(p, k, 4), pk_where(p, "", get(p, k, 2), " est un"), ln)
        } else if (kd == N_ASSIGN && copy_assign(p, k) == 0 && is_kind(p, get(p, k, 4), N_VALUES) && is_kind(p, get(p, k, 5), N_FNCALL) && pk_no_op(p, k)) {
            var g: u64 = pk_sig(p, l, get(p, get(p, k, 5), 2))
            if (g != NONE) {
                var t: u64 = get(p, get(p, k, 4), 4)
                var j: u64 = 0
                while (t != NIL) {
                    var rk: u64 = pk_ret_at(p, get(p, g, 3), j)
                    if (rk == NONE) {
                        t = NIL
                    } else {
                        var tk2: u64 = pk_kind(p, l, f, t)
                        if (pk_differs(p, tk2, rk)) {
                            pk_same(p, tk2, rk, pk_where(p, "", get(p, get(p, k, 5), 2), " renvoie là un"), pk_text(p, t), ln, NONE)
                        }
                        j += 1
                        t = get(p, t, 7)
                    }
                }
            }
        } else if (kd == N_ASSIGN && !is_kind(p, get(p, k, 4), N_VALUES) && pk_no_op(p, k)) {
            var tk: u64 = pk_kind(p, l, f, get(p, k, 4))   // avant la marque : pk_kind écrit des mots
            if (pk_differs(p, pk_kind(p, l, f, get(p, k, 5)), tk)) {
                var tw: u64 = mark(p)
                put_expr(p, get(p, k, 4))
                put_str(p, " est un")
                var twr: u64 = since(p, tw)
                pk_given(p, l, f, tk, get(p, k, 5), twr, ln)
            }
        } else if (kd == N_RETURN && is_kind(p, get(p, k, 4), N_VALUES)) {
            var it: u64 = get(p, get(p, k, 4), 4)
            var j2: u64 = 0
            while (it != NIL) {
                var rk2: u64 = pk_ret_at(p, get(p, f, 3), j2)
                if (rk2 == NONE) {
                    it = NIL
                } else {
                    pk_given(p, l, f, rk2, it, pk_where(p, "", get(p, f, 2), " renvoie là un"), ln)
                    j2 += 1
                    it = get(p, it, 7)
                }
            }
        } else if (kd == N_RETURN && get(p, k, 4) != NIL) {
            pk_given(p, l, f, get(p, f, 3), get(p, k, 4), pk_where(p, "", get(p, f, 2), " renvoie un"), ln)
        }
        pk_children(p, l, f, k, ln, 1)
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// les enfants de k, pour pk_given_walk (mode 1) ou pk_arith (mode 2) ; un nœud inconnu : refusé
fn pk_children(p: ptr<P>, l: ptr<L>, f: u64, k: u64, ln: u64, mode: u64) {
    var kd: u64 = get(p, k, 0)
    var rr: u64 = child_roles(kd)
    if (rr == NONE) {
        rr = 0
        if (kd == N_FOREACH || kd == N_CFOR) {
            rr = (1 << 4) | (1 << 5) | (1 << 14)
        } else if (kd == N_SCOPE || kd == N_SSTACK || kd == N_DEFER) {
            rr = 1 << 12
        } else if (kd == N_GOTO || kd == N_YIELD || kd == N_BIND || kd == N_MASKED) {
            rr = 1 << 4
        } else if (kd == N_SPAWN) {
            rr = (1 << 4) | (1 << 13)
        } else if (kd == N_PARALLEL) {
            rr = (1 << 12) | (1 << 5)
        } else if (kd == N_AWAIT) {
            rr = (1 << 4) | (1 << 5)
        } else if (kd == N_RED) {
            rr = (1 << 4) | (1 << 5) | (1 << 6)
        } else if (kd == N_RED2) {
            rr = 1 << 3
        } else if (kd == N_GENFOR) {
            rr = (1 << 4) | (1 << 13)
        } else if (kd == N_CLOSURE) {
            rr = 1 << 5
        } else if (kd != N_MODE && kd != N_LABEL && kd != N_CLET && kd != N_OPTMODE && kd != N_PROFILE && kd != N_EXPECT && kd != N_EXPECT2 && kd != N_OPTPASS && kd != N_PAIR) {
            unsupported("pointers.check : une instruction que ce contrôle ne parcourt pas")
        }
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        var how: u64 = 2
        if (((rr >> fd) & 1) != 0) {
            how = 0
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            how = 1
        }
        if (how != 2 && mode == 1) {
            pk_given_walk(p, l, f, get(p, k, fd), ln, how)
        } else if (how != 2) {
            pk_arith(p, l, f, get(p, k, fd), ln, how)
        }
    }
    if (kd == N_MATCH && mode == 1) {
        pk_given_walk(p, l, f, get(p, k, 5), ln, 1)
    } else if (kd == N_MATCH) {
        pk_arith(p, l, f, get(p, k, 5), ln, 1)
    }
}

// pointers._Checker.visit : les enfants d'abord, puis p + k, p - k sur un pointeur typé
fn pk_arith(p: ptr<P>, l: ptr<L>, f: u64, e: u64, line: u64, chain: u64) {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var ln: u64 = pk_line(p, k, line)
        pk_children(p, l, f, k, ln, 2)
        if (is_kind(p, k, N_BINOP) && (op_is(p, k, "+") || op_is(p, k, "-"))) {
            var left: u64 = pk_pointee(p, l, f, get(p, k, 4))
            var right: u64 = pk_pointee(p, l, f, get(p, k, 5))
            if (left != NONE || right != NONE) {
                pk_arith_error(p, f, k, left, right, ln)
            }
        }
        if (chain == 0) {
            return
        }
        k = get(p, k, 7)
    }
}

// pointers._Checker.message
fn pk_arith_error(p: ptr<P>, f: u64, e: u64, left: u64, right: u64, line: u64) {
    var plus: bool = op_is(p, e, "+")
    var q: u64 = get(p, e, 4)
    var by: u64 = get(p, e, 5)
    var elem: u64 = left
    if (left == NONE) {
        q = get(p, e, 5)
        by = get(p, e, 4)
        elem = right
    }
    var km: u64 = mark(p)                      // k, entre parenthèses pour p - (a + b)
    if (!plus && is_kind(p, by, N_BINOP)) {
        put_byte(p, '(')
        put_expr(p, by)
        put_byte(p, ')')
    } else {
        put_expr(p, by)
    }
    var kt: u64 = since(p, km)
    var m: u64 = mark(p)
    put_expr(p, e)
    if (left != NONE && right != NONE) {
        if (plus) {
            put_str(p, " : deux adresses ne s'additionnent pas")
        } else {
            put_str(p, " : en octets ou en éléments ? Écris u64(")
            put_expr(p, get(p, e, 4))
            put_str(p, ") - u64(")
            put_expr(p, get(p, e, 5))
            put_str(p, ") pour des octets")
        }
    } else if (left == NONE && !plus) {
        put_str(p, " : une adresse ne se soustrait pas d'un nombre")
    } else {
        put_str(p, " : en octets ou en éléments ? Écris ")
        var indexed: bool = 0
        if (is_kind(p, q, N_NAME)) {
            var qt: slice<u8> = text_of(p, get(p, q, 2))
            indexed = pk_name_kind(p, f, get(p, q, 2)) != NONE
            if (qt.len > 4 && qt[qt.len - 4] == '.' && qt[qt.len - 3] == 'p' && qt[qt.len - 2] == 't' && qt[qt.len - 1] == 'r') {
                indexed = 1
            }
        }
        if (indexed) {
            put_byte(p, '&')
            put_expr(p, q)
            put_byte(p, '[')
            if (plus) {
                put_ref(p, kt)
            } else if (is_kind(p, by, N_IMM)) {
                put_byte(p, '-')
                put_ref(p, kt)
            } else {
                put_str(p, "0 - ")
                put_ref(p, kt)
            }
            put_byte(p, ']')
        } else {
            put_str(p, "q ")
            put_ref(p, get(p, e, 2))
            put_str(p, "= ")
            put_ref(p, kt)
            put_str(p, " sur une variable q")
        }
        put_str(p, " pour des éléments, ")
        var et: slice<u8> = text_of(p, elem)
        if (word_is(et, "?")) {
            put_str(p, "ptr<T>")
        } else {
            put_str(p, "ptr<")
            put_ref(p, elem)
            put_byte(p, '>')
        }
        put_str(p, "(u64(")
        put_expr(p, q)
        put_str(p, ") ")
        put_ref(p, get(p, e, 2))
        put_byte(p, ' ')
        put_ref(p, kt)
        put_str(p, ") pour des octets")
    }
    pk_plain(p, since(p, m))
    pk_refuse(p, line, since(p, m))
}

// pointers.check : chaque fonction (pas les génériques, remplacées par leurs instances chez Python),
// l'arithmétique puis les pointeurs donnés
fn pointers_all(p: ptr<P>, l: ptr<L>) {
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        if (generic_fn(p, f)) {
            continue
        }
        pk_arith(p, l, f, get(p, f, 5), get(p, f, 1), 1)
        pk_given_walk(p, l, f, get(p, f, 5), get(p, f, 1), 1)
    }
}

// enums._Checker.match, avant que les types soient remplacés : le match sur une variable de type
// enum note l'enum (a : son nœud + 1) et le nombre de variantes qu'aucun bras ne nomme (b) ; sans
// else, Python refuse (une variante sans bras, ou une valeur hors de l'enum)
fn annotate_matches(p: ptr<P>, l: ptr<L>) {
    p[0].mixed = NIL
    if (l[0].ens.len == 0) {
        return
    }
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        annotate_block(p, l, f, get(p, f, 5))
    }
}

// les lectures base[...].v d'une variante d'union dans cette expression : (base, champ, type) ajoutés
fn union_reads(p: ptr<P>, l: ptr<L>, f: u64, e: u64, out: ptr<u64>, n: ptr<u64>) {
    if (e == NIL) {
        return
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_INDEX) {
        if (get(p, e, 3) != NONE && !is_tag(p, get(p, e, 3)) && n[0] < 60) {
            var bk: u64 = declared_kind(p, l, f, get(p, e, 2))
            if (bk != NONE && ptr_elem(p, bk) != NONE) {
                var stn: u64 = struct_named(p, ptr_elem(p, bk))
                if (stn != NONE && get(p, stn, 3) == 1) {
                    out[n[0]] = get(p, e, 2)
                    out[n[0] + 1] = get(p, e, 3)
                    n[0] += 2
                }
            }
        }
        union_reads(p, l, f, get(p, e, 4), out, n)
        return
    }
    if (kd == N_FNCALL || kd == N_VALUES || kd == N_ATOMIC) {
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            union_reads(p, l, f, a, out, n)
            a = get(p, a, 7)
        }
        return
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP || kd == N_RANGE || kd == N_CHAINED) {
        union_reads(p, l, f, get(p, e, 4), out, n)
        union_reads(p, l, f, get(p, e, 5), out, n)
    } else if (kd == N_NOT || kd == N_CONVERT || kd == N_REF) {
        union_reads(p, l, f, get(p, e, 4), out, n)
    }
}

// exprs.Lowerer.mem_types (x86) : deux variantes d'une même base lues dans une instruction, la
// même adresse peut-être, chargées avec le type de la dernière ; la fonction est notée (refusée sur x86)
fn note_mixed(p: ptr<P>, l: ptr<L>, f: u64, a: u64, b: u64) {
    var rd: [u64; 64]
    var n: u64 = 0
    union_reads(p, l, f, a, &rd[0], &n)
    union_reads(p, l, f, b, &rd[0], &n)
    for (var i: u64 = 0; i < n; i += 2) {
        for (var j: u64 = i + 2; j < n; j += 2) {
            if (same_text(p, rd[i], rd[j]) && !same_text(p, rd[i + 1], rd[j + 1])) {
                var mx: u64 = node(p, N_PAIR, 0, f, 0, 0, 0, 0)
                set(p, mx, 7, p[0].mixed)
                p[0].mixed = mx
                return
            }
        }
    }
}

fn mixed_fn(p: ptr<P>, f: u64) -> bool {
    var x: u64 = p[0].mixed
    while (x != NIL) {
        if (get(p, x, 2) == f) {
            return 1
        }
        x = get(p, x, 7)
    }
    return 0
}

fn annotate_block(p: ptr<P>, l: ptr<L>, f: u64, head: u64) {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_ASSIGN) {
            note_mixed(p, l, f, get(p, k, 4), get(p, k, 5))
        } else if (kd == N_FOR) {
            note_mixed(p, l, f, get(p, k, 4), NIL)
            if (get(p, k, 2) != NIL) {
                note_mixed(p, l, f, get(p, get(p, k, 2), 4), get(p, get(p, k, 2), 5))
            }
            if (get(p, k, 5) != NIL) {
                note_mixed(p, l, f, get(p, get(p, k, 5), 4), get(p, get(p, k, 5), 5))
            }
        } else if (kd == N_IF || kd == N_WHILE || kd == N_LOOP || kd == N_VARDECL || kd == N_RETURN || kd == N_CALLSTMT || kd == N_MATCH || kd == N_GOTO) {
            note_mixed(p, l, f, get(p, k, 4), NIL)
        }
        if (kd == N_IF) {
            annotate_block(p, l, f, get(p, k, 5))
            annotate_block(p, l, f, get(p, k, 6))
        } else if (kd == N_WHILE || kd == N_LOOP) {
            annotate_block(p, l, f, get(p, k, 5))
            annotate_block(p, l, f, get(p, k, 6))
        } else if (kd == N_FOR) {
            annotate_block(p, l, f, get(p, k, 6))
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                annotate_block(p, l, f, get(p, am, 5))
                am = get(p, am, 7)
            }
            annotate_match(p, l, f, k)
        }
        k = get(p, k, 7)
    }
}

// le type déclaré du nom : une variable de f, un paramètre, une globale ; NONE sinon
fn declared_kind(p: ptr<P>, l: ptr<L>, f: u64, name: u64) -> u64 {
    var d: u64 = decl_in(p, get(p, f, 5), name)
    if (d != NONE) {
        return d
    }
    var prm: u64 = get(p, f, 4)
    while (prm != NIL) {
        if (same_text(p, get(p, prm, 2), name)) {
            return get(p, prm, 3)
        }
        prm = get(p, prm, 7)
    }
    for (var g: u64 = 0; g < l[0].gls.len; g += 1) {
        var gn: u64 = vget(&l[0].gls, g)
        if (same_text(p, get(p, gn, 2), name) && get(p, gn, 4) == NONE) {
            return get(p, gn, 3)
        }
    }
    return NONE
}

fn decl_in(p: ptr<P>, head: u64, name: u64) -> u64 {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var got: u64 = NONE
        if (kd == N_VARDECL && same_text(p, get(p, k, 2), name)) {
            return get(p, k, 3)
        }
        if (kd == N_IF || kd == N_WHILE || kd == N_LOOP) {
            got = decl_in(p, get(p, k, 5), name)
            if (got == NONE) {
                got = decl_in(p, get(p, k, 6), name)
            }
        } else if (kd == N_FOR) {
            got = decl_in(p, get(p, k, 2), name)
            if (got == NONE) {
                got = decl_in(p, get(p, k, 6), name)
            }
        } else if (kd == N_MATCH) {
            var am: u64 = get(p, k, 5)
            while (am != NIL && got == NONE) {
                got = decl_in(p, get(p, am, 5), name)
                am = get(p, am, 7)
            }
        }
        if (got != NONE) {
            return got
        }
        k = get(p, k, 7)
    }
    return NONE
}

// enums._Checker.kind : une variable, p[i] (l'élément de ptr<E>), p[i].f (le champ de la struct)
fn match_kind(p: ptr<P>, l: ptr<L>, f: u64, value: u64) -> u64 {
    var kd: u64 = get(p, value, 0)
    if (kd == N_NAME) {
        return declared_kind(p, l, f, get(p, value, 2))
    }
    if (kd != N_INDEX) {
        return NONE
    }
    var bk: u64 = declared_kind(p, l, f, get(p, value, 2))
    if (bk == NONE || ptr_elem(p, bk) == NONE) {
        return NONE
    }
    if (get(p, value, 3) == NONE) {
        return ptr_elem(p, bk)
    }
    var stn: u64 = struct_named(p, ptr_elem(p, bk))
    if (stn == NONE) {
        return NONE
    }
    var fl: u64 = get(p, stn, 4)
    while (fl != NIL) {
        if (same_text(p, get(p, fl, 2), get(p, value, 3))) {
            return get(p, fl, 3)
        }
        fl = get(p, fl, 7)
    }
    return NONE
}

fn is_tag(p: ptr<P>, r: u64) -> bool {
    var s: slice<u8> = text_of(p, r)
    return word_is(s, "tag")
}

// le rang de la variante nommée par ce champ, NONE si ce n'en est pas une
fn variant_rank(p: ptr<P>, en: u64, field: u64) -> u64 {
    var r: u64 = 0
    var vr: u64 = get(p, en, 4)
    while (vr != NIL) {
        if (same_text(p, get(p, vr, 2), field)) {
            return r
        }
        r += 1
        vr = get(p, vr, 7)
    }
    return NONE
}

// enums._Checker.reads_of_others, en plus large (l'indice n'est pas comparé) : base[...].v lu,
// v une variante hors de allowed (des bits sur les rangs)
fn bad_read(p: ptr<P>, e: u64, base: u64, en: u64, allowed: u64) -> bool {
    if (e == NIL) {
        return 0
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_INDEX) {
        if (get(p, e, 3) != NONE && same_text(p, get(p, e, 2), base) && !is_tag(p, get(p, e, 3))) {
            var r: u64 = variant_rank(p, en, get(p, e, 3))
            if (r != NONE && (r >= 64 || ((allowed >> r) & 1) == 0)) {
                return 1
            }
        }
        return bad_read(p, get(p, e, 4), base, en, allowed)
    }
    if (kd == N_FNCALL || kd == N_VALUES || kd == N_ATOMIC) {
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            if (bad_read(p, a, base, en, allowed)) {
                return 1
            }
            a = get(p, a, 7)
        }
        return 0
    }
    if (kd == N_BINOP || kd == N_COND || kd == N_BOOLOP || kd == N_RANGE || kd == N_CHAINED) {
        return bad_read(p, get(p, e, 4), base, en, allowed) || bad_read(p, get(p, e, 5), base, en, allowed)
    }
    if (kd == N_NOT || kd == N_CONVERT || kd == N_REF) {
        return bad_read(p, get(p, e, 4), base, en, allowed)
    }
    return 0
}

fn plain_assign(p: ptr<P>, k: u64) -> bool {
    var op: slice<u8> = text_of(p, get(p, k, 2))
    return op.len == 0
}

fn bad_reads(p: ptr<P>, head: u64, base: u64, en: u64, allowed: u64) -> bool {
    var k: u64 = head
    while (k != NIL) {
        var kd: u64 = get(p, k, 0)
        var bad: bool = 0
        if (kd == N_IF || kd == N_WHILE || kd == N_LOOP) {
            if (bad_read(p, get(p, k, 4), base, en, allowed) || bad_reads(p, get(p, k, 5), base, en, allowed) || bad_reads(p, get(p, k, 6), base, en, allowed)) {
                bad = 1
            }
        } else if (kd == N_FOR) {
            if (bad_reads(p, get(p, k, 2), base, en, allowed) || bad_read(p, get(p, k, 4), base, en, allowed) || bad_reads(p, get(p, k, 5), base, en, allowed) || bad_reads(p, get(p, k, 6), base, en, allowed)) {
                bad = 1
            }
        } else if (kd == N_ASSIGN) {
            var tg: u64 = get(p, k, 4)         // écrite : permise (un changement de variante), son indice lu
            var tread: u64 = tg
            if (get(p, tg, 0) == N_INDEX && plain_assign(p, k)) {
                tread = get(p, tg, 4)
            }
            if (bad_read(p, tread, base, en, allowed) || bad_read(p, get(p, k, 5), base, en, allowed)) {
                bad = 1
            }
        } else if (kd == N_VARDECL || kd == N_RETURN || kd == N_CALLSTMT || kd == N_GOTO) {
            if (bad_read(p, get(p, k, 4), base, en, allowed)) {
                bad = 1
            }
        } else if (kd == N_MATCH) {
            if (bad_read(p, get(p, k, 4), base, en, allowed)) {
                bad = 1
            }
            var am: u64 = get(p, k, 5)
            while (am != NIL) {
                if (bad_reads(p, get(p, am, 5), base, en, allowed)) {
                    bad = 1
                }
                am = get(p, am, 7)
            }
        }
        if (bad) {
            return 1
        }
        k = get(p, k, 7)
    }
    return 0
}

// les variantes que le bras nomme (bits sur les rangs)
fn arm_bits(p: ptr<P>, am: u64, en: u64, prefix: u64) -> u64 {
    var bits: u64 = 0
    var r: u64 = 0
    var vr: u64 = get(p, en, 4)
    while (vr != NIL && r < 64) {
        var x: u64 = get(p, am, 4)
        while (x != NIL) {
            if ((get(p, x, 0) == N_IMM && get(p, x, 3) == 0 && get(p, x, 2) == get(p, vr, 3)) || (get(p, x, 0) == N_NAME && names_variant(p, get(p, x, 2), prefix, get(p, vr, 2)))) {
                bits = bits | (1 << r)
            }
            x = get(p, x, 7)
        }
        r += 1
        vr = get(p, vr, 7)
    }
    return bits
}

// chaque valeur des bras nomme une variante (sans else, une autre est une erreur pour sema)
fn arms_named(p: ptr<P>, st: u64, en: u64, prefix: u64) -> bool {
    var am: u64 = get(p, st, 5)
    while (am != NIL) {
        var x: u64 = get(p, am, 4)
        while (x != NIL) {
            var ok: bool = 0
            var vr: u64 = get(p, en, 4)
            while (vr != NIL) {
                if ((get(p, x, 0) == N_IMM && get(p, x, 3) == 0 && get(p, x, 2) == get(p, vr, 3)) || (get(p, x, 0) == N_NAME && names_variant(p, get(p, x, 2), prefix, get(p, vr, 2)))) {
                    ok = 1
                }
                vr = get(p, vr, 7)
            }
            if (!ok) {
                return 0
            }
            x = get(p, x, 7)
        }
        am = get(p, am, 7)
    }
    return 1
}

fn annotate_match(p: ptr<P>, l: ptr<L>, f: u64, st: u64) {
    var value: u64 = get(p, st, 4)
    var kind: u64 = match_kind(p, l, f, value)
    if (kind == NONE) {
        return
    }
    var en: u64 = NONE
    for (var j: u64 = 0; j < l[0].ens.len; j += 1) {
        var e: u64 = vget(&l[0].ens, j)
        if (same_text(p, get(p, e, 2), kind)) {
            en = e
        }
    }
    if (en == NONE) {
        return
    }
    var prefix: u64 = get(p, en, 2)
    if (get(p, en, 5) != NONE) {
        prefix = get(p, en, 5)
    }
    var missing: u64 = 0
    var has_else: u64 = 0
    var vr: u64 = get(p, en, 4)
    while (vr != NIL) {                        // chaque variante : un bras la nomme-t-il ?
        var named: u64 = 0
        var am: u64 = get(p, st, 5)
        while (am != NIL) {
            if (get(p, am, 4) == NIL) {
                has_else = 1
            }
            var x: u64 = get(p, am, 4)
            while (x != NIL) {
                if (get(p, x, 0) == N_IMM && get(p, x, 3) == 0 && get(p, x, 2) == get(p, vr, 3)) {
                    named = 1
                }
                if (get(p, x, 0) == N_NAME && names_variant(p, get(p, x, 2), prefix, get(p, vr, 2))) {
                    named = 1
                }
                x = get(p, x, 7)
            }
            am = get(p, am, 7)
        }
        if (named == 0) {
            missing += 1
        }
        vr = get(p, vr, 7)
    }
    if (has_else == 0 && (missing != 0 || !arms_named(p, st, en, prefix))) {
        unsupported("un match sur une enum sans else (une erreur pour sema)")
    }
    if (get(p, en, 5) != NONE && get(p, value, 0) == N_INDEX && get(p, value, 3) != NONE && is_tag(p, get(p, value, 3))) {
        var nvar: u64 = 0
        var named_all: u64 = 0
        var vq: u64 = get(p, en, 4)
        while (vq != NIL) {
            nvar += 1
            vq = get(p, vq, 7)
        }
        if (nvar > 63) {
            unsupported("une union de plus de 63 variantes")
        }
        var aq: u64 = get(p, st, 5)
        while (aq != NIL) {
            named_all = named_all | arm_bits(p, aq, en, prefix)
            aq = get(p, aq, 7)
        }
        aq = get(p, st, 5)
        while (aq != NIL) {                    // un bras lit une variante qu'il ne traite pas : refusé
            var allowed: u64 = arm_bits(p, aq, en, prefix)
            if (get(p, aq, 4) == NIL) {
                allowed = ((1 << nvar) - 1) & (named_all ^ 0xFFFFFFFFFFFFFFFF)
            }
            if (bad_reads(p, get(p, aq, 5), get(p, value, 2), en, allowed)) {
                unsupported("un bras de match qui lit une autre variante de l'union (une erreur pour sema)")
            }
            aq = get(p, aq, 7)
        }
    }
    set(p, st, 2, en + 1)
    set(p, st, 3, missing)
}

// le texte n est prefix.variant
fn names_variant(p: ptr<P>, n: u64, prefix: u64, variant: u64) -> bool {
    var s: slice<u8> = text_of(p, n)
    var a: slice<u8> = text_of(p, prefix)
    var b: slice<u8> = text_of(p, variant)
    if (s.len != a.len + 1 + b.len) {
        return 0
    }
    if (!bytes_same(s[0..a.len], a) || s[a.len] != '.') {
        return 0
    }
    var rest: slice<u8> = s[a.len + 1..s.len]
    return bytes_same(rest, b)
}

// --- regunions.rewrite : une union d'entiers (Option<u64>, Result<u64, u32>) dans des registres ---
// r.tag (u8) et un porteur r.i (le type des variantes, u64 s'ils diffèrent) ; rendue par plusieurs
// résultats (u8, porteur), donnée en deux paramètres. Pas encore : une niche, un flottant, une
// slice, ?, match sur l'union, ses éléments en mémoire : la fonction est refusée si elle est atteinte.

struct RS {
    n: u64
    st: [u64; 64]           // les unions (N_STRUCT)
    ok: [u64; 64]           // 1 : dans des registres, d'une forme portée ; 2 : pas encore
    carrier: [u64; 64]      // le type du porteur i
    prefix: [u64; 64]       // Option (Option.None), le nom de l'union sinon
    empty: [u64; 64]        // une niche : la variante vide (sa valeur : 0, un pointeur nul) ; NONE sinon
    upar: u64               // N_PAIR (nom, 0) : les fonctions qui prennent une union
}

struct RU {
    rs: ptr<RS>
    env: u64                // N_PAIR (nom, type) : les paramètres, puis chaque déclaration
    ret: u64                // l'union rendue, ou NONE
    count: u64              // try1, try2 : les temporaires
    bad: u64                // 1 : une forme pas encore portée
    line: u64               // la ligne de l'instruction (celle d'une Cond écrite)
}

fn ru_int_kind(p: ptr<P>, k: u64) -> bool {
    var s: slice<u8> = text_of(p, k)
    if (word_is(s, "u8") || word_is(s, "u16") || word_is(s, "u32") || word_is(s, "u64")) {
        return 1
    }
    if (word_is(s, "i8") || word_is(s, "i16") || word_is(s, "i32") || word_is(s, "i64")) {
        return 1
    }
    return 0
}

fn ru_ptr_kind(p: ptr<P>, k: u64) -> bool {
    var s: slice<u8> = text_of(p, k)
    return s.len > 4 && word_is(s[0..4], "ptr<")
}

// l'enum des variantes de l'union (U#tag), ou NONE
fn ru_tags(p: ptr<P>, l: ptr<L>, prefix: u64) -> u64 {
    for (var j: u64 = 0; j < l[0].ens.len; j += 1) {
        var en: u64 = vget(&l[0].ens, j)
        if (get(p, en, 5) != NONE && same_text(p, get(p, en, 5), prefix)) {
            return en
        }
    }
    return NONE
}

// regunions._unions : les unions du programme, leur porteur
fn ru_unions(p: ptr<P>, l: ptr<L>, rs: ptr<RS>) {
    rs[0].n = 0
    rs[0].upar = NIL
    for (var j: u64 = 0; j < l[0].sts.len; j += 1) {
        var st: u64 = vget(&l[0].sts, j)
        if (get(p, st, 3) != 1) {
            continue
        }
        var prefix: u64 = get(p, st, 2)
        var gl: u64 = get(p, st, 6) & (NICHE_BIT - 1)
        if (gl != 0) {                         // une instance : le nom de la générique
            prefix = get(p, gl - 1, 2)
        }
        var empty: u64 = NONE
        if ((get(p, st, 6) & NICHE_BIT) != 0) {
            var en0: u64 = ru_tags(p, l, prefix)
            var vr0: u64 = get(p, en0, 4)
            var full: u64 = get(p, get(p, get(p, st, 4), 7), 2)
            while (vr0 != NIL) {
                if (!same_text(p, get(p, vr0, 2), full)) {
                    empty = get(p, vr0, 2)
                }
                vr0 = get(p, vr0, 7)
            }
        }
        var ok: u64 = 1
        var carrier: u64 = NONE
        var mixed: u64 = 0
        var ptrs: u64 = 0
        var f: u64 = get(p, get(p, st, 4), 7)
        if (f == NIL) {
            ok = 2
        }
        while (f != NIL) {
            var k: u64 = get(p, f, 3)
            if (ru_ptr_kind(p, k)) {
                ptrs = 1
            } else if (!ru_int_kind(p, k)) {
                ok = 2                         // un flottant, un bool, une struct, une slice : pas encore
            }
            if (carrier == NONE) {
                carrier = k
            } else if (!same_text(p, carrier, k)) {
                mixed = 1
            }
            f = get(p, f, 7)
        }
        if (mixed == 1 && ptrs == 1) {
            ok = 2                             // un pointeur et un entier : en mémoire chez Python
        }
        if (mixed == 1) {
            carrier = word_ref(p, "u64")
        }
        if (ru_tags(p, l, prefix) == NONE) {
            ok = 2
        }
        if (rs[0].n == 64) {
            unsupported("regunions : plus de 64 unions")
        }
        rs[0].st[rs[0].n] = st
        rs[0].ok[rs[0].n] = ok
        rs[0].carrier[rs[0].n] = carrier
        rs[0].prefix[rs[0].n] = prefix
        rs[0].empty[rs[0].n] = empty
        rs[0].n += 1
    }
}

// l'union de type k (son rang), ou NONE
fn ru_of_kind(p: ptr<P>, rs: ptr<RS>, k: u64) -> u64 {
    if (k == NONE || k == NIL) {
        return NONE
    }
    for (var j: u64 = 0; j < rs[0].n; j += 1) {
        if (same_text(p, get(p, rs[0].st[j], 2), k)) {
            return j
        }
    }
    return NONE
}

// le type de la variante v de l'union u ; NIL : une étiquette seule ; NONE : pas une variante
fn ru_variant(p: ptr<P>, l: ptr<L>, rs: ptr<RS>, u: u64, v: u64) -> u64 {
    var f: u64 = get(p, get(p, rs[0].st[u], 4), 7)
    while (f != NIL) {
        if (same_text(p, get(p, f, 2), v)) {
            return get(p, f, 3)
        }
        f = get(p, f, 7)
    }
    var en: u64 = ru_tags(p, l, rs[0].prefix[u])
    var vr: u64 = get(p, en, 4)
    while (vr != NIL) {
        if (same_text(p, get(p, vr, 2), v)) {
            return NIL
        }
        vr = get(p, vr, 7)
    }
    return NONE
}

// le texte t après "prefix." , ou NONE
fn ru_after(p: ptr<P>, t: u64, prefix: u64) -> u64 {
    var s: slice<u8> = text_of(p, t)
    var a: slice<u8> = text_of(p, prefix)
    if (s.len <= a.len + 1) {
        return NONE
    }
    if (!bytes_same(s[0..a.len], a) || s[a.len] != '.') {
        return NONE
    }
    var rest: slice<u8> = s[a.len + 1..s.len]
    var m: u64 = mark(p)
    put_str(p, rest)
    return since(p, m)
}

// var.suffixe
fn ru_part(p: ptr<P>, var_name: u64, suffix: slice<u8>) -> u64 {
    var m: u64 = mark(p)
    put_ref(p, var_name)
    put_byte(p, '.')
    put_str(p, suffix)
    return since(p, m)
}

fn ru_named(p: ptr<P>, t: u64) -> u64 {
    return node(p, N_NAME, 0, t, 0, 0, 0, 0)
}

fn ru_refuse(what: slice<u8>) {
    eprint("ir : regunions : ")
    eprint(what)
    eprint(" (une erreur pour Python)\n")
    sys_exit_group(3)
}

// une déclaration (nom, type) de plus ; deux types pour un nom dont l'un est une union : pas encore
fn ru_declare(p: ptr<P>, ru: ptr<RU>, name: u64, k: u64, param: u64) {
    var rs: ptr<RS> = ru[0].rs
    var e: u64 = ru[0].env
    while (e != NIL) {
        if (same_text(p, get(p, e, 2), name) && !same_text(p, get(p, e, 3), k)) {
            if (ru_of_kind(p, rs, k) != NONE || ru_of_kind(p, rs, get(p, e, 3)) != NONE) {
                ru[0].bad = 1
            }
        }
        e = get(p, e, 4)
    }
    ru[0].env = node(p, N_PAIR, 0, name, k, ru[0].env, param, 0)
}

// le type de la variable t (env de Python : une déclaration, la première, avant un paramètre), ou NONE
fn ru_env_kind(p: ptr<P>, ru: ptr<RU>, t: u64) -> u64 {
    var decl: u64 = NONE
    var param: u64 = NONE
    var e: u64 = ru[0].env
    while (e != NIL) {
        if (same_text(p, get(p, e, 2), t)) {
            if (get(p, e, 5) == 1) {
                param = get(p, e, 3)
            } else {
                decl = get(p, e, 3)
            }
        }
        e = get(p, e, 4)
    }
    if (decl != NONE) {
        return decl
    }
    return param
}

// le champ nommé step de la struct nommée k (son type), ou NONE
fn ru_field_kind(p: ptr<P>, l: ptr<L>, k: u64, step: u64) -> u64 {
    for (var j: u64 = 0; j < l[0].sts.len; j += 1) {
        var st: u64 = vget(&l[0].sts, j)
        if (same_text(p, get(p, st, 2), k)) {
            var f: u64 = get(p, st, 4)
            while (f != NIL) {
                if (same_text(p, get(p, f, 2), step)) {
                    return get(p, f, 3)
                }
                f = get(p, f, 7)
            }
            return NONE
        }
    }
    return NONE
}

// regunions._Function.kind_at : le type de p[i] (sans champ) ou de p[i].val, ou NONE
fn ru_kind_at(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, e: u64) -> u64 {
    var base: u64 = get(p, e, 2)
    var k: u64 = ru_env_kind(p, ru, base)
    if (k == NONE) {
        var g: u64 = global_named(p, base)
        if (g == NONE || (get(p, g, 4) == NONE)) {
            return NONE
        }
        k = get(p, g, 3)                       // une globale tableau : [kind; 1]
    } else {
        var s: slice<u8> = text_of(p, k)
        var form: u64 = 0
        if (s.len > 5 && word_is(s[0..4], "ptr<")) {
            form = 1
        } else if (s.len > 2 && s[0] == '[') {
            form = 2
        }
        if (form == 0) {
            return NONE
        }
        var m: u64 = mark(p)
        if (form == 1) {
            put_str(p, s[4..s.len - 1])
        } else {
            var i: u64 = 1
            while (i < s.len && s[i] != ';') {
                i += 1
            }
            var hi: u64 = i
            while (hi > 1 && s[hi - 1] == ' ') {
                hi -= 1
            }
            put_str(p, s[1..hi])
        }
        k = since(p, m)
    }
    var fl: u64 = get(p, e, 3)
    if (fl == NONE || fl == NIL || fl == 0) {
        return k
    }
    var f: slice<u8> = text_of(p, fl)
    var at: u64 = 0
    while (at <= f.len) {
        var end: u64 = at
        while (end < f.len && f[end] != '.') {
            end += 1
        }
        var sm: u64 = mark(p)
        put_str(p, f[at..end])
        var step: u64 = since(p, sm)
        k = ru_field_kind(p, l, k, step)
        if (k == NONE) {
            return NONE
        }
        at = end + 1
    }
    return k
}

// regunions._Function.elem : p[i] ou p[i].val, une union : son rang ; NONE sinon (p[i].tag aussi)
fn ru_elem(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, e: u64) -> u64 {
    if (get(p, e, 0) != N_INDEX) {
        return NONE
    }
    var fl: u64 = get(p, e, 3)
    if (fl != NONE && fl != NIL && fl != 0) {
        var f: slice<u8> = text_of(p, fl)
        if (word_is(f, "tag")) {
            return NONE
        }
        if (f.len > 4 && word_is(f[f.len - 4..f.len], ".tag")) {
            return NONE
        }
    }
    return ru_of_kind(p, ru[0].rs, ru_kind_at(p, l, ru, e))
}

// l'union de la variable nommée t, ou NONE
fn ru_var(p: ptr<P>, ru: ptr<RU>, t: u64) -> u64 {
    var e: u64 = ru[0].env
    while (e != NIL) {
        if (same_text(p, get(p, e, 2), t)) {
            var u: u64 = ru_of_kind(p, ru[0].rs, get(p, e, 3))
            if (u != NONE) {
                return u
            }
        }
        e = get(p, e, 4)
    }
    return NONE
}

// 1 : f prend une union
fn ru_takes(p: ptr<P>, rs: ptr<RS>, name: u64) -> bool {
    var e: u64 = rs[0].upar
    while (e != NIL) {
        if (same_text(p, get(p, e, 2), name)) {
            return 1
        }
        e = get(p, e, 4)
    }
    return 0
}

// regunions._decls et un premier regard : bit 0, la fonction touche une union ; ru.bad sur une
// forme pas encore portée
fn ru_scan(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, e: u64, chain: u64) -> u64 {
    var rs: ptr<RS> = ru[0].rs
    var out: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            var vk: u64 = get(p, k, 3)
            ru_declare(p, ru, get(p, k, 2), vk, 0)
            var u: u64 = ru_of_kind(p, rs, vk)
            if (u != NONE) {
                out = 1
                if (rs[0].ok[u] != 1) {
                    ru[0].bad = 1
                }
            }
        } else if (kd == N_ASSIGN && get(p, get(p, k, 4), 0) == N_INDEX && ru_elem(p, l, ru, get(p, k, 4)) != NONE) {
            out = 1                            // p[i] = v d'une union : regunions.store, pas encore
            ru[0].bad = 1
        } else if (kd == N_CONVERT && ru_of_kind(p, rs, get(p, k, 2)) != NONE) {
            out = 1
            ru[0].bad = 1
        } else if (kd == N_TRY || kd == N_MATCH) {
            out = out | 2
        } else if (kd == N_FNCALL && ru_takes(p, rs, get(p, k, 2))) {
            out = 1
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            out = out | 2                      // pas encore parcouru ici
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                out = out | ru_scan(p, l, ru, get(p, k, fd), 0)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                out = out | ru_scan(p, l, ru, get(p, k, fd), 1)
            }
        }
        if (chain == 0) {
            return out
        }
        k = get(p, k, 7)
    }
    return out
}

// le type rendu de la fonction nommée t (sa déclaration d'avant la récriture), ou NONE
fn ru_ret_of(p: ptr<P>, l: ptr<L>, t: u64) -> u64 {
    var at: u64 = 0
    var f: u64 = l_fn(p, l, t, &at)
    if (f == NONE) {
        return NONE
    }
    return vget(&l[0].urets, at)
}

// regunions._Function.read : le porteur, converti au type de la variante
fn ru_read(p: ptr<P>, ru: ptr<RU>, u: u64, var_name: u64, kind: u64) -> u64 {
    var carrier: u64 = ru_named(p, ru_part(p, var_name, "i"))
    if (same_text(p, ru[0].rs[0].carrier[u], kind)) {
        return carrier
    }
    return node(p, N_CONVERT, 0, kind, 0, carrier, 0, 0)
}

fn ru_to_carrier(p: ptr<P>, ru: ptr<RU>, u: u64, kind: u64, value: u64) -> u64 {
    var c: u64 = ru[0].rs[0].carrier[u]
    if (same_text(p, c, kind)) {
        return value
    }
    return node(p, N_CONVERT, 0, c, 0, value, 0, 0)
}

// regunions._Function.variant_name : r.Some d'une variable r : (union, variable) ; NONE sinon
fn ru_variant_name(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, t: u64, out: ptr<u64>) -> u64 {
    var s: slice<u8> = text_of(p, t)
    var dot: u64 = NONE
    for (var i: u64 = 0; i < s.len && dot == NONE; i += 1) {
        if (s[i] == '.') {
            dot = i
        }
    }
    if (dot == NONE) {
        return NONE
    }
    var vm: u64 = mark(p)
    put_str(p, s[0..dot])
    var vname: u64 = since(p, vm)
    var u: u64 = ru_var(p, ru, vname)
    if (u == NONE) {
        return NONE
    }
    var rest: slice<u8> = s[dot + 1..s.len]
    var head: u64 = 0
    while (head < rest.len && rest[head] != '.') {
        head += 1
    }
    if (word_is(rest, "tag") || word_is(rest[0..head], "i")) {
        return NONE
    }
    var rm: u64 = mark(p)
    put_str(p, rest)
    var variant: u64 = since(p, rm)
    var kind: u64 = ru_variant(p, l, ru[0].rs, u, variant)
    if (kind == NONE) {
        ru_refuse("une variante qui n'est pas dans l'union")
    }
    if (kind == NIL) {
        ru_refuse("la lecture d'une variante qui ne porte rien")
    }
    out[0] = vname
    out[1] = kind
    return u
}

// regunions._Function.tag_owner : r.tag d'une niche : son union, le porteur dans out ; NONE sinon
fn ru_tag_owner(p: ptr<P>, ru: ptr<RU>, e: u64, out: ptr<u64>) -> u64 {
    if (get(p, e, 0) != N_NAME) {
        return NONE                            // p[i].tag d'une niche : en mémoire, refusé ailleurs
    }
    var t: slice<u8> = text_of(p, get(p, e, 2))
    if (t.len <= 4 || !word_is(t[t.len - 4..t.len], ".tag")) {
        return NONE
    }
    var vm: u64 = mark(p)
    put_str(p, t[0..t.len - 4])
    var vname: u64 = since(p, vm)
    var u: u64 = ru_var(p, ru, vname)
    if (u == NONE || ru[0].rs[0].empty[u] == NONE) {
        return NONE
    }
    out[0] = ru_named(p, ru_part(p, vname, "i"))
    return u
}

// regunions._Function.tag_cond d'une niche : le porteur comparé à sa valeur libre (0)
fn ru_tag_cond(p: ptr<P>, ru: ptr<RU>, u: u64, payload: u64, op: u64, variant: u64, kd: u64) -> u64 {
    var o: slice<u8> = text_of(p, op)
    var nop: u64 = op
    if (!same_text(p, variant, ru[0].rs[0].empty[u])) {
        if (word_is(o, "==")) {
            nop = word_ref(p, "!=")
        } else {
            nop = word_ref(p, "==")
        }
    }
    if (kd == N_COND) {
        return node(p, N_COND, ru[0].line, nop, 0, payload, imm_node(p, 0, 0), 0)
    }
    return node(p, N_BINOP, 0, nop, 0, payload, imm_node(p, 0, 0), 0)
}

// regunions._Function.expr
fn ru_expr(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, e: u64) -> u64 {
    if (e == NIL || e == NONE) {
        return e
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_COND || kd == N_BINOP) {
        var op: slice<u8> = text_of(p, get(p, e, 2))
        if (word_is(op, "==") || word_is(op, "!=")) {
            for (var side: u64 = 0; side < 2; side += 1) {
                var tg: u64 = get(p, e, 4 + side)
                var other: u64 = get(p, e, 5 - side)
                var pay: [u64; 1]
                pay[0] = NIL
                var tu: u64 = ru_tag_owner(p, ru, tg, &pay[0])
                if (tu != NONE && get(p, other, 0) == N_NAME) {
                    var variant: u64 = ru_after(p, get(p, other, 2), ru[0].rs[0].prefix[tu])
                    if (variant != NONE) {
                        return ru_tag_cond(p, ru, tu, pay[0], get(p, e, 2), variant, kd)
                    }
                }
            }
        }
    }
    var pay2: [u64; 1]
    pay2[0] = NIL
    if (ru_tag_owner(p, ru, e, &pay2[0]) != NONE) {
        ru_refuse("r.tag d'une union sans tag : compare-la (== U.X), ou match")
    }
    if (kd == N_NAME) {
        var got: [u64; 2]
        got[0] = 0
        got[1] = 0
        var u: u64 = ru_variant_name(p, l, ru, get(p, e, 2), &got[0])
        if (u != NONE) {
            return ru_read(p, ru, u, got[0], got[1])
        }
        if (ru_var(p, ru, get(p, e, 2)) != NONE) {
            ru_refuse("une union lue en entier : lis r.tag, ou une variante")
        }
        return e
    }
    if (kd == N_TRY) {
        ru[0].bad = 1
        return e
    }
    if (kd == N_FNCALL && ru_takes(p, ru[0].rs, get(p, e, 2))) {
        var at: u64 = 0
        var f: u64 = l_fn(p, l, get(p, e, 2), &at)
        var prm: u64 = get(p, f, 4)
        var args: u64 = NIL
        var a: u64 = get(p, e, 4)
        while (a != NIL) {
            var nxt: u64 = get(p, a, 7)
            set(p, a, 7, NIL)
            var pu: u64 = NONE
            if (prm != NIL) {
                pu = ru_of_kind(p, ru[0].rs, get(p, prm, 3))
                prm = get(p, prm, 7)
            }
            if (pu == NONE) {
                args = append(p, args, ru_expr(p, l, ru, a))
            } else {
                var two: [u64; 2]
                two[0] = NIL
                two[1] = NIL
                if (ru_parts(p, l, ru, pu, a, &two[0]) == 1) {
                    ru_refuse("une union donnée par un appel : reçois-la d'abord dans une variable")
                }
                args = append(p, args, two[0])
                if (two[1] != NIL) {
                    args = append(p, args, two[1])
                }
            }
            a = nxt
        }
        set(p, e, 4, args)
        return e
    }
    var rr: u64 = child_roles(kd)
    if (rr == NONE) {
        ru[0].bad = 1
        return e
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0) {
            set(p, e, fd, ru_expr(p, l, ru, get(p, e, fd)))
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            var outl: u64 = NIL
            var x: u64 = get(p, e, fd)
            while (x != NIL) {
                var xn: u64 = get(p, x, 7)
                set(p, x, 7, NIL)
                outl = append(p, outl, ru_expr(p, l, ru, x))
                x = xn
            }
            set(p, e, fd, outl)
        }
    }
    return e
}

// regunions._Function.parts : la valeur v de l'union u en (étiquette, porteur) dans out ; 1 : un
// appel (reçu comme plusieurs résultats)
fn ru_parts(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, u: u64, v: u64, out: ptr<u64>) -> u64 {
    var rs: ptr<RS> = ru[0].rs
    var kd: u64 = get(p, v, 0)
    if (kd == N_NAME) {
        var q: u64 = ru_var(p, ru, get(p, v, 2))
        if (q != NONE) {
            if (q != u) {
                ru_refuse("une union d'un autre type")
            }
            if (rs[0].empty[u] != NONE) {      // une niche : le porteur seul
                out[0] = ru_named(p, ru_part(p, get(p, v, 2), "i"))
                out[1] = NIL
                return 0
            }
            out[0] = ru_named(p, ru_part(p, get(p, v, 2), "tag"))
            out[1] = ru_named(p, ru_part(p, get(p, v, 2), "i"))
            return 0
        }
        var variant: u64 = ru_after(p, get(p, v, 2), rs[0].prefix[u])
        if (variant != NONE) {
            var vk: u64 = ru_variant(p, l, rs, u, variant)
            if (vk == NONE) {
                ru_refuse("une variante qui n'est pas dans l'union")
            }
            if (vk != NIL) {
                ru_refuse("une variante qui porte une valeur, écrite sans elle")
            }
            set(p, v, 7, NIL)
            if (rs[0].empty[u] != NONE) {      // la variante vide d'une niche : sa valeur (un pointeur nul)
                out[0] = imm_node(p, 0, 0)
                out[1] = NIL
                return 0
            }
            out[0] = v
            out[1] = imm_node(p, 0, 0)
            return 0
        }
    }
    if (kd == N_FNCALL) {
        var cv: u64 = ru_after(p, get(p, v, 2), rs[0].prefix[u])
        if (cv != NONE) {
            var ck: u64 = ru_variant(p, l, rs, u, cv)
            if (ck == NONE) {
                ru_refuse("une variante qui n'est pas dans l'union")
            }
            if (ck == NIL) {
                ru_refuse("une variante qui ne porte rien, appelée")
            }
            var arg: u64 = get(p, v, 4)
            if (arg == NIL || get(p, arg, 7) != NIL) {
                ru_refuse("une variante prend une valeur")
            }
            var x: u64 = ru_expr(p, l, ru, arg)
            if (rs[0].empty[u] != NONE) {
                out[0] = ru_to_carrier(p, ru, u, ck, x)
                out[1] = NIL
                return 0
            }
            out[0] = ru_named(p, get(p, v, 2))
            out[1] = ru_to_carrier(p, ru, u, ck, x)
            return 0
        }
        var got: u64 = ru_of_kind(p, rs, ru_ret_of(p, l, get(p, v, 2)))
        if (got != NONE) {
            if (got != u) {
                ru_refuse("un appel qui rend une autre union")
            }
            return 1
        }
    }
    if (kd == N_INDEX && ru_elem(p, l, ru, v) != NONE) {
        ru[0].bad = 1                          // un élément en mémoire : pas encore
        out[0] = imm_node(p, 0, 0)
        out[1] = imm_node(p, 0, 0)
        return 0
    }
    ru_refuse("une valeur d'union qui n'est ni une variable, ni U.X, ni U.X(v), ni un appel")
    return 0
}

fn ru_assign_node(p: ptr<P>, target: u64, value: u64, line: u64) -> u64 {
    set(p, value, 7, NIL)
    return node(p, N_ASSIGN, line, word_ref(p, ""), 0, target, value, 0)
}

// regunions._Function.assign
fn ru_assign(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, u: u64, var_name: u64, v: u64, line: u64) -> u64 {
    var two: [u64; 2]
    two[0] = NIL
    two[1] = NIL
    var tag: u64 = ru_named(p, ru_part(p, var_name, "tag"))
    var carrier: u64 = ru_named(p, ru_part(p, var_name, "i"))
    if (ru[0].rs[0].empty[u] != NONE) {        // une niche : r.i seul
        if (ru_parts(p, l, ru, u, v, &two[0]) == 1) {
            return ru_assign_node(p, carrier, ru_expr(p, l, ru, v), line)
        }
        return ru_assign_node(p, carrier, two[0], line)
    }
    if (ru_parts(p, l, ru, u, v, &two[0]) == 1) {
        var names: u64 = append(p, tag, carrier)
        var tuple: u64 = node(p, N_VALUES, 0, 0, 0, names, 0, 0)
        return ru_assign_node(p, tuple, ru_expr(p, l, ru, v), line)
    }
    var first: u64 = ru_assign_node(p, tag, two[0], line)
    return append(p, first, ru_assign_node(p, carrier, two[1], line))
}

// regunions._Function.decl
fn ru_decl(p: ptr<P>, ru: ptr<RU>, u: u64, name: u64, line: u64) -> u64 {
    ru_declare(p, ru, name, get(p, ru[0].rs[0].st[u], 2), 0)
    if (ru[0].rs[0].empty[u] != NONE) {
        return node(p, N_VARDECL, line, ru_part(p, name, "i"), ru[0].rs[0].carrier[u], NIL, 0, 0)
    }
    var a: u64 = node(p, N_VARDECL, line, ru_part(p, name, "tag"), word_ref(p, "u8"), NIL, 0, 0)
    return append(p, a, node(p, N_VARDECL, line, ru_part(p, name, "i"), ru[0].rs[0].carrier[u], NIL, 0, 0))
}

// regunions._Function.return_
fn ru_return(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, v: u64, line: u64) -> u64 {
    var u: u64 = ru[0].ret
    var two: [u64; 2]
    two[0] = NIL
    two[1] = NIL
    if (ru_parts(p, l, ru, u, v, &two[0]) == 1) {
        var md: u64 = get(p, v, 3)
        var tl: u64 = 0
        if (md != 0 && md != NONE) {
            var mtext: slice<u8> = text_of(p, md)
            if (word_is(mtext, "tail")) {
                tl = 1
            }
        }
        if (tl == 1) {
            return node(p, N_RETURN, line, 0, 0, ru_expr(p, l, ru, v), 0, 0)
        }
        ru[0].count += 1
        var m: u64 = mark(p)
        put_str(p, "try")
        put_number(p, ru[0].count)
        var tmp: u64 = since(p, m)
        var decls: u64 = ru_decl(p, ru, u, tmp, line)
        decls = append(p, decls, ru_assign(p, l, ru, u, tmp, v, line))
        return append(p, decls, ru_return(p, l, ru, ru_named(p, tmp), line))
    }
    set(p, two[0], 7, NIL)
    if (two[1] == NIL) {                       // une niche : une valeur
        return node(p, N_RETURN, line, 0, 0, two[0], 0, 0)
    }
    set(p, two[1], 7, NIL)
    var vals: u64 = node(p, N_VALUES, 0, 0, 0, append(p, two[0], two[1]), 0, 0)
    return node(p, N_RETURN, line, 0, 0, vals, 0, 0)
}

fn ru_block(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, head: u64) -> u64 {
    var out: u64 = NIL
    var st: u64 = head
    while (st != NIL) {
        var nxt: u64 = get(p, st, 7)
        set(p, st, 7, NIL)
        var got: u64 = ru_stmt(p, l, ru, st)
        if (got != NIL) {
            out = append(p, out, got)
        }
        st = nxt
    }
    return out
}

// regunions._Function.stmt : la suite d'instructions qui remplace st
fn ru_stmt(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, st: u64) -> u64 {
    var outer: u64 = ru[0].line
    ru[0].line = get(p, st, 1)
    var got_st: u64 = ru_stmt_in(p, l, ru, st)
    ru[0].line = outer
    return got_st
}

fn ru_stmt_in(p: ptr<P>, l: ptr<L>, ru: ptr<RU>, st: u64) -> u64 {
    var rs: ptr<RS> = ru[0].rs
    var kd: u64 = get(p, st, 0)
    var line: u64 = get(p, st, 1)
    if (kd == N_ASSIGN && get(p, get(p, st, 4), 0) == N_NAME) {   // o.tag = U.X d'une niche
        var opt0: slice<u8> = text_of(p, get(p, st, 2))
        var pay: [u64; 1]
        pay[0] = NIL
        var nu: u64 = ru_tag_owner(p, ru, get(p, st, 4), &pay[0])
        if (opt0.len == 0 && nu != NONE) {
            var val: u64 = get(p, st, 5)
            var vv: u64 = NONE
            if (get(p, val, 0) == N_NAME) {
                vv = ru_after(p, get(p, val, 2), rs[0].prefix[nu])
            }
            if (vv == NONE) {
                ru_refuse("o.tag = v d'une union sans tag : une niche prend U.X")
            }
            if (same_text(p, vv, rs[0].empty[nu])) {
                return ru_assign_node(p, pay[0], imm_node(p, 0, 0), line)
            }
            return NIL                         // l'autre variante : sa valeur, écrite ensuite, le dit
        }
    }
    if (kd == N_VARDECL) {
        var u: u64 = ru_of_kind(p, rs, get(p, st, 3))
        if (u != NONE) {
            var decls: u64 = ru_decl(p, ru, u, get(p, st, 2), line)
            if (get(p, st, 4) != NIL) {
                decls = append(p, decls, ru_assign(p, l, ru, u, get(p, st, 2), get(p, st, 4), line))
            }
            return decls
        }
    }
    if (kd == N_ASSIGN && get(p, get(p, st, 4), 0) == N_NAME) {
        var target: u64 = get(p, get(p, st, 4), 2)
        var opt: slice<u8> = text_of(p, get(p, st, 2))
        var plain: u64 = 0
        if (opt.len == 0) {
            plain = 1
        }
        var tu: u64 = ru_var(p, ru, target)
        if (plain == 1 && tu != NONE) {
            return ru_assign(p, l, ru, tu, target, get(p, st, 5), line)
        }
        var got: [u64; 2]
        got[0] = 0
        got[1] = 0
        var vu: u64 = ru_variant_name(p, l, ru, target, &got[0])
        if (vu != NONE) {
            var carrier: u64 = ru_named(p, ru_part(p, got[0], "i"))
            var value: u64 = ru_expr(p, l, ru, get(p, st, 5))
            if (plain == 1) {
                return ru_assign_node(p, carrier, ru_to_carrier(p, ru, vu, got[1], value), line)
            }
            if (!same_text(p, rs[0].carrier[vu], got[1])) {
                ru_refuse("r.X op= ... sur un porteur d'un autre type : écris r.X = r.X op ...")
            }
            set(p, value, 7, NIL)
            return node(p, N_ASSIGN, line, get(p, st, 2), 0, carrier, value, 0)
        }
    }
    if (kd == N_RETURN && ru[0].ret != NONE && get(p, st, 4) != NIL) {
        return ru_return(p, l, ru, get(p, st, 4), line)
    }
    var rr: u64 = child_roles(kd)
    if (rr == NONE || kd == N_MATCH || kd == N_ARM) {
        ru[0].bad = 1
        return st
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0) {
            if (kd == N_FOR && (fd == 2 || fd == 5)) {   // For.init, For.step : une instruction
                var one: u64 = get(p, st, fd)
                if (one != NIL && one != NONE) {
                    var got1: u64 = ru_stmt(p, l, ru, one)
                    if (got1 == NIL || get(p, got1, 7) != NIL) {
                        ru[0].bad = 1
                    }
                    set(p, st, fd, got1)
                }
            } else {
                set(p, st, fd, ru_expr(p, l, ru, get(p, st, fd)))
            }
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            if (fd == 4) {                     // une liste d'expressions (des opérandes)
                var outl: u64 = NIL
                var x: u64 = get(p, st, fd)
                while (x != NIL) {
                    var xn: u64 = get(p, x, 7)
                    set(p, x, 7, NIL)
                    outl = append(p, outl, ru_expr(p, l, ru, x))
                    x = xn
                }
                set(p, st, fd, outl)
            } else {
                set(p, st, fd, ru_block(p, l, ru, get(p, st, fd)))
            }
        }
    }
    return st
}

// regunions.rewrite : chaque fonction (pas les génériques), puis leurs paramètres et résultats
fn regunions_all(p: ptr<P>, l: ptr<L>) {
    var rsv: RS
    rsv.n = 0
    rsv.upar = NIL
    var rs: ptr<RS> = &rsv
    ru_unions(p, l, rs)
    if (rs[0].n == 0) {
        return
    }
    vec_init(u64, &l[0].urets)
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        vec_push_or_exit(u64, &l[0].urets, &p[0].heap, get(p, f, 3))
        var pr: u64 = get(p, f, 4)
        while (pr != NIL) {
            if (ru_of_kind(p, rs, get(p, pr, 3)) != NONE) {
                rs[0].upar = node(p, N_PAIR, 0, get(p, f, 2), 0, rs[0].upar, 0, 0)
            }
            pr = get(p, pr, 7)
        }
    }
    var done: Vec<u64>
    vec_init(u64, &done)
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        vec_push_or_exit(u64, &done, &p[0].heap, 0)
        if (generic_fn(p, f)) {
            continue
        }
        var ru: RU
        ru.rs = rs
        ru.env = NIL
        ru.count = 0
        ru.bad = 0
        ru.line = 0
        ru.ret = ru_of_kind(p, rs, get(p, f, 3))
        var touched: u64 = 0
        if (ru.ret != NONE) {
            touched = 1
            if (ru.ret == NONE || rs[0].ok[ru.ret] != 1) {
                ru.bad = 1
            }
        }
        var pr: u64 = get(p, f, 4)
        while (pr != NIL) {
            ru_declare(p, &ru, get(p, pr, 2), get(p, pr, 3), 1)
            var pu: u64 = ru_of_kind(p, rs, get(p, pr, 3))
            if (pu != NONE) {
                touched = 1
                if (pu == NONE || rs[0].ok[pu] != 1) {
                    ru.bad = 1
                }
            }
            pr = get(p, pr, 7)
        }
        var seen: u64 = ru_scan(p, l, &ru, get(p, f, 5), 1)
        if ((seen & 1) != 0) {
            touched = 1
        }
        if (touched == 0) {
            continue
        }
        if ((seen & 2) != 0 || ru.bad == 1) {
            gen_poison(p, l, f, 7)
            continue
        }
        set(p, f, 5, ru_block(p, l, &ru, get(p, f, 5)))
        if (ru.bad == 1) {
            gen_poison(p, l, f, 7)
            continue
        }
        vput(&done, j, 1)
    }
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        if (vget(&done, j) == 0) {
            continue
        }
        var f: u64 = vget(&l[0].fns, j)
        var params: u64 = NIL
        var pr: u64 = get(p, f, 4)
        while (pr != NIL) {
            var nxt: u64 = get(p, pr, 7)
            set(p, pr, 7, NIL)
            var pu: u64 = ru_of_kind(p, rs, get(p, pr, 3))
            if (pu == NONE) {
                params = append(p, params, pr)
            } else if (rs[0].empty[pu] != NONE) {  // une niche : le porteur seul
                params = append(p, params, node(p, N_PARAM, get(p, pr, 1), ru_part(p, get(p, pr, 2), "i"), rs[0].carrier[pu], get(p, pr, 4), get(p, pr, 5), get(p, pr, 6)))
            } else {
                var a: u64 = node(p, N_PARAM, get(p, pr, 1), ru_part(p, get(p, pr, 2), "tag"), word_ref(p, "u8"), get(p, pr, 4), get(p, pr, 5), get(p, pr, 6))
                var b: u64 = node(p, N_PARAM, get(p, pr, 1), ru_part(p, get(p, pr, 2), "i"), rs[0].carrier[pu], get(p, pr, 4), get(p, pr, 5), get(p, pr, 6))
                params = append(p, params, a)
                params = append(p, params, b)
            }
            pr = nxt
        }
        set(p, f, 4, params)
        var ru2: u64 = ru_of_kind(p, rs, get(p, f, 3))
        if (ru2 != NONE && rs[0].empty[ru2] != NONE) {
            set(p, f, 3, rs[0].carrier[ru2])
        } else if (ru2 != NONE) {
            var m: u64 = mark(p)
            put_str(p, "(u8, ")
            put_ref(p, rs[0].carrier[ru2])
            put_byte(p, ')')
            set(p, f, 3, since(p, m))
        }
    }
}

// --- structvars.by_value : var it: Item, une struct tenue par valeur : un tableau [Item; 1] du cadre,
// it.price lu ou écrit en place (it[0].price). Pas encore : une struct donnée ou rendue par valeur
// (structcalls.py), fields.promote d'une fonction à boucle (ses champs en registres) : refusées si atteintes.

struct SV {
    held: u64               // N_PAIR (nom, struct) : les variables tenues
    bad: u64
}

// le nom t (sans point) est-il tenu ; sa struct, NONE sinon
fn sv_held(p: ptr<P>, sv: ptr<SV>, t: u64) -> u64 {
    var e: u64 = sv[0].held
    while (e != NIL) {
        if (same_text(p, get(p, e, 2), t)) {
            return get(p, e, 3)
        }
        e = get(p, e, 4)
    }
    return NONE
}

// le texte avant le premier point de t, et après dans rest ; NONE sans point
fn sv_split(p: ptr<P>, t: u64, rest: ptr<u64>) -> u64 {
    var s: slice<u8> = text_of(p, t)
    var dot: u64 = NONE
    for (var i: u64 = 0; i < s.len && dot == NONE; i += 1) {
        if (s[i] == '.') {
            dot = i
        }
    }
    if (dot == NONE) {
        return NONE
    }
    var hm: u64 = mark(p)
    put_str(p, s[0..dot])
    var head: u64 = since(p, hm)
    var rm: u64 = mark(p)
    put_str(p, s[dot + 1..s.len])
    rest[0] = since(p, rm)
    return head
}

// les déclarations de structs du corps, et un premier regard : bit 0 une boucle, bit 1 une
// instruction écrite (fields._HAND), bit 2 une forme pas encore parcourue
fn sv_scan(p: ptr<P>, l: ptr<L>, sv: ptr<SV>, e: u64, chain: u64, decls: ptr<u64>) -> u64 {
    var out: u64 = 0
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_VARDECL) {
            decls[0] = node(p, N_PAIR, 0, get(p, k, 2), get(p, k, 3), decls[0], 0, 0)
        } else if (kd == N_WHILE || kd == N_FOR || kd == N_LOOP || kd == N_FOREACH || kd == N_GENFOR || kd == N_PARALLEL || kd == N_RED || kd == N_CFOR) {
            out = out | 1
        } else if (kd == N_INSTR || kd == N_LABEL || kd == N_GOTO) {
            out = out | 2
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            out = out | 4
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0) {
                out = out | sv_scan(p, l, sv, get(p, k, fd), 0, decls)
            } else if (((rr >> (fd + 8)) & 1) != 0) {
                out = out | sv_scan(p, l, sv, get(p, k, fd), 1, decls)
            }
        }
        if (chain == 0) {
            return out
        }
        k = get(p, k, 7)
    }
    return out
}

// _Rewriter.whole : it seul, d'un côté de = : la struct entière, l'élément 0 de son tableau
fn sv_whole(p: ptr<P>, sv: ptr<SV>, e: u64) -> u64 {
    if (get(p, e, 0) == N_NAME && sv_held(p, sv, get(p, e, 2)) != NONE) {
        return node(p, N_INDEX, 0, get(p, e, 2), NONE, imm_node(p, 0, 0), 0, 0)
    }
    return e
}

// _Rewriter.expr : it.price -> it[0].price ; it.p[i] -> it[0].p[i] (Chained)
fn sv_expr(p: ptr<P>, sv: ptr<SV>, e: u64) -> u64 {
    if (e == NIL || e == NONE) {
        return e
    }
    var kd: u64 = get(p, e, 0)
    if (kd == N_NAME) {
        var rest: u64 = NONE
        var head: u64 = sv_split(p, get(p, e, 2), &rest)
        if (head != NONE && sv_held(p, sv, head) != NONE) {
            return node(p, N_INDEX, 0, head, rest, imm_node(p, 0, 0), 0, 0)
        }
        if (head == NONE && sv_held(p, sv, get(p, e, 2)) != NONE) {
            sv[0].bad = 1                      // la struct entière ailleurs (un appel, un return) : structcalls
        }
        return e
    }
    if (kd == N_REF && get(p, get(p, e, 4), 0) == N_NAME && sv_held(p, sv, get(p, get(p, e, 4), 2)) != NONE) {
        return e                               // &it : l'adresse du tableau
    }
    if (kd == N_INDEX) {
        var irest: u64 = NONE
        var ihead: u64 = sv_split(p, get(p, e, 2), &irest)
        if (ihead != NONE && sv_held(p, sv, ihead) != NONE) {
            var inner: u64 = node(p, N_INDEX, 0, ihead, irest, imm_node(p, 0, 0), 0, 0)
            return node(p, N_CHAINED, 0, get(p, e, 3), 0, inner, sv_expr(p, sv, get(p, e, 4)), 0)
        }
    }
    var rr: u64 = child_roles(kd)
    if (rr == NONE) {
        sv[0].bad = 1
        return e
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0) {
            set(p, e, fd, sv_expr(p, sv, get(p, e, fd)))
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            var outl: u64 = NIL
            var x: u64 = get(p, e, fd)
            while (x != NIL) {
                var xn: u64 = get(p, x, 7)
                set(p, x, 7, NIL)
                outl = append(p, outl, sv_expr(p, sv, x))
                x = xn
            }
            set(p, e, fd, outl)
        }
    }
    return e
}

fn sv_block(p: ptr<P>, sv: ptr<SV>, head: u64) -> u64 {
    var out: u64 = NIL
    var st: u64 = head
    while (st != NIL) {
        var nxt: u64 = get(p, st, 7)
        set(p, st, 7, NIL)
        out = append(p, out, sv_stmt(p, sv, st))
        st = nxt
    }
    return out
}

fn sv_stmt(p: ptr<P>, sv: ptr<SV>, st: u64) -> u64 {
    var kd: u64 = get(p, st, 0)
    if (kd == N_VARDECL) {
        var sk: u64 = sv_held(p, sv, get(p, st, 2))
        if (sk != NONE) {
            if (get(p, st, 4) != NIL) {
                unsupported("var it: S = v copie une struct (une erreur pour structvars.py)")
            }
            var m: u64 = mark(p)
            put_byte(p, '[')
            put_ref(p, sk)
            put_str(p, "; 1]")
            set(p, st, 3, since(p, m))
            return st
        }
    }
    if (kd == N_ASSIGN) {
        var target: u64 = get(p, st, 4)
        if (!(get(p, target, 0) == N_NAME && sv_held(p, sv, get(p, target, 2)) != NONE)) {
            target = sv_expr(p, sv, target)
        }
        var whole: u64 = sv_whole(p, sv, target)
        var aop: slice<u8> = text_of(p, get(p, st, 2))
        if (whole != target && !word_is(aop, "copy")) {
            unsupported("une struct entière n'a pas d'opération, seulement ses champs (une erreur pour structvars.py)")
        }
        set(p, st, 4, whole)
        var value: u64 = get(p, st, 5)
        if (!(get(p, value, 0) == N_NAME && sv_held(p, sv, get(p, value, 2)) != NONE)) {
            value = sv_expr(p, sv, value)
        }
        set(p, st, 5, sv_whole(p, sv, value))
        return st
    }
    var rr: u64 = child_roles(kd)
    if (rr == NONE || kd == N_MATCH) {
        sv[0].bad = 1
        return st
    }
    for (var fd: u64 = 2; fd < 7; fd += 1) {
        if (((rr >> fd) & 1) != 0) {
            if (kd == N_FOR && (fd == 2 || fd == 5)) {
                var one: u64 = get(p, st, fd)
                if (one != NIL && one != NONE) {
                    set(p, st, fd, sv_stmt(p, sv, one))
                }
            } else {
                set(p, st, fd, sv_expr(p, sv, get(p, st, fd)))
            }
        } else if (((rr >> (fd + 8)) & 1) != 0) {
            if (fd == 4) {
                var outl: u64 = NIL
                var x: u64 = get(p, st, fd)
                while (x != NIL) {
                    var xn: u64 = get(p, x, 7)
                    set(p, x, 7, NIL)
                    outl = append(p, outl, sv_expr(p, sv, x))
                    x = xn
                }
                set(p, st, fd, outl)
            } else {
                set(p, st, fd, sv_block(p, sv, get(p, st, fd)))
            }
        }
    }
    return st
}

// 1 : k nomme une struct du programme (une union en mémoire aussi)
fn sv_struct_kind(p: ptr<P>, l: ptr<L>, k: u64) -> bool {
    if (k == NONE || k == NIL) {
        return 0
    }
    for (var j: u64 = 0; j < l[0].sts.len; j += 1) {
        if (same_text(p, get(p, vget(&l[0].sts, j), 2), k)) {
            return 1
        }
    }
    return 0
}

// 1 : un appel d'une fonction de la liste fs (N_PAIR) dans e
fn sv_calls(p: ptr<P>, fs: u64, e: u64, chain: u64) -> bool {
    var k: u64 = e
    while (k != NIL && k != NONE) {
        var kd: u64 = get(p, k, 0)
        if (kd == N_FNCALL) {
            var q: u64 = fs
            while (q != NIL) {
                if (same_text(p, get(p, q, 2), get(p, k, 2))) {
                    return 1
                }
                q = get(p, q, 4)
            }
        }
        var rr: u64 = child_roles(kd)
        if (rr == NONE) {
            rr = 0
        }
        for (var fd: u64 = 2; fd < 7; fd += 1) {
            if (((rr >> fd) & 1) != 0 && sv_calls(p, fs, get(p, k, fd), 0)) {
                return 1
            } else if (((rr >> (fd + 8)) & 1) != 0 && sv_calls(p, fs, get(p, k, fd), 1)) {
                return 1
            }
        }
        if (chain == 0) {
            return 0
        }
        k = get(p, k, 7)
    }
    return 0
}

fn structvars_all(p: ptr<P>, l: ptr<L>) {
    if (l[0].sts.len == 0) {
        return
    }
    var byval: u64 = NIL                       // structcalls : une struct donnée ou rendue par valeur
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        var hit: u64 = 0
        if (sv_struct_kind(p, l, get(p, f, 3))) {
            hit = 1
        }
        var pr: u64 = get(p, f, 4)
        while (pr != NIL) {
            if (sv_struct_kind(p, l, get(p, pr, 3))) {
                hit = 1
            }
            pr = get(p, pr, 7)
        }
        if (hit == 1) {
            byval = node(p, N_PAIR, 0, get(p, f, 2), 0, byval, 0, 0)
        }
    }
    for (var j: u64 = 0; j < l[0].fns.len; j += 1) {
        var f: u64 = vget(&l[0].fns, j)
        if (generic_fn(p, f)) {
            continue
        }
        var q: u64 = byval
        var mine: u64 = 0
        while (q != NIL) {
            if (same_text(p, get(p, q, 2), get(p, f, 2))) {
                mine = 1
            }
            q = get(p, q, 4)
        }
        if (mine == 1 || (byval != NIL && sv_calls(p, byval, get(p, f, 5), 1))) {
            gen_poison(p, l, f, 8)
            continue
        }
        var sv: SV
        sv.held = NIL
        sv.bad = 0
        var decls: u64 = NIL
        var seen: u64 = sv_scan(p, l, &sv, get(p, f, 5), 1, &decls)
        var d: u64 = decls
        while (d != NIL) {
            if (sv_struct_kind(p, l, get(p, d, 3)) && sv_held(p, &sv, get(p, d, 2)) == NONE) {
                sv.held = node(p, N_PAIR, 0, get(p, d, 2), get(p, d, 3), sv.held, 0, 0)
            }
            d = get(p, d, 4)
        }
        if (sv.held == NIL) {
            continue
        }
        d = decls                              // un nom tenu déclaré deux fois, ou paramètre : pas encore
        while (d != NIL) {
            var hk: u64 = sv_held(p, &sv, get(p, d, 2))
            if (hk != NONE && !same_text(p, hk, get(p, d, 3))) {
                sv.bad = 1
            }
            d = get(p, d, 4)
        }
        var pr2: u64 = get(p, f, 4)
        while (pr2 != NIL) {
            if (sv_held(p, &sv, get(p, pr2, 2)) != NONE) {
                sv.bad = 1
            }
            pr2 = get(p, pr2, 7)
        }
        if ((seen & 4) != 0 || ((seen & 1) != 0 && (seen & 2) == 0)) {
            sv.bad = 1                         // fields.promote d'une fonction à boucle : pas encore
        }
        if (sv.bad == 1) {
            gen_poison(p, l, f, 8)
            continue
        }
        set(p, f, 5, sv_block(p, &sv, get(p, f, 5)))
        if (sv.bad == 1) {
            gen_poison(p, l, f, 8)
        }
    }
}

// enums.Retype : le nom d'une enum remplacé par son type de base dans chaque type du module
// (paramètres, variables, conversions, résultats, globales, champs, comptime)
fn retype_all(p: ptr<P>, l: ptr<L>) {
    if (l[0].ens.len == 0) {
        return
    }
    var n: u64 = p[0].nodes.len / NW
    for (var k: u64 = 0; k < n; k += 1) {
        var kd: u64 = get(p, k, 0)
        var at: u64 = 0
        if (kd == N_VARDECL || kd == N_PARAM || kd == N_FUNCTION || kd == N_GLOBAL) {
            at = 3
        } else if (kd == N_CONVERT) {
            at = 2
        } else if (kd == N_CLET) {
            at = 5
        }
        if (at != 0 && get(p, k, at) != NONE) {
            set(p, k, at, retyped(p, l, get(p, k, at)))
        }
    }
}

// le texte r, chaque nom d'enum (pas précédé de [\w.#], pas suivi de [\w#] ni de .\w) remplacé
// par sa base ; r lui-même s'il n'en contient pas
fn retyped(p: ptr<P>, l: ptr<L>, r: u64) -> u64 {
    var s: slice<u8> = text_of(p, r)
    var out: [u8; 512]
    var n: u64 = 0
    var changed: u64 = 0
    var i: u64 = 0
    while (i < s.len) {
        var best: u64 = NONE
        var blen: u64 = 0
        if (i == 0 || !(word_char(s[i - 1]) || s[i - 1] == '.' || s[i - 1] == '#')) {
            for (var j: u64 = 0; j < l[0].ens.len; j += 1) {
                var e: u64 = vget(&l[0].ens, j)
                var name: slice<u8> = text_of(p, get(p, e, 2))
                var end: u64 = i + name.len
                if (name.len > blen && end <= s.len && bytes_same(s[i..end], name)) {
                    var after_ok: bool = 1
                    if (end < s.len && (word_char(s[end]) || s[end] == '#')) {
                        after_ok = 0
                    }
                    if (end + 1 < s.len && s[end] == '.' && word_char(s[end + 1])) {
                        after_ok = 0
                    }
                    if (after_ok) {
                        best = e
                        blen = name.len
                    }
                }
            }
        }
        if (best != NONE) {
            var b: slice<u8> = text_of(p, get(p, best, 3))
            for (var x: u64 = 0; x < b.len && n < 512; x += 1) {
                out[n] = b[x]
                n += 1
            }
            i += blen
            changed = 1
        } else {
            if (n < 512) {
                out[n] = s[i]
                n += 1
            }
            i += 1
        }
    }
    if (changed == 0) {
        return r
    }
    if (n >= 512) {
        unsupported("un type de plus de 512 octets")
    }
    var m: u64 = mark(p)
    for (var x: u64 = 0; x < n; x += 1) {
        put_byte(p, out[x])
    }
    return since(p, m)
}

fn bytes_same(a: slice<u8>, b: slice<u8>) -> bool {
    if (a.len != b.len) {
        return 0
    }
    for (var x: u64 = 0; x < a.len; x += 1) {
        if (a[x] != b[x]) {
            return 0
        }
    }
    return 1
}

// modules.resolve, pour un import : le fichier trouvé (son dossier, puis la bibliothèque), lu une fois
fn load_module(p: ptr<P>, l: ptr<L>, imp: u64, base: u64) -> u64 {
    var name: u64 = get(p, imp, 2)
    var ln: u64 = get(p, imp, 1)
    if (get(p, imp, 3) != NONE) {
        unsupported("un import avec as")
    }
    var path: u64 = module_file(p, base, name)
    var buf: [u8; 4096]
    c_path(p, path, &buf[0])
    var (src: ptr<u8>, n: i64) = file_map(&buf[0])
    if (n < 0 && l[0].lib != NONE) {
        path = module_file(p, l[0].lib, name)
        c_path(p, path, &buf[0])
        var (src2: ptr<u8>, n2: i64) = file_map(&buf[0])
        src = src2
        n = n2
    }
    if (n < 0) {
        import_error(p, ln, name, "module introuvable")
    }
    for (var j: u64 = 0; j < l[0].ns; j += 1) {
        if (same_text(p, l[0].stack[j], path)) {
            import_error(p, ln, name, "import circulaire")
        }
    }
    for (var j: u64 = 0; j < l[0].nm; j += 1) {
        if (same_text(p, l[0].path[j], path)) {
            return j
        }
    }
    var target: u64 = p[0].target
    parse_more(p, text_of(p, path), slice(src, u64(n)))
    p[0].target = target
    return gather_module(p, l, path)
}

// modules.reached : les fonctions et les globales importées que rien du fichier n'atteint, ôtées ;
// après gather_module, p ne tient que le dernier module lu (un import relit p) : ses fonctions,
// structs et globales redeviennent celles du module k, ses imports fusionnés (comme reached_only,
// sans le tri de ce qu'il atteint), pour les passes d'avant reached_only
fn merged_view(p: ptr<P>, l: ptr<L>, k: u64) {
    vec_init(u64, &p[0].functions)
    for (var j: u64 = l[0].f0[k]; j < l[0].f1[k]; j += 1) {
        vec_push_or_exit(u64, &p[0].functions, &p[0].heap, vget(&l[0].fns, j))
    }
    vec_init(u64, &p[0].structs)
    for (var j: u64 = l[0].s0[k]; j < l[0].s1[k]; j += 1) {
        vec_push_or_exit(u64, &p[0].structs, &p[0].heap, vget(&l[0].sts, j))
    }
    vec_init(u64, &p[0].globals)
    for (var j: u64 = l[0].g0[k]; j < l[0].g1[k]; j += 1) {
        vec_push_or_exit(u64, &p[0].globals, &p[0].heap, vget(&l[0].gls, j))
    }
}

// les restantes dans p.functions et p.globals, leur module dans gm
// modules.reached : seen[j] = 1 pour chaque fonction j de la vue du module k qu'on atteint ; all :
// les noms mentionnés (les globales gardées)
fn reach_marks(p: ptr<P>, l: ptr<L>, k: u64, seen: ptr<u64>, all: ptr<Vec<u64>>) {
    var f0: u64 = l[0].f0[k]
    var nf: u64 = l[0].f1[k] - f0
    if (nf > 1024) {
        unsupported("plus de 1024 fonctions")
    }
    var todo: [u64; 1024]
    var nt: u64 = 0
    for (var j: u64 = 0; j < nf; j += 1) {
        seen[j] = 0
        if (vget(&l[0].fmod, f0 + j) == NONE) {
            seen[j] = 1
            todo[nt] = j
            nt += 1
        }
    }
    while (nt > 0) {
        nt -= 1
        var f: u64 = vget(&l[0].fns, f0 + todo[nt])
        mentions_init(p, l)
        var prm: u64 = get(p, f, 4)
        while (prm != NIL) {
            vec_push_or_exit(u64, &l[0].locals, &p[0].heap, get(p, prm, 2))
            prm = get(p, prm, 7)
        }
        mention_list(p, l, get(p, f, 5))
        for (var pass: u64 = 0; pass < 2; pass += 1) {
            var ws: slice<u64> = vec_slice(u64, &l[0].names)
            if (pass == 1) {
                ws = vec_slice(u64, &l[0].calls)
            }
            for (var i: u64 = 0; i < ws.len; i += 1) {
                if (pass == 0 && has_text(p, &l[0].locals, ws[i])) {
                    continue
                }
                if (!has_text(p, all, ws[i])) {
                    vec_push_or_exit(u64, all, &p[0].heap, ws[i])
                }
                for (var j: u64 = 0; j < nf; j += 1) {
                    if (seen[j] == 0 && same_text(p, get(p, vget(&l[0].fns, f0 + j), 2), ws[i])) {
                        seen[j] = 1
                        todo[nt] = j
                        nt += 1
                    }
                }
            }
        }
    }
}

fn reached_only(p: ptr<P>, l: ptr<L>, k: u64, fm: ptr<Vec<u64>>, gm: ptr<Vec<u64>>) {
    var f0: u64 = l[0].f0[k]
    var nf: u64 = l[0].f1[k] - f0
    var seen: [u64; 1024]
    var all: Vec<u64>
    vec_init(u64, &all)
    reach_marks(p, l, k, &seen[0], &all)
    vec_init(u64, &p[0].functions)
    vec_init(u64, fm)
    for (var j: u64 = 0; j < nf; j += 1) {
        if (seen[j] == 1) {
            vec_push_or_exit(u64, &p[0].functions, &p[0].heap, vget(&l[0].fns, f0 + j))
            vec_push_or_exit(u64, fm, &p[0].heap, vget(&l[0].fmod, f0 + j))
        }
    }
    vec_init(u64, &p[0].structs)
    for (var j: u64 = l[0].s0[k]; j < l[0].s1[k]; j += 1) {
        vec_push_or_exit(u64, &p[0].structs, &p[0].heap, vget(&l[0].sts, j))
    }
    vec_init(u64, &p[0].globals)
    vec_init(u64, gm)
    for (var j: u64 = l[0].g0[k]; j < l[0].g1[k]; j += 1) {
        var g: u64 = vget(&l[0].gls, j)
        var m: u64 = vget(&l[0].gmod, j)
        if (m == NONE || !global_symbol(p, g) || has_text(p, &all, get(p, g, 2))) {
            vec_push_or_exit(u64, &p[0].globals, &p[0].heap, g)
            vec_push_or_exit(u64, gm, &p[0].heap, m)
        }
    }
}

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    if (argc < 2) {
        eprint("ir : un fichier\n")
        return 2
    }
    var (src: ptr<u8>, n: i64) = file_map(argv[1])
    if (n < 0) {
        eprint("ir : lecture impossible\n")
        return 2
    }
    var name: ptr<u8> = argv[1]
    var len: u64 = 0
    while (name[len] != 0) {
        len += 1
    }
    var p: P
    if (parse_source(&p, slice(name, len), slice(src, u64(n))) != 0) {
        return 2
    }
    var ld: L
    ld.lib = NONE
    for (var k: u64 = 2; k + 1 < u64(argc); k += 1) {
        if (arg_is(argv[k], "--lib")) {     // le dossier de la bibliothèque (std.*)
            var lm: u64 = mark(&p)
            var lp: ptr<u8> = argv[k + 1]
            var ll: u64 = 0
            while (lp[ll] != 0) {
                put_byte(&p, lp[ll])
                ll += 1
            }
            if (ll > 0 && lp[ll - 1] != '/') {
                put_byte(&p, '/')
            }
            ld.lib = since(&p, lm)
        }
    }
    vec_init(u64, &ld.fns)
    vec_init(u64, &ld.fmod)
    vec_init(u64, &ld.gls)
    vec_init(u64, &ld.gmod)
    vec_init(u64, &ld.tst)
    vec_init(u64, &ld.sts)
    vec_init(u64, &ld.exs)
    vec_init(u64, &ld.ens)
    vec_init(u64, &ld.ims)
    vec_init(u64, &ld.imod)
    vec_init(u64, &ld.ifs)
    vec_init(u64, &ld.mfns)
    vec_init(u64, &ld.mmod)
    vec_init(u64, &ld.mkeys)
    vec_init(u64, &ld.cls)
    vec_init(u64, &ld.clshown)
    vec_init(u64, &ld.clused)
    vec_init(u64, &ld.clcaps)
    vec_init(u64, &ld.alnode)
    vec_init(u64, &ld.alpre)
    vec_init(u64, &ld.gen)
    vec_init(u64, &ld.sps)
    ld.nm = 0
    ld.ns = 0
    ld.a64 = 0                                 // la cible : --target, sinon la ligne `target` du fichier
    if (p.target != NONE) {
        var t0: slice<u8> = text_of(&p, p.target)
        if (word_is(t0, "aarch64")) {
            ld.a64 = 1
        }
    }
    var written: u64 = ld.a64
    var na0: u64 = u64(argc)
    for (var k0: u64 = 2; k0 + 1 < na0; k0 += 1) {
        if (arg_is(argv[k0], "--target")) {
            ld.a64 = 0
            if (arg_is(argv[k0 + 1], "aarch64")) {
                ld.a64 = 1
            }
            if (p.target != NONE && ld.a64 != written) {   // target.resolve : l'erreur de Python
                unsupported("--target contraire à la ligne target du fichier")
            }
        }
    }
    var main_tk: slice<u64> = p.tk
    var km: u64 = gather_module(&p, &ld, word_ref(&p, slice(name, len)))
    merged_view(&p, &ld, km)                   // le fichier et ses imports, pas le dernier module lu
    p.path = slice(name, len)                  // les erreurs des passes : celles du fichier
    p.src = slice(src, u64(n))
    p.tk = main_tk
    comptime_all(&p, &ld)                      // comptime.decide : la branche choisie seule
    generic_fns_all(&p, &ld, km)               // generics.instantiate : sum(u32, a, n) -> sum__u32
    bool_all(&p, &ld, km)                          // les bool : comme des u8, aux formes sûres seulement
    nulls_all(&p, &ld)                         // nulls.check : ?ptr<T> testé avant usage, puis ptr<T>
    threads_all(&p, &ld)                       // threads.rewrite : scope, avant les defers
    defer_all(&p, &ld)                         // defer.rewrite : avant toute autre passe
    strings_all(&p, &ld, km)                   // comptime._literals : les .LstrN
    instantiate_all(&p, &ld, km)
    pointers_all(&p, &ld)                      // pointers.check : après generics.instantiate, avant unsafes.mark
    annotate_matches(&p, &ld)
    retype_all(&p, &ld)
    regunions_all(&p, &ld)                     // regunions.rewrite : Option, Result en registres
    structvars_all(&p, &ld)                    // structvars.by_value : var it: Item -> [Item; 1]
    p.path = slice(name, len)
    p.src = slice(src, u64(n))
    p.tk = main_tk
    var fmods: Vec<u64>
    var gmods: Vec<u64>
    reached_only(&p, &ld, km, &fmods, &gmods)
    var rf: slice<u64> = vec_slice(u64, &p.functions)
    for (var j: u64 = 0; j < rf.len; j += 1) {
        if (generic_fn(&p, rf[j])) {
            unsupported("une fonction générique atteinte (generics.instantiate : pas encore)")
        }
        for (var q: u64 = 0; q < ld.gpoison.len; q += 1) {
            if (vget(&ld.gpoison, q) == rf[j]) {
                var why: u64 = vget(&ld.gpwhy, q)
                if (why == 1) {
                    unsupported("generics : une instruction que la récriture des appels ne parcourt pas encore")
                } else if (why == 2) {
                    unsupported("generics : max ou min d'une générique (max(T, xs))")
                } else if (why == 8) {
                    unsupported("structvars : une struct par valeur d'une forme pas encore portée (donnée ou rendue par valeur, fields.promote d'une boucle)")
                } else if (why == 7) {
                    unsupported("regunions : une union d'une forme pas encore portée (niche, flottant, ?, match, élément en mémoire)")
                } else if (why == 3) {
                    unsupported("generics : un appel de générique d'une autre forme (interface, nombre, fonction comptime, slice)")
                }
                unsupported("generics : une instance dont le corps a une instruction pas encore copiée, T.f(...)")
            }
        }
    }
    var gs: slice<u64> = vec_slice(u64, &p.globals)
    for (var g: u64 = 0; g < gs.len; g += 1) {
        check_global(&p, gs[g])
    }
    var out: [u8; 65536]
    var w: Writer
    writer_init(&w, 1, out[..])
    var fns: slice<u64> = vec_slice(u64, &p.functions)
    var exs: slice<u64> = vec_slice(u64, &ld.exs)
    if (fns.len + exs.len > 256) {
        unsupported("plus de 256 fonctions")
    }
    var ms: M
    var m: ptr<M> = &ms
    var mx: MX
    m[0].x = &mx
    for (var j: u64 = 0; j < 256; j += 1) {
        mx.finst[j] = NONE
    }
    m[0].n = fns.len
    m[0].ne = fns.len + exs.len
    m[0].nmw = 0
    for (var j: u64 = 0; j < exs.len; j += 1) {
        prepare_extern(&p, m, fns.len + j, exs[j])
    }
    m[0].i64_kind = word_ref(&p, "i64")
    m[0].sysg = NONE                           // sema.front : syscall, s'il n'est pas déclaré (pas dans externs=)
    var sname: u64 = word_ref(&p, "syscall")
    if (fn_index(m, &p, sname) == NONE && m[0].ne < 256) {
        var sprm: u64 = node(&p, N_PARAM, 0, word_ref(&p, "n"), word_ref(&p, "u64"), 0, 0, 0)
        var sattr: u64 = node(&p, N_FATTR, 0, NIL, NIL, NIL, F_EXTERN | F_VARIADIC, node(&p, N_FATTR2, 0, NONE, NONE, NONE, NIL, NIL))
        var sfn: u64 = node(&p, N_FUNCTION, 0, sname, m[0].i64_kind, sprm, NIL, sattr)
        m[0].sysg = m[0].ne
        prepare_extern(&p, m, m[0].ne, sfn)
        m[0].writes[m[0].sysg] = SYS_WRITES
        m[0].ne += 1
    }
    var cname: u64 = word_ref(&p, "cl_clone3")   // exprs.CL_CLONE3 : clone3, écrit par le compilateur (std.thread)
    m[0].cloneg = NONE
    if (fn_index(m, &p, cname) == NONE && m[0].ne < 256) {
        m[0].cloneg = m[0].ne
        var cprm: u64 = node(&p, N_PARAM, 0, word_ref(&p, "args"), word_ref(&p, "ptr<u64>"), 0, 0, 0)
        var cattr: u64 = node(&p, N_FATTR, 0, NIL, NIL, NIL, F_EXTERN, node(&p, N_FATTR2, 0, NONE, NONE, NONE, NIL, NIL))
        var cfn: u64 = node(&p, N_FUNCTION, 0, cname, m[0].i64_kind, cprm, NIL, cattr)
        prepare_extern(&p, m, m[0].ne, cfn)
        m[0].ne += 1
    }
    m[0].a64 = 0
    if (p.target != NONE) {
        var tt: slice<u8> = text_of(&p, p.target)
        if (word_is(tt, "aarch64")) {
            m[0].a64 = 1
        }
    }
    var debug: u64 = 0
    var na: u64 = u64(argc)
    for (var k: u64 = 2; k < na; k += 1) {
        if (arg_is(argv[k], "--target") && k + 1 < na) {
            m[0].a64 = 0
            if (arg_is(argv[k + 1], "aarch64")) {
                m[0].a64 = 1
            }
            k += 1
        } else if (arg_is(argv[k], "--lib") && k + 1 < na) {
            k += 1
        } else {
            debug = 1
        }
    }
    for (var j: u64 = 0; j < fns.len; j += 1) {  // les signatures, connues de chaque fonction (Kinds)
        m[0].fnode[j] = fns[j]
        m[0].fmod[j] = vget(&fmods, j)
        m[0].x[0].finst[j] = inst_shown(&p, &ld, fns[j])
    }
    for (var j: u64 = 0; j < fns.len; j += 1) {
        prepare(&p, m, j, fns[j])
    }
    copies_all(&p, m)                          // inline.py : après le hoisting, avant views.fold
    var nlow: u64 = fns.len                    // les closures (au bout) : recopiées, rien à elles
    while (nlow > 0 && (il_flags(&p, fns[nlow - 1]) & F_CLOSURE) != 0) {
        nlow -= 1
    }
    for (var j: u64 = 0; j < nlow; j += 1) {
        if ((il_flags(&p, fns[j]) & F_CLOSURE) != 0) {
            unsupported("une closure avant d'autres fonctions (generics)")
        }
    }
    for (var j: u64 = 0; j < nlow; j += 1) {
        prepare_views(&p, m, j)
    }
    var rank: u64 = 0
    for (var j: u64 = 0; j < nlow; j += 1) {
        order_from(&p, m, j, &rank)
    }
    // les appelées d'abord : l'allocation d'une appelante sait ce qu'elles écrivent (sema)
    for (var r: u64 = 0; r < nlow; r += 1) {
        for (var j: u64 = 0; j < nlow; j += 1) {
            if (m[0].rank[j] == r) {
                lower_function(&p, m, j, &w, 0, 0)
            }
        }
    }
    stack_check(&p, m, &ld)
    print_warnings(&p, m)
    for (var j: u64 = 0; j < nlow; j += 1) {
        lower_function(&p, m, j, &w, 1, debug)
    }
    for (var g: u64 = 0; g < gs.len; g += 1) {
        dump_global(&p, &w, gs[g], vget(&gmods, g))
    }
    if (exs.len > 0) {
        write_str(&w, "externs=[")
        for (var j: u64 = 0; j < exs.len; j += 1) {
            if (j > 0) {
                write_str(&w, " ")
            }
            quoted_ref(&p, &w, get(&p, exs[j], 2))
        }
        write_str(&w, "]\n")
    }
    if (m[0].a64 == 1) {
        write_str(&w, "target=\"aarch64\"\n")
    } else {
        write_str(&w, "target=\"x86_64\"\n")
    }
    writer_flush(&w)
    return 0
}
