// #971 : des formes que Python lit ; parse.cl les écrit pareil, ir.cl les refuse (pas encore abaissées)
type Meters = distinct f32
type Seconds = distinct f64

@expect(padding == 0)
@expect(size <= 16)
struct Item {
    a: u64
    b: u64
}

struct Big {
    a: u64
    b: u64
    c: u64
    d: u64
}

enum Op {
    A
    B
}

fn first(a: ptr<f32> align 32, n: u64) -> f32 {
    return a[0]
}

fn pinned(n: i64 in rsi, d: ptr<u64> align 64 noalias) -> i64 {
    var q: u64 in rdx = 0
    var s: f32x8 in ymm3
    var t: u64 in rcx
    t = q
    return n
}

fn grow(v: Big copy, w: Big copy) -> u64 {
    v.a = v.a + 1
    w.b = w.b + v.a
    return v.a + w.b
}

fn pick(op: Op, x: Meters) -> u64 {
    match assume (op) {
        Op.A => {
            return 1
        }
        Op.B => {
            return 2
        }
    }
    match (op) {
        Op.A => {
            return 3
        }
        else => {
            return 4
        }
    }
    return 0
}
