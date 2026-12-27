// @branch(check) : BranchProfile(0.0, bounds=True) ; ud2 dans un bloc @cold n'est pas un appel ; aarch64 : brk #1
fn reg(e: ptr<u64>, lim: u64) -> u64 {
    var me: u64 = atomic_add(e[0], 1)
    @branch(check)
    @cold
    if (me >= lim) {
        ud2
    }
    return me
}

fn reg2(e: ptr<u64>, lim: u64) -> u64 {
    var me: u64 = e[1]
    @cold
    if (me >= lim) {
        ud2
    }
    return me + 1
}

fn sum(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = a[i]
        @branch(check)
        if (x >= lim) {
            ud2
        }
        s += x
    }
    return s
}
