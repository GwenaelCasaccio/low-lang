enum Op: u8 { A, B, C }
const T: [u8; 3] = [Op.A, Op.C,
    Op.B,
]
const S = "ab\n"
const Q: [u8; 4] = "abc"
const W: [i32; 2] = [-1, 0x10]

const FA = 0 - 1
const FB = 1 << 63
const FC = FB * 2
const FD = (FA + 2) / 1 % 7
const FE = FZ + 1
const FZ = 4
const FF = 7 / 2

const KK: [u64; 3] = [
    0x40, 3, 7
]
const FG: [u32; 2] = [0, 4]
const N = 8
const M = 16

interface Hash {
    fn hash(k: Self) -> u64
    fn eq(a: Self, b: Self) -> bool
}

fn twice(x: u64) -> u64 {
    return x * 2
}

fn g(comptime T: type, d: ptr<T>, x: f32) -> f32 {
    comptime MR = 6
    comptime if (N == 8) {
        T.drop(own(d[0]), 1)
    } else {
        d[0] = 1
    }
    var h: fn(u64) -> u64 = &twice
    var s: f32 = 0.0
    var y: f64 = 1.5e3
    s = s + x * 2.5
    return s
}

interface It(comptime T: type) {
    fn next(it: mut ptr<Self>) -> u64
    fn reset(it: ptr<Self>)
}

interface Hash2 {
    fn hash(k: Self) -> u64
}

struct M { a: u64 }

impl It<u64> for M {
    fn next(it: mut ptr<M>) -> u64 {
        return it[0].a
    }
    fn reset(it: ptr<M>) {
        it[0].a = 0
    }
}

impl Hash2 for u64 {
    @inline
    fn hash(k: u64) -> u64 {
        return k
    }
}

fn s(comptime T: Hash2, comptime f: fn(T) -> T, x: T) -> T {
    return f(x)
}
