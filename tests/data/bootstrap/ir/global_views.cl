// views.globals_at (x86) : T[k] devient u64@&T[8k], lu et écrit à [rip + T + 8k], son adresse
// &T[k] un lea [rip + T + 8k] ; tailles 8, 16, 32, 64 bits ; aarch64 garde le pointeur
global T: [u64; 8]
global B: [u8; 16]
global H: [u32; 8]

fn put(p: ptr<u64>, v: u64) {
    p[0] = v
}

fn reads(x: u64) -> u64 {
    if (T[0] != 0) {
        return 1
    }
    T[0] = 1
    T[3] = x
    B[5] = 7
    var a: u64 = T[2] + x
    var b: u32 = H[1]
    H[2] += b
    return a + u64(B[5])
}

fn addrs(x: u64) -> u64 {
    put(&T[1], x)
    put(&T[0], 2)
    T[0] = 1
    return T[1] * x
}
