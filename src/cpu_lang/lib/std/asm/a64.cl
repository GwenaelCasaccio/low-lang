// std.asm.a64 : l'encodeur aarch64 des instructions qu'émet le compilateur (#232, #257).
//
//   import std.asm.a64
//   var a: A64
//   a64_clear(&a)
//   a64_mnemonic(&a, "add")                        // 0 : connue
//   a64_reg_op(&a, 0, a64_regno("x0"))
//   a64_reg_op(&a, 1, a64_regno("x1"))
//   a64_imm_op(&a, 2, 16)
//   var err: u64 = a64_encode(&a)                  // a.word : 0x91004020
//
// Les choix sont ceux de l'assembleur GNU : mov #imm en movz, puis movn, puis orr (masque) ;
// add / sub d'un immédiat négatif retournés ; lsl #12 dès que l'immédiat le demande ;
// ldr / str : le déplacement aligné non signé d'abord, ldur / stur sinon ; un registre sp
// prend la forme étendue (uxtx). Une étiquette (b, bl, b.cond, cbz, tbz) est un opérande
// AK_SYM dont imm est la distance en octets ; adrp et les :lo12: laissent leur champ à 0
// (le réadressage le remplit).

// genres d'opérandes
const AK_NONE = 0
const AK_REG = 1                               // x, w, b, h, s, d, q, v (a64_regno)
const AK_IMM = 2
const AK_MEM = 3                               // a.mbase, a.mindex, a.ext, a.exta, a.ofs, a.mode
const AK_SHIFT = 4                             // lsl #n... : a.shk[j] le genre, a.imm[j] la quantité
const AK_COND = 5                              // a.imm[j] : la condition
const AK_NAME = 6                              // barrière, registre système, prfm : a64_name
const AK_SYM = 7                               // une étiquette : a.imm[j], la distance
const AK_FIMM = 8                              // #1.5 : a.imm[j], les bits du f64
const AK_LIST = 9                              // {v0.16b, v1.16b} : a.r[j] le premier, a.imm[j] le nombre

// un registre : numéro | classe << 8 | drapeaux
const AC_X = 1
const AC_W = 2
const AC_B = 3
const AC_H = 4
const AC_S = 5
const AC_D = 6
const AC_Q = 7
const AC_V = 8                                 // v.T : voies << 16, taille (0 b, 1 h, 2 s, 3 d) << 24
const AR_SP = 4096                             // sp, wsp (31)
const AR_ZR = 8192                             // xzr, wzr (31)
const AR_ELEM = 1073741824                     // v.s[i] : l'indice << 32
const A_NONE = 0xFFFFFFFFFFFFFFFF

// les décalages et extensions (a.shk, a.ext)
const AS_LSL = 0
const AS_LSR = 1
const AS_ASR = 2
const AS_ROR = 3
const AS_UXTW = 10
const AS_UXTX = 11
const AS_SXTW = 14
const AS_SXTX = 15

struct A64 {
    form: u64                                  // la forme (un octet de la table) et l'opcode de base
    base: u64
    base2: u64                                 // vecteurs : la forme scalaire, ou le genre d'un décalage
    cond: u64
    n: u64
    k: [u64; 5]
    r: [u64; 5]
    imm: [u64; 5]
    shk: [u64; 5]
    mbase: u64
    mindex: u64
    ext: u64
    exta: u64                                  // A_NONE : pas de quantité écrite
    ofs: u64
    mode: u64                                  // 0 [x, #o], 1 [x, #o]!, 2 [x], #o
    lo12: u64                                  // [x, :lo12:s] : le champ reste à 0
    word: u64
}

fn a64_clear(a: ptr<A64>) {
    a[0].form = 0
    a[0].base = 0
    a[0].base2 = 0
    a[0].cond = 0
    a[0].n = 0
    for (var j: u64 = 0; j < 5; j += 1) {
        a[0].k[j] = AK_NONE
        a[0].r[j] = 0
        a[0].imm[j] = 0
        a[0].shk[j] = 0
    }
    a[0].mbase = 0
    a[0].mindex = A_NONE
    a[0].ext = A_NONE
    a[0].exta = A_NONE
    a[0].ofs = 0
    a[0].mode = 0
    a[0].lo12 = 0
    a[0].word = 0
}

fn a64_put(a: ptr<A64>, j: u64, k: u64) {
    a[0].k[j] = k
    if (j + 1 > a[0].n) {
        a[0].n = j + 1
    }
}

fn a64_reg_op(a: ptr<A64>, j: u64, reg: u64) {
    a64_put(a, j, AK_REG)
    a[0].r[j] = reg
}

fn a64_imm_op(a: ptr<A64>, j: u64, v: u64) {
    a64_put(a, j, AK_IMM)
    a[0].imm[j] = v
}

fn a64_eq(s: slice<u8>, t: slice<u8>, at: u64, n: u64) -> u64 {
    if (s.len != n) {
        return 0
    }
    for (var j: u64 = 0; j < n; j += 1) {
        if (s[j] != t[at + j]) {
            return 0
        }
    }
    return 1
}

fn a64_hex(c: u8) -> u64 {
    if (c <= '9') {
        return u64(c) - 48
    }
    return u64(c) - 87
}

// le nombre décimal de s[at..end] (A_NONE si ce n'en est pas un)
fn a64_dec(s: slice<u8>, at: u64, end: u64) -> u64 {
    if (at >= end) {
        return A_NONE
    }
    var v: u64 = 0
    for (var j: u64 = at; j < end; j += 1) {
        if (s[j] < '0' || s[j] > '9') {
            return A_NONE
        }
        v = v * 10 + (u64(s[j]) - 48)
    }
    return v
}

// la valeur d'un mot de la table « nom valeur ; » (valeur décimale), A_NONE s'il n'y est pas
fn a64_lookup(s: slice<u8>, t: slice<u8>) -> u64 {
    var at: u64 = 0
    while (at < t.len) {
        var e: u64 = at
        while (t[e] != ' ') {
            e += 1
        }
        var v: u64 = 0
        var p: u64 = e + 1
        while (t[p] != ' ') {
            v = v * 10 + (u64(t[p]) - 48)
            p += 1
        }
        if (a64_eq(s, t, at, e - at) == 1) {
            return v
        }
        at = p + 1
    }
    return A_NONE
}

fn a64_cond(s: slice<u8>) -> u64 {
    return a64_lookup(s, "eq 0 ne 1 cs 2 hs 2 cc 3 lo 3 mi 4 pl 5 vs 6 vc 7 hi 8 ls 9 ge 10 lt 11 gt 12 le 13 al 14 nv 15 ")
}

// les décalages et extensions d'un opérande (lsl, sxtw...)
fn a64_shift(s: slice<u8>) -> u64 {
    return a64_lookup(s, "lsl 0 lsr 1 asr 2 ror 3 uxtb 8 uxth 9 uxtw 10 uxtx 11 sxtb 12 sxth 13 sxtw 14 sxtx 15 ")
}

// barrières (1 << 16), registres système (2 << 16), prfm (3 << 16), opérations de cache (4 << 16 :
// op1, CRn, CRm, op2 de sys, décalés de 5 : dc cvau = d50b7b20)
fn a64_name(s: slice<u8>) -> u64 {
    return a64_lookup(s, "sy 65551 ish 65547 ishld 65545 ishst 65546 ld 65549 st 65550 osh 65539 oshld 65537 oshst 65538 nsh 65543 nshld 65541 nshst 65542 tpidr_el0 188034 tpidrro_el0 188035 cntvct_el0 188162 cntfrq_el0 188160 fpcr 186912 fpsr 186913 nzcv 186896 midr_el1 180224 dczid_el0 186375 ctr_el0 186369 pldl1keep 196608 pldl1strm 196609 pldl2keep 196610 pldl2strm 196611 pldl3keep 196612 pldl3strm 196613 plil1keep 196616 pstl1keep 196624 pstl1strm 196625 pstl2keep 196626 pstl3keep 196628 cvau 285657 civac 285681 cvac 285649 zva 285601 ivau 285609 ")
}

