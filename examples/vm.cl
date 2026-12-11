// Une VM à bytecode : le même interpréteur, dispatch par `match` (une table de sauts, un saut
// indirect partagé) ou `@threaded` (chaque bras recopie le dispatch : un saut indirect par
// opcode, comme `goto *table[op]` en C). Le simulateur prédit ces sauts par cible :
//   cpu-lang sim examples/vm.cl                         (prédicteur tage : ITTAGE simplifié)
//   cpu-lang sim examples/vm.cl --predictor gshare      (BTB seul pour les sauts indirects)
uarch golden_cove        // le cœur simulé ; l'ISA reste libre : cpu-lang test examples/vm.cl --target aarch64

enum Op: u8 {
    SetR     // r = arg
    Load     // acc = arg
    AddR     // acc += r
    DecR     // r -= 1
    Jnz      // si r != 0 : pc = arg
    Even     // si acc est pair : pc = arg
    Mul3     // acc = 3 * acc + 1
    Half     // acc = acc / 2
    IncR     // r += 1
    NotOne   // si acc != 1 : pc = arg
    Jmp      // pc = arg
    Halt
}

// Le programme : deux tableaux parallèles, l'opcode et son argument
// somme de 1 à 1000 : une boucle de 3 opcodes, toujours la même suite
//   0: SetR 1000  1: Load 0  2: AddR  3: DecR  4: Jnz 2  5: Halt
const SUM: [u8; 6] = [Op.SetR, Op.Load, Op.AddR, Op.DecR, Op.Jnz, Op.Halt]
const SUM_ARG: [u32; 6] = [1000, 0, 0, 0, 2, 0]

// Collatz à partir de 27 (111 pas) : la suite des opcodes dépend de la parité de acc
//   0: SetR 0  1: Load 27  2: Even 5  3: Mul3  4: Jmp 6  5: Half  6: IncR  7: NotOne 2  8: Halt
const COLLATZ: [u8; 9] = [Op.SetR, Op.Load, Op.Even, Op.Mul3, Op.Jmp, Op.Half, Op.IncR, Op.NotOne, Op.Halt]
const COLLATZ_ARG: [u32; 9] = [0, 27, 5, 0, 6, 0, 0, 2, 0]

// dispatch par switch : un seul `jmp` indirect, en tête de boucle, pour tous les opcodes
@data(ops = COLLATZ, args = COLLATZ_ARG)
fn run_switch(ops: ptr<u8>, args: ptr<u32>) -> u64 {
    var pc: u64 = 0
    var acc: u64 = 0
    var r: u64 = 0
    var going: u64 = 1
    // d'un bras au suivant : jmp <fin du match>, le test de boucle, l'opcode, sa borne, la table
    @expect(dispatch_instrs <= 10)
    while (going != 0) {
        match (ops[pc]) {
            Op.SetR => {
                r = args[pc]
                pc += 1
            }
            Op.Load => {
                acc = args[pc]
                pc += 1
            }
            Op.AddR => {
                acc += r
                pc += 1
            }
            Op.DecR => {
                r -= 1
                pc += 1
            }
            Op.Jnz => {
                pc += 1
                if (r != 0) {
                    pc = args[pc - 1]
                }
            }
            Op.Even => {
                pc += 1
                if ((acc & 1) == 0) {
                    pc = args[pc - 1]
                }
            }
            Op.Mul3 => {
                acc = acc * 3 + 1
                pc += 1
            }
            Op.Half => {
                acc = acc >> 1
                pc += 1
            }
            Op.IncR => {
                r += 1
                pc += 1
            }
            Op.NotOne => {
                pc += 1
                if (acc != 1) {
                    pc = args[pc - 1]
                }
            }
            Op.Jmp => {
                pc = args[pc]
            }
            Op.Halt => {
                going = 0
            }
        }
    }
    return acc + r
}

