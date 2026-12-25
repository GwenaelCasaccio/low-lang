// enums: constants Op.Add... (globals, folded), the type replaced by its base in parameters,
// variables, results, pointers, struct fields; one from an imported module
import mods.colors

enum Op: u8 { Add, Sub, Mul = 5, Halt }

struct Cell {
    k: u16
    v: u64
}

fn step(op: Op, a: u64, b: u64) -> u64 {
    var r: u64 = 0
    if (op == Op.Add) {
        r = a + b
    } else if (op == Op.Mul) {
        r = a * b
    }
    return r
}

fn code(x: u64) -> Op {
    var o: Op = Op.Halt
    if (x < 3) {
        o = Op.Sub
    }
    return o
}

fn get(p: ptr<Op>, i: u64) -> Op {
    return p[i]
}

fn conv(x: u64) -> u64 {
    var c: Color = u16(x + 1)
    if (x == Op.Mul) {
        return shade(c)
    }
    return u64(c)
}

fn put(p: ptr<Cell>, i: u64) {
    p[i].k = Color.Blue
    p[i].v = Op.Halt
}