// un registre : x0..x30, w0..w30, sp, wsp, xzr, wzr, lr, b/h/s/d/q0..31, v0..31 (.16b, .s[1]...)
fn a64_regno(s: slice<u8>) -> u64 {
    if (s.len < 2) {
        return A_NONE
    }
    if (a64_eq(s, "sp", 0, 2) == 1) {
        return 31 | (AC_X << 8) | AR_SP
    }
    if (a64_eq(s, "wsp", 0, 3) == 1) {
        return 31 | (AC_W << 8) | AR_SP
    }
    if (a64_eq(s, "xzr", 0, 3) == 1) {
        return 31 | (AC_X << 8) | AR_ZR
    }
    if (a64_eq(s, "wzr", 0, 3) == 1) {
        return 31 | (AC_W << 8) | AR_ZR
    }
    if (a64_eq(s, "lr", 0, 2) == 1) {
        return 30 | (AC_X << 8)
    }
    if (a64_eq(s, "fp", 0, 2) == 1) {
        return 29 | (AC_X << 8)
    }
    var cls: u64 = a64_lookup(slice(&s[0], 1), "x 1 w 2 b 3 h 4 s 5 d 6 q 7 v 8 ")
    if (cls == A_NONE) {
        return A_NONE
    }
    var e: u64 = 1
    while (e < s.len && s[e] >= '0' && s[e] <= '9') {
        e += 1
    }
    var num: u64 = a64_dec(s, 1, e)
    if (num == A_NONE || e - 1 > 2 || num > 31 || (num == 31 && cls <= AC_W)) {
        return A_NONE
    }
    if (e == s.len) {
        if (cls == AC_V) {
            return A_NONE
        }
        return num | (cls << 8)
    }
    if (cls != AC_V || s[e] != '.') {
        return A_NONE
    }
    // .16b, .4s, .2d, .8h, .8b, .4h, .2s, .1d, .1q ; .b[i], .s[i]...
    var p: u64 = e + 1
    var q: u64 = p
    while (q < s.len && s[q] >= '0' && s[q] <= '9') {
        q += 1
    }
    var lanes: u64 = 0
    if (q > p) {
        lanes = a64_dec(s, p, q)
    }
    if (q >= s.len) {
        return A_NONE
    }
    var esz: u64 = a64_lookup(slice(&s[q], 1), "b 0 h 1 s 2 d 3 q 4 ")
    if (esz == A_NONE) {
        return A_NONE
    }
    var r: u64 = num | (AC_V << 8) | (lanes << 16) | (esz << 24)
    if (q + 1 == s.len) {
        if (lanes == 0) {
            return r | AR_ELEM                 // v0.d (sans indice) : ins, dup
        }
        return r
    }
    if (lanes != 0 || s[q + 1] != '[' || s[s.len - 1] != ']') {
        return A_NONE
    }
    var ix: u64 = a64_dec(s, q + 2, s.len - 1)
    if (ix == A_NONE) {
        return A_NONE
    }
    return r | AR_ELEM | (ix << 32)
}

fn a64_num(r: u64) -> u64 {
    return r & 31
}

fn a64_cls(r: u64) -> u64 {
    return (r >> 8) & 15
}

// la ligne de la table t qui nomme s : « nom forme base [base2] ; » dans a ; 1 si aucune
fn a64_find(a: ptr<A64>, s: slice<u8>, t: slice<u8>) -> u64 {
    var at: u64 = 0
    while (at < t.len) {
        var e: u64 = at
        while (t[e] != ' ') {
            e += 1
        }
        var v: u64 = 0
        var p: u64 = e + 3
        while (t[p] != ';' && t[p] != ' ') {
            v = v * 16 + a64_hex(t[p])
            p += 1
        }
        var v2: u64 = 0
        if (t[p] == ' ') {
            p += 1
            while (t[p] != ';') {
                v2 = v2 * 16 + a64_hex(t[p])
                p += 1
            }
        }
        if (a64_eq(s, t, at, e - at) == 1) {
            a[0].form = u64(t[e + 1])
            a[0].base = v
            a[0].base2 = v2
            return 0
        }
        at = p + 1
    }
    return 1
}

// la forme et l'opcode de base de s (b.cond : la condition dans a.cond) ; 1 si inconnue
fn a64_mnemonic(a: ptr<A64>, s: slice<u8>) -> u64 {
    if (s.len > 2 && s[0] == 'b' && s[1] == '.') {
        var c: u64 = a64_cond(slice(&s[2], s.len - 2))
        if (c == A_NONE) {
            return 1
        }
        a[0].form = 'j'
        a[0].base = 0x54000000
        a[0].cond = c
        return 0
    }
    if (a64_find(a, s, "add a 0;adds a 1;sub a 2;subs a 3;cmp c 3;cmn c 1;neg n 2;negs n 3;and l 0;orr l 2;eor l 4;ands l 6;bic l 1;orn l 3;eon l 5;bics l 7;tst T 6;mvn N 3;mov M 0;movn W 0;movz W 2;movk W 3;lsl S 8;lsr S 9;asr S a;ror S b;lslv 2 8;lsrv 2 9;asrv 2 a;rorv 2 b;udiv 2 2;sdiv 2 3;rbit 1 0;rev16 1 1;rev32 1 2;rev 1 3;clz 1 4;cls 1 5;madd 4 0;msub 4 1;smaddl 4 2;smsubl 4 3;umaddl 4 a;umsubl 4 b;mul 3 0;mneg 3 1;smull 3 2;umull 3 a;smulh 3 4;umulh 3 c;csel C 0;csinc C 1;csinv C 2;csneg C 3;cset Z 1;csetm Z 2;cinc I 1;cinv I 2;cneg I 3;ubfx B 0;sbfx B 1;ubfiz B 2;sbfiz B 3;bfi B 4;bfxil B 5;sxtb X 0;sxth X 10;sxtw X 20;uxtb X 1;uxth X 11;extr E 0;b b 14000000;bl b 94000000;cbz z 34000000;cbnz z 35000000;tbz t 36000000;tbnz t 37000000;br r d61f0000;blr r d63f0000;ret r d65f0000;adrp p 90000000;adr p 10000000;ldr L 41;ldur L 49;str L 40;stur L 48;ldrb L 1;ldurb L 9;strb L 0;sturb L 8;ldrh L 11;ldurh L 19;strh L 10;sturh L 18;ldrsb L 2;ldursb L a;ldrsh L 12;ldursh L 1a;ldrsw L 22;ldursw L 2a;ldp P 1;stp P 0;ldpsw P 3;ldapr A 38bfc000;ldaprb a 38bfc000;ldaprh a 78bfc000;ldar A 8dffc00;ldarb a 8dffc00;ldarh a 48dffc00;stlr A 89ffc00;stlrb a 89ffc00;stlrh a 489ffc00;ldxr A 85f7c00;ldaxr A 85ffc00;ldxrb a 85f7c00;ldaxrb a 85ffc00;stxr Q 8007c00;stlxr Q 800fc00;stxrb q 8007c00;stlxrb q 800fc00;ldadd O 38200000;ldaddb o 38200000;ldaddh o 78200000;ldadda O 38a00000;ldaddab o 38a00000;ldaddah o 78a00000;ldaddl O 38600000;ldaddlb o 38600000;ldaddlh o 78600000;ldaddal O 38e00000;ldaddalb o 38e00000;ldaddalh o 78e00000;ldclr O 38201000;ldclrb o 38201000;ldclrh o 78201000;ldclra O 38a01000;ldclrab o 38a01000;ldclrah o 78a01000;ldclrl O 38601000;ldclrlb o 38601000;ldclrlh o 78601000;ldclral O 38e01000;ldclralb o 38e01000;ldclralh o 78e01000;ldeor O 38202000;ldeorb o 38202000;ldeorh o 78202000;ldeora O 38a02000;ldeorab o 38a02000;ldeorah o 78a02000;ldeorl O 38602000;ldeorlb o 38602000;ldeorlh o 78602000;ldeoral O 38e02000;ldeoralb o 38e02000;ldeoralh o 78e02000;ldset O 38203000;ldsetb o 38203000;ldseth o 78203000;ldseta O 38a03000;ldsetab o 38a03000;ldsetah o 78a03000;ldsetl O 38603000;ldsetlb o 38603000;ldsetlh o 78603000;ldsetal O 38e03000;ldsetalb o 38e03000;ldsetalh o 78e03000;swp O 38208000;swpb o 38208000;swph o 78208000;swpa O 38a08000;swpab o 38a08000;swpah o 78a08000;swpl O 38608000;swplb o 38608000;swplh o 78608000;swpal O 38e08000;swpalb o 38e08000;swpalh o 78e08000;cas K 8a07c00;casb k 8a07c00;cash k 48a07c00;casa K 8e07c00;casab k 8e07c00;casah k 48e07c00;casl K 8a0fc00;caslb k 8a0fc00;caslh k 48a0fc00;casal K 8e0fc00;casalb k 8e0fc00;casalh k 48e0fc00;svc Y d4000001;brk Y d4200000;hlt Y d4400000;nop y d503201f;yield y d503203f;wfe y d503205f;sev y d503209f;isb y d5033fdf;dmb D d50330bf;dsb D d503309f;mrs m d5200000;msr m d5000000;dc R d5000000;ic R d5000001;prfm F f9800000;") == 0) {
        return 0
    }
    return a64_vector(a, s)
}

