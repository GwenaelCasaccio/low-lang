// ctjit : le code des fonctions @comptime, écrit pour la machine qui compile (#258).
//
// parser.cl parcourt l'arbre (jc_* : ce que son interpréteur sait faire) et appelle ces
// primitives : un texte d'assembleur pour l'hôte (x86-64 ou aarch64, celle où tourne le
// compilateur, pas la cible), assemblé en mémoire (elf.cl, elfas_assemble), placé dans une zone
// std.jit, scellée, puis appelée. Une machine à accumulateur : la valeur courante dans rax / x0,
// les opérandes gauches sur la pile, chaque variable dans une case du cadre.
//
// Les gardes : le budget de pas (l'interpréteur compte un pas par instruction et par expression ;
// ici, le même compte, retiré d'un registre par tronçon sans branchement), une division par
// zéro, une fin de fonction sans return, un break hors d'une boucle, la pile (2 Mio au plus).
// Une garde qui part rend la main tout de suite (la pile remise comme à l'entrée) et JT_ST[1] = 1 :
// l'appelant rejoue alors le calcul dans l'interpréteur, qui donne l'erreur exacte.
//
// Les conventions, propres à ce code : r15 / x28 le budget, r14 / x27 l'état (JT_ST), rbp / x29
// le cadre ; les arguments empilés de gauche à droite (8 octets chacun sur x86-64, 16 sur
// aarch64), retirés par l'appelant ; le résultat dans rax / x0.
import std.jit
import elf

const JT_NTXT = 1048576                  // le texte ; au-delà, refusé (les sauts b.cond d'aarch64 : ±1 Mio)
const JT_STACK = 2097152                 // la pile que le code peut prendre

global JT_TXT: [u8; JT_NTXT]
global JT_N: u64 = 0
global JT_FULL: u64 = 0                  // 1 : le texte a débordé, le code ne sera pas fait
global JT_A64: u64 = 0                   // l'émetteur : 0 x86-64, 1 aarch64
global JT_LABEL: u64 = 0
global JT_PEND: u64 = 0                  // des pas comptés, pas encore retirés du budget
global JT_CUR: u64 = 0                   // la fonction en cours d'écriture (jt_function)
global JT_ST: [u64; 8]                   // budget, erreur, sp de l'entrée, limite de pile, fonction, appels
global JT_CODE: u64 = 0                  // la zone placée, sa taille
global JT_SIZE: u64 = 0
global JT_TEXT: u64 = 0                  // la section .text du dernier assemblage

// les opérations de jt_op : a (empilé) op b (la valeur courante)
const JT_ADD = 1
const JT_SUB = 2
const JT_MUL = 3
const JT_AND = 4
const JT_OR = 5
const JT_XOR = 6
const JT_DIV = 7
const JT_MOD = 8
const JT_SHL = 9
const JT_SHR = 10
const JT_EQ = 11
const JT_NE = 12
const JT_LT = 13
const JT_LE = 14
const JT_GT = 15
const JT_GE = 16
const JT_MIN = 17
const JT_MAX = 18
const JT_SAR = 19                        // >> d'un iN : arithmétique

// les types de jt_wrap : la valeur ramenée à ses bits, le signe étendu pour un iN
const JT_U64 = 0
const JT_U32 = 1
const JT_U16 = 2
const JT_U8 = 3
const JT_BOOL = 4
const JT_I32 = 5
const JT_I16 = 6
const JT_I8 = 7

fn jt_byte(b: u8) {
    if (JT_N + 1 >= JT_NTXT) {
        JT_FULL = 1
        return
    }
    JT_TXT[JT_N] = b
    JT_N += 1
}

fn jt_s(s: slice<u8>) {
    for (var k: u64 = 0; k < s.len; k += 1) {
        jt_byte(s[k])
    }
}

fn jt_dec(v: u64) {
    var d: [u8; 24]
    var n: u64 = 0
    var x: u64 = v
    while (x >= 10) {
        d[n] = u8('0' + x % 10)
        n += 1
        x = x / 10
    }
    jt_byte(u8('0' + x))
    while (n > 0) {
        n -= 1
        jt_byte(d[n])
    }
}

