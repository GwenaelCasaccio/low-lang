// std.asm.x64 : l'encodeur x86-64 des instructions qu'émet le compilateur (#232, #257).
//
//   import std.asm.x64
//   var x: X64
//   x64_clear(&x)
//   x.mn = x64_mnemonic("add", &cc)                // l'identifiant, cc : la condition (jcc, setcc...)
//   x64_reg_op(&x, 0, x64_reg("rax"))              // opérande 0 : rax
//   x64_imm_op(&x, 1, 1000)                        // opérande 1 : 1000
//   var err: u64 = x64_encode(&x)                  // x.out[0..x.len] : 48 05 e8 03 00 00
//
// Les choix sont ceux de l'assembleur GNU (sans -O), octet pour octet : forme courte de
// l'accumulateur (add rax, imm32 : 05), imm8 étendu dès qu'il tient (83), d1 pour un décalage
// de 1, 90+r pour xchg avec rax, mov r64, imm32 étendu (c7) avant movabs (b8+r), disp8 dès
// qu'il tient, [rbp] écrit [rbp + 0], VEX à 3 octets pour BMI2. Un déplacement symbolique
// (x.dsym) prend toujours 32 bits : x.dat dit où, pour la réadressage ; x.immat, où commence
// l'immédiat qui le suit (un réadressage relatif à rip compte ses octets).
//
// Les sauts vers une étiquette (jmp, jcc, call) ne passent pas ici : leur taille dépend de la
// distance, que seul l'assembleur connaît (voir bootstrap/elf.cl).

// genres d'opérandes
const XK_NONE = 0
const XK_REG = 1
const XK_IMM = 2
const XK_MEM = 3

// un registre : numéro (0..15) | taille << 8 | drapeaux << 16
const XR_REX = 65536                           // spl, bpl, sil, dil : un REX même vide
const XR_HIGH = 131072                         // ah, ch, dh, bh : jamais de REX
const XR_VEC = 262144                          // xmm, ymm
const XR_RIP = 524288
const XR_NONE = 0xFFFFFFFFFFFFFFFF

// mnémoniques (l'ordre de la liste de x64_mnemonic)
const XM_ADD = 0
const XM_OR = 1
const XM_ADC = 2
const XM_SBB = 3
const XM_AND = 4
const XM_SUB = 5
const XM_XOR = 6
const XM_CMP = 7
const XM_MOV = 8
const XM_LEA = 9
const XM_TEST = 10
const XM_MOVZX = 11
const XM_MOVSX = 12
const XM_MOVSXD = 13
const XM_PUSH = 14
const XM_POP = 15
const XM_ROL = 16
const XM_ROR = 17
const XM_SHL = 18
const XM_SHR = 19
const XM_SAL = 20
const XM_SAR = 21
const XM_IMUL = 22
const XM_MUL = 23
const XM_DIV = 24
const XM_IDIV = 25
const XM_NEG = 26
const XM_NOT = 27
const XM_INC = 28
const XM_DEC = 29
const XM_JMP = 30
const XM_CALL = 31
const XM_RET = 32
const XM_SYSCALL = 33
const XM_UD2 = 34
const XM_PAUSE = 35
const XM_MFENCE = 36
const XM_LFENCE = 37
const XM_SFENCE = 38
const XM_CMPXCHG = 39
const XM_XADD = 40
const XM_XCHG = 41
const XM_TZCNT = 42
const XM_LZCNT = 43
const XM_POPCNT = 44
const XM_BSF = 45
const XM_BSR = 46
const XM_BSWAP = 47
const XM_SHLX = 48
const XM_SHRX = 49
const XM_SARX = 50
const XM_RORX = 51
const XM_PREFETCHT0 = 52
const XM_NOP = 53
const XM_INT3 = 54
const XM_CQO = 55
const XM_CDQ = 56
const XM_BT = 57
const XM_ANDN = 58                             // BMI1 : andn d, a, b = ~a & b
const XM_RDTSC = 59                            // le compteur de temps (harnais de bench)
const XM_RDTSCP = 60
const XM_BLSI = 61                             // BMI1 : blsi d, s = s & -s (VEX F3 /3, vvvv = d)
const XM_BLSMSK = 62                           // s ^ (s - 1) (/2)
const XM_BLSR = 63                             // s & (s - 1) (/1)
const XM_BZHI = 64                             // BMI2 : bzhi d, s, n (comme shlx, opcode F5)
const XM_PDEP = 65                             // pdep d, a, masque (comme andn, F2 0F38 F5)
const XM_PEXT = 66                             // pext (F3 0F38 F5)
const XM_PREFETCHNTA = 67                      // 0F 18 /0
const XM_PREFETCHT1 = 68                       // /2
const XM_PREFETCHT2 = 69                       // /3
const XM_LAST = 69                             // le dernier de la table des noms
const XM_JCC = 100                             // jcc, setcc, cmovcc : la condition dans cc
const XM_SETCC = 101
const XM_CMOVCC = 102
const XM_BAD = 0xFFFFFFFF


// les conditions : nom, code

struct X64 {
    mn: u64                                    // XM_*
    cc: u64                                    // condition (XM_JCC, XM_SETCC, XM_CMOVCC)
    n: u64                                     // nombre d'opérandes
    lock: u64                                  // préfixe lock
    seg: u64                                   // 0, ou 0x64 (fs), 0x65 (gs)
    k: [u64; 4]                                // XK_*
    r: [u64; 4]                                // registre (XK_REG)
    sz: [u64; 4]                               // taille en octets (0 : à déduire)
    imm: [u64; 4]                              // immédiat (XK_IMM), complément à deux
    base: u64                                  // l'opérande mémoire (une seule par instruction)
    index: u64
    scale: u64
    disp: u64
    dsym: u64                                  // 1 : le déplacement est un symbole (32 bits)
    out: [u8; 16]
    len: u64
    dat: u64                                   // où est le déplacement 32 bits, XR_NONE sinon
    immat: u64                                 // où commence l'immédiat, len s'il n'y en a pas
}

fn x64_clear(x: ptr<X64>) {
    x[0].mn = XM_BAD
    x[0].cc = 0
    x[0].n = 0
    x[0].lock = 0
    x[0].seg = 0
    for (var j: u64 = 0; j < 4; j += 1) {
        x[0].k[j] = XK_NONE
        x[0].r[j] = 0
        x[0].sz[j] = 0
        x[0].imm[j] = 0
    }
    x[0].base = XR_NONE
    x[0].index = XR_NONE
    x[0].scale = 1
    x[0].disp = 0
    x[0].dsym = 0
    x[0].len = 0
    x[0].dat = XR_NONE
    x[0].immat = 0
}

fn x64_reg_op(x: ptr<X64>, j: u64, reg: u64) {
    x[0].k[j] = XK_REG
    x[0].r[j] = reg
    x[0].sz[j] = (reg >> 8) & 255
    if (j + 1 > x[0].n) {
        x[0].n = j + 1
    }
}

fn x64_imm_op(x: ptr<X64>, j: u64, v: u64) {
    x[0].k[j] = XK_IMM
    x[0].imm[j] = v
    if (j + 1 > x[0].n) {
        x[0].n = j + 1
    }
}

// l'opérande mémoire j : base, index, scale, disp se règlent dans x (XR_NONE : absent)
fn x64_mem_op(x: ptr<X64>, j: u64, size: u64) {
    x[0].k[j] = XK_MEM
    x[0].sz[j] = size
    if (j + 1 > x[0].n) {
        x[0].n = j + 1
    }
}

