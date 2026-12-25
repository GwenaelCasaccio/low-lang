// match sur une expression : calculée dans un temporaire (x86-64), une valeur (aarch64)

// un octet lu par l'aiguillage, une table de sauts
fn run(ops: ptr<u8>, n: u64) -> u64 {
    var acc: u64 = 0
    for (var pc: u64 = 0; pc < n; pc += 1) {
        match (ops[pc]) {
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
                acc = 0
            }
        }
    }
    return acc
}

// une somme, des valeurs dispersées
fn pick(a: u64, b: u64) -> u64 {
    var r: u64 = 0
    match (a + b) {
        1 => {
            r = 10
        }
        7 => {
            r = 20
        }
        else => {
            r = 30
        }
    }
    return r
}

// x & 7 : huit entrées, sans borne à vérifier
fn masked(x: u64) -> u64 {
    var r: u64 = 0
    match (x & 7) {
        0, 1 => {
            r = 2
        }
        2 => {
            r = 5
        }
        3 => {
            r = 9
        }
        5 => {
            r = 11
        }
        else => {
            r = 1
        }
    }
    return r
}

// un signé : i64, décalé de lo
fn signed_ops(a: i32, b: i32) -> i64 {
    var r: i64 = 0
    match (a - b) {
        -2 => {
            r = 1
        }
        -1 => {
            r = 2
        }
        0 => {
            r = 3
        }
        1 => {
            r = 4
        }
    }
    return r
}

fn total(ops: ptr<u8>) -> u64 {
    return run(ops, 4) + pick(3, 4) + masked(13) + u64(signed_ops(5, 6))
}