// les vecteurs et flottants (NEON, FP) : add v0.4s... prend cette table quand ses opérandes sont
// des registres v, b, h, s, d ou q (a64_vector après les opérandes)
fn a64_vector(a: ptr<A64>, s: slice<u8>) -> u64 {
    return a64_find(a, s, "add v e208400 0;sub v 2e208400 0;mul v e209c00 0;mla v e209400 0;mls v 2e209400 0;cmeq v 2e208c00 e209800;cmtst v e208c00 0;cmgt v e203400 e208800;cmge v e203c00 2e208800;cmhi v 2e203400 0;cmhs v 2e203c00 0;smax v e206400 0;smin v e206c00 0;umax v 2e206400 0;umin v 2e206c00 0;addp v e20bc00 5e31b800;smaxp v e20a400 0;sminp v e20ac00 0;umaxp v 2e20a400 0;uminp v 2e20ac00 0;sshl v e204400 0;ushl v 2e204400 0;sqadd v e200c00 0;uqadd v 2e200c00 0;sqsub v e202c00 0;uqsub v 2e202c00 0;urhadd v 2e201400 0;uabd v 2e207400 0;sabd v e207400 0;zip1 v e003800 0;zip2 v e007800 0;uzp1 v e001800 0;uzp2 v e005800 0;trn1 v e002800 0;trn2 v e006800 0;and g e201c00 0;bic g e601c00 0;orr g ea01c00 0;orn g ee01c00 0;eor g 2e201c00 0;bsl g 2e601c00 0;bit g 2ea01c00 0;bif g 2ee01c00 0;udot g 2e809400 0;sdot g e809400 0;fadd f e20d400 1e202800;fsub f ea0d400 1e203800;fmul f 2e20dc00 1e200800;fdiv f 2e20fc00 1e201800;fmax f e20f400 1e204800;fmin f ea0f400 1e205800;fmaxnm f e20c400 1e206800;fminnm f ea0c400 1e207800;fmla f e20cc00 0;fmls f ea0cc00 0;fcmeq f e20e400 0;fcmge f 2e20e400 0;fcmgt f 2ea0e400 0;fabd f 2ea0d400 0;faddp f 2e20d400 7e30d800;fmaxnmp f 2e20c400 7e30c800;fminnmp f 2ea0c400 7eb0c800;fmaxp f 2e20f400 7e30f800;fminp f 2ea0f400 7eb0f800;fnmul f 0 1e208800;cnt u e205800 0;not u 2e205800 0;mvn u 2e205800 0;rev64 u e200800 0;rev32 u 2e200800 0;rev16 u e201800 0;neg u 2e20b800 0;abs u e20b800 0;cls u e204800 0;clz u 2e204800 0;rbit u 2e605800 0;xtn u e212800 0;fabs h ea0f800 1e20c000;fneg h 2ea0f800 1e214000;fsqrt h 2ea1f800 1e21c000;frintn h e218800 1e244000;frintp h ea18800 1e24c000;frintm h e219800 1e254000;frintz h ea19800 1e25c000;frinta h 2e218800 1e264000;frintx h 2e219800 1e274000;frinti h 2ea19800 1e27c000;scvtf H e21d800 1e220000;ucvtf H 2e21d800 1e230000;fcvtzs H ea1b800 1e380000;fcvtzu H 2ea1b800 1e390000;fcvtns H e21a800 1e200000;fcvtms H e21b800 1e300000;fcvtps H ea1a800 1e280000;fcvtas H e21c800 1e240000;addv x e31b800 0;umaxv x 2e30a800 0;uminv x 2e31a800 0;smaxv x e30a800 0;sminv x e31a800 0;uaddlv x 2e303800 0;saddlv x e303800 0;fmaxnmv e 2e30c800 0;fminnmv e 2eb0c800 0;fmaxv e 2e30f800 0;fminv e 2eb0f800 0;shl s f005400 1;sshr s f000400 2;ushr s 2f000400 2;ssra s f001400 2;usra s 2f001400 2;shrn s f008400 3;rshrn s f008c00 3;shrn2 s f008400 3;ushll s 2f00a400 4;sshll s f00a400 4;ushll2 s 2f00a400 4;sshll2 s f00a400 4;uxtl s 2f00a400 4;sxtl s f00a400 4;uxtl2 s 2f00a400 4;sxtl2 s f00a400 4;uaddl w 2e200000 0;uaddl2 w 2e200000 0;saddl w e200000 0;saddl2 w e200000 0;uaddw w 2e201000 0;uaddw2 w 2e201000 0;saddw w e201000 0;saddw2 w e201000 0;usubl w 2e202000 0;usubl2 w 2e202000 0;ssubl w e202000 0;ssubl2 w e202000 0;usubw w 2e203000 0;usubw2 w 2e203000 0;ssubw w e203000 0;ssubw2 w e203000 0;umull w 2e20c000 0;umull2 w 2e20c000 0;smull w e20c000 0;smull2 w e20c000 0;umlal w 2e208000 0;umlal2 w 2e208000 0;smlal w e208000 0;smlal2 w e208000 0;pmull w e20e000 0;pmull2 w e20e000 0;dup d e000400 e000c00;umov U e003c00 0;smov U e002c00 0;ins i 4e001c00 6e000400;mov V 0 0;movi J 0 0;tbl G e000000 0;tbx G e001000 0;ext 0 2e000000 0;fmadd 5 1f000000 0;fmsub 5 1f008000 0;fnmadd 5 1f200000 0;fnmsub 5 1f208000 0;fcmp 6 1e202000 0;fcmpe 6 1e202010 0;fcsel 7 1e200c00 0;fmov 8 0 0;fcvt 9 1e204000 0;")
}