fn x64_word_eq(s: slice<u8>, t: slice<u8>, at: u64, n: u64) -> u64 {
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

// l'identifiant de s (XM_*), et la condition dans cc[0] pour jcc, setcc, cmovcc ; XM_BAD sinon
fn x64_mnemonic(s: slice<u8>, cc: ptr<u64>) -> u64 {
    var t: slice<u8> = "add or adc sbb and sub xor cmp mov lea test movzx movsx movsxd push pop rol ror shl shr sal sar imul mul div idiv neg not inc dec jmp call ret syscall ud2 pause mfence lfence sfence cmpxchg xadd xchg tzcnt lzcnt popcnt bsf bsr bswap shlx shrx sarx rorx prefetcht0 nop int3 cqo cdq bt andn rdtsc rdtscp blsi blsmsk blsr bzhi pdep pext prefetchnta prefetcht1 prefetcht2 "
    var id: u64 = 0
    var at: u64 = 0
    while (at < t.len) {
        var e: u64 = at
        while (t[e] != ' ') {
            e += 1
        }
        if (x64_word_eq(s, t, at, e - at) == 1) {
            return id
        }
        id += 1
        at = e + 1
    }
    var fam: u64 = XM_BAD
    var skip: u64 = 0
    if (s.len >= 2 && s[0] == 'j') {
        fam = XM_JCC
        skip = 1
    } else if (s.len >= 4 && s[0] == 's' && s[1] == 'e' && s[2] == 't') {
        fam = XM_SETCC
        skip = 3
    } else if (s.len >= 5 && s[0] == 'c' && s[1] == 'm' && s[2] == 'o' && s[3] == 'v') {
        fam = XM_CMOVCC
        skip = 4
    }
    if (fam == XM_BAD) {
        var v: u64 = x64_vfind(s)
        if (v != XR_NONE) {
            return XM_VEX + v
        }
        return XM_BAD
    }
    var c: slice<u8> = "o0 no1 b2 c2 nae2 ae3 nb3 nc3 e4 z4 ne5 nz5 be6 na6 a7 nbe7 s8 ns9 p10 pe10 np11 po11 l12 nge12 ge13 nl13 le14 ng14 g15 nle15 "
    var p: u64 = 0
    while (p < c.len) {
        var q: u64 = p
        while (c[q] > '9') {
            q += 1
        }
        var w: u64 = q
        var code: u64 = 0
        while (c[w] != ' ') {
            code = code * 10 + (u64(c[w]) - 48)
            w += 1
        }
        if (s.len - skip == q - p) {
            var same: u64 = 1
            for (var j: u64 = 0; j < q - p; j += 1) {
                if (s[skip + j] != c[p + j]) {
                    same = 0
                }
            }
            if (same == 1) {
                cc[0] = code
                return fam
            }
        }
        p = w + 1
    }
    return XM_BAD
}

fn x64_num(s: slice<u8>, from: u64) -> u64 {
    var v: u64 = 0
    for (var j: u64 = from; j < s.len; j += 1) {
        if (s[j] < '0' || s[j] > '9') {
            return XR_NONE
        }
        v = v * 10 + (u64(s[j]) - 48)
    }
    if (from >= s.len) {
        return XR_NONE
    }
    return v
}

// un nom de registre : numéro | taille << 8 | drapeaux ; XR_NONE si ce n'en est pas un
fn x64_reg(s: slice<u8>) -> u64 {
    var legacy: slice<u8> = "rax rcx rdx rbx rsp rbp rsi rdi eax ecx edx ebx esp ebp esi edi ax  cx  dx  bx  sp  bp  si  di  al  cl  dl  bl  spl bpl sil dil ah  ch  dh  bh  "
    for (var k: u64 = 0; k < 36; k += 1) {
        var n: u64 = 3
        if (legacy[4 * k + 2] == ' ') {
            n = 2
        }
        if (x64_word_eq(s, legacy, 4 * k, n) == 1) {
            var g: u64 = k / 8
            var num: u64 = k % 8
            if (g == 0) {
                return num | (8 << 8)
            }
            if (g == 1) {
                return num | (4 << 8)
            }
            if (g == 2) {
                return num | (2 << 8)
            }
            if (g == 3) {
                if (num >= 4) {
                    return num | (1 << 8) | XR_REX
                }
                return num | (1 << 8)
            }
            return (num + 4) | (1 << 8) | XR_HIGH
        }
    }
    if (s.len == 3 && s[0] == 'r' && s[1] == 'i' && s[2] == 'p') {
        return XR_RIP | (8 << 8)
    }
    if (s.len >= 2 && s[0] == 'r') {
        var last: u8 = s[s.len - 1]
        var size: u64 = 8
        var end: u64 = s.len
        if (last == 'd') {
            size = 4
            end -= 1
        } else if (last == 'w') {
            size = 2
            end -= 1
        } else if (last == 'b') {
            size = 1
            end -= 1
        }
        var v: u64 = x64_num(s[0..end], 1)
        if (v != XR_NONE && v >= 8 && v <= 15) {
            return v | (size << 8)
        }
        return XR_NONE
    }
    if (s.len >= 4 && s[1] == 'm' && s[2] == 'm' && (s[0] == 'x' || s[0] == 'y')) {
        var w: u64 = x64_num(s, 3)
        if (w != XR_NONE && w <= 15) {
            if (s[0] == 'x') {
                return w | (16 << 8) | XR_VEC
            }
            return w | (32 << 8) | XR_VEC
        }
    }
    return XR_NONE
}

fn xb(x: ptr<X64>, b: u64) {
    x[0].out[x[0].len] = u8(b & 255)
    x[0].len += 1
}

fn xbytes(x: ptr<X64>, v: u64, n: u64) {
    for (var j: u64 = 0; j < n; j += 1) {
        xb(x, (v >> (8 * j)) & 255)
    }
}

// v tronqué à size octets, puis étendu avec son signe : tient-il dans un octet signé ?
fn x64_fits8(v: u64, size: u64) -> u64 {
    var t: u64 = v
    if (size == 1) {
        return 1
    }
    // comme gas : une valeur de 32 bits s'étend sur son signe (0xFFFFFFFF vaut -1), puis, sur 16 bits,
    // une valeur de 16 bits (0xFFF0 vaut -16) ; -65535 garde son imm16
    if ((size == 2 || size == 4) && v <= 0xFFFFFFFF && v >= 0x80000000) {
        t = v | 0xFFFFFFFF00000000
    }
    if (size == 2 && t <= 0xFFFF && t >= 0x8000) {
        t = t | 0xFFFFFFFFFFFF0000
    }
    if (t <= 127 || t >= 0xFFFFFFFFFFFFFF80) {
        return 1
    }
    return 0
}

fn x64_fits32(v: u64) -> u64 {
    if (v <= 0x7FFFFFFF || v >= 0xFFFFFFFF80000000) {
        return 1
    }
    return 0
}

// segment, 66 (16 bits), lock, puis le préfixe obligatoire (f3, f2) s'il y en a un
fn x64_prefixes(x: ptr<X64>, size: u64, mandatory: u64) {
    if (x[0].seg != 0) {                         // l'ordre de gas : segment, 66, lock
        xb(x, x[0].seg)
    }
    if (size == 2) {
        xb(x, 0x66)
    }
    if (x[0].lock == 1) {
        xb(x, 0xF0)
    }
    if (mandatory != 0) {
        xb(x, mandatory)
    }
}

// REX : w, le champ reg (un numéro ou un registre), l'opérande r/m j (ou XR_NONE : aucune)
fn x64_rex(x: ptr<X64>, w: u64, reg: u64, j: u64) {
    var rex: u64 = 0
    var force: u64 = 0
    if (w == 1) {
        rex = rex | 8
    }
    if (reg != XR_NONE) {
        if ((reg & 8) != 0) {
            rex = rex | 4
        }
        if ((reg & XR_REX) != 0) {
            force = 1
        }
    }
    if (j != XR_NONE) {
        if (x[0].k[j] == XK_REG) {
            if ((x[0].r[j] & 8) != 0) {
                rex = rex | 1
            }
            if ((x[0].r[j] & XR_REX) != 0) {
                force = 1
            }
        } else if (x[0].k[j] == XK_MEM) {
            if (x[0].index != XR_NONE && (x[0].index & 8) != 0) {
                rex = rex | 2
            }
            if (x[0].base != XR_NONE && (x[0].base & XR_RIP) == 0 && (x[0].base & 8) != 0) {
                rex = rex | 1
            }
        }
    }
    if (rex != 0 || force == 1) {
        xb(x, 0x40 | rex)
    }
}

fn x64_scale(s: u64) -> u64 {
    if (s == 2) {
        return 1
    }
    if (s == 4) {
        return 2
    }
    if (s == 8) {
        return 3
    }
    return 0
}

// ModRM (+ SIB + déplacement) : reg dans le champ reg, l'opérande j en r/m
fn x64_modrm(x: ptr<X64>, reg: u64, j: u64) {
    var rf: u64 = (reg & 7) << 3
    if (x[0].k[j] == XK_REG) {
        xb(x, 0xC0 | rf | (x[0].r[j] & 7))
        return
    }
    var base: u64 = x[0].base
    var index: u64 = x[0].index
    var disp: u64 = x[0].disp
    if (base != XR_NONE && (base & XR_RIP) != 0) {
        xb(x, rf | 5)
        x[0].dat = x[0].len
        xbytes(x, disp, 4)
        return
    }
    if (base == XR_NONE) {
        xb(x, rf | 4)
        if (index == XR_NONE) {
            xb(x, 0x25)
        } else {
            xb(x, (x64_scale(x[0].scale) << 6) | ((index & 7) << 3) | 5)
        }
        x[0].dat = x[0].len
        xbytes(x, disp, 4)
        return
    }
    var md: u64 = 2
    if (x[0].dsym == 0) {
        if (disp == 0 && (base & 7) != 5) {
            md = 0
        } else if (x64_fits8(disp, 8) == 1) {
            md = 1
        }
    }
    if (index != XR_NONE || (base & 7) == 4) {
        xb(x, (md << 6) | rf | 4)
        var ix: u64 = 4
        if (index != XR_NONE) {
            ix = index & 7
        }
        xb(x, (x64_scale(x[0].scale) << 6) | (ix << 3) | (base & 7))
    } else {
        xb(x, (md << 6) | rf | (base & 7))
    }
    if (md == 1) {
        xb(x, disp & 255)
    } else if (md == 2) {
        x[0].dat = x[0].len
        xbytes(x, disp, 4)
    }
}

// la taille de l'opération : celle d'un registre, sinon celle donnée à la mémoire (ptr)
fn x64_size(x: ptr<X64>) -> u64 {
    for (var j: u64 = 0; j < x[0].n; j += 1) {
        if (x[0].k[j] == XK_REG) {
            return x[0].sz[j]
        }
    }
    for (var k: u64 = 0; k < x[0].n; k += 1) {
        if (x[0].k[k] == XK_MEM && x[0].sz[k] != 0) {
            return x[0].sz[k]
        }
    }
    return 0
}

fn x64_w(size: u64) -> u64 {
    if (size == 8) {
        return 1
    }
    return 0
}

// une instruction r/m, reg : préfixes, REX, opcode (1 ou 2 octets, 0x0f d'abord si op > 255), ModRM
fn x64_rm(x: ptr<X64>, size: u64, op: u64, reg: u64, j: u64) {
    x64_prefixes(x, size, 0)
    x64_rex(x, x64_w(size), reg, j)
    if (op > 255) {
        xb(x, op >> 8)
    }
    xb(x, op & 255)
    x64_modrm(x, reg, j)
}

// comme x64_rm, avec un préfixe obligatoire (f3 0f bc : tzcnt) et un opcode 0f xx
fn x64_rm_pre(x: ptr<X64>, size: u64, pre: u64, op: u64, reg: u64, j: u64) {
    x64_prefixes(x, size, pre)
    x64_rex(x, x64_w(size), reg, j)
    xb(x, 0x0F)
    xb(x, op)
    x64_modrm(x, reg, j)
}

fn x64_imm(x: ptr<X64>, v: u64, n: u64) {
    x[0].immat = x[0].len
    xbytes(x, v, n)
}

fn x64_immsize(size: u64) -> u64 {
    if (size == 8) {
        return 4
    }
    return size
}

// VEX à 3 octets : map (1 : 0f, 2 : 0f38, 3 : 0f3a), pp (0, 1 : 66, 2 : f3, 3 : f2)
fn x64_vex3(x: ptr<X64>, map: u64, pp: u64, w: u64, vvvv: u64, reg: u64, j: u64) {
    var b1: u64 = map
    if ((reg & 8) == 0) {
        b1 = b1 | 0x80
    }
    var xx: u64 = 0
    var bb: u64 = 0
    if (x[0].k[j] == XK_REG) {
        bb = x[0].r[j] & 8
    } else {
        if (x[0].index != XR_NONE) {
            xx = x[0].index & 8
        }
        if (x[0].base != XR_NONE && (x[0].base & XR_RIP) == 0) {
            bb = x[0].base & 8
        }
    }
    if (xx == 0) {
        b1 = b1 | 0x40
    }
    if (bb == 0) {
        b1 = b1 | 0x20
    }
    xb(x, 0xC4)
    xb(x, b1)
    xb(x, (w << 7) | (((vvvv & 15) ^ 15) << 3) | pp)
}

fn x64_is_acc(x: ptr<X64>, j: u64) -> u64 {
    if (x[0].k[j] == XK_REG && (x[0].r[j] & 15) == 0 && (x[0].r[j] & XR_HIGH) == 0) {
        return 1
    }
    return 0
}

// add, or, adc, sbb, and, sub, xor, cmp : code k (0..7)
fn x64_alu(x: ptr<X64>, k: u64) -> u64 {
    var size: u64 = x64_size(x)
    if (x[0].k[1] == XK_REG) {
        var op: u64 = 8 * k + 1
        if (size == 1) {
            op = 8 * k
        }
        x64_rm(x, size, op, x[0].r[1], 0)
        return 0
    }
    if (x[0].k[1] == XK_MEM) {
        var op2: u64 = 8 * k + 3
        if (size == 1) {
            op2 = 8 * k + 2
        }
        x64_rm(x, size, op2, x[0].r[0], 1)
        return 0
    }
    if (x[0].k[1] != XK_IMM) {
        return 1
    }
    var v: u64 = x[0].imm[1]
    if (size == 1) {
        if (x64_is_acc(x, 0) == 1) {
            x64_prefixes(x, size, 0)
            x64_rex(x, 0, XR_NONE, 0)
            xb(x, 8 * k + 4)
            x64_imm(x, v, 1)
            return 0
        }
        x64_rm(x, size, 0x80, k, 0)
        x64_imm(x, v, 1)
        return 0
    }
    if (x64_fits8(v, size) == 1) {
        x64_rm(x, size, 0x83, k, 0)
        x64_imm(x, v, 1)
        return 0
    }
    if (x64_is_acc(x, 0) == 1) {
        x64_prefixes(x, size, 0)
        x64_rex(x, x64_w(size), XR_NONE, 0)
        xb(x, 8 * k + 5)
        x64_imm(x, v, x64_immsize(size))
        return 0
    }
    x64_rm(x, size, 0x81, k, 0)
    x64_imm(x, v, x64_immsize(size))
    return 0
}

fn x64_mov(x: ptr<X64>) -> u64 {
    var size: u64 = x64_size(x)
    if (x[0].k[1] == XK_REG) {
        if (size == 1) {
            x64_rm(x, size, 0x88, x[0].r[1], 0)
        } else {
            x64_rm(x, size, 0x89, x[0].r[1], 0)
        }
        return 0
    }
    if (x[0].k[1] == XK_MEM) {
        if (size == 1) {
            x64_rm(x, size, 0x8A, x[0].r[0], 1)
        } else {
            x64_rm(x, size, 0x8B, x[0].r[0], 1)
        }
        return 0
    }
    if (x[0].k[1] != XK_IMM) {
        return 1
    }
    var v: u64 = x[0].imm[1]
    if (x[0].k[0] == XK_REG) {
        var r: u64 = x[0].r[0]
        if (size == 8 && x64_fits32(v) == 1) {
            x64_rm(x, size, 0xC7, 0, 0)
            x64_imm(x, v, 4)
            return 0
        }
        x64_prefixes(x, size, 0)
        x64_rex(x, x64_w(size), XR_NONE, 0)
        if (size == 1) {
            xb(x, 0xB0 + (r & 7))
        } else {
            xb(x, 0xB8 + (r & 7))
        }
        x64_imm(x, v, size)
        return 0
    }
    if (size == 1) {
        x64_rm(x, size, 0xC6, 0, 0)
    } else {
        x64_rm(x, size, 0xC7, 0, 0)
    }
    x64_imm(x, v, x64_immsize(size))
    return 0
}

fn x64_test(x: ptr<X64>) -> u64 {
    var size: u64 = x64_size(x)
    if (x[0].k[1] == XK_REG) {
        var op: u64 = 0x85
        if (size == 1) {
            op = 0x84
        }
        x64_rm(x, size, op, x[0].r[1], 0)
        return 0
    }
    if (x[0].k[1] == XK_MEM) {
        var op2: u64 = 0x85
        if (size == 1) {
            op2 = 0x84
        }
        x64_rm(x, size, op2, x[0].r[0], 1)
        return 0
    }
    var v: u64 = x[0].imm[1]
    if (x64_is_acc(x, 0) == 1) {
        x64_prefixes(x, size, 0)
        x64_rex(x, x64_w(size), XR_NONE, 0)
        if (size == 1) {
            xb(x, 0xA8)
        } else {
            xb(x, 0xA9)
        }
        x64_imm(x, v, x64_immsize(size))
        return 0
    }
    if (size == 1) {
        x64_rm(x, size, 0xF6, 0, 0)
    } else {
        x64_rm(x, size, 0xF7, 0, 0)
    }
    x64_imm(x, v, x64_immsize(size))
    return 0
}

// rol ror rcl rcr shl shr sal sar : /k ; par 1 (d1), par cl (d3), par imm8 (c1)
fn x64_shift(x: ptr<X64>, k: u64) -> u64 {
    var size: u64 = x[0].sz[0]
    var b: u64 = 1
    if (size == 1) {
        b = 0
    }
    if (x[0].k[1] == XK_REG) {
        x64_rm(x, size, 0xD2 + b, k, 0)
        return 0
    }
    if (x[0].n == 1 || x[0].imm[1] == 1) {          // shl r : d1 /4, comme shl r, 1
        x64_rm(x, size, 0xD0 + b, k, 0)
        return 0
    }
    x64_rm(x, size, 0xC0 + b, k, 0)
    x64_imm(x, x[0].imm[1], 1)
    return 0
}

// f6/f7 /k : mul, div, idiv, neg, not, (imul à un opérande) ; fe/ff /k : inc, dec
fn x64_unary(x: ptr<X64>, base: u64, k: u64) -> u64 {
    var size: u64 = x64_size(x)
    if (size == 1) {
        x64_rm(x, size, base, k, 0)
    } else {
        x64_rm(x, size, base + 1, k, 0)
    }
    return 0
}

fn x64_imul(x: ptr<X64>) -> u64 {
    var size: u64 = x64_size(x)
    if (x[0].n == 1) {
        return x64_unary(x, 0xF6, 5)
    }
    var src: u64 = 1
    var imm: u64 = 1
    if (x[0].n == 3) {
        imm = 2
    }
    if (x[0].n == 2 && x[0].k[1] != XK_IMM) {
        x64_rm(x, size, 0x0FAF, x[0].r[0], 1)
        return 0
    }
    if (x[0].n == 2) {
        src = 0
    }
    var v: u64 = x[0].imm[imm]
    if (x64_fits8(v, size) == 1) {
        x64_rm(x, size, 0x6B, x[0].r[0], src)
        x64_imm(x, v, 1)
        return 0
    }
    x64_rm(x, size, 0x69, x[0].r[0], src)
    x64_imm(x, v, x64_immsize(size))
    return 0
}

fn x64_xchg(x: ptr<X64>) -> u64 {
    var size: u64 = x64_size(x)
    if (size != 1 && x[0].k[0] == XK_REG && x[0].k[1] == XK_REG) {
        var other: u64 = XR_NONE
        if (x64_is_acc(x, 0) == 1) {
            other = 1
        } else if (x64_is_acc(x, 1) == 1) {
            other = 0
        }
        if (other != XR_NONE) {
            x64_prefixes(x, size, 0)
            x64_rex(x, x64_w(size), XR_NONE, other)
            xb(x, 0x90 + (x[0].r[other] & 7))
            return 0
        }
    }
    var op: u64 = 0x87
    if (size == 1) {
        op = 0x86
    }
    if (x[0].k[0] == XK_MEM) {
        x64_rm(x, size, op, x[0].r[1], 0)
    } else if (x[0].k[1] == XK_MEM) {
        x64_rm(x, size, op, x[0].r[0], 1)
    } else {
        x64_rm(x, size, op, x[0].r[1], 0)
    }
    return 0
}

fn x64_pushpop(x: ptr<X64>, op: u64) -> u64 {
    if (op == 0x50 && x[0].k[0] == XK_IMM) {
        if (x64_fits8(x[0].imm[0], 8) == 1) {   // push imm8 (6a), étendu sur son signe
            xb(x, 0x6A)
            x64_imm(x, x[0].imm[0], 1)
        } else {
            xb(x, 0x68)
            x64_imm(x, x[0].imm[0], 4)
        }
        return 0
    }
    if (x[0].k[0] != XK_REG || x[0].sz[0] != 8) {
        return 1
    }
    var r: u64 = x[0].r[0]
    if ((r & 8) != 0) {
        xb(x, 0x41)
    }
    xb(x, op + (r & 7))
    return 0
}

// shlx (66), sarx (f3), shrx (f2) : reg = dst, vvvv = le compte, r/m = la source
fn x64_bmi2(x: ptr<X64>, pp: u64) -> u64 {
    var size: u64 = x[0].sz[0]
    x64_vex3(x, 2, pp, x64_w(size), x[0].r[2], x[0].r[0], 1)
    xb(x, 0xF7)
    x64_modrm(x, x[0].r[0], 1)
    return 0
}

// --- vecteurs (AVX, AVX2, FMA) ----------------------------------------------------------------
//
// Une ligne de la table : nom, pp (0, 1 : 66, 2 : f3, 3 : f2), carte (1 : 0f, 2 : 0f38, 3 : 0f3a),
// opcode, second opcode (le stockage d'un move, le /chiffre d'un décalage), W, forme :
//   v reg, vvvv, r/m          m reg, r/m             i reg, vvvv, r/m, imm8
//   b reg, vvvv, r/m, is4     I reg, r/m, imm8       x r/m, reg, imm8 (vextract)
//   h vvvv, r/m, imm8 (/n)    M move (charger, ranger) S vmovss, vmovsd
//   c vcvtsi2s* (W : le gpr)  t vcvt*2si (W : le gpr) k vmaskmov
//   d vmovd                   q vmovq                z vzeroupper
// (la table est recopiée dans x64_vfind et x64_vfield : une chaîne littérale reste locale.)
// gas : VEX à 2 octets dès que possible (carte 0f, W0, ni X ni B) ; un move entre registres dont
// la source est haute (8..15) et la destination basse prend la forme « ranger » pour cela.
const XM_VEX = 1000

fn x64_hex(c: u8) -> u64 {
    if (c <= '9') {
        return u64(c) - 48
    }
    return u64(c) - 87
}

// la ligne de la table qui nomme s : son début (XR_NONE : aucune)
fn x64_vfind(s: slice<u8>) -> u64 {
    var t: slice<u8> = "vmovups 0 1 10 11 0 M;vmovupd 1 1 10 11 0 M;vmovaps 0 1 28 29 0 M;vmovapd 1 1 28 29 0 M;vmovdqa 1 1 6f 7f 0 M;vmovdqu 2 1 6f 7f 0 M;vmovss 2 1 10 11 0 S;vmovsd 3 1 10 11 0 S;vaddps 0 1 58 0 0 v;vaddpd 1 1 58 0 0 v;vaddss 2 1 58 0 0 v;vaddsd 3 1 58 0 0 v;vmulps 0 1 59 0 0 v;vmulpd 1 1 59 0 0 v;vmulss 2 1 59 0 0 v;vmulsd 3 1 59 0 0 v;vsubps 0 1 5c 0 0 v;vsubpd 1 1 5c 0 0 v;vsubss 2 1 5c 0 0 v;vsubsd 3 1 5c 0 0 v;vminps 0 1 5d 0 0 v;vminpd 1 1 5d 0 0 v;vminss 2 1 5d 0 0 v;vminsd 3 1 5d 0 0 v;vdivps 0 1 5e 0 0 v;vdivpd 1 1 5e 0 0 v;vdivss 2 1 5e 0 0 v;vdivsd 3 1 5e 0 0 v;vmaxps 0 1 5f 0 0 v;vmaxpd 1 1 5f 0 0 v;vmaxss 2 1 5f 0 0 v;vmaxsd 3 1 5f 0 0 v;vandps 0 1 54 0 0 v;vandpd 1 1 54 0 0 v;vandnps 0 1 55 0 0 v;vandnpd 1 1 55 0 0 v;vorps 0 1 56 0 0 v;vorpd 1 1 56 0 0 v;vxorps 0 1 57 0 0 v;vxorpd 1 1 57 0 0 v;vsqrtps 0 1 51 0 0 m;vcmpps 0 1 c2 0 0 i;vsqrtpd 1 1 51 0 0 m;vcmppd 1 1 c2 0 0 i;vsqrtss 2 1 51 0 0 v;vcmpss 2 1 c2 0 0 i;vsqrtsd 3 1 51 0 0 v;vcmpsd 3 1 c2 0 0 i;vpaddb 1 1 fc 0 0 v;vpaddw 1 1 fd 0 0 v;vpaddd 1 1 fe 0 0 v;vpaddq 1 1 d4 0 0 v;vpsubb 1 1 f8 0 0 v;vpsubw 1 1 f9 0 0 v;vpsubd 1 1 fa 0 0 v;vpsubq 1 1 fb 0 0 v;vpand 1 1 db 0 0 v;vpandn 1 1 df 0 0 v;vpor 1 1 eb 0 0 v;vpxor 1 1 ef 0 0 v;vpcmpeqb 1 1 74 0 0 v;vpcmpeqw 1 1 75 0 0 v;vpcmpeqd 1 1 76 0 0 v;vpcmpgtb 1 1 64 0 0 v;vpcmpgtw 1 1 65 0 0 v;vpcmpgtd 1 1 66 0 0 v;vpminub 1 1 da 0 0 v;vpmaxub 1 1 de 0 0 v;vpsadbw 1 1 f6 0 0 v;vunpckhpd 1 1 15 0 0 v;vunpcklpd 1 1 14 0 0 v;vpmullw 1 1 d5 0 0 v;vunpckhps 0 1 15 0 0 v;vunpcklps 0 1 14 0 0 v;vmovhlps 0 1 12 0 0 v;vmovlhps 0 1 16 0 0 v;vhaddps 3 1 7c 0 0 v;vhaddpd 1 1 7c 0 0 v;vmovshdup 2 1 16 0 0 m;vmovsldup 2 1 12 0 0 m;vpcmpeqq 1 2 29 0 0 v;vpcmpgtq 1 2 37 0 0 v;vpmulld 1 2 40 0 0 v;vpshufb 1 2 0 0 0 v;vpermd 1 2 36 0 0 v;vpermps 1 2 16 0 0 v;vptest 1 2 17 0 0 m;vpshufd 1 1 70 0 0 I;vpermilps 1 3 4 0 0 I;vroundps 1 3 8 0 0 I;vroundpd 1 3 9 0 0 I;vroundss 1 3 a 0 0 i;vroundsd 1 3 b 0 0 i;vshufps 0 1 c6 0 0 i;vshufpd 1 1 c6 0 0 i;vperm2f128 1 3 6 0 0 i;vperm2i128 1 3 46 0 0 i;vinsertf128 1 3 18 0 0 i;vinserti128 1 3 38 0 0 i;vpalignr 1 3 f 0 0 i;vpclmulqdq 1 3 44 0 0 i;vblendps 1 3 c 0 0 i;vblendpd 1 3 d 0 0 i;vblendvps 1 3 4a 0 0 b;vblendvpd 1 3 4b 0 0 b;vpblendvb 1 3 4c 0 0 b;vextractf128 1 3 19 0 0 x;vextracti128 1 3 39 0 0 x;vbroadcastss 1 2 18 0 0 m;vbroadcastsd 1 2 19 0 0 m;vpbroadcastb 1 2 78 0 0 m;vpbroadcastw 1 2 79 0 0 m;vpbroadcastd 1 2 58 0 0 m;vpbroadcastq 1 2 59 0 0 m;vfmadd132ps 1 2 98 0 0 v;vfmadd132pd 1 2 98 0 1 v;vfmadd132ss 1 2 99 0 0 v;vfmadd132sd 1 2 99 0 1 v;vfmsub132ps 1 2 9a 0 0 v;vfmsub132pd 1 2 9a 0 1 v;vfmsub132ss 1 2 9b 0 0 v;vfmsub132sd 1 2 9b 0 1 v;vfnmadd132ps 1 2 9c 0 0 v;vfnmadd132pd 1 2 9c 0 1 v;vfnmadd132ss 1 2 9d 0 0 v;vfnmadd132sd 1 2 9d 0 1 v;vfnmsub132ps 1 2 9e 0 0 v;vfnmsub132pd 1 2 9e 0 1 v;vfnmsub132ss 1 2 9f 0 0 v;vfnmsub132sd 1 2 9f 0 1 v;vfmadd213ps 1 2 a8 0 0 v;vfmadd213pd 1 2 a8 0 1 v;vfmadd213ss 1 2 a9 0 0 v;vfmadd213sd 1 2 a9 0 1 v;vfmsub213ps 1 2 aa 0 0 v;vfmsub213pd 1 2 aa 0 1 v;vfmsub213ss 1 2 ab 0 0 v;vfmsub213sd 1 2 ab 0 1 v;vfnmadd213ps 1 2 ac 0 0 v;vfnmadd213pd 1 2 ac 0 1 v;vfnmadd213ss 1 2 ad 0 0 v;vfnmadd213sd 1 2 ad 0 1 v;vfnmsub213ps 1 2 ae 0 0 v;vfnmsub213pd 1 2 ae 0 1 v;vfnmsub213ss 1 2 af 0 0 v;vfnmsub213sd 1 2 af 0 1 v;vfmadd231ps 1 2 b8 0 0 v;vfmadd231pd 1 2 b8 0 1 v;vfmadd231ss 1 2 b9 0 0 v;vfmadd231sd 1 2 b9 0 1 v;vfmsub231ps 1 2 ba 0 0 v;vfmsub231pd 1 2 ba 0 1 v;vfmsub231ss 1 2 bb 0 0 v;vfmsub231sd 1 2 bb 0 1 v;vfnmadd231ps 1 2 bc 0 0 v;vfnmadd231pd 1 2 bc 0 1 v;vfnmadd231ss 1 2 bd 0 0 v;vfnmadd231sd 1 2 bd 0 1 v;vfnmsub231ps 1 2 be 0 0 v;vfnmsub231pd 1 2 be 0 1 v;vfnmsub231ss 1 2 bf 0 0 v;vfnmsub231sd 1 2 bf 0 1 v;vucomiss 0 1 2e 0 0 m;vucomisd 1 1 2e 0 0 m;vcomiss 0 1 2f 0 0 m;vcomisd 1 1 2f 0 0 m;vcvtsi2ss 2 1 2a 0 0 c;vcvtsi2sd 3 1 2a 0 0 c;vcvttss2si 2 1 2c 0 0 t;vcvttsd2si 3 1 2c 0 0 t;vcvtss2si 2 1 2d 0 0 t;vcvtsd2si 3 1 2d 0 0 t;vcvtsd2ss 3 1 5a 0 0 v;vcvtss2sd 2 1 5a 0 0 v;vcvtdq2ps 0 1 5b 0 0 m;vcvttps2dq 2 1 5b 0 0 m;vcvtps2dq 1 1 5b 0 0 m;vcvtdq2pd 2 1 e6 0 0 m;vcvtps2pd 0 1 5a 0 0 m;vcvtpd2ps 1 1 5a 0 0 m;vpmovmskb 1 1 d7 0 0 m;vmovmskps 0 1 50 0 0 m;vmovmskpd 1 1 50 0 0 m;vmaskmovps 1 2 2c 2e 0 k;vmaskmovpd 1 2 2d 2f 0 k;vpsrlw 1 1 71 2 0 h;vpsrld 1 1 72 2 0 h;vpsrlq 1 1 73 2 0 h;vpsllw 1 1 71 6 0 h;vpslld 1 1 72 6 0 h;vpsllq 1 1 73 6 0 h;vpsraw 1 1 71 4 0 h;vpsrad 1 1 72 4 0 h;vmovd 1 1 6e 7e 0 d;vmovq 1 1 6e 7e 1 q;vzeroupper 0 1 77 0 0 z;"
    var at: u64 = 0
    while (at < t.len) {
        var e: u64 = at
        while (t[e] != ' ') {
            e += 1
        }
        if (x64_word_eq(s, t, at, e - at) == 1) {
            return e + 1
        }
        while (t[e] != ';') {
            e += 1
        }
        at = e + 1
    }
    return XR_NONE
}

// le champ k (0 : pp ... 5 : forme) de la ligne qui commence à at
fn x64_vfield(at: u64, k: u64) -> u64 {
    var t: slice<u8> = "vmovups 0 1 10 11 0 M;vmovupd 1 1 10 11 0 M;vmovaps 0 1 28 29 0 M;vmovapd 1 1 28 29 0 M;vmovdqa 1 1 6f 7f 0 M;vmovdqu 2 1 6f 7f 0 M;vmovss 2 1 10 11 0 S;vmovsd 3 1 10 11 0 S;vaddps 0 1 58 0 0 v;vaddpd 1 1 58 0 0 v;vaddss 2 1 58 0 0 v;vaddsd 3 1 58 0 0 v;vmulps 0 1 59 0 0 v;vmulpd 1 1 59 0 0 v;vmulss 2 1 59 0 0 v;vmulsd 3 1 59 0 0 v;vsubps 0 1 5c 0 0 v;vsubpd 1 1 5c 0 0 v;vsubss 2 1 5c 0 0 v;vsubsd 3 1 5c 0 0 v;vminps 0 1 5d 0 0 v;vminpd 1 1 5d 0 0 v;vminss 2 1 5d 0 0 v;vminsd 3 1 5d 0 0 v;vdivps 0 1 5e 0 0 v;vdivpd 1 1 5e 0 0 v;vdivss 2 1 5e 0 0 v;vdivsd 3 1 5e 0 0 v;vmaxps 0 1 5f 0 0 v;vmaxpd 1 1 5f 0 0 v;vmaxss 2 1 5f 0 0 v;vmaxsd 3 1 5f 0 0 v;vandps 0 1 54 0 0 v;vandpd 1 1 54 0 0 v;vandnps 0 1 55 0 0 v;vandnpd 1 1 55 0 0 v;vorps 0 1 56 0 0 v;vorpd 1 1 56 0 0 v;vxorps 0 1 57 0 0 v;vxorpd 1 1 57 0 0 v;vsqrtps 0 1 51 0 0 m;vcmpps 0 1 c2 0 0 i;vsqrtpd 1 1 51 0 0 m;vcmppd 1 1 c2 0 0 i;vsqrtss 2 1 51 0 0 v;vcmpss 2 1 c2 0 0 i;vsqrtsd 3 1 51 0 0 v;vcmpsd 3 1 c2 0 0 i;vpaddb 1 1 fc 0 0 v;vpaddw 1 1 fd 0 0 v;vpaddd 1 1 fe 0 0 v;vpaddq 1 1 d4 0 0 v;vpsubb 1 1 f8 0 0 v;vpsubw 1 1 f9 0 0 v;vpsubd 1 1 fa 0 0 v;vpsubq 1 1 fb 0 0 v;vpand 1 1 db 0 0 v;vpandn 1 1 df 0 0 v;vpor 1 1 eb 0 0 v;vpxor 1 1 ef 0 0 v;vpcmpeqb 1 1 74 0 0 v;vpcmpeqw 1 1 75 0 0 v;vpcmpeqd 1 1 76 0 0 v;vpcmpgtb 1 1 64 0 0 v;vpcmpgtw 1 1 65 0 0 v;vpcmpgtd 1 1 66 0 0 v;vpminub 1 1 da 0 0 v;vpmaxub 1 1 de 0 0 v;vpsadbw 1 1 f6 0 0 v;vunpckhpd 1 1 15 0 0 v;vunpcklpd 1 1 14 0 0 v;vpmullw 1 1 d5 0 0 v;vunpckhps 0 1 15 0 0 v;vunpcklps 0 1 14 0 0 v;vmovhlps 0 1 12 0 0 v;vmovlhps 0 1 16 0 0 v;vhaddps 3 1 7c 0 0 v;vhaddpd 1 1 7c 0 0 v;vmovshdup 2 1 16 0 0 m;vmovsldup 2 1 12 0 0 m;vpcmpeqq 1 2 29 0 0 v;vpcmpgtq 1 2 37 0 0 v;vpmulld 1 2 40 0 0 v;vpshufb 1 2 0 0 0 v;vpermd 1 2 36 0 0 v;vpermps 1 2 16 0 0 v;vptest 1 2 17 0 0 m;vpshufd 1 1 70 0 0 I;vpermilps 1 3 4 0 0 I;vroundps 1 3 8 0 0 I;vroundpd 1 3 9 0 0 I;vroundss 1 3 a 0 0 i;vroundsd 1 3 b 0 0 i;vshufps 0 1 c6 0 0 i;vshufpd 1 1 c6 0 0 i;vperm2f128 1 3 6 0 0 i;vperm2i128 1 3 46 0 0 i;vinsertf128 1 3 18 0 0 i;vinserti128 1 3 38 0 0 i;vpalignr 1 3 f 0 0 i;vpclmulqdq 1 3 44 0 0 i;vblendps 1 3 c 0 0 i;vblendpd 1 3 d 0 0 i;vblendvps 1 3 4a 0 0 b;vblendvpd 1 3 4b 0 0 b;vpblendvb 1 3 4c 0 0 b;vextractf128 1 3 19 0 0 x;vextracti128 1 3 39 0 0 x;vbroadcastss 1 2 18 0 0 m;vbroadcastsd 1 2 19 0 0 m;vpbroadcastb 1 2 78 0 0 m;vpbroadcastw 1 2 79 0 0 m;vpbroadcastd 1 2 58 0 0 m;vpbroadcastq 1 2 59 0 0 m;vfmadd132ps 1 2 98 0 0 v;vfmadd132pd 1 2 98 0 1 v;vfmadd132ss 1 2 99 0 0 v;vfmadd132sd 1 2 99 0 1 v;vfmsub132ps 1 2 9a 0 0 v;vfmsub132pd 1 2 9a 0 1 v;vfmsub132ss 1 2 9b 0 0 v;vfmsub132sd 1 2 9b 0 1 v;vfnmadd132ps 1 2 9c 0 0 v;vfnmadd132pd 1 2 9c 0 1 v;vfnmadd132ss 1 2 9d 0 0 v;vfnmadd132sd 1 2 9d 0 1 v;vfnmsub132ps 1 2 9e 0 0 v;vfnmsub132pd 1 2 9e 0 1 v;vfnmsub132ss 1 2 9f 0 0 v;vfnmsub132sd 1 2 9f 0 1 v;vfmadd213ps 1 2 a8 0 0 v;vfmadd213pd 1 2 a8 0 1 v;vfmadd213ss 1 2 a9 0 0 v;vfmadd213sd 1 2 a9 0 1 v;vfmsub213ps 1 2 aa 0 0 v;vfmsub213pd 1 2 aa 0 1 v;vfmsub213ss 1 2 ab 0 0 v;vfmsub213sd 1 2 ab 0 1 v;vfnmadd213ps 1 2 ac 0 0 v;vfnmadd213pd 1 2 ac 0 1 v;vfnmadd213ss 1 2 ad 0 0 v;vfnmadd213sd 1 2 ad 0 1 v;vfnmsub213ps 1 2 ae 0 0 v;vfnmsub213pd 1 2 ae 0 1 v;vfnmsub213ss 1 2 af 0 0 v;vfnmsub213sd 1 2 af 0 1 v;vfmadd231ps 1 2 b8 0 0 v;vfmadd231pd 1 2 b8 0 1 v;vfmadd231ss 1 2 b9 0 0 v;vfmadd231sd 1 2 b9 0 1 v;vfmsub231ps 1 2 ba 0 0 v;vfmsub231pd 1 2 ba 0 1 v;vfmsub231ss 1 2 bb 0 0 v;vfmsub231sd 1 2 bb 0 1 v;vfnmadd231ps 1 2 bc 0 0 v;vfnmadd231pd 1 2 bc 0 1 v;vfnmadd231ss 1 2 bd 0 0 v;vfnmadd231sd 1 2 bd 0 1 v;vfnmsub231ps 1 2 be 0 0 v;vfnmsub231pd 1 2 be 0 1 v;vfnmsub231ss 1 2 bf 0 0 v;vfnmsub231sd 1 2 bf 0 1 v;vucomiss 0 1 2e 0 0 m;vucomisd 1 1 2e 0 0 m;vcomiss 0 1 2f 0 0 m;vcomisd 1 1 2f 0 0 m;vcvtsi2ss 2 1 2a 0 0 c;vcvtsi2sd 3 1 2a 0 0 c;vcvttss2si 2 1 2c 0 0 t;vcvttsd2si 3 1 2c 0 0 t;vcvtss2si 2 1 2d 0 0 t;vcvtsd2si 3 1 2d 0 0 t;vcvtsd2ss 3 1 5a 0 0 v;vcvtss2sd 2 1 5a 0 0 v;vcvtdq2ps 0 1 5b 0 0 m;vcvttps2dq 2 1 5b 0 0 m;vcvtps2dq 1 1 5b 0 0 m;vcvtdq2pd 2 1 e6 0 0 m;vcvtps2pd 0 1 5a 0 0 m;vcvtpd2ps 1 1 5a 0 0 m;vpmovmskb 1 1 d7 0 0 m;vmovmskps 0 1 50 0 0 m;vmovmskpd 1 1 50 0 0 m;vmaskmovps 1 2 2c 2e 0 k;vmaskmovpd 1 2 2d 2f 0 k;vpsrlw 1 1 71 2 0 h;vpsrld 1 1 72 2 0 h;vpsrlq 1 1 73 2 0 h;vpsllw 1 1 71 6 0 h;vpslld 1 1 72 6 0 h;vpsllq 1 1 73 6 0 h;vpsraw 1 1 71 4 0 h;vpsrad 1 1 72 4 0 h;vmovd 1 1 6e 7e 0 d;vmovq 1 1 6e 7e 1 q;vzeroupper 0 1 77 0 0 z;"
    var p: u64 = at
    for (var j: u64 = 0; j < k; j += 1) {
        while (t[p] != ' ') {
            p += 1
        }
        p += 1
    }
    if (k == 5) {
        return u64(t[p])
    }
    var v: u64 = 0
    while (t[p] != ' ' && t[p] != ';') {
        v = v * 16 + x64_hex(t[p])
        p += 1
    }
    return v
}

// le préfixe VEX : 2 octets (c5) si la carte est 0f, W0, et ni index ni base hauts ; sinon 3 (c4)
fn x64_vex(x: ptr<X64>, map: u64, pp: u64, w: u64, l: u64, vvvv: u64, reg: u64, j: u64) {
    var xx: u64 = 0
    var bb: u64 = 0
    if (j != XR_NONE) {
        if (x[0].k[j] == XK_REG) {
            bb = x[0].r[j] & 8
        } else {
            if (x[0].index != XR_NONE) {
                xx = x[0].index & 8
            }
            if (x[0].base != XR_NONE && (x[0].base & XR_RIP) == 0) {
                bb = x[0].base & 8
            }
        }
    }
    var rbar: u64 = 0x80
    if ((reg & 8) != 0) {
        rbar = 0
    }
    var last: u64 = (((vvvv & 15) ^ 15) << 3) | (l << 2) | pp
    if (map == 1 && w == 0 && xx == 0 && bb == 0) {
        xb(x, 0xC5)
        xb(x, rbar | last)
        return
    }
    var b1: u64 = rbar | map
    if (xx == 0) {
        b1 = b1 | 0x40
    }
    if (bb == 0) {
        b1 = b1 | 0x20
    }
    xb(x, 0xC4)
    xb(x, b1)
    xb(x, (w << 7) | last)
}

// une instruction VEX complète : préfixe, opcode, ModRM (reg, r/m j)
// wl : bit 0 = VEX.W, bit 1 = VEX.L (8 paramètres au plus, règle de bootstrap)
fn x64_vop(x: ptr<X64>, map: u64, pp: u64, wl: u64, vvvv: u64, reg: u64, j: u64, op: u64) {
    x64_vex(x, map, pp, wl & 1, wl >> 1, vvvv, reg, j)
    xb(x, op)
    x64_modrm(x, reg, j)
}

fn x64_is_y(x: ptr<X64>) -> u64 {
    for (var j: u64 = 0; j < x[0].n; j += 1) {
        if (x[0].k[j] == XK_REG && (x[0].r[j] & XR_VEC) != 0 && x[0].sz[j] == 32) {
            return 1
        }
        if (x[0].k[j] == XK_MEM && x[0].sz[j] == 32) {
            return 1
        }
    }
    return 0
}

fn x64_hi(x: ptr<X64>, j: u64) -> u64 {
    if (x[0].k[j] == XK_REG && (x[0].r[j] & 8) != 0) {
        return 1
    }
    return 0
}

fn x64_venc(x: ptr<X64>) -> u64 {
    var at: u64 = x[0].mn - XM_VEX
    var pp: u64 = x64_vfield(at, 0)
    var map: u64 = x64_vfield(at, 1)
    var op: u64 = x64_vfield(at, 2)
    var op2: u64 = x64_vfield(at, 3)
    var w: u64 = x64_vfield(at, 4)
    var form: u64 = x64_vfield(at, 5)
    var l: u64 = x64_is_y(x)
    var r0: u64 = x[0].r[0]
    var r1: u64 = x[0].r[1]
    if (op == 0x5A && pp == 1 && (x[0].sz[0] == 32 || (x[0].k[1] == XK_MEM && x[0].sz[1] == 0))) {
        return 1                               // vcvtpd2ps : la largeur vient de la source (ymm ← zmm : EVEX)
    }
    if (form == 'v') {
        x64_vop(x, map, pp, w | (l << 1), r1, r0, 2, op)
    } else if (form == 'm' || form == 'u') {
        x64_vop(x, map, pp, w | (l << 1), 0, r0, 1, op)
    } else if (form == 'i') {
        x64_vop(x, map, pp, w | (l << 1), r1, r0, 2, op)
        x64_imm(x, x[0].imm[3], 1)
    } else if (form == 'b') {
        x64_vop(x, map, pp, w | (l << 1), r1, r0, 2, op)
        x64_imm(x, (x[0].r[3] & 15) << 4, 1)
    } else if (form == 'I') {
        x64_vop(x, map, pp, w | (l << 1), 0, r0, 1, op)
        x64_imm(x, x[0].imm[2], 1)
    } else if (form == 'x') {
        x64_vop(x, map, pp, w | 2, 0, r1, 0, op)
        x64_imm(x, x[0].imm[2], 1)
    } else if (form == 'h') {
        x64_vop(x, map, pp, w | (l << 1), r0, op2, 1, op)
        x64_imm(x, x[0].imm[2], 1)
    } else if (form == 'M') {
        if (x[0].k[0] == XK_MEM) {
            x64_vop(x, map, pp, w | (l << 1), 0, r1, 0, op2)
        } else if (x[0].k[1] == XK_REG && x64_hi(x, 1) == 1 && x64_hi(x, 0) == 0) {
            x64_vop(x, map, pp, w | (l << 1), 0, r1, 0, op2)
        } else {
            x64_vop(x, map, pp, w | (l << 1), 0, r0, 1, op)
        }
    } else if (form == 'S') {
        if (x[0].k[0] == XK_MEM) {
            x64_vop(x, map, pp, w, 0, r1, 0, op2)
        } else if (x[0].k[1] == XK_MEM) {
            x64_vop(x, map, pp, w, 0, r0, 1, op)
        } else if (x64_hi(x, 2) == 1 && x64_hi(x, 0) == 0) {
            x64_vop(x, map, pp, w, r1, x[0].r[2], 0, op2)
        } else {
            x64_vop(x, map, pp, w, r1, r0, 2, op)
        }
    } else if (form == 'c') {
        x64_vop(x, map, pp, x64_w(x[0].sz[2]), r1, r0, 2, op)
    } else if (form == 't') {
        x64_vop(x, map, pp, x64_w(x[0].sz[0]), 0, r0, 1, op)
    } else if (form == 'k') {
        if (x[0].k[0] == XK_MEM) {
            x64_vop(x, map, pp, w | (l << 1), r1, x[0].r[2], 0, op2)
        } else {
            x64_vop(x, map, pp, w | (l << 1), r1, r0, 2, op)
        }
    } else if (form == 'd' || form == 'q') {
        var vec0: u64 = 0
        if (x[0].k[0] == XK_REG && (r0 & XR_VEC) != 0) {
            vec0 = 1
        }
        var vec1: u64 = 0
        if (x[0].k[1] == XK_REG && (r1 & XR_VEC) != 0) {
            vec1 = 1
        }
        if (form == 'q' && vec0 == 1 && vec1 == 1) {
            if (x64_hi(x, 1) == 1 && x64_hi(x, 0) == 0) {
                x64_vop(x, 1, 1, 0, 0, r1, 0, 0xD6)
            } else {
                x64_vop(x, 1, 2, 0, 0, r0, 1, 0x7E)
            }
        } else if (form == 'q' && vec0 == 1 && x[0].k[1] == XK_MEM) {
            x64_vop(x, 1, 2, 0, 0, r0, 1, 0x7E)
        } else if (form == 'q' && x[0].k[0] == XK_MEM) {
            x64_vop(x, 1, 1, 0, 0, r1, 0, 0xD6)
        } else if (vec0 == 1) {
            x64_vop(x, 1, 1, w, 0, r0, 1, op)
        } else if (vec1 == 1) {
            x64_vop(x, 1, 1, w, 0, r1, 0, op2)
        } else {
            return 1
        }
    } else if (form == 'z') {
        xb(x, 0xC5)
        xb(x, 0xF8)
        xb(x, 0x77)
    } else {
        return 1
    }
    return 0
}

// encode x (x64_clear puis les opérandes) : 0, ou 1 si la forme n'est pas connue
fn x64_encode(x: ptr<X64>) -> u64 {
    var mn: u64 = x[0].mn
    x[0].len = 0
    x[0].dat = XR_NONE
    x[0].immat = 16
    var err: u64 = 0
    var size: u64 = x64_size(x)
    // nombres d'opérandes admis, un masque hexadécimal par mnémonique (bit n : n opérandes) ; gas
    // accepte d'autres formes (adc à trois opérandes d'APX, idiv eax, m) qu'on refuse plutôt que mal coder
    var arity: slice<u8> = "4444444444444422666666e22222222211111114444444428888211114811444888222"
    var allowed: u64 = 0
    if (mn <= XM_LAST) {
        allowed = x64_hex(arity[mn])
    } else if (mn == XM_SETCC) {
        allowed = 2
    } else if (mn == XM_CMOVCC) {
        allowed = 4
    }
    if (allowed != 0 && ((allowed >> x[0].n) & 1) == 0) {
        return 1
    }
    if (mn <= XM_CMP) {
        err = x64_alu(x, mn)
    } else if (mn >= XM_VEX && mn != XM_BAD) {
        err = x64_venc(x)
    } else if (mn == XM_MOV) {
        err = x64_mov(x)
    } else if (mn == XM_LEA) {
        x64_rm(x, size, 0x8D, x[0].r[0], 1)
    } else if (mn == XM_TEST) {
        err = x64_test(x)
    } else if (mn == XM_MOVZX || mn == XM_MOVSX) {
        var src: u64 = x[0].sz[1]
        if (src != 1 && src != 2) {
            return 1                           // movsx r64, r32 : c'est movsxd
        }
        var op: u64 = 0x0FB6
        if (mn == XM_MOVSX) {
            op = 0x0FBE
        }
        if (src == 2) {
            op += 1
        }
        x64_rm(x, x[0].sz[0], op, x[0].r[0], 1)
    } else if (mn == XM_MOVSXD) {
        if (x[0].sz[0] != 8) {
            return 1
        }
        x64_rm(x, 8, 0x63, x[0].r[0], 1)
    } else if (mn == XM_PUSH) {
        err = x64_pushpop(x, 0x50)
    } else if (mn == XM_POP) {
        err = x64_pushpop(x, 0x58)
    } else if (mn >= XM_ROL && mn <= XM_SAR) {
        var k: u64 = mn - XM_ROL
        if (mn >= XM_SHL) {
            k = mn - XM_SHL + 4
        }
        if (mn == XM_SAR) {
            k = 7
        } else if (mn == XM_SAL) {
            k = 4                              // sal : le même code que shl (/4), comme gas
        }
        err = x64_shift(x, k)
    } else if (mn == XM_IMUL) {
        err = x64_imul(x)
    } else if (mn == XM_MUL) {
        err = x64_unary(x, 0xF6, 4)
    } else if (mn == XM_DIV) {
        err = x64_unary(x, 0xF6, 6)
    } else if (mn == XM_IDIV) {
        err = x64_unary(x, 0xF6, 7)
    } else if (mn == XM_NEG) {
        err = x64_unary(x, 0xF6, 3)
    } else if (mn == XM_NOT) {
        err = x64_unary(x, 0xF6, 2)
    } else if (mn == XM_INC) {
        err = x64_unary(x, 0xFE, 0)
    } else if (mn == XM_DEC) {
        err = x64_unary(x, 0xFE, 1)
    } else if (mn == XM_JMP || mn == XM_CALL) {
        if (x[0].k[0] == XK_IMM || x[0].k[0] == XK_NONE || (x[0].sz[0] != 0 && x[0].sz[0] != 8)) {
            return 1                           // jmp dword ptr [m] : un saut lointain pour gas
        }
        var dig: u64 = 4
        if (mn == XM_CALL) {
            dig = 2
        }
        x64_rm(x, 4, 0xFF, dig, 0)
    } else if (mn == XM_RET) {
        xb(x, 0xC3)
    } else if (mn == XM_SYSCALL) {
        xb(x, 0x0F)
        xb(x, 0x05)
    } else if (mn == XM_UD2) {
        xb(x, 0x0F)
        xb(x, 0x0B)
    } else if (mn == XM_PAUSE) {
        xb(x, 0xF3)
        xb(x, 0x90)
    } else if (mn == XM_RDTSC) {
        xb(x, 0x0F)
        xb(x, 0x31)
    } else if (mn == XM_RDTSCP) {
        xb(x, 0x0F)
        xb(x, 0x01)
        xb(x, 0xF9)
    } else if (mn == XM_MFENCE || mn == XM_LFENCE || mn == XM_SFENCE) {
        xb(x, 0x0F)
        xb(x, 0xAE)
        if (mn == XM_MFENCE) {
            xb(x, 0xF0)
        } else if (mn == XM_LFENCE) {
            xb(x, 0xE8)
        } else {
            xb(x, 0xF8)
        }
    } else if (mn == XM_CMPXCHG || mn == XM_XADD) {
        var op2: u64 = 0x0FB1
        if (mn == XM_XADD) {
            op2 = 0x0FC1
        }
        if (size == 1) {
            op2 -= 1
        }
        x64_rm(x, size, op2, x[0].r[1], 0)
    } else if (mn == XM_XCHG) {
        err = x64_xchg(x)
    } else if (mn == XM_TZCNT) {
        x64_rm_pre(x, size, 0xF3, 0xBC, x[0].r[0], 1)
    } else if (mn == XM_LZCNT) {
        x64_rm_pre(x, size, 0xF3, 0xBD, x[0].r[0], 1)
    } else if (mn == XM_POPCNT) {
        x64_rm_pre(x, size, 0xF3, 0xB8, x[0].r[0], 1)
    } else if (mn == XM_BSF) {
        x64_rm(x, size, 0x0FBC, x[0].r[0], 1)
    } else if (mn == XM_BSR) {
        x64_rm(x, size, 0x0FBD, x[0].r[0], 1)
    } else if (mn == XM_BSWAP) {
        x64_rex(x, x64_w(size), XR_NONE, 0)
        xb(x, 0x0F)
        xb(x, 0xC8 + (x[0].r[0] & 7))
    } else if (mn == XM_SHLX) {
        err = x64_bmi2(x, 1)
    } else if (mn == XM_SARX) {
        err = x64_bmi2(x, 2)
    } else if (mn == XM_SHRX) {
        err = x64_bmi2(x, 3)
    } else if (mn == XM_RORX) {
        x64_vex3(x, 3, 3, x64_w(x[0].sz[0]), 0, x[0].r[0], 1)
        xb(x, 0xF0)
        x64_modrm(x, x[0].r[0], 1)
        x64_imm(x, x[0].imm[2], 1)
    } else if (mn == XM_PREFETCHT0) {
        x64_rm(x, 4, 0x0F18, 1, 0)
    } else if (mn == XM_NOP) {
        xb(x, 0x90)
    } else if (mn == XM_INT3) {
        xb(x, 0xCC)
    } else if (mn == XM_CQO) {
        xb(x, 0x48)
        xb(x, 0x99)
    } else if (mn == XM_CDQ) {
        xb(x, 0x99)
    } else if (mn == XM_BT) {
        if (x[0].k[1] == XK_IMM) {
            x64_rm(x, size, 0x0FBA, 4, 0)
            x64_imm(x, x[0].imm[1], 1)
        } else {
            x64_rm(x, size, 0x0FA3, x[0].r[1], 0)
        }
    } else if (mn == XM_ANDN) {
        x64_vex3(x, 2, 0, x64_w(x[0].sz[0]), x[0].r[1], x[0].r[0], 2)
        xb(x, 0xF2)
        x64_modrm(x, x[0].r[0], 2)
    } else if (mn == XM_BLSI || mn == XM_BLSMSK || mn == XM_BLSR) {
        var digit: u64 = 64 - mn                // blsi /3, blsmsk /2, blsr /1
        x64_vex3(x, 2, 0, x64_w(x[0].sz[0]), x[0].r[0], digit, 1)
        xb(x, 0xF3)
        x64_modrm(x, digit, 1)
    } else if (mn == XM_BZHI) {
        x64_vex3(x, 2, 0, x64_w(x[0].sz[0]), x[0].r[2], x[0].r[0], 1)
        xb(x, 0xF5)
        x64_modrm(x, x[0].r[0], 1)
    } else if (mn == XM_PDEP || mn == XM_PEXT) {
        var pp: u64 = 3                         // pdep f2, pext f3
        if (mn == XM_PEXT) {
            pp = 2
        }
        x64_vex3(x, 2, pp, x64_w(x[0].sz[0]), x[0].r[1], x[0].r[0], 2)
        xb(x, 0xF5)
        x64_modrm(x, x[0].r[0], 2)
    } else if (mn == XM_PREFETCHNTA) {
        x64_rm(x, 4, 0x0F18, 0, 0)
    } else if (mn == XM_PREFETCHT1 || mn == XM_PREFETCHT2) {
        x64_rm(x, 4, 0x0F18, mn - XM_PREFETCHT1 + 2, 0)
    } else if (mn == XM_SETCC) {
        x64_rm(x, 1, 0x0F90 + x[0].cc, 0, 0)
    } else if (mn == XM_CMOVCC) {
        x64_rm(x, size, 0x0F40 + x[0].cc, x[0].r[0], 1)
    } else {
        err = 1
    }
    if (x[0].immat == 16) {
        x[0].immat = x[0].len
    }
    return err
}
