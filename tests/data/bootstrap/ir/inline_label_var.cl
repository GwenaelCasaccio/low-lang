// An @inline function whose variable has the name of its end label once renamed (key_is.1.end):
// the jmp to the label is not a read of the variable, which stays out of the callee-saved registers.
@inline
fn key_is(q: ptr<u8>, n: u64) -> bool {
    var i: u64 = 0
    while (i < n) {
        if (q[i] != 65) {
            return 0
        }
        i += 1
    }
    var end: bool = q[i] == 34
    return end
}

fn other(x: u64) -> u64 {
    return x + 1
}

fn find(q: ptr<u8>, n: u64, m: u64) -> u64 {
    var k: u64 = 0
    var t: u64 = 0
    while (k < m) {
        var same: bool = key_is(&q[k], n)
        if (same) {
            return k
        }
        t = other(t)
        k += 1
    }
    return t
}
