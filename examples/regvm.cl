// Une machine à registres : un assembleur texte, un bytecode de 64 bits, un interpréteur threadé.
//
//   cpu-lang build examples/regvm.cl -o regvm
//   ./regvm examples/regvm/fib.s              (un programme ; sans argument : l'entrée standard)
//   cpu-lang sim examples/regvm.cl            (la boucle d'exécution, sur le bytecode de SUM)
//
// Le programme source :
//
//       li   r1, 1000          ; r1 = 1000
//   loop:
//       add  r0, r0, r1        ; trois registres
//       sub  r1, r1, 1         ; ou deux et une constante : un autre opcode
//       bnez r1, loop
//       print r0
//       halt
//
// 16 registres r0..r15 de 64 bits, une mémoire de 65 536 mots (load r1, r2, 8 : r1 = mem[r2 + 8]),
// une pile d'adresses de retour (call, ret). `print` range la valeur dans un tampon : main les
// affiche à la fin, la boucle d'exécution n'appelle pas la libc (le simulateur la suit en entier).
//
// Une instruction tient dans un u64 (comme le bytecode de Lua) :
//
//   bits  0..7   opcode       8..15  a      16..23  b      24..31  c      32..63  constante (i32)
//
// L'assembleur choisit l'opcode d'après la forme des opérandes : `add r0, r0, r1` est Add,
// `add r0, r0, 5` est AddI. Un gestionnaire ne teste donc jamais si son opérande est un registre.
// Deux passes sur le texte : la première note l'adresse des étiquettes (std.map), la seconde
// encode (std.array). Les mnémoniques sont aussi dans une table de hachage : nom -> formes.

import std.file
import std.io
import std.libc
import std.map
import std.array
import std.str


uarch golden_cove        // le cœur simulé ; l'ISA reste libre : cpu-lang test examples/regvm.cl --target aarch64

enum Op: u8 {
    Halt
    Li       // a = k
    Mov      // a = b
    Add      // a = b + c
    AddI     // a = b + k
    Sub
    SubI
    Mul
    MulI
    DivU     // a = b / c (non signé ; c = 0 : 0)
    RemU
    And
    Or
    Xor
    ShlI     // a = b << k
    ShrI
    Jmp      // pc = k
    Beq      // si a == b : pc = k
    Bne
    BltU     // si a < b (non signé) : pc = k
    Beqz     // si a == 0 : pc = k
    Bnez
    Load     // a = mem[b + k]
    Store    // mem[b + k] = a
    Call     // empile pc + 1, pc = k
    Ret
    Print    // out[n] = a
    Shl      // a = b << c (c modulo 64) ; ajoutés en fin : les bytecodes ci-dessous restent valides
    Shr
}

const MEM_WORDS = 65536
const STACK = 256          // profondeur d'appels
const OUT_MAX = 4096       // valeurs affichées gardées
const CODE_BYTES = 16777216  // le plafond du tas où le bytecode grandit

// la forme des opérandes : 1 par registre, 2 par constante, en base 4 (r, r, k -> 1 + 4 + 32)
const NONE = 0
const R = 1
const RR = 5
const RI = 9
const RRR = 21
const RRI = 37
const I = 2

// erreurs de l'assembleur
const E_MNEMONIC = 1
const E_OPERANDS = 2
const E_OPERAND = 3
const E_LABEL = 4
const E_TWICE = 5
const E_RANGE = 6
const E_JUNK = 7

fn asm_message(err: u64) -> ptr<u8> {
    if (err == E_MNEMONIC) {
        return "instruction inconnue"
    }
    if (err == E_OPERANDS) {
        return "opérandes inattendus pour cette instruction"
    }
    if (err == E_OPERAND) {
        return "opérande illisible (r0..r15, un entier ou une étiquette)"
    }
    if (err == E_LABEL) {
        return "étiquette inconnue"
    }
    if (err == E_TWICE) {
        return "étiquette définie deux fois"
    }
    if (err == E_RANGE) {
        return "constante hors de i32"
    }
    if (err == E_JUNK) {
        return "texte en trop en fin de ligne"
    }
    return "erreur"
}

// --- l'assembleur -------------------------------------------------------------------------