// le masque logique v (sur 64 ou 32 bits) : N << 12 | immr << 6 | imms ; A_NONE s'il n'en est pas un
fn a64_bitmask(value: u64, sf: u64) -> u64 {
    var v: u64 = value
    if (sf == 0) {
        v = (v & 0xFFFFFFFF) | (v << 32)
    }
    if (v == 0 || v == 0xFFFFFFFFFFFFFFFF) {
        return A_NONE
    }
    var size: u64 = 64
    while (size > 2) {
        var half: u64 = size / 2
        var m: u64 = (1 << half) - 1
        if ((v & m) != ((v >> half) & m)) {
            break
        }
        size = half
    }
    var mask: u64 = 0xFFFFFFFFFFFFFFFF
    if (size < 64) {
        mask = (1 << size) - 1
    }
    var elt: u64 = v & mask
    var ones: u64 = 0
    for (var b: u64 = 0; b < size; b += 1) {
        ones += (elt >> b) & 1
    }
    var pat: u64 = (1 << ones) - 1
    for (var immr: u64 = 0; immr < size; immr += 1) {
        // ROR(pat, immr) sur size bits
        var rot: u64 = pat
        if (immr > 0) {
            rot = ((pat >> immr) | (pat << (size - immr))) & mask
        }
        if (rot == elt) {
            var nbit: u64 = 0
            if (size == 64) {
                nbit = 1
            }
            var imms: u64 = ((0x3F ^ (2 * size - 1)) | (ones - 1)) & 0x3F
            if (size == 64) {
                imms = ones - 1
            }
            return (nbit << 12) | (immr << 6) | imms
        }
    }
    return A_NONE
}

// mov Rd, #v : movz, movn ou orr, comme gas ; A_NONE si aucun
fn a64_movi(sf: u64, d: u64, value: u64) -> u64 {
    var width: u64 = 32
    var all: u64 = 0xFFFFFFFF
    if (sf == 1) {
        width = 64
        all = 0xFFFFFFFFFFFFFFFF
    }
    var v: u64 = value & all
    for (var hw: u64 = 0; hw < width / 16; hw += 1) {
        if ((v & (all ^ (0xFFFF << (16 * hw)))) == 0) {
            return 0x52800000 | (sf << 31) | (hw << 21) | (((v >> (16 * hw)) & 0xFFFF) << 5) | d
        }
    }
    var nv: u64 = (v ^ 0xFFFFFFFFFFFFFFFF) & all
    for (var hw2: u64 = 0; hw2 < width / 16; hw2 += 1) {
        if ((nv & (all ^ (0xFFFF << (16 * hw2)))) == 0) {
            return 0x12800000 | (sf << 31) | (hw2 << 21) | (((nv >> (16 * hw2)) & 0xFFFF) << 5) | d
        }
    }
    var bm: u64 = a64_bitmask(v, sf)
    if (bm == A_NONE) {
        return A_NONE
    }
    return 0x32000000 | (sf << 31) | ((bm >> 12) << 22) | (((bm >> 6) & 63) << 16) | ((bm & 63) << 10) | (31 << 5) | d
}

fn a64_sf(r: u64) -> u64 {
    if (a64_cls(r) == AC_X) {
        return 1
    }
    return 0
}

fn a64_is_sp(a: ptr<A64>, j: u64) -> u64 {
    if (a[0].k[j] == AK_REG && (a[0].r[j] & AR_SP) != 0) {
        return 1
    }
    return 0
}

// add, adds, sub, subs (o = op << 1 | S) : d, n, puis l'opérande j (et son décalage en j + 1)
fn a64_addsub(a: ptr<A64>, o: u64, d: u64, n: u64, j: u64, sf: u64, spn: u64) -> u64 {
    var op: u64 = o >> 1
    var s: u64 = o & 1
    if (a[0].k[j] == AK_IMM) {
        var v: u64 = a[0].imm[j]
        if (v >= 0x8000000000000000) {
            v = 0 - v
            op = op ^ 1
        }
        var sh: u64 = 0
        if (a[0].k[j + 1] == AK_SHIFT) {
            if (a[0].shk[j + 1] != AS_LSL || (a[0].imm[j + 1] != 0 && a[0].imm[j + 1] != 12)) {
                return 1
            }
            if (a[0].imm[j + 1] == 12) {
                sh = 1
            }
        } else if (v > 4095 && (v & 0xFFF) == 0 && (v >> 12) < 4096) {
            sh = 1
            v = v >> 12
        }
        if (v > 4095) {
            return 1
        }
        a[0].word = 0x11000000 | (sf << 31) | (op << 30) | (s << 29) | (sh << 22) | (v << 10) | (n << 5) | d
        return 0
    }
    if (a[0].k[j] != AK_REG) {
        return 1
    }
    var m: u64 = a64_num(a[0].r[j])
    var amt: u64 = 0
    var kind: u64 = AS_LSL
    if (a[0].k[j + 1] == AK_SHIFT) {
        kind = a[0].shk[j + 1]
        amt = a[0].imm[j + 1]
    }
    if (spn == 1 || kind >= 8) {
        var opt: u64 = kind - 8
        if (kind < 8) {
            if (kind != AS_LSL) {
                return 1
            }
            opt = 2 | sf                       // uxtw, uxtx
        }
        a[0].word = 0x0B200000 | (sf << 31) | (op << 30) | (s << 29) | (m << 16) | (opt << 13) | (amt << 10) | (n << 5) | d
        return 0
    }
    if (kind > AS_ASR) {
        return 1
    }
    a[0].word = 0x0B000000 | (sf << 31) | (op << 30) | (s << 29) | (kind << 22) | (m << 16) | (amt << 10) | (n << 5) | d
    return 0
}

// and, orr, eor, ands, bic, orn, eon, bics (o = opc << 1 | N)
fn a64_logic(a: ptr<A64>, o: u64, d: u64, n: u64, j: u64, sf: u64) -> u64 {
    var opc: u64 = o >> 1
    var nb: u64 = o & 1
    if (a[0].k[j] == AK_IMM) {
        var v: u64 = a[0].imm[j]
        if (nb == 1) {
            v = v ^ 0xFFFFFFFFFFFFFFFF         // bic #m : and #~m, comme gas
        }
        var bm: u64 = a64_bitmask(v, sf)
        if (bm == A_NONE) {
            return 1
        }
        a[0].word = 0x12000000 | (sf << 31) | (opc << 29) | ((bm >> 12) << 22) | (((bm >> 6) & 63) << 16) | ((bm & 63) << 10) | (n << 5) | d
        return 0
    }
    if (a[0].k[j] != AK_REG) {
        return 1
    }
    var kind: u64 = AS_LSL
    var amt: u64 = 0
    if (a[0].k[j + 1] == AK_SHIFT) {
        kind = a[0].shk[j + 1]
        amt = a[0].imm[j + 1]
        if (kind > AS_ROR) {
            return 1
        }
    }
    a[0].word = 0x0A000000 | (sf << 31) | (opc << 29) | (kind << 22) | (nb << 21) | (a64_num(a[0].r[j]) << 16) | (amt << 10) | (n << 5) | d
    return 0
}

