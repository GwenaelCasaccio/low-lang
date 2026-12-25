// @threaded : chaque bras recopie le test de la boucle, ce qui précède le match et son aiguillage

fn run(ops: ptr<u8>, n: u64) -> u64 {
    var acc: u64 = 0
    var pc: u64 = 0
    @threaded
    while (pc < n) {
        var op: u64 = ops[pc]
        pc += 1
        match (op) {
            0 => {
                acc += 1
            }
            1 => {
                acc += 3
            }
            2 => {
                acc = acc ^ pc
            }
            3 => {
                acc -= 1
            }
            else => {
                return acc
            }
        }
    }
    return acc
}

fn sparse(ops: ptr<u64>, n: u64) -> u64 {
    var acc: u64 = 0
    var pc: u64 = 0
    @threaded
    while (pc < n && acc != 77) {
        var op: u64 = ops[pc]
        var w: u64
        pc += 1
        match (op) {
            1 => {
                acc += 1
            }
            100 => {
                acc += 3
                break
            }
            5000000000 => {
                acc = acc ^ pc
            }
            else => {
                acc -= 1
            }
        }
    }
    return acc
}

fn forever(ops: ptr<u8>) -> u64 {
    var acc: u64 = 0
    var pc: u64 = 0
    @threaded
    while (1) {
        pc += 1
        match (ops[pc]) {
            0 => {
                return acc
            }
            1 => {
                acc += 1
            }
            2 => {
                acc += 2
            }
            3 => {
                acc += 3
            }
        }
    }
    return acc
}
