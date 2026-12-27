// A float comparison kept in a bool (exprs.Lowerer.float_setcc): on x86-64 vucomisd then seta /
// setae (x < y read as y > x: false when unordered), == and != through the low bit of a vcmpss mask;
// on aarch64 fcmp then cset, or the flags reused by the if that reads the bool. A side in memory
// is refused on x86-64 (Python falls back to an integer cmp there).

fn less(x: f64, y: f64) -> bool {
    var b: bool = x < y
    return b
}

fn ops(x: f32, y: f32, p: ptr<f32>) -> u64 {
    var a: bool = x == y
    var b: bool = x != y
    var c: bool = x >= p[0]
    var e: bool = p[1] > y
    var n: u64 = 0
    if (a) {
        n += 1
    }
    if (b) {
        n += 2
    }
    if (c) {
        n += 4
    }
    if (a && b) {
        n += 8
    }
    if (e) {
        n += 16
    }
    return n
}