fn a64_bfm(opc: u64, sf: u64, immr: u64, imms: u64, n: u64, d: u64) -> u64 {
    return 0x13000000 | (sf << 31) | (opc << 29) | (sf << 22) | (immr << 16) | (imms << 10) | (n << 5) | d
}

// les chargements et rangements simples (forme L) : b = taille << 4 | opc | 8 (ldur, stur)
fn a64_ldst(a: ptr<A64>, b: u64) -> u64 {
    var t: u64 = a[0].r[0]
    var cls: u64 = a64_cls(t)
    var size: u64 = b >> 4
    var opc: u64 = b & 3
    var v: u64 = 0
    var scale: u64 = 0
    if (cls >= AC_B && cls <= AC_Q) {
        if (size != 4) {
            return 1
        }
        v = 1
        size = cls - AC_B
        if (cls == AC_Q) {
            size = 0
            opc = opc | 2
            scale = 4
        } else {
            scale = size
        }
    } else {
        if (size == 4) {
            size = 2 + a64_sf(t)
        } else if (opc == 2 && size < 2 && a64_sf(t) == 0) {
            opc = 3                            // ldrsb, ldrsh vers w
        }
        scale = size
    }
    if (a[0].k[1] != AK_MEM) {
        return 1
    }
    var n: u64 = a64_num(a[0].mbase)
    var rt: u64 = a64_num(t)
    var top: u64 = (size << 30) | (v << 26) | (opc << 22) | (n << 5) | rt
    if (a[0].mindex != A_NONE) {
        var opt: u64 = 3
        if (a[0].ext != A_NONE && a[0].ext != AS_LSL) {
            opt = a[0].ext - 8
        }
        var sbit: u64 = 0
        if (a[0].exta != A_NONE && (a[0].exta != 0 || scale == 0)) {
            sbit = 1
        }
        a[0].word = 0x38200800 | top | (a64_num(a[0].mindex) << 16) | (opt << 13) | (sbit << 12)
        return 0
    }
    var ofs: u64 = a[0].ofs
    if (a[0].mode != 0) {
        var md: u64 = 3
        if (a[0].mode == 2) {
            md = 1
        }
        a[0].word = 0x38000000 | top | ((ofs & 0x1FF) << 12) | (md << 10)
        return 0
    }
    var unit: u64 = 1 << scale
    if ((b & 8) == 0 && ofs < 0x8000000000000000 && (ofs & (unit - 1)) == 0 && (ofs >> scale) < 4096) {
        a[0].word = 0x39000000 | top | ((ofs >> scale) << 10)
        return 0
    }
    if (ofs + 256 < 512) {
        a[0].word = 0x38000000 | top | ((ofs & 0x1FF) << 12)
        return 0
    }
    return 1
}

// ldp, stp, ldpsw (b = 1 : chargement, 3 : ldpsw)
fn a64_pair(a: ptr<A64>, b: u64) -> u64 {
    var t: u64 = a[0].r[0]
    var cls: u64 = a64_cls(t)
    var opc: u64 = 0
    var v: u64 = 0
    var scale: u64 = 2
    if (b == 3) {
        opc = 1
    } else if (cls == AC_X) {
        opc = 2
        scale = 3
    } else if (cls == AC_S || cls == AC_D || cls == AC_Q) {
        v = 1
        opc = cls - AC_S
        scale = opc + 2
    } else if (cls != AC_W) {
        return 1
    }
    if (a[0].k[2] != AK_MEM) {
        return 1
    }
    var md: u64 = 2
    if (a[0].mode == 1) {
        md = 3
    } else if (a[0].mode == 2) {
        md = 1
    }
    var imm7: u64 = (a[0].ofs >> scale) & 0x7F
    if (a[0].ofs >= 0x8000000000000000) {
        imm7 = ((0 - ((0 - a[0].ofs) >> scale)) & 0x7F)
    }
    a[0].word = 0x28000000 | (opc << 30) | (v << 26) | (md << 23) | ((b & 1) << 22) | (imm7 << 15) | (a64_num(a[0].r[1]) << 10) | (a64_num(a[0].mbase) << 5) | a64_num(t)
    return 0
}

// la taille d'un accès atomique : 3 (x), 2 (w)
fn a64_size(r: u64) -> u64 {
    return 2 + a64_sf(r)
}