struct Asm {
    src: ptr<u8>
    n: u64
    pos: u64
    line: u64
    pass: u64           // 1 : les étiquettes ; 2 : le code
    count: u64          // adresse de l'instruction suivante
    err: u64
    errline: u64
    code: ptr<Vec<u64>>
    heap: ptr<Heap>     // où code grandit
    labels: ptr<Map<Str, u64>>
    mnem: ptr<Map<Str, u64>>
}

fn _fail(a: ptr<Asm>, err: u64) {
    if (a[0].err == 0) {
        a[0].err = err
        a[0].errline = a[0].line
    }
}

// blancs, virgules et commentaire (de ';' à la fin de la ligne)
fn _skip(a: ptr<Asm>) {
    var s: ptr<u8> = a[0].src
    var n: u64 = a[0].n
    var i: u64 = a[0].pos
    while (i < n) {
        var chr: u8 = s[i]
        if (chr != ' ' && chr != '\t' && chr != ',' && chr != '\r') {
            break
        }
        i += 1
    }
    if (i < n && s[i] == ';') {
        while (i < n && s[i] != '\n') {
            i += 1
        }
    }
    a[0].pos = i
}

// un mot : lettres, chiffres, '_', '.', '-'
fn _word(a: ptr<Asm>) -> (ptr<u8>, u64) {
    _skip(a)
    var s: ptr<u8> = a[0].src
    var n: u64 = a[0].n
    var start: u64 = a[0].pos
    var i: u64 = start
    while (i < n) {
        var chr: u8 = s[i]
        var lower: u8 = chr | 32                 // 'A' | 32 == 'a' : une seule comparaison pour les deux casses
        var ok: u64 = 0
        if (lower >= 'a' && lower <= 'z') {
            ok = 1
        }
        if (chr >= '0' && chr <= '9') {
            ok = 1
        }
        if (chr == '_' || chr == '.' || chr == '-') {
            ok = 1
        }
        if (ok == 0) {
            break
        }
        i += 1
    }
    a[0].pos = i
    var w: ptr<u8> = s
    w += start
    return (w, i - start)
}

// un opérande : (genre, valeur), genre 0 : aucun (fin de ligne), R, I ; une erreur : genre 0
// et a.err posé
fn _operand(a: ptr<Asm>) -> (u64, u64) {
    var (w: ptr<u8>, k: u64) = _word(a)
    if (k == 0) {
        return (0, 0)
    }
    var c: u8 = w[0]
    if (c == 'r' && k >= 2 && w[1] >= '0' && w[1] <= '9') {         // r0 .. r15
        var digits: ptr<u8> = w
        digits += 1
        var (r: u64, used: u64) = str_parse_u64(digits, k - 1)
        if (used == k - 1 && r < 16) {
            return (R, r)
        }
        _fail(a, E_OPERAND)
        return (0, 0)
    }
    if (c == '-' || (c >= '0' && c <= '9')) {                          // -12, 4096
        var negative: u64 = 0
        var from: ptr<u8> = w
        var len: u64 = k
        if (c == '-') {
            negative = 1
            from += 1
            len -= 1
        }
        var (v: u64, read: u64) = str_parse_u64(from, len)
        if (read != len || len == 0) {
            _fail(a, E_OPERAND)
            return (0, 0)
        }
        if (negative != 0) {
            if (v > 2147483648) {
                _fail(a, E_RANGE)
            }
            overflow(wrap) { v = 0 - v }  // -v en complément à deux, dans un u64
        } else {
            if (v > 2147483647) {
                _fail(a, E_RANGE)
            }
        }
        return (I, v)
    }
    var labels: ptr<Map<Str, u64>> = a[0].labels
    var name: Str
    name.ptr = w
    name.len = k
    var o: Option<u64> = map_get(Str, u64, labels, name)               // une étiquette
    var addr: u64 = 0
    if (o.tag == Option.Some) {
        addr = o.Some
    } else {
        if (a[0].pass == 2) {
            _fail(a, E_LABEL)
        }
    }
    return (I, addr)
}

// place un opérande : un registre dans le champ suivant (a, puis b, puis c), une constante en haut
fn _place(ins: u64, slot: u64, kind: u64, v: u64) -> (u64, u64) {
    var placed: u64 = ins
    var next: u64 = slot
    if (kind == R) {
        placed = ins | v * slot
        next = slot * 256
    }
    if (kind == I) {
        placed = ins | (v & 4294967295) * 4294967296
    }
    return (placed, next)
}

