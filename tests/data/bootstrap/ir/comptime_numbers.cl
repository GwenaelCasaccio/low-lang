// A generic's comptime number parameter (comptime k: u64): the instance f__8, k a constant in
// its body (comptime k = 8 first, folded where two numbers meet), its comptime if decided; a
// global array's pointer declared at the first statement after the comptime locals.

const WIDTH = 4

global table: [u64; 8]

fn scaled(x: u64, comptime k: u64) -> u64 {
    comptime if (k > 4) {
        return x * k + table[2]
    }
    return (x << (k - 1)) + (1 + 2)
}

fn sized(comptime T: type, x: u64) -> u64 {
    return scaled(x, size_of(T))
}

fn local(n: u64) -> u64 {
    comptime K = 3
    return table[K] + n
}

fn use(n: u64) -> u64 {
    return scaled(n, 8) + scaled(n, WIDTH) + sized(u16, n) + local(n)
}