// encode a (a64_mnemonic puis les opérandes) dans a.word ; 1 si la forme est inconnue
fn a64_encode(a: ptr<A64>) -> u64 {
    var f: u64 = a[0].form
    if (f == 'v' || f == 'g' || f == 'f' || f == 'u' || f == 'h' || f == 'H' || f == 'x' || f == 'e' || f == 's' || f == 'w' || f == 'd' || f == 'U' || f == 'i' || f == 'V' || f == 'J' || f == 'G' || f == '0' || (f >= '5' && f <= '9')) {
        return a64_venc(a)
    }
    var b: u64 = a[0].base
    var r0: u64 = a[0].r[0]
    var d: u64 = a64_num(r0)
    var target: u64 = 9                        // l'opérande cible des sauts et d'adr : un symbole
    if (f == 'b' || f == 'j') {
        target = 0
    } else if (f == 'z' || f == 'p') {
        target = 1
    } else if (f == 't') {
        target = 2
    }
    if (target != 9 && (a[0].n != target + 1 || a[0].k[target] != AK_SYM)) {
        return 1                               // adr x0, #12 : une adresse absolue pour gas
    }
    var n: u64 = a64_num(a[0].r[1])
    var m: u64 = a64_num(a[0].r[2])
    var sf: u64 = a64_sf(r0)
    if (f == 'a') {
        var spn: u64 = 0
        if (a64_is_sp(a, 1) == 1 || ((b & 1) == 0 && a64_is_sp(a, 0) == 1)) {
            spn = 1
        }
        return a64_addsub(a, b, d, n, 2, sf, spn)
    } else if (f == 'c') {
        return a64_addsub(a, b, 31, d, 1, sf, a64_is_sp(a, 0))
    } else if (f == 'n') {
        return a64_addsub(a, b, d, 31, 1, sf, 0)
    } else if (f == 'l') {
        return a64_logic(a, b, d, n, 2, sf)
    } else if (f == 'T') {
        return a64_logic(a, b, 31, d, 1, sf)
    } else if (f == 'N') {
        return a64_logic(a, b, d, 31, 1, sf)
    } else if (f == 'M') {
        if (a[0].n != 2) {
            return 1                           // mov x, x, lsl #n : orr décalé, pas encore
        }
        if (a[0].k[1] == AK_IMM) {
            var w: u64 = a64_movi(sf, d, a[0].imm[1])
            if (w == A_NONE) {
                return 1
            }
            a[0].word = w
        } else if (a64_is_sp(a, 0) == 1 || a64_is_sp(a, 1) == 1) {
            a[0].word = 0x11000000 | (sf << 31) | (n << 5) | d
        } else {
            a[0].word = 0x2A0003E0 | (sf << 31) | (n << 16) | d
        }
    } else if (f == 'W') {
        var hw: u64 = 0
        if (a[0].k[2] == AK_SHIFT) {
            hw = a[0].imm[2] / 16
        }
        if (a[0].imm[1] > 0xFFFF) {
            return 1
        }
        a[0].word = 0x12800000 | (sf << 31) | (b << 29) | (hw << 21) | (a[0].imm[1] << 5) | d
    } else if (f == 'S') {
        if (a[0].k[2] == AK_REG) {
            a[0].word = 0x1AC00000 | (sf << 31) | (m << 16) | (b << 10) | (n << 5) | d
            return 0
        }
        var width: u64 = 32 << sf
        var s: u64 = a[0].imm[2]
        if (s >= width) {
            return 1
        }
        if (b == 8) {
            a[0].word = a64_bfm(2, sf, (width - s) & (width - 1), width - 1 - s, n, d)
        } else if (b == 9) {
            a[0].word = a64_bfm(2, sf, s, width - 1, n, d)
        } else if (b == 10) {
            a[0].word = a64_bfm(0, sf, s, width - 1, n, d)
        } else {
            a[0].word = 0x13800000 | (sf << 31) | (sf << 22) | (n << 16) | (s << 10) | (n << 5) | d
        }
    } else if (f == '2') {
        a[0].word = 0x1AC00000 | (sf << 31) | (m << 16) | (b << 10) | (n << 5) | d
    } else if (f == '1') {
        var op1: u64 = b
        if (b == 3 && sf == 0) {
            op1 = 2
        }
        a[0].word = 0x5AC00000 | (sf << 31) | (op1 << 10) | (n << 5) | d
    } else if (f == '4' || f == '3') {
        var ra: u64 = 31
        if (f == '4') {
            ra = a64_num(a[0].r[3])
        }
        a[0].word = 0x1B000000 | (sf << 31) | ((b >> 1) << 21) | (m << 16) | ((b & 1) << 15) | (ra << 10) | (n << 5) | d
    } else if (f == 'C') {
        a[0].word = 0x1A800000 | (sf << 31) | ((b >> 1) << 30) | (m << 16) | (a[0].imm[3] << 12) | ((b & 1) << 10) | (n << 5) | d
    } else if (f == 'Z') {
        a[0].word = 0x1A800000 | (sf << 31) | ((b >> 1) << 30) | (31 << 16) | ((a[0].imm[1] ^ 1) << 12) | ((b & 1) << 10) | (31 << 5) | d
    } else if (f == 'I') {
        a[0].word = 0x1A800000 | (sf << 31) | ((b >> 1) << 30) | (n << 16) | ((a[0].imm[2] ^ 1) << 12) | ((b & 1) << 10) | (n << 5) | d
    } else if (f == 'B') {
        var width2: u64 = 32 << sf
        var lsb: u64 = a[0].imm[2]
        var wd: u64 = a[0].imm[3]
        if (wd == 0 || lsb + wd > width2) {
            return 1
        }
        var opc: u64 = 2
        if (b == 1 || b == 3) {
            opc = 0
        } else if (b >= 4) {
            opc = 1
        }
        if (b == 0 || b == 1 || b == 5) {
            a[0].word = a64_bfm(opc, sf, lsb, lsb + wd - 1, n, d)
        } else {
            a[0].word = a64_bfm(opc, sf, (width2 - lsb) & (width2 - 1), wd - 1, n, d)
        }
    } else if (f == 'X') {
        var imms: u64 = 7
        if ((b >> 4) == 1) {
            imms = 15
        } else if ((b >> 4) == 2) {
            imms = 31
        }
        var opc2: u64 = 0
        var sf2: u64 = sf
        if ((b & 1) == 1) {
            opc2 = 2
            sf2 = 0                            // uxtb, uxth : toujours sur w
        }
        a[0].word = a64_bfm(opc2, sf2, 0, imms, n, d)
    } else if (f == 'E') {
        a[0].word = 0x13800000 | (sf << 31) | (sf << 22) | (m << 16) | (a[0].imm[3] << 10) | (n << 5) | d
    } else if (f == 'b') {
        a[0].word = b | ((a[0].imm[0] >> 2) & 0x3FFFFFF)
    } else if (f == 'j') {
        a[0].word = b | (((a[0].imm[0] >> 2) & 0x7FFFF) << 5) | a[0].cond
    } else if (f == 'z') {
        a[0].word = b | (sf << 31) | (((a[0].imm[1] >> 2) & 0x7FFFF) << 5) | d
    } else if (f == 't') {
        var bit: u64 = a[0].imm[1]
        a[0].word = b | ((bit >> 5) << 31) | ((bit & 31) << 19) | (((a[0].imm[2] >> 2) & 0x3FFF) << 5) | d
    } else if (f == 'r') {
        var rn: u64 = 30
        if (a[0].n > 0) {
            rn = d
        }
        a[0].word = b | (rn << 5)
    } else if (f == 'p') {
        a[0].word = b | d
    } else if (f == 'L') {
        return a64_ldst(a, b)
    } else if (f == 'P') {
        return a64_pair(a, b)
    } else if (f == 'A') {
        a[0].word = b | (a64_size(r0) << 30) | (a64_num(a[0].mbase) << 5) | d
    } else if (f == 'a') {
        a[0].word = b | (a64_num(a[0].mbase) << 5) | d
    } else if (f == 'Q') {
        a[0].word = b | (a64_size(a[0].r[1]) << 30) | (d << 16) | (a64_num(a[0].mbase) << 5) | n
    } else if (f == 'q') {
        a[0].word = b | (d << 16) | (a64_num(a[0].mbase) << 5) | n
    } else if (f == 'O' || f == 'K') {
        a[0].word = b | (a64_size(r0) << 30) | (d << 16) | (a64_num(a[0].mbase) << 5) | n
    } else if (f == 'o' || f == 'k') {
        a[0].word = b | (d << 16) | (a64_num(a[0].mbase) << 5) | n
    } else if (f == 'Y') {
        a[0].word = b | ((a[0].imm[0] & 0xFFFF) << 5)
    } else if (f == 'y') {
        a[0].word = b
    } else if (f == 'D') {
        if ((a[0].imm[0] >> 16) != 1) {
            return 1
        }
        a[0].word = b | ((a[0].imm[0] & 15) << 8)
    } else if (f == 'm') {
        if ((a[0].k[0] == AK_NAME && (a[0].imm[0] >> 16) != 2) || (a[0].k[1] == AK_NAME && (a[0].imm[1] >> 16) != 2)) {
            return 1                           // msr / mrs : un registre système, pas une barrière ni un cvau
        }
        if (a[0].k[0] == AK_NAME) {
            a[0].word = b | ((a[0].imm[0] & 0xFFFF) << 5) | n
        } else {
            a[0].word = b | ((a[0].imm[1] & 0xFFFF) << 5) | d
        }
    } else if (f == 'R') {                    // dc cvau, x : sys #3, c7, c11, #1, x
        if (a[0].n != 2 || a[0].k[0] != AK_NAME || (a[0].imm[0] >> 16) != 4 || a[0].k[1] != AK_REG || a64_sf(a[0].r[1]) != 1) {
            return 1
        }
        var ivau: u64 = 0
        if ((a[0].imm[0] & 0xFFFF) == 0x5BA9) {
            ivau = 1
        }
        if (ivau != (b & 1)) {
            return 1                           // ic ivau seulement, dc les autres (le bit 0 de la base : ic)
        }
        a[0].word = (b - (b & 1)) | ((a[0].imm[0] & 0xFFFF) << 5) | a64_num(a[0].r[1])
    } else if (f == 'F') {
        if (a[0].k[1] != AK_MEM || a[0].mindex != A_NONE || a[0].mode != 0 || a[0].lo12 != 0) {
            return 1                           // prfm [x, x] : pas encore
        }
        if ((a[0].ofs & 7) != 0 || a[0].ofs >= 32768) {
            return 1                           // prfum : pas encore
        }
        a[0].word = b | ((a[0].ofs >> 3) << 10) | (a64_num(a[0].mbase) << 5) | (a[0].imm[0] & 31)
    } else {
        return 1
    }
    return 0
}

