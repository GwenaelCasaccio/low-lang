// match: a jump table for dense values (idx = v - lo, cmp + ja to else, lea / movsxd / add, jmp
// through the table, tables= on the function), compares otherwise (cmp + je per value, a 64-bit
// constant through a temporary); arms under their labels, jmp to the end; the enum annotation
// (Op : 5/6 variantes); dispatch_part on the dispatch, and in a loop that ends with a match, on
// what precedes it, the latch and the test; break, continue, return in an arm
enum Tok: u8 { Num = 3, Plus, Minus, Star, Slash, End }

enum Op: u8 { Add, Sub, Mul, Div, Neg, Halt }

fn run(op: Op, a: u64, b: u64) -> u64 {
    var r: u64 = 0
    match (op) {
        Op.Add => { r = a + b }
        Op.Sub => { r = a - b }
        Op.Mul => { r = a * b }
        Op.Neg, Op.Div => { r = 0 - a }
        else => { r = 7 }
    }
    return r
}

fn small(x: u64) -> u64 {
    var r: u64 = 1
    match (x) {
        3 => { r = 5 }
        100 => { r = 9 }
        else => { r = 2 }
    }
    return r
}

fn eval_tokens(p: ptr<u8>, n: u64) -> u64 {
    var acc: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var t: u8 = p[i]
        i += 1
        match (t) {
            Tok.Num => { acc += 1 }
            Tok.Plus => { acc += 2 }
            Tok.Minus => { acc -= 1 }
            Tok.Star => { acc *= 3 }
            Tok.End => { break }
            else => { continue }
        }
        acc += 1
    }
    return acc
}

fn wide(x: i64) -> i64 {
    match (x) {
        -5 => { return 1 }
        5000000000 => { return 2 }
        7 => { return 3 }
        else => { x += 1 }
    }
    return 0
}

fn helper(a: u64) -> u64 {
    return a * 3
}

fn calls(x: u64, y: u64) -> u64 {
    var r: u64 = 0
    match (x) {
        10 => { r = helper(y) }
        11 => { r = helper(y + 1) }
        12, 13 => { r = y }
        14 => { r = 9 }
    }
    if (r > 3) {
        match (y) {
            1 => { r += 1 }
            else => { r += 2 }
        }
    }
    return r + y
}

fn run_tokens(p: ptr<u8>, n: u64) -> u64 {
    var acc: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var t: Tok = p[i]
        i += 1
        match (t) {
            Tok.Num => { acc += 1 }
            Tok.Plus => { acc += 2 }
            Tok.Minus => { acc -= 1 }
            Tok.Star => { acc *= 3 }
            Tok.End => { break }
            else => { acc += i }
        }
    }
    return acc
}

fn forever(p: ptr<u8>) -> u64 {
    var i: u64 = 0
    while (1 == 1) {
        var op: u8 = p[i]
        i += 1
        match (op) {
            0 => { return i }
            1 => { i += 2 }
            2 => { i += 3 }
            3 => { i += 4 }
            else => { i += 1 }
        }
    }
    return 0
}
