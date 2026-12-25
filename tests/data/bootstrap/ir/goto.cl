// goto (v) [a, b] : sans durées de vie (live_ranges None), toutes les variables vivantes partout

// hors d'une boucle : une feuille, la table du goto, la suite après
fn pick(op: u64, x: u64) -> u64 {
    var r: u64 = x
    goto (op) [a, b, c]
    r = 0
    return r
a:
    r += 1
    return r
b:
    r += 2
    return r
c:
    r += 3
    return r
}

fn twice(x: u64) -> u64 {
    return x + x
}

// avec un appel : x19, x20... dans l'ordre des déclarations (aarch64), les registres préservés (x86)
fn calls(op: u64, x: u64, y: u64) -> u64 {
    var acc: u64 = twice(x)
    goto (op & 3) [first, second]
    return acc
first:
    acc += twice(y)
    return acc
second:
    var z: u64 = y / 3
    acc -= z
    return acc
}

// dans une boucle : chaque gestionnaire saute au suivant (dispatch=1 sur le saut indirect)
fn run(ops: ptr<u8>, n: u64) -> u64 {
    var pc: u64 = 0
    var acc: u64 = 0
    while (pc < n) {
        goto (ops[pc]) [h_inc, h_dec, h_halt]
    h_inc:
        acc += 1
        pc += 1
        goto (ops[pc]) [h_inc, h_dec, h_halt]
    h_dec:
        acc -= 1
        pc += 1
        goto (ops[pc]) [h_inc, h_dec, h_halt]
    h_halt:
        pc = n
    }
    return acc
}