// --- vecteurs et flottants ---------------------------------------------------------------------

fn a64_esz(r: u64) -> u64 {
    return (r >> 24) & 7
}

fn a64_vlanes(r: u64) -> u64 {
    return (r >> 16) & 255
}

fn a64_ix(r: u64) -> u64 {
    return (r >> 32) & 15
}

// Q : 1 si l'arrangement fait 128 bits
fn a64_q(r: u64) -> u64 {
    if ((a64_vlanes(r) << a64_esz(r)) == 16) {
        return 1
    }
    return 0
}

// le type d'un registre flottant scalaire : s 0, d 1, h 3 (A_NONE sinon)
fn a64_ftype(r: u64) -> u64 {
    var c: u64 = a64_cls(r)
    if (c == AC_S) {
        return 0
    } else if (c == AC_D) {
        return 1
    } else if (c == AC_H) {
        return 3
    }
    return A_NONE
}

fn a64_isv(a: ptr<A64>, j: u64) -> u64 {
    if (a[0].k[j] == AK_REG && a64_cls(a[0].r[j]) == AC_V) {
        return 1
    }
    return 0
}

fn a64_isgpr(a: ptr<A64>, j: u64) -> u64 {
    if (a[0].k[j] == AK_REG && a64_cls(a[0].r[j]) <= AC_W) {
        return 1
    }
    return 0
}

// l'imm5 d'un élément v.T[i] : (i << (taille + 1)) | (1 << taille)
fn a64_imm5(r: u64) -> u64 {
    var sz: u64 = a64_esz(r)
    return (a64_ix(r) << (sz + 1)) | (1 << sz)
}

// un f64 (ses bits) en immédiat de fmov sur 8 bits ; A_NONE s'il ne s'écrit pas ainsi
fn a64_fimm8(bits: u64) -> u64 {
    if ((bits & 0xFFFFFFFFFFFF) != 0) {
        return A_NONE
    }
    var e: u64 = (bits >> 52) & 2047
    if (e < 1020 || e > 1027) {
        return A_NONE
    }
    var b: u64 = (e >> 9) & 1
    var c: u64 = (e >> 1) & 1
    var d: u64 = e & 1
    // e = NOT(b) : b b b b b b b : c : d sur 11 bits
    var want: u64 = ((b ^ 1) << 10) | (b * 0x3FC) | (c << 1) | d
    if (want != e) {
        return A_NONE
    }
    return ((bits >> 63) << 7) | (b << 6) | (c << 5) | (d << 4) | ((bits >> 48) & 15)
}

// movi : un octet par bit (abcdefgh) dans les champs 18..16 et 9..5
fn a64_abc(imm8: u64) -> u64 {
    return ((imm8 >> 5) << 16) | ((imm8 & 31) << 5)
}

fn a64_venc(a: ptr<A64>) -> u64 {
    var f: u64 = a[0].form
    var b: u64 = a[0].base
    var b2: u64 = a[0].base2
    var r0: u64 = a[0].r[0]
    var r1: u64 = a[0].r[1]
    var r2: u64 = a[0].r[2]
    var d: u64 = a64_num(r0)
    var n: u64 = a64_num(r1)
    var m: u64 = a64_num(r2)
    if (f == 'v') {
        if (a[0].n == 2 && b2 != 0 && a64_cls(r0) == AC_D && a64_isv(a, 1) == 1) {
            a[0].word = b2 | (a64_esz(r1) << 22) | (n << 5) | d                  // addp d, v.2d
            return 0
        }
        if (a64_isv(a, 0) == 0 || a64_isv(a, 1) == 0) {
            return 1
        }
        if (a[0].k[2] == AK_IMM) {
            if (b2 == 0 || a[0].imm[2] != 0) {
                return 1
            }
            a[0].word = b2 | (a64_q(r0) << 30) | (a64_esz(r0) << 22) | (n << 5) | d   // cmeq v, v, #0
            return 0
        }
        if (a64_isv(a, 2) == 0) {
            return 1
        }
        a[0].word = b | (a64_q(r0) << 30) | (a64_esz(r0) << 22) | (m << 16) | (n << 5) | d
    } else if (f == 'g') {
        if (a64_isv(a, 0) == 0 || a64_isv(a, 2) == 0) {
            return 1
        }
        a[0].word = b | (a64_q(r0) << 30) | (m << 16) | (n << 5) | d
    } else if (f == 'f') {
        if (a64_isv(a, 0) == 1) {
            if (b == 0 || a64_isv(a, 1) == 0 || a64_isv(a, 2) == 0) {
                return 1                       // fcmeq v, v, #0 : pas encore
            }
            a[0].word = b | (a64_q(r0) << 30) | ((a64_esz(r0) & 1) << 22) | (m << 16) | (n << 5) | d
            return 0
        }
        var ty: u64 = a64_ftype(r0)
        if (ty == A_NONE || (b2 == 0 && a[0].n != 3)) {
            return 1
        }
        if (b2 == 0) {
            a[0].word = b | 0x50000000 | ((ty & 1) << 22) | (m << 16) | (n << 5) | d   // fcmeq d, d, d
        } else if (a[0].n == 2) {
            a[0].word = b2 | ((a64_esz(r1) & 1) << 22) | (n << 5) | d             // faddp s, v.2s
        } else {
            a[0].word = b2 | (ty << 22) | (m << 16) | (n << 5) | d
        }
    } else if (f == 'u') {
        if (a64_isv(a, 0) == 0) {
            return 1
        }
        a[0].word = b | (a64_q(r0) << 30) | (a64_esz(r0) << 22) | (n << 5) | d
    } else if (f == 'h') {
        if (a64_isv(a, 0) == 1) {
            a[0].word = b | (a64_q(r0) << 30) | ((a64_esz(r0) & 1) << 22) | (n << 5) | d
            return 0
        }
        var ty2: u64 = a64_ftype(r0)
        if (ty2 == A_NONE) {
            return 1
        }
        a[0].word = b2 | (ty2 << 22) | (n << 5) | d
    } else if (f == 'H') {
        if (a64_isv(a, 0) == 1) {
            if (b == 0 || a[0].n != 2) {       // scvtf v, v, #fbits : pas encore
                return 1
            }
            a[0].word = b | (a64_q(r0) << 30) | ((a64_esz(r0) & 1) << 22) | (n << 5) | d
            return 0
        }
        var fr: u64 = r1                       // fcvtzs x, d : le flottant est la source
        var gr: u64 = r0
        if (a64_isgpr(a, 1) == 1) {
            fr = r0                            // scvtf d, x
            gr = r1
        }
        var ty3: u64 = a64_ftype(fr)
        if (ty3 == A_NONE || a64_cls(gr) > AC_W) {
            return 1
        }
        a[0].word = b2 | (a64_sf(gr) << 31) | (ty3 << 22) | (n << 5) | d
    } else if (f == 'x') {
        a[0].word = b | (a64_q(r1) << 30) | (a64_esz(r1) << 22) | (n << 5) | d
    } else if (f == 'e') {
        a[0].word = b | (a64_q(r1) << 30) | (n << 5) | d
    } else if (f == 's') {
        var sh: u64 = 0
        if (a[0].k[2] == AK_IMM) {
            sh = a[0].imm[2]
        }
        var src: u64 = r0
        if (b2 >= 3) {
            src = r1                           // shrn : la taille du résultat ; ushll : de la source
            if (b2 == 3) {
                src = r0
            }
        }
        var es: u64 = 8 << a64_esz(src)
        var hb: u64 = 0
        if (b2 == 1 || b2 == 4) {
            hb = es + sh
        } else {
            hb = 2 * es - sh
        }
        var q: u64 = a64_q(r0)
        if (b2 == 4) {
            q = a64_q(r1)
        }
        a[0].word = b | (q << 30) | (hb << 16) | (n << 5) | d
    } else if (f == 'w') {
        a[0].word = b | (a64_q(r2) << 30) | (a64_esz(r2) << 22) | (m << 16) | (n << 5) | d
    } else if (f == 'd') {
        if (a64_isgpr(a, 1) == 1) {
            a[0].word = b2 | (a64_q(r0) << 30) | ((1 << a64_esz(r0)) << 16) | (n << 5) | d
        } else if (a64_isv(a, 0) == 1 && (r0 & AR_ELEM) == 0) {
            a[0].word = b | (a64_q(r0) << 30) | (a64_imm5(r1) << 16) | (n << 5) | d
        } else {
            a[0].word = 0x5E000400 | (a64_imm5(r1) << 16) | (n << 5) | d        // dup s, v.s[i]
        }
    } else if (f == 'U') {
        a[0].word = b | (a64_sf(r0) << 30) | (a64_imm5(r1) << 16) | (n << 5) | d
    } else if (f == 'i' || f == 'V') {
        return a64_vmov(a, f, b, b2)
    } else if (f == 'J') {
        return a64_vmovi(a)
    } else if (f == 'G') {
        a[0].word = b | (a64_q(r0) << 30) | (m << 16) | ((a[0].imm[1] - 1) << 13) | (n << 5) | d
    } else if (f == '0') {
        a[0].word = b | (a64_q(r0) << 30) | (m << 16) | ((a[0].imm[3] & 15) << 11) | (n << 5) | d
    } else if (f == '5') {
        a[0].word = b | (a64_ftype(r0) << 22) | (m << 16) | (a64_num(a[0].r[3]) << 10) | (n << 5) | d
    } else if (f == '6') {
        if (a[0].k[1] == AK_FIMM || a[0].k[1] == AK_IMM) {
            if (a[0].imm[1] != 0) {
                return 1
            }
            a[0].word = b | (a64_ftype(r0) << 22) | (d << 5) | 8                 // fcmp d, #0.0
        } else {
            a[0].word = b | (a64_ftype(r0) << 22) | (n << 16) | (d << 5)
        }
    } else if (f == '7') {
        a[0].word = b | (a64_ftype(r0) << 22) | (m << 16) | (a[0].imm[3] << 12) | (n << 5) | d
    } else if (f == '8') {
        return a64_fmov(a)
    } else if (f == '9') {
        var dt: u64 = a64_ftype(r0)
        if (dt == 3) {
            dt = 3
        }
        a[0].word = b | (a64_ftype(r1) << 22) | ((4 | dt) << 15) | (n << 5) | d
    } else {
        return 1
    }
    return 0
}