fn jt_hex(v: u64) {
    jt_s("0x")
    var started: u64 = 0
    for (var k: u64 = 16; k > 0; k -= 1) {
        var h: u64 = (v >> (4 * (k - 1))) & 15
        if (h != 0 || started == 1 || k == 1) {
            started = 1
            if (h < 10) {
                jt_byte(u8('0' + h))
            } else {
                jt_byte(u8('a' + h - 10))
            }
        }
    }
}

// une ligne : l'instruction s, sa fin
fn jt_line(s: slice<u8>) {
    jt_s("    ")
    jt_s(s)
    jt_byte('\n')
}

/// jt_begin(a64) : un texte vide pour l'émetteur a64 (0 x86-64, 1 aarch64), l'entrée et la sortie
/// des gardes écrites
fn jt_begin(a64: u64) {
    JT_N = 0
    JT_FULL = 0
    JT_A64 = a64
    JT_LABEL = 0
    JT_PEND = 0
    if (a64 == 0) {
        jt_s("    .intel_syntax noprefix\n    .text\n")
        jt_s("jt_entry:\n")
        jt_line("push rbp")
        jt_line("push r14")
        jt_line("push r15")
        jt_line("mov r14, rdi")
        jt_line("mov r15, qword ptr [r14]")
        jt_line("mov qword ptr [r14+16], rsp")
        jt_line("mov rax, rsp")
        jt_line("sub rax, 2097152")
        jt_line("mov qword ptr [r14+24], rax")
        jt_line("push rsi")
        jt_line("call qword ptr [r14+32]")
        jt_line("add rsp, 8")
        jt_line("mov qword ptr [r14], r15")
        jt_line("mov qword ptr [r14+8], 0")
        jt_line("pop r15")
        jt_line("pop r14")
        jt_line("pop rbp")
        jt_line("ret")
        jt_s(".Ljt_fail:\n")
        jt_line("mov rsp, qword ptr [r14+16]")
        jt_line("mov qword ptr [r14+8], 1")
        jt_line("pop r15")
        jt_line("pop r14")
        jt_line("pop rbp")
        jt_line("ret")
        return
    }
    jt_s("    .text\n")
    jt_s("jt_entry:\n")
    jt_line("stp x29, x30, [sp, #-16]!")
    jt_line("stp x27, x28, [sp, #-16]!")
    jt_line("mov x27, x0")
    jt_line("ldr x28, [x27]")
    jt_line("mov x9, sp")
    jt_line("str x9, [x27, #16]")
    jt_line("sub x9, x9, #512, lsl #12")
    jt_line("str x9, [x27, #24]")
    jt_line("str x1, [sp, #-16]!")
    jt_line("ldr x9, [x27, #32]")
    jt_line("blr x9")
    jt_line("add sp, sp, #16")
    jt_line("str x28, [x27]")
    jt_line("str xzr, [x27, #8]")
    jt_line("ldp x27, x28, [sp], #16")
    jt_line("ldp x29, x30, [sp], #16")
    jt_line("ret")
    jt_s(".Ljt_fail:\n")
    jt_line("ldr x9, [x27, #16]")
    jt_line("mov sp, x9")
    jt_line("mov x9, #1")
    jt_line("str x9, [x27, #8]")
    jt_line("ldp x27, x28, [sp], #16")
    jt_line("ldp x29, x30, [sp], #16")
    jt_line("ret")
}

/// jt_tick(n) : n pas de plus, retirés du budget au prochain branchement
fn jt_tick(n: u64) {
    JT_PEND += n
}

/// jt_flush() : les pas en attente retirés du budget, la garde s'il ne suffit pas
fn jt_flush() {
    while (JT_PEND > 0) {
        var n: u64 = JT_PEND
        if (n > 4095) {
            n = 4095
        }
        JT_PEND -= n
        if (JT_A64 == 0) {
            jt_s("    sub r15, ")
            jt_dec(n)
            jt_s("\n    jb .Ljt_fail\n")
        } else {
            jt_s("    subs x28, x28, #")
            jt_dec(n)
            jt_s("\n    b.lo .Ljt_fail\n")
        }
    }
}

/// jt_label_new() : un nouveau label, à poser par jt_label
fn jt_label_new() -> u64 {
    JT_LABEL += 1
    return JT_LABEL
}

fn jt_ref(l: u64) {
    jt_s(".Ljt")
    jt_dec(l)
}

fn jt_label(l: u64) {
    jt_flush()
    jt_ref(l)
    jt_s(":\n")
}

