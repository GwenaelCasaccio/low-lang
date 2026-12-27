// &buf[K], K une const : l'indice plié sous le &
const K = 16

fn fill(q: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        q[i] = i
    }
}

fn halves() -> u64 {
    var buf: [u64; 48]
    var a: ptr<u64> = &buf[K]
    var b: ptr<u64> = &buf[2 * K]
    fill(&buf[0], K)
    fill(a, K)
    fill(b, K)
    return buf[K + 1] + a[2] + b[3]
}