// mov (vecteurs) et ins : v.16b <- v.16b (orr), élément <- registre ou élément (ins),
// registre <- élément (umov), scalaire <- élément (dup)
fn a64_vmov(a: ptr<A64>, f: u64, b: u64, b2: u64) -> u64 {
    var r0: u64 = a[0].r[0]
    var r1: u64 = a[0].r[1]
    var d: u64 = a64_num(r0)
    var n: u64 = a64_num(r1)
    if (a64_isv(a, 0) == 1 && (r0 & AR_ELEM) == 0) {
        if (a64_isv(a, 1) == 0 || f != 'V') {
            return 1
        }
        a[0].word = 0x0EA01C00 | (a64_q(r0) << 30) | (n << 16) | (n << 5) | d
        return 0
    }
    if (a64_isv(a, 0) == 1) {
        if (a64_isgpr(a, 1) == 1) {
            a[0].word = 0x4E001C00 | (a64_imm5(r0) << 16) | (n << 5) | d
            return 0
        }
        a[0].word = 0x6E000400 | (a64_imm5(r0) << 16) | ((a64_ix(r1) << a64_esz(r1)) << 11) | (n << 5) | d
        return 0
    }
    if (f != 'V') {
        return 1
    }
    if (a64_isgpr(a, 0) == 1) {
        a[0].word = 0x0E003C00 | (a64_sf(r0) << 30) | (a64_imm5(r1) << 16) | (n << 5) | d
        return 0
    }
    a[0].word = 0x5E000400 | (a64_imm5(r1) << 16) | (n << 5) | d
    return 0
}

// movi v.2d / d (octets 0 ou ff), v.16b, v.4s / v.8h (lsl #n)
fn a64_vmovi(a: ptr<A64>) -> u64 {
    var r0: u64 = a[0].r[0]
    var d: u64 = a64_num(r0)
    var v: u64 = a[0].imm[1]
    var sh: u64 = 0
    if (a[0].k[2] == AK_SHIFT) {
        sh = a[0].imm[2]
    }
    if (a64_cls(r0) == AC_D || (a64_isv(a, 0) == 1 && a64_esz(r0) == 3)) {
        var imm8: u64 = 0
        for (var k: u64 = 0; k < 8; k += 1) {
            var byte: u64 = (v >> (8 * k)) & 255
            if (byte == 255) {
                imm8 = imm8 | (1 << k)
            } else if (byte != 0) {
                return 1
            }
        }
        var q: u64 = 0
        if (a64_cls(r0) == AC_V) {
            q = 1
        }
        a[0].word = 0x2F00E400 | (q << 30) | a64_abc(imm8) | d
        return 0
    }
    if (a64_isv(a, 0) == 0 || v > 255) {
        return 1
    }
    var es: u64 = a64_esz(r0)
    var cmode: u64 = 0
    if (es == 0) {
        cmode = 0xE
    } else if (es == 1) {
        cmode = 8 | (sh / 4)
    } else if (es == 2) {
        cmode = sh / 4
    } else {
        return 1
    }
    a[0].word = 0x0F000400 | (a64_q(r0) << 30) | (cmode << 12) | a64_abc(v) | d
    return 0
}

// fmov : entre flottants, entre un flottant et un registre général, #imm
fn a64_fmov(a: ptr<A64>) -> u64 {
    var r0: u64 = a[0].r[0]
    var r1: u64 = a[0].r[1]
    var d: u64 = a64_num(r0)
    var n: u64 = a64_num(r1)
    if (a[0].k[1] == AK_FIMM || a[0].k[1] == AK_IMM) {
        var bits: u64 = a[0].imm[1]
        if (a[0].k[1] == AK_IMM) {
            return 1
        }
        var i8: u64 = a64_fimm8(bits)
        if (i8 == A_NONE) {
            return 1
        }
        if (a64_isv(a, 0) == 1) {
            var op: u64 = 0
            if (a64_esz(r0) == 3) {
                op = 1
            }
            a[0].word = 0x0F00F400 | (a64_q(r0) << 30) | (op << 29) | a64_abc(i8) | d
            return 0
        }
        a[0].word = 0x1E201000 | (a64_ftype(r0) << 22) | (i8 << 13) | d
        return 0
    }
    if (a64_isgpr(a, 1) == 1) {
        a[0].word = 0x1E270000 | (a64_sf(r1) << 31) | (a64_ftype(r0) << 22) | (n << 5) | d
        return 0
    }
    if (a64_isgpr(a, 0) == 1) {
        a[0].word = 0x1E260000 | (a64_sf(r0) << 31) | (a64_ftype(r1) << 22) | (n << 5) | d
        return 0
    }
    a[0].word = 0x1E204000 | (a64_ftype(r0) << 22) | (n << 5) | d
    return 0
}
