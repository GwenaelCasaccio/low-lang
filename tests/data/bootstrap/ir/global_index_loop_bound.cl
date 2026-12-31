// A loop bound that indexes a global array by another (A[B[1]]): the condition recomputed at the
// end of each turn is rewritten too, B[1] read at [B + 8] there as well (#881).
global A: [u64; 4]
global B: [u64; 4]

fn f() -> u64 {
    var s: u64 = 0
    for (var k: u64 = 0; k < A[B[1]]; k += 1) {
        s += 1
    }
    return s
}

fn g(k: u64) -> u64 {
    var s: u64 = 0
    while (k < A[B[2]]) {
        s += 1
        k += 1
    }
    return s
}

fn main() -> i32 {
    B[1] = 2
    A[2] = 3
    return i32(f() + g(1))
}
