// onze tableaux locaux dans une fonction (la table en tient 32)
fn many(n: u64) -> u64 {
    var a0: [u64; 2]
    var a1: [u64; 3]
    var a2: [u64; 4]
    var a3: [u64; 5]
    var a4: [u64; 6]
    var a5: [u64; 7]
    var a6: [u64; 8]
    var a7: [u64; 9]
    var a8: [u64; 10]
    var a9: [u64; 11]
    var a10: [u64; 12]
    a0[0] = n + 0
    a1[1] = n + 1
    a2[0] = n + 2
    a3[1] = n + 3
    a4[0] = n + 4
    a5[1] = n + 5
    a6[0] = n + 6
    a7[1] = n + 7
    a8[0] = n + 8
    a9[1] = n + 9
    a10[0] = n + 10
    var s: u64 = 0
    s += a0[0]
    s += a1[1]
    s += a2[0]
    s += a3[1]
    s += a4[0]
    s += a5[1]
    s += a6[0]
    s += a7[1]
    s += a8[0]
    s += a9[1]
    s += a10[0]
    return s
}
