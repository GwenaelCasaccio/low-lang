// comptime N = v dans une fonction : un nombre, visible jusqu'à la fin de son bloc, replié comme une
// const (parser.settle) ; l'instruction s'en va (les positions ne la comptent pas)

const BASE = 10

fn f(x: u64) -> u64 {
    comptime N = 4
    comptime M: u32 = N * BASE + 1
    var a: u64 = x * N
    if (a > M) {
        comptime K = M - 1
        return a + K
    }
    return a + size_of(u32) * N
}

fn g(x: u64) -> u64 {
    comptime N = 4
    var a: u64 = x + (size_of(u32) ^ N)
    var b: u64 = x + (size_of(u32) ^ BASE)
    var c: u64 = x + (N ^ 1) + (BASE ^ 3)
    return a + b + c
}
