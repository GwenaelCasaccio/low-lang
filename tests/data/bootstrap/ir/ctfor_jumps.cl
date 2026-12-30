// break and continue in the body of a comptime for: comptime keeps the same statement in every
// copy, so its position (pos=) is the one of the last copy numbered, in all of them.
fn walk(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    comptime for k in 0..3 {
        for (var i#k: u64 = 0; i#k < n; i#k += 1) {
            if (p[i#k] == k) {
                s += 7
                continue
            }
            if (p[i#k] > 100) {
                s += 9
                break
            }
            s += p[i#k] * (k + 1)
        }
    }
    return s
}