fn jt_jump(l: u64) {
    jt_flush()
    if (JT_A64 == 0) {
        jt_s("    jmp ")
    } else {
        jt_s("    b ")
    }
    jt_ref(l)
    jt_byte('\n')
}

/// jt_jump_if(l, nz) : vers l si la valeur courante est nulle (nz = 0) ou non nulle (nz = 1)
fn jt_jump_if(l: u64, nz: u64) {
    jt_flush()
    if (JT_A64 == 0) {
        jt_line("test rax, rax")
        if (nz == 1) {
            jt_s("    jnz ")
        } else {
            jt_s("    jz ")
        }
    } else if (nz == 1) {
        jt_s("    cbnz x0, ")
    } else {
        jt_s("    cbz x0, ")
    }
    jt_ref(l)
    jt_byte('\n')
}

/// jt_fail() : la garde, sans condition (une fin sans return, un break hors d'une boucle)
fn jt_fail() {
    jt_flush()
    if (JT_A64 == 0) {
        jt_line("jmp .Ljt_fail")
    } else {
        jt_line("b .Ljt_fail")
    }
}

/// jt_imm(v) : la valeur courante = v
fn jt_imm(v: u64) {
    if (JT_A64 == 0) {
        if (v == 0) {
            jt_line("xor eax, eax")
            return
        }
        jt_s("    mov rax, ")
        jt_hex(v)
        jt_byte('\n')
        return
    }
    jt_s("    movz x0, #")
    jt_hex(v & 0xFFFF)
    jt_byte('\n')
    for (var k: u64 = 1; k < 4; k += 1) {
        var h: u64 = (v >> (16 * k)) & 0xFFFF
        if (h != 0) {
            jt_s("    movk x0, #")
            jt_hex(h)
            jt_s(", lsl #")
            jt_dec(16 * k)
            jt_byte('\n')
        }
    }
}

/// jt_push() : la valeur courante empilée
fn jt_push() {
    if (JT_A64 == 0) {
        jt_line("push rax")
    } else {
        jt_line("str x0, [sp, #-16]!")
    }
}

// l'adresse de la case k sur aarch64 : x29 - 8 (k + 1) ; 0 si elle tient dans ldur, 1 dans x9
fn jt_a_slot(k: u64) -> u64 {
    var off: u64 = 8 * (k + 1)
    if (off <= 256) {
        return 0
    }
    jt_s("    sub x9, x29, #")
    jt_dec(off)
    jt_byte('\n')
    return 1
}

/// jt_load(k) : la valeur courante = la variable k
fn jt_load(k: u64) {
    if (JT_A64 == 0) {
        jt_s("    mov rax, qword ptr [rbp-")
        jt_dec(8 * (k + 1))
        jt_s("]\n")
        return
    }
    if (jt_a_slot(k) == 1) {
        jt_line("ldr x0, [x9]")
        return
    }
    jt_s("    ldur x0, [x29, #-")
    jt_dec(8 * (k + 1))
    jt_s("]\n")
}

/// jt_store(k) : la variable k = la valeur courante
fn jt_store(k: u64) {
    if (JT_A64 == 0) {
        jt_s("    mov qword ptr [rbp-")
        jt_dec(8 * (k + 1))
        jt_s("], rax\n")
        return
    }
    if (jt_a_slot(k) == 1) {
        jt_line("str x0, [x9]")
        return
    }
    jt_s("    stur x0, [x29, #-")
    jt_dec(8 * (k + 1))
    jt_s("]\n")
}

/// jt_flip() : le bit de signe de la valeur courante retourné (une comparaison signée)
fn jt_flip() {
    if (JT_A64 == 0) {
        jt_line("mov rdx, 0x8000000000000000")
        jt_line("xor rax, rdx")
    } else {
        jt_line("eor x0, x0, #0x8000000000000000")
    }
}

/// jt_flip_pushed() : le bit de signe de la valeur empilée retourné
fn jt_flip_pushed() {
    if (JT_A64 == 0) {
        jt_line("mov rdx, 0x8000000000000000")
        jt_line("pop rcx")
        jt_line("xor rcx, rdx")
        jt_line("push rcx")
    } else {
        jt_line("ldr x1, [sp]")
        jt_line("eor x1, x1, #0x8000000000000000")
        jt_line("str x1, [sp]")
    }
}

