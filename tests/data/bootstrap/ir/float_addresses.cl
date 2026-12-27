// The address of a float element in integer code: &p[i] of a ptr<f64> or of a global [f32; n]
// array, its bits written through a ptr<u64> / ptr<u32> (bench/float.cl prepares its values so).

global VALUES: [f64; 64]
global SINGLES: [f32; 64]

fn bits(n: u64, x: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        var b: ptr<u64> = ptr<u64>(&VALUES[i + 8])
        b[0] = (x & 9227875636482146303) | ((1 + i % 2046) << 52)
        var s: ptr<u32> = ptr<u32>(&SINGLES[i])
        s[0] = u32(x & 2155872255)
    }
}

fn copy(p: ptr<f64>, q: ptr<u64>, k: u64) {
    var at: ptr<u64> = ptr<u64>(&p[k])
    q[0] = at[0]
}