// une ligne : [étiquette:] [instruction opérandes]
fn _line(a: ptr<Asm>) {
    var (w: ptr<u8>, k: u64) = _word(a)
    if (k == 0) {
        return
    }
    var s: ptr<u8> = a[0].src
    var pos: u64 = a[0].pos
    var labels: ptr<Map<Str, u64>> = a[0].labels
    if (pos < a[0].n && s[pos] == ':') {                        // "nom:"
        a[0].pos = pos + 1
        if (a[0].pass == 1) {
            var name: Str
            name.ptr = w
            name.len = k
            if (map_has(Str, u64, labels, name) != 0) {
                _fail(a, E_TWICE)
            }
            map_put_or_exit(Str, u64, labels, a[0].heap, name, a[0].count)
        }
        w, k = _word(a)                                       // une instruction peut suivre
        if (k == 0) {
            return
        }
    }
    var mnem: ptr<Map<Str, u64>> = a[0].mnem
    var verb: Str
    verb.ptr = w
    verb.len = k
    var known: Option<u64> = map_get(Str, u64, mnem, verb)
    if (known.tag == Option.None) {
        _fail(a, E_MNEMONIC)
        return
    }
    var forms: u64 = known.Some
    var (k0: u64, v0: u64) = _operand(a)
    var (k1: u64, v1: u64) = _operand(a)
    var (k2: u64, v2: u64) = _operand(a)
    var (k3: u64, v3: u64) = _operand(a)
    if (k3 != 0) {
        _fail(a, E_OPERANDS)
    }
    // forms : deux formes de 16 bits, (forme << 8) | opcode ; la seconde peut manquer
    var shape: u64 = k0 + k1 * 4 + k2 * 16
    var op: u64 = 255
    if ((forms >> 8 & 255) == shape) {
        op = forms & 255
    }
    var second: u64 = forms >> 16
    if (second != 0 && (second >> 8 & 255) == shape) {
        op = second & 255
    }
    if (op == 255) {
        _fail(a, E_OPERANDS)
        return
    }
    if (a[0].pass == 2) {
        var ins: u64 = op
        var slot: u64 = 256
        ins, slot = _place(ins, slot, k0, v0)
        ins, slot = _place(ins, slot, k1, v1)
        ins, slot = _place(ins, slot, k2, v2)
        vec_push_or_exit(u64, a[0].code, a[0].heap, ins)
    }
    a[0].count += 1
}

fn _pass(a: ptr<Asm>, pass: u64) {
    a[0].pass = pass
    a[0].pos = 0
    a[0].line = 1
    a[0].count = 0
    var s: ptr<u8> = a[0].src
    var n: u64 = a[0].n
    while (a[0].pos < n && a[0].err == 0) {
        _line(a)
        _skip(a)
        var pos: u64 = a[0].pos
        if (pos < n) {
            if (s[pos] != '\n') {
                _fail(a, E_JUNK)
            }
            a[0].pos = pos + 1
            a[0].line += 1
        }
    }
}

fn _form(m: ptr<Map<Str, u64>>, h: ptr<Heap>, name: ptr<u8>, op: u64, shape: u64, op2: u64, shape2: u64) {
    var key: Str
    key.ptr = name
    key.len = str_len(name)
    var forms: u64 = op | shape * 256
    if (shape2 != 0) {
        forms = forms | (op2 | shape2 * 256) * 65536
    }
    map_put_or_exit(Str, u64, m, h, key, forms)
}

