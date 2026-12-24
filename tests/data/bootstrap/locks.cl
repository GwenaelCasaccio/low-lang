fn f(m: ptr<u64>, c: ptr<u64>, node: ptr<u64>, i: u64) {
    lock(m[0]) {
        c[0] += 1
    }
    lock(m[i + 2]) @ticket {
        c[1] += 1
    }
    lock(m[4]) @mcs(node) {
        c[2] += 1
    }
    lock(m[6]) @spin(100) {
        c[3] += 1
    }
    lock(m[7]) @seq(write) {
        c[4] = 1
    }
    var x: u64 = 0
    lock(m[7]) @seq(read) {
        x = c[4]
    }
    lock(m[8]) @read {
        x = c[5]
    }
    lock(m[8]) @write {
        c[5] = x
    }
}