/// jt_not() : 1 si la valeur courante est nulle, 0 sinon
fn jt_not() {
    if (JT_A64 == 0) {
        jt_line("test rax, rax")
        jt_line("sete al")
        jt_line("movzx eax, al")
    } else {
        jt_line("cmp x0, #0")
        jt_line("cset x0, eq")
    }
}

/// jt_truth() : 1 si la valeur courante n'est pas nulle, 0 sinon
fn jt_truth() {
    if (JT_A64 == 0) {
        jt_line("test rax, rax")
        jt_line("setne al")
        jt_line("movzx eax, al")
    } else {
        jt_line("cmp x0, #0")
        jt_line("cset x0, ne")
    }
}

// les conditions d'une comparaison (non signée : les signées passent par jt_flip)
fn jt_cc(op: u64) -> slice<u8> {
    if (JT_A64 == 0) {
        if (op == JT_EQ) {
            return "e"
        }
        if (op == JT_NE) {
            return "ne"
        }
        if (op == JT_LT) {
            return "b"
        }
        if (op == JT_LE) {
            return "be"
        }
        if (op == JT_GT) {
            return "a"
        }
        return "ae"
    }
    if (op == JT_EQ) {
        return "eq"
    }
    if (op == JT_NE) {
        return "ne"
    }
    if (op == JT_LT) {
        return "lo"
    }
    if (op == JT_LE) {
        return "ls"
    }
    if (op == JT_GT) {
        return "hi"
    }
    return "hs"
}

/// jt_op(op) : la valeur courante = (dépilée) op (valeur courante) ; division par zéro : la garde
fn jt_op(op: u64) {
    if (JT_A64 == 0) {
        jt_line("pop rcx")
        if (op == JT_ADD) {
            jt_line("add rax, rcx")
        } else if (op == JT_SUB) {
            jt_line("sub rcx, rax")
            jt_line("mov rax, rcx")
        } else if (op == JT_MUL) {
            jt_line("imul rax, rcx")
        } else if (op == JT_AND) {
            jt_line("and rax, rcx")
        } else if (op == JT_OR) {
            jt_line("or rax, rcx")
        } else if (op == JT_XOR) {
            jt_line("xor rax, rcx")
        } else if (op == JT_DIV || op == JT_MOD) {
            jt_line("test rax, rax")
            jt_line("jz .Ljt_fail")
            jt_line("mov r8, rax")
            jt_line("mov rax, rcx")
            jt_line("xor edx, edx")
            jt_line("div r8")
            if (op == JT_MOD) {
                jt_line("mov rax, rdx")
            }
        } else if (op == JT_SHL || op == JT_SHR || op == JT_SAR) {
            jt_line("mov rdx, rcx")
            jt_line("mov rcx, rax")
            jt_line("mov rax, rdx")
            if (op == JT_SHL) {
                jt_line("shl rax, cl")
            } else if (op == JT_SHR) {
                jt_line("shr rax, cl")
            } else {
                jt_line("sar rax, cl")
            }
        } else if (op == JT_MIN) {
            jt_line("cmp rcx, rax")
            jt_line("cmovb rax, rcx")
        } else if (op == JT_MAX) {
            jt_line("cmp rcx, rax")
            jt_line("cmova rax, rcx")
        } else {
            jt_line("cmp rcx, rax")
            jt_s("    set")
            jt_s(jt_cc(op))
            jt_s(" al\n")
            jt_line("movzx eax, al")
        }
        return
    }
    jt_line("ldr x1, [sp], #16")
    if (op == JT_ADD) {
        jt_line("add x0, x1, x0")
    } else if (op == JT_SUB) {
        jt_line("sub x0, x1, x0")
    } else if (op == JT_MUL) {
        jt_line("mul x0, x1, x0")
    } else if (op == JT_AND) {
        jt_line("and x0, x1, x0")
    } else if (op == JT_OR) {
        jt_line("orr x0, x1, x0")
    } else if (op == JT_XOR) {
        jt_line("eor x0, x1, x0")
    } else if (op == JT_DIV) {
        jt_line("cbz x0, .Ljt_fail")
        jt_line("udiv x0, x1, x0")
    } else if (op == JT_MOD) {
        jt_line("cbz x0, .Ljt_fail")
        jt_line("udiv x2, x1, x0")
        jt_line("msub x0, x2, x0, x1")
    } else if (op == JT_SHL) {
        jt_line("lsl x0, x1, x0")
    } else if (op == JT_SHR) {
        jt_line("lsr x0, x1, x0")
    } else if (op == JT_SAR) {
        jt_line("asr x0, x1, x0")
    } else if (op == JT_MIN) {
        jt_line("cmp x1, x0")
        jt_line("csel x0, x1, x0, lo")
    } else if (op == JT_MAX) {
        jt_line("cmp x1, x0")
        jt_line("csel x0, x1, x0, hi")
    } else {
        jt_line("cmp x1, x0")
        jt_s("    cset x0, ")
        jt_s(jt_cc(op))
        jt_byte('\n')
    }
}