fn _mnemonics(m: ptr<Map<Str, u64>>, h: ptr<Heap>) {
    _form(m, h, "halt", Op.Halt, NONE, 0, 0)
    _form(m, h, "li", Op.Li, RI, 0, 0)
    _form(m, h, "mov", Op.Mov, RR, 0, 0)
    _form(m, h, "add", Op.Add, RRR, Op.AddI, RRI)
    _form(m, h, "sub", Op.Sub, RRR, Op.SubI, RRI)
    _form(m, h, "mul", Op.Mul, RRR, Op.MulI, RRI)
    _form(m, h, "div", Op.DivU, RRR, 0, 0)
    _form(m, h, "rem", Op.RemU, RRR, 0, 0)
    _form(m, h, "and", Op.And, RRR, 0, 0)
    _form(m, h, "or", Op.Or, RRR, 0, 0)
    _form(m, h, "xor", Op.Xor, RRR, 0, 0)
    _form(m, h, "shl", Op.Shl, RRR, Op.ShlI, RRI)
    _form(m, h, "shr", Op.Shr, RRR, Op.ShrI, RRI)
    _form(m, h, "jmp", Op.Jmp, I, 0, 0)
    _form(m, h, "beq", Op.Beq, RRI, 0, 0)
    _form(m, h, "bne", Op.Bne, RRI, 0, 0)
    _form(m, h, "blt", Op.BltU, RRI, 0, 0)
    _form(m, h, "beqz", Op.Beqz, RI, 0, 0)
    _form(m, h, "bnez", Op.Bnez, RI, 0, 0)
    _form(m, h, "load", Op.Load, RRI, 0, 0)
    _form(m, h, "store", Op.Store, RRI, 0, 0)
    _form(m, h, "call", Op.Call, I, 0, 0)
    _form(m, h, "ret", Op.Ret, NONE, 0, 0)
    _form(m, h, "print", Op.Print, R, 0, 0)
}

// le texte src (n octets) en bytecode, ajouté à code, suivi d'un halt : (erreur, ligne), (0, 0) si
// le programme est correct
fn assemble(src: ptr<u8>, n: u64, code: ptr<Vec<u64>>, h: ptr<Heap>) -> (u64, u64) {
    var labels: Map<Str, u64>
    var mnem: Map<Str, u64>
    map_init(Str, u64, &labels)
    map_init(Str, u64, &mnem)
    _mnemonics(&mnem, h)
    var a: Asm
    var ap: ptr<Asm> = &a
    ap[0].src = src
    ap[0].n = n
    ap[0].err = 0
    ap[0].errline = 0
    ap[0].code = code
    ap[0].heap = h
    ap[0].labels = &labels
    ap[0].mnem = &mnem
    _pass(ap, 1)
    if (ap[0].err == 0) {
        _pass(ap, 2)
    }
    var none: u64 = Op.Halt
    vec_push_or_exit(u64, code, h, none)                     // tomber de la fin : s'arrêter
    map_free(Str, u64, &labels, h)
    map_free(Str, u64, &mnem, h)
    return (ap[0].err, ap[0].errline)
}

// --- l'interpréteur -----------------------------------------------------------------------

// Bytecode de la boucle de l'en-tête (somme de 1 à 1000), encodé par l'assembleur :
//   0: li r1, 1000   1: add r0, r0, r1   2: sub r1, r1, 1   3: bnez r1, 1   4: print r0   5: halt
const SUM: [u64; 6] = [
    Op.Li | 1 << 8 | 1000 << 32,
    Op.Add | 1 << 24,
    Op.SubI | 1 << 8 | 1 << 16 | 1 << 32,
    Op.Bnez | 1 << 8 | 1 << 32,
    Op.Print,
    Op.Halt,
]
global SUM_MEM: [u64; 69632]    // MEM_WORDS + OUT_MAX

