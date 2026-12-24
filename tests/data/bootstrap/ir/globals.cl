// const remplacées par leur nombre, globales écrites après les fonctions
const N = 4
const K: u64 = 7
const NEG: i32 = -3
const BYTE: u8 = 200
const BIG = 1 << 40
const D = K * 3 + 1
const MIN: i8 = -128
const ALL = 18446744073709551615
const PI: f64 = 3.25
const HELLO = "bonjour \"cpu\"\n"
const PRIMES: [u32; 4] = [2, 3, 5, 7]
global TABLE: [u64; N]
global BYTES: [u8; 3] = [1, 2, 3]
global COUNTER: u64 = 0
global DELTA: i64 = -1
global SPARE: i64

fn scaled(n: u64) -> u64 {
    var x: u64 = n * K + D
    var b: u8 = BYTE
    if (n > BIG) {
        x ^= ALL
    }
    return x + u64(NEG) + u64(b) + K * 2
}

fn bounded(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < N; i += 1) {
        s += i * n
    }
    while (s < D) {
        s = s * 2 + 1
    }
    var m: i64 = MIN
    return s + u64(m)
}
