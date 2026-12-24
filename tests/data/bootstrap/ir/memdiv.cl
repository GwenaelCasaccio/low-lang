// une division dont un opérande est un p[i] : le dividende chargé dans rax, un diviseur de 64 bits
// lu en place (div qword [p + i*8]), un étroit étendu dans un temporaire ; rax et rdx pris avant
// les adresses, un indice qu'une adresse ne tient pas va ailleurs (#755)
struct T {
    a: u64
    b: u64
    d: u8
}

fn rem(p1: u32, t: ptr<T>, k: u64) -> u32 {
    var r: u32 = p1 % t[k].d
    return r
}

fn more(p: ptr<u64>, q: ptr<i32>, a: u64, i: u64, x: i32) -> u64 {
    var s: u64 = a / p[i]
    s += p[i + 1] % 10
    p[i] = p[2 * i] / a
    var y: i32 = q[i] / x
    var z: i32 = x % q[i + 3]
    q[i] = q[i + 1] / -3
    return s + u64(i64(y) + i64(z)) + p[i] / 8
}