// examples/regvm/collatz.s, départs sous 1000 (li r9, 1000) : le vol le plus long. La suite des
// opcodes dépend de la parité de chaque valeur : les sauts indirects ne suivent plus un cycle fixe.
const COLLATZ: [u64; 27] = [
    Op.Li | 1 << 8 | 1 << 32,
    Op.Li | 9 << 8 | 1000 << 32,
    Op.Li | 5 << 8,
    Op.Li | 6 << 8,
    Op.Mov | 2 << 8 | 1 << 16,
    Op.Li | 3 << 8,
    Op.Li | 4 << 8 | 1 << 32,
    Op.Beq | 2 << 8 | 4 << 16 | 17 << 32,
    Op.And | 7 << 8 | 2 << 16 | 4 << 24,
    Op.Beqz | 7 << 8 | 14 << 32,
    Op.MulI | 2 << 8 | 2 << 16 | 3 << 32,
    Op.AddI | 2 << 8 | 2 << 16 | 1 << 32,
    Op.AddI | 3 << 8 | 3 << 16 | 1 << 32,
    Op.Jmp | 6 << 32,
    Op.ShrI | 2 << 8 | 2 << 16 | 1 << 32,
    Op.AddI | 3 << 8 | 3 << 16 | 1 << 32,
    Op.Jmp | 6 << 32,
    Op.BltU | 3 << 8 | 5 << 16 | 21 << 32,
    Op.Beq | 3 << 8 | 5 << 16 | 21 << 32,
    Op.Mov | 5 << 8 | 3 << 16,
    Op.Mov | 6 << 8 | 1 << 16,
    Op.AddI | 1 << 8 | 1 << 16 | 1 << 32,
    Op.BltU | 1 << 8 | 9 << 16 | 4 << 32,
    Op.Print | 6 << 8,
    Op.Print | 5 << 8,
    Op.Halt,
    Op.Halt,
]
const COLLATZ_SRC = "; le plus long vol de Collatz pour un départ sous 100000 : affiche le départ, puis la longueur\n    li   r1, 1              ; départ\n    li   r9, 1000\n    li   r5, 0              ; meilleure longueur\n    li   r6, 0              ; son départ\nstart:\n    mov  r2, r1\n    li   r3, 0              ; longueur\nstep:\n    li   r4, 1\n    beq  r2, r4, landed\n    and  r7, r2, r4         ; parité\n    beqz r7, even\n    mul  r2, r2, 3\n    add  r2, r2, 1\n    add  r3, r3, 1\n    jmp  step\neven:\n    shr  r2, r2, 1\n    add  r3, r3, 1\n    jmp  step\nlanded:\n    blt  r3, r5, worse\n    beq  r3, r5, worse\n    mov  r5, r3\n    mov  r6, r1\nworse:\n    add  r1, r1, 1\n    blt  r1, r9, start\n    print r6\n    print r5\n    halt\n"