/// jt_divide(rem, ca, cb, chk) : la valeur courante = (dépilée a) / (valeur courante b), ou son reste
/// si rem, comme evaluate.py : |a| / |b| puis le signe, vers zéro ; a - q * b pour le reste. ca, cb :
/// 1 si a, b sont négatifs quand leur bit 63 l'est. chk : 32 ou 64, le quotient doit tenir dans
/// i32, i64 (sinon la garde) ; b nul : la garde
fn jt_divide(rem: u64, ca: u64, cb: u64, chk: u64) {
    if (JT_A64 == 0) {
        jt_line("pop rcx")
        jt_line("test rax, rax")
        jt_line("jz .Ljt_fail")
        jt_line("mov r8, rax")
        jt_line("xor r9d, r9d")
        jt_line("mov r10, rcx")
        if (ca == 1) {
            jt_line("mov r9, rcx")
            jt_line("sar r9, 63")
            jt_line("xor r10, r9")
            jt_line("sub r10, r9")
        }
        jt_line("mov r11, r8")
        if (cb == 1) {
            jt_line("mov rdx, r8")
            jt_line("sar rdx, 63")
            jt_line("xor r11, rdx")
            jt_line("sub r11, rdx")
            jt_line("xor r9, rdx")
        }
        jt_line("mov rax, r10")
        jt_line("xor edx, edx")
        jt_line("div r11")
        if (chk != 0) {                        // |q| <= 2^(chk-1) - 1, ou 2^(chk-1) s'il est négatif
            jt_line("mov edx, 1")
            jt_s("    shl rdx, ")
            jt_dec(chk - 1)
            jt_byte('\n')
            jt_line("sub rdx, 1")
            jt_line("sub rdx, r9")
            jt_line("cmp rax, rdx")
            jt_line("ja .Ljt_fail")
        }
        jt_line("xor rax, r9")
        jt_line("sub rax, r9")
        if (rem == 1) {
            jt_line("imul rax, r8")
            jt_line("sub rcx, rax")
            jt_line("mov rax, rcx")
        }
        return
    }
    jt_line("ldr x1, [sp], #16")
    jt_line("cbz x0, .Ljt_fail")
    jt_line("mov x9, #0")
    jt_line("mov x2, x1")
    if (ca == 1) {
        jt_line("asr x9, x1, #63")
        jt_line("eor x2, x2, x9")
        jt_line("sub x2, x2, x9")
    }
    jt_line("mov x3, x0")
    if (cb == 1) {
        jt_line("asr x10, x0, #63")
        jt_line("eor x3, x3, x10")
        jt_line("sub x3, x3, x10")
        jt_line("eor x9, x9, x10")
    }
    jt_line("udiv x4, x2, x3")
    if (chk != 0) {
        jt_line("mov x5, #1")
        jt_s("    lsl x5, x5, #")
        jt_dec(chk - 1)
        jt_byte('\n')
        jt_line("sub x5, x5, #1")
        jt_line("sub x5, x5, x9")
        jt_line("cmp x4, x5")
        jt_line("b.hi .Ljt_fail")
    }
    jt_line("eor x4, x4, x9")
    jt_line("sub x4, x4, x9")
    if (rem == 1) {
        jt_line("msub x0, x4, x0, x1")
    } else {
        jt_line("mov x0, x4")
    }
}