// le même, threadé : chaque bras se termine par sa propre copie du test et du dispatch
@data(ops = COLLATZ, args = COLLATZ_ARG)
fn run_threaded(ops: ptr<u8>, args: ptr<u32>) -> u64 {
    var pc: u64 = 0
    var acc: u64 = 0
    var r: u64 = 0
    var going: u64 = 1
    @threaded
    @expect(dispatch_instrs <= 9)   // le test de boucle recopié, puis le même dispatch
    while (going != 0) {
        match (ops[pc]) {
            Op.SetR => {
                r = args[pc]
                pc += 1
            }
            Op.Load => {
                acc = args[pc]
                pc += 1
            }
            Op.AddR => {
                acc += r
                pc += 1
            }
            Op.DecR => {
                r -= 1
                pc += 1
            }
            Op.Jnz => {
                pc += 1
                if (r != 0) {
                    pc = args[pc - 1]
                }
            }
            Op.Even => {
                pc += 1
                if ((acc & 1) == 0) {
                    pc = args[pc - 1]
                }
            }
            Op.Mul3 => {
                acc = acc * 3 + 1
                pc += 1
            }
            Op.Half => {
                acc = acc >> 1
                pc += 1
            }
            Op.IncR => {
                r += 1
                pc += 1
            }
            Op.NotOne => {
                pc += 1
                if (acc != 1) {
                    pc = args[pc - 1]
                }
            }
            Op.Jmp => {
                pc = args[pc]
            }
            Op.Halt => {
                going = 0
            }
        }
    }
    return acc + r
}

// le même, threadé à la main : chaque gestionnaire saute au suivant par `goto` (le `goto *` de
// gcc) ; l'ordre de la liste suit celui de l'enum Op
@data(ops = COLLATZ, args = COLLATZ_ARG)
fn run_goto(ops: ptr<u8>, args: ptr<u32>) -> u64 {
    var pc: u64 = 0
    var acc: u64 = 0
    var r: u64 = 0
    var going: u64 = 1
    labels HANDLERS = [h_setr, h_load, h_addr, h_decr, h_jnz, h_even, h_mul3, h_half, h_incr, h_notone, h_jmp, h_halt]
    // movzx, cmp, ja, lea, movsxd, add, jmp sur x86 (7) ; aarch64 : adrp + add pour la table (8)
    @expect(dispatch_instrs <= 8)
    while (going != 0) {
        goto (ops[pc]) HANDLERS
    h_setr:
        r = args[pc]
        pc += 1
        goto (ops[pc]) HANDLERS
    h_load:
        acc = args[pc]
        pc += 1
        goto (ops[pc]) HANDLERS
    h_addr:
        acc += r
        pc += 1
        goto (ops[pc]) HANDLERS
    h_decr:
        r -= 1
        pc += 1
        goto (ops[pc]) HANDLERS
    h_jnz:
        pc += 1
        if (r != 0) {
            pc = args[pc - 1]
        }
        goto (ops[pc]) HANDLERS
    h_even:
        pc += 1
        if ((acc & 1) == 0) {
            pc = args[pc - 1]
        }
        goto (ops[pc]) HANDLERS
    h_mul3:
        acc = acc * 3 + 1
        pc += 1
        goto (ops[pc]) HANDLERS
    h_half:
        acc = acc >> 1
        pc += 1
        goto (ops[pc]) HANDLERS
    h_incr:
        r += 1
        pc += 1
        goto (ops[pc]) HANDLERS
    h_notone:
        pc += 1
        if (acc != 1) {
            pc = args[pc - 1]
        }
        goto (ops[pc]) HANDLERS
    h_jmp:
        pc = args[pc]
        goto (ops[pc]) HANDLERS
    h_halt:
        going = 0
    }
    return acc + r
}

test "la VM calcule" {
    assert(run_switch(SUM, SUM_ARG) == 500500)
    assert(run_threaded(SUM, SUM_ARG) == 500500)
    assert(run_switch(COLLATZ, COLLATZ_ARG) == 112)
    assert(run_threaded(COLLATZ, COLLATZ_ARG) == 112)
    assert(run_goto(SUM, SUM_ARG) == 500500)
    assert(run_goto(COLLATZ, COLLATZ_ARG) == 112)
}