// exécute code ; mem : MEM_WORDS mots pour load / store, puis OUT_MAX pour les valeurs de
// `print` (hors de portée du programme : son adresse est masquée à 65535) ; renvoie le nombre
// de `print`
//
// Threadé : chaque gestionnaire lit l'instruction suivante et saute à son gestionnaire par la
// table H, un saut indirect par gestionnaire (le prédicteur apprend « après Add vient Sub »).
// Les registres de la machine sont un tableau sur la pile ([rsp + a*8]) : un registre de la
// machine est un accès mémoire, que le store forwarding relie à l'instruction suivante.
@data(code = COLLATZ, mem = SUM_MEM)
@hot(pc, w, op, a, b, c, s, code)   // le dispatch et les opérandes : jamais en pile
@expect(in_register(pc, w, op, a, b, c, s, code))
fn run(code: ptr<u64>, mem: ptr<u64>) -> u64 {
    var regs: [u64; 16]
    var stack: [u64; STACK]              // adresses de retour ; depth & 255 : un débordement reboucle
    var x: u64 = 0
    while (x < 16) {
        regs[x] = 0
        x += 1
    }
    var pc: u64 = 0
    var depth: u64 = 0
    var nout: u64 = 0
    var a: u64 = 0
    var b: u64 = 0
    var c: u64 = 0
    var s: i64 = 0
    var w: u64 = code[0]
    var op: u64 = w & 255
    labels H = [h_halt, h_li, h_mov, h_add, h_addi, h_sub, h_subi, h_mul, h_muli, h_divu, h_remu, h_and, h_or, h_xor, h_shli, h_shri, h_jmp, h_beq, h_bne, h_bltu, h_beqz, h_bnez, h_load, h_store, h_call, h_ret, h_print, h_shl, h_shr]
    // l'opcode est déjà décodé (op = w & 255) : la borne, la table, le saut ; 6 sur x86, 7 sur aarch64
    @expect(dispatch_instrs <= 7)
    while (1 == 1) {
        goto (op) H
    h_li:
        a = w >> 8 & 15
        s = i64(w)
        s = s >> 32                      // sar : la constante, signe étendu
        regs[a] = u64(s)
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_mov:
        a = w >> 8 & 15
        b = w >> 16 & 15
        regs[a] = regs[b]
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_add:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        overflow(wrap) { regs[a] = regs[b] + regs[c] }  // la machine émulée boucle, comme la vraie
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_addi:
        a = w >> 8 & 15
        b = w >> 16 & 15
        s = i64(w)
        s = s >> 32
        x = u64(s)
        overflow(wrap) { regs[a] = regs[b] + x }  // la machine émulée boucle, comme la vraie
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_sub:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        overflow(wrap) { regs[a] = regs[b] - regs[c] }  // la machine émulée boucle, comme la vraie
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_subi:
        a = w >> 8 & 15
        b = w >> 16 & 15
        s = i64(w)
        s = s >> 32
        x = u64(s)
        overflow(wrap) { regs[a] = regs[b] - x }  // la machine émulée boucle, comme la vraie
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_mul:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        overflow(wrap) { regs[a] = regs[b] * regs[c] }  // la machine émulée boucle, comme la vraie
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_muli:
        a = w >> 8 & 15
        b = w >> 16 & 15
        s = i64(w)
        s = s >> 32
        x = u64(s)
        overflow(wrap) { regs[a] = regs[b] * x }  // la machine émulée boucle, comme la vraie
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_divu:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        x = 0
        c = regs[c]
        if (c != 0) {
            x = regs[b]
            x = x / c
        }
        regs[a] = x
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_remu:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        x = 0
        c = regs[c]
        if (c != 0) {
            x = regs[b]
            x = x % c
        }
        regs[a] = x
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_and:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        regs[a] = regs[b] & regs[c]
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_or:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        regs[a] = regs[b] | regs[c]
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_xor:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        regs[a] = regs[b] ^ regs[c]
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_shli:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 32                      // shlx : le nombre de bits dans n'importe quel registre
        regs[a] = regs[b] << c
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_shri:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 32
        regs[a] = regs[b] >> c
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_jmp:
        pc = w >> 32
        w = code[pc]
        op = w & 255
        goto (op) H
    h_beq:
        a = w >> 8 & 15
        b = w >> 16 & 15
        pc += 1
        if (regs[a] == regs[b]) {
            pc = w >> 32
        }
        w = code[pc]
        op = w & 255
        goto (op) H
    h_bne:
        a = w >> 8 & 15
        b = w >> 16 & 15
        pc += 1
        if (regs[a] != regs[b]) {
            pc = w >> 32
        }
        w = code[pc]
        op = w & 255
        goto (op) H
    h_bltu:
        a = w >> 8 & 15
        b = w >> 16 & 15
        pc += 1
        if (regs[a] < regs[b]) {
            pc = w >> 32
        }
        w = code[pc]
        op = w & 255
        goto (op) H
    h_beqz:
        a = w >> 8 & 15
        pc += 1
        if (regs[a] == 0) {
            pc = w >> 32
        }
        w = code[pc]
        op = w & 255
        goto (op) H
    h_bnez:
        a = w >> 8 & 15
        pc += 1
        if (regs[a] != 0) {
            pc = w >> 32
        }
        w = code[pc]
        op = w & 255
        goto (op) H
    h_load:
        a = w >> 8 & 15
        b = w >> 16 & 15
        s = i64(w)
        s = s >> 32
        overflow(wrap) { x = regs[b] + u64(s) & 65535 }  // un décalage négatif : modulo 2^64
        regs[a] = mem[x]
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_store:
        a = w >> 8 & 15
        b = w >> 16 & 15
        s = i64(w)
        s = s >> 32
        overflow(wrap) { x = regs[b] + u64(s) & 65535 }  // un décalage négatif : modulo 2^64
        mem[x] = regs[a]
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_call:
        x = depth & 255
        stack[x] = pc + 1
        depth += 1
        pc = w >> 32
        w = code[pc]
        op = w & 255
        goto (op) H
    h_ret:
        depth -= 1
        x = depth & 255
        pc = stack[x]
        w = code[pc]
        op = w & 255
        goto (op) H
    h_shl:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        x = regs[c]
        regs[a] = regs[b] << x
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_shr:
        a = w >> 8 & 15
        b = w >> 16 & 15
        c = w >> 24 & 15
        x = regs[c]
        regs[a] = regs[b] >> x
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_print:
        a = w >> 8 & 15
        if (nout < OUT_MAX) {
            x = regs[a]
            mem[nout + MEM_WORDS] = x
        }
        nout += 1
        pc += 1
        w = code[pc]
        op = w & 255
        goto (op) H
    h_halt:
        return nout
    }
    return nout
}

// --- le programme ---------------------------------------------------------------------------