/// jt_wrap(t) : la valeur courante ramenée au type t (JT_U64 ... JT_I8)
fn jt_wrap(t: u64) {
    if (t == JT_U64) {
        return
    }
    if (JT_A64 == 0) {
        if (t == JT_U32) {
            jt_line("mov eax, eax")
        } else if (t == JT_U16) {
            jt_line("movzx eax, ax")
        } else if (t == JT_U8) {
            jt_line("movzx eax, al")
        } else if (t == JT_BOOL) {
            jt_line("and eax, 1")
        } else if (t == JT_I32) {
            jt_line("movsxd rax, eax")
        } else if (t == JT_I16) {
            jt_line("movsx rax, ax")
        } else {
            jt_line("movsx rax, al")
        }
        return
    }
    if (t == JT_U32) {
        jt_line("mov w0, w0")
    } else if (t == JT_U16) {
        jt_line("and x0, x0, #0xffff")
    } else if (t == JT_U8) {
        jt_line("and x0, x0, #0xff")
    } else if (t == JT_BOOL) {
        jt_line("and x0, x0, #1")
    } else if (t == JT_I32) {
        jt_line("sxtw x0, w0")
    } else if (t == JT_I16) {
        jt_line("sxth x0, w0")
    } else {
        jt_line("sxtb x0, w0")
    }
}

fn jt_fname(f: u64) {
    jt_s("jt_f")
    jt_dec(f)
}

/// jt_function(f, nparams, nvars) : la fonction f commence ; ses paramètres recopiés dans les
/// variables 0 .. nparams - 1, nvars variables en tout ; la garde de pile
fn jt_function(f: u64, nparams: u64, nvars: u64) {
    JT_PEND = 0
    JT_CUR = f
    jt_fname(f)
    jt_s(":\n")
    var room: u64 = (8 * nvars + 15) & (0 - 16)
    if (JT_A64 == 0) {
        jt_line("push rbp")
        jt_line("mov rbp, rsp")
        if (room > 0) {
            jt_s("    sub rsp, ")
            jt_dec(room)
            jt_byte('\n')
        }
        jt_line("cmp rsp, qword ptr [r14+24]")
        jt_line("jb .Ljt_fail")
        if (f != 0) {                          // un appel de plus : 150 au plus (evaluate.MAX_DEPTH)
            jt_line("mov rax, qword ptr [r14+40]")
            jt_line("add rax, 1")
            jt_line("mov qword ptr [r14+40], rax")
            jt_line("cmp rax, 150")
            jt_line("ja .Ljt_fail")
        }
        for (var k: u64 = 0; k < nparams; k += 1) {
            jt_s("    mov rax, qword ptr [rbp+")
            jt_dec(16 + 8 * (nparams - 1 - k))
            jt_s("]\n")
            jt_store(k)
        }
        return
    }
    jt_line("stp x29, x30, [sp, #-16]!")
    jt_line("mov x29, sp")
    if (room > 0) {
        jt_s("    sub sp, sp, #")
        jt_dec(room)
        jt_byte('\n')
    }
    jt_line("mov x9, sp")
    jt_line("ldr x10, [x27, #24]")
    jt_line("cmp x9, x10")
    jt_line("b.lo .Ljt_fail")
    if (f != 0) {
        jt_line("ldr x9, [x27, #40]")
        jt_line("add x9, x9, #1")
        jt_line("str x9, [x27, #40]")
        jt_line("cmp x9, #150")
        jt_line("b.hi .Ljt_fail")
    }
    for (var k: u64 = 0; k < nparams; k += 1) {
        jt_s("    ldr x0, [x29, #")
        jt_dec(16 + 16 * (nparams - 1 - k))
        jt_s("]\n")
        jt_store(k)
    }
}

/// jt_return() : la fonction rend la valeur courante
fn jt_return() {
    jt_flush()
    if (JT_A64 == 0) {
        if (JT_CUR != 0) {
            jt_line("mov rcx, qword ptr [r14+40]")
            jt_line("sub rcx, 1")
            jt_line("mov qword ptr [r14+40], rcx")
        }
        jt_line("mov rsp, rbp")
        jt_line("pop rbp")
        jt_line("ret")
    } else {
        if (JT_CUR != 0) {
            jt_line("ldr x9, [x27, #40]")
            jt_line("sub x9, x9, #1")
            jt_line("str x9, [x27, #40]")
        }
        jt_line("mov sp, x29")
        jt_line("ldp x29, x30, [sp], #16")
        jt_line("ret")
    }
}

