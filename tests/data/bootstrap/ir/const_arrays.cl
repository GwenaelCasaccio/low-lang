// var h: [u64; N] (N une const) : le type écrit avec le nombre ; dans la zone rouge, le texte
// d'une comparaison sur h[i] est [rsp - 128 + i*8] (s.Mem.__str__)
const N = 16

fn histogram_max(a: ptr<u8>, n: u64) -> u64 {
    var h: [u64; N]
    var i: u64 = 0
    do {
        h[i] = 0
        i += 1
    } while (i < N)
    i = 0
    do {
        var x: u64 = a[i] & 15
        h[x] += 1
        i += 1
    } while (i < n)
    var best: u64 = 0
    i = 0
    do {
        if (h[i] > best) {
            best = h[i]
        }
        i += 1
    } while (i < N)
    return best
}