fn main(argc: i32, argv: ptr<ptr<u8>>) -> i32 {
    var src: ptr<u8> = 0
    var size: i64 = 0
    if (argc >= 2) {
        var path: ptr<u8> = argv[1]
        src, size = file_map(path)
    } else {
        src, size = file_read(0)
    }
    if (size < 0) {
        eprint("regvm : lecture impossible\n")
        return 1
    }
    var n: u64 = u64(size)
    var h: Heap
    heap_init(&h, CODE_BYTES)
    var code: Vec<u64>
    vec_init(u64, &code)
    var (err: u64, line: u64) = assemble(src, n, &code, &h)
    if (err != 0) {
        var msg: ptr<u8> = asm_message(err)
        printf("ligne %lu : %s\n", line, msg)
        return 2
    }
    var mem: ptr<u64> = alloc_u64(MEM_WORDS + OUT_MAX)
    memset(ptr<u8>(mem), 0, (MEM_WORDS + OUT_MAX) * 8)   // la mémoire de la machine part de zéro
    var bytecode: ptr<u64> = code.data
    var count: u64 = run(bytecode, mem)
    var out: ptr<u64> = mem
    var skip: u64 = MEM_WORDS                     // en éléments : out += k avance de k * 8 octets
    out += skip
    var shown: u64 = count
    if (shown > OUT_MAX) {
        shown = OUT_MAX
    }
    var i: u64 = 0
    while (i < shown) {
        printf("%lu\n", out[i])
        i += 1
    }
    return 0
}

// --- tests ----------------------------------------------------------------------------------

struct Outcome {
    count: u64       // nombre de print ; une erreur d'assemblage : l'erreur, le bit 63 posé
    first: u64       // premier print ; une erreur : la ligne
    last: u64
}

// assemble et exécute src, le résultat dans r
fn _exec(src: ptr<u8>, r: ptr<Outcome>) {
    var n: u64 = str_len(src)
    var h: Heap
    heap_init(&h, CODE_BYTES)
    var code: Vec<u64>
    vec_init(u64, &code)
    var (err: u64, line: u64) = assemble(src, n, &code, &h)
    if (err != 0) {
        heap_release(&h)
        r[0].count = err | 9223372036854775808
        r[0].first = line
        r[0].last = 0
        return
    }
    var mem: ptr<u64> = alloc_u64(MEM_WORDS + OUT_MAX)
    memset(ptr<u8>(mem), 0, (MEM_WORDS + OUT_MAX) * 8)   // la mémoire de la machine part de zéro
    var bytecode: ptr<u64> = code.data
    var count: u64 = run(bytecode, mem)
    var first: u64 = mem[MEM_WORDS]
    var last: u64 = mem[count - 1 + MEM_WORDS]
    free(ptr<u8>(mem))
    heap_release(&h)
    r[0].count = count
    r[0].first = first
    r[0].last = last
}

test "somme de 1 à 1000" {
    var o: Outcome
    var r: ptr<Outcome> = &o
    _exec("    li r1, 1000\nloop:\n    add r0, r0, r1\n    sub r1, r1, 1\n    bnez r1, loop\n    print r0\n    halt\n", r)
    assert(r[0].count == 1)
    assert(r[0].first == 500500)
}

test "le bytecode de SUM est celui de l'assembleur" {
    var src: ptr<u8> = "li r1, 1000\nadd r0, r0, r1\nsub r1, r1, 1\nbnez r1, 1\nprint r0\nhalt\n"
    var h: Heap
    heap_init(&h, CODE_BYTES)
    var code: Vec<u64>
    vec_init(u64, &code)
    var (err: u64, line: u64) = assemble(src, str_len(src), &code, &h)
    assert(err == 0)
    var k: u64 = 0
    while (k < 6) {
        var got: Option<u64> = vec_at(u64, &code, k)
        assert(got.Some == SUM[k])
        k += 1
    }
    var count: u64 = run(SUM, SUM_MEM)
    assert(count == 1)
    assert(SUM_MEM[MEM_WORDS] == 500500)
}