/// jt_call(f, nargs) : la valeur courante = f(les nargs valeurs empilées), qui sont retirées
fn jt_call(f: u64, nargs: u64) {
    jt_flush()
    if (JT_A64 == 0) {
        jt_s("    call ")
        jt_fname(f)
        jt_byte('\n')
        if (nargs > 0) {
            jt_s("    add rsp, ")
            jt_dec(8 * nargs)
            jt_byte('\n')
        }
        return
    }
    jt_s("    bl ")
    jt_fname(f)
    jt_byte('\n')
    if (nargs > 0) {
        jt_s("    add sp, sp, #")
        jt_dec(16 * nargs)
        jt_byte('\n')
    }
}

/// jt_free() : la zone du dernier jt_place rendue
fn jt_free() {
    if (JT_CODE == 0) {
        return
    }
    unsafe { var code: ptr<u8> = ptr<u8>(JT_CODE) }
    jit_free(code, JT_SIZE)
    JT_CODE = 0
    JT_SIZE = 0
}

/// jt_place() : le texte assemblé (pour l'hôte seulement), placé, réadressé, scellé ; 0, ou 1 si
/// c'est impossible (texte trop long, mmap, un réadressage inconnu) : à faire sans le JIT
fn jt_place() -> u64 {
    jt_free()
    if (JT_FULL == 1 || JT_A64 != jit_arch()) {
        return 1
    }
    if (elfas_assemble(JT_TXT[0..JT_N], JT_A64) != 0) {
        return 1
    }
    var t: u64 = elfas_section(".text")
    if (t == 0) {
        return 1
    }
    var n: u64 = elfas_size(t)
    var got: ?ptr<u8> = jit_alloc(n)
    if (got == 0) {
        return 1
    }
    var code: ptr<u8> = got
    var src: ptr<u8> = elfas_bytes(t)
    for (var j: u64 = 0; j < n; j += 1) {
        code[j] = src[j]
    }
    JT_CODE = u64(code)
    JT_SIZE = n
    JT_TEXT = t
    for (var r: u64 = 0; r < elfas_relocs(); r += 1) {
        if (elfas_rel_section(r) != t) {
            jt_free()
            return 1
        }
        var sy: u64 = elfas_rel_symbol(r)
        var v: u64 = 0
        if (sy == EL_NONE) {
            if (elfas_rel_target(r) != t) {
                jt_free()
                return 1
            }
            v = JT_CODE
        } else {
            if (elfas_symbol_section(sy) != t) {
                jt_free()
                return 1
            }
            v = JT_CODE + elfas_symbol_value(sy)
        }
        var at: u64 = elfas_rel_offset(r)
        if (elfas_patch(&code[at], elfas_rel_type(r), JT_CODE + at, v + elfas_rel_addend(r)) != 0) {
            jt_free()
            return 1
        }
    }
    if (jit_seal(code, n) != 0) {
        jt_free()
        return 1
    }
    return 0
}

/// jt_address(f) : l'adresse de la fonction f dans la zone placée ; 0 si elle n'y est pas
fn jt_address(f: u64) -> u64 {
    var name: [u8; 32]
    var n: u64 = 0
    var pre: slice<u8> = "jt_f"
    for (var k: u64 = 0; k < pre.len; k += 1) {
        name[n] = pre[k]
        n += 1
    }
    var d: [u8; 24]
    var m: u64 = 0
    var x: u64 = f
    while (x >= 10) {
        d[m] = u8('0' + x % 10)
        m += 1
        x = x / 10
    }
    name[n] = u8('0' + x)
    n += 1
    while (m > 0) {
        m -= 1
        name[n] = d[m]
        n += 1
    }
    var sy: u64 = elfas_symbol(name[0..n])
    if (sy == EL_NONE || elfas_symbol_section(sy) != JT_TEXT) {
        return 0
    }
    return JT_CODE + elfas_symbol_value(sy)
}

/// jt_run(at, arg, budget) : la fonction d'adresse at (jt_address) appelée avec arg ; son
/// résultat. JT_ST[1] : 0, ou 1 si une garde est partie. JT_ST[0] : le budget qui reste.
fn jt_run(at: u64, arg: u64, budget: u64) -> u64 {
    JT_ST[0] = budget
    JT_ST[1] = 0
    JT_ST[4] = at
    JT_ST[5] = 0                               // les appels imbriqués (jt_function)
    var e: u64 = elfas_symbol("jt_entry")
    unsafe { var code: ptr<u8> = ptr<u8>(JT_CODE + elfas_symbol_value(e)) }
    return jit_call2(code, u64(&JT_ST[0]), arg)
}