test "le bytecode de COLLATZ est celui de l'assembleur" {
    var h: Heap
    heap_init(&h, CODE_BYTES)
    var code: Vec<u64>
    vec_init(u64, &code)
    var (err: u64, line: u64) = assemble(COLLATZ_SRC, str_len(COLLATZ_SRC), &code, &h)
    assert(err == 0)
    assert(code.len == 27)
    var k: u64 = 0
    while (k < 27) {
        var got: Option<u64> = vec_at(u64, &code, k)
        assert(got.Some == COLLATZ[k])
        k += 1
    }
    var count: u64 = run(COLLATZ, SUM_MEM)
    assert(count == 2)
    assert(SUM_MEM[MEM_WORDS] == 871)
    assert(SUM_MEM[MEM_WORDS + 1] == 178)
}

test "fibonacci récursif : call, ret, une pile en mémoire" {
    // fib(n) dans r0 ; r15 : sommet de la pile de données (sauvegarde de n et de fib(n - 1))
    var o: Outcome
    var r: ptr<Outcome> = &o
    _exec("    li r15, 1000\n    li r1, 0\nnext:\n    mov r0, r1\n    call fib\n    print r0\n    add r1, r1, 1\n    li r2, 21\n    blt r1, r2, next\n    halt\n\nfib:                    ; r0 = fib(r0), r1 et r2 préservés\n    li r3, 2\n    blt r0, r3, done\n    store r0, r15, 0\n    add r15, r15, 2\n    sub r0, r0, 1\n    call fib\n    store r0, r15, -1\n    load r0, r15, -2\n    sub r0, r0, 2\n    call fib\n    load r3, r15, -1\n    add r0, r0, r3\n    sub r15, r15, 2\ndone:\n    ret\n", r)
    assert(r[0].count == 21)
    assert(r[0].first == 0)
    assert(r[0].last == 6765)
}

test "crible d'Ératosthène en mémoire" {
    // les premiers < 1000 : 168, le dernier 997
    var o: Outcome
    var r: ptr<Outcome> = &o
    _exec("    li r1, 2\n    li r9, 1000\nouter:\n    load r2, r1, 0\n    bnez r2, skip      ; composé\n    print r1\n    mul r3, r1, r1\nmark:\n    blt r3, r9, set\n    jmp skip\nset:\n    li r4, 1\n    store r4, r3, 0\n    add r3, r3, r1\n    jmp mark\nskip:\n    add r1, r1, 1\n    blt r1, r9, outer\n", r)
    assert(r[0].count == 168)
    assert(r[0].first == 2)
    assert(r[0].last == 997)
}

test "arithmétique : négatifs, division, décalages" {
    var o: Outcome
    var r: ptr<Outcome> = &o
    _exec("li r1, -7\nli r2, 3\nmul r3, r1, r2\nadd r3, r3, 100   ; 79\nli r4, 10\ndiv r5, r3, r4    ; 7\nrem r6, r3, r4    ; 9\nshl r7, r5, 4     ; 112\nshr r8, r7, 3     ; 14\nxor r9, r8, r6    ; 7\nor r9, r9, r4     ; 15\nand r9, r9, r6    ; 9\nsub r9, r9, r1    ; 16\nli r10, 60\nshl r9, r9, r10   ; 16 << 60 = 0\nli r10, 3\nshl r11, r4, r10  ; 80\nshr r11, r11, r2  ; 10\nadd r9, r9, r11   ; 10\nprint r3\nprint r9\n", r)
    assert(r[0].count == 2)
    assert(r[0].first == 79)
    assert(r[0].last == 10)
}

test "erreurs de l'assembleur : ligne et cause" {
    var o: Outcome
    var r: ptr<Outcome> = &o
    var bad: u64 = 9223372036854775808
    _exec("li r1, 1\nfoo r1\n", r)
    assert(r[0].count == (E_MNEMONIC | bad))
    assert(r[0].first == 2)
    _exec("li r1, 1\n\n  jmp nowhere\n", r)
    assert(r[0].count == (E_LABEL | bad))
    assert(r[0].first == 3)
    _exec("div r1, r2, 3\n", r)
    assert(r[0].count == (E_OPERANDS | bad))
    _exec("a:\na:\n", r)
    assert(r[0].count == (E_TWICE | bad))
    assert(r[0].first == 2)
    _exec("li r16, 1\n", r)
    assert(r[0].count == (E_OPERAND | bad))
    _exec("li r1, 3000000000\n", r)
    assert(r[0].count == (E_RANGE | bad))
    _exec("li r1, 2 r3\n", r)
    assert(r[0].count == (E_OPERANDS | bad))
}
