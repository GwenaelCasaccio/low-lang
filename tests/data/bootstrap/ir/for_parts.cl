// for (; c; pas), for (init; c; ), for (; c; ) (#722) : if (c) { do ... } avec le pas au latch ;
// sans pas, la variable de l'init est déclarée dans le bloc qui entoure la boucle
fn count(n: u64, a: ptr<u64>) -> u64 {
    var k: u64 = 0
    var t: u64 = 0
    for (; k < n; k += 1) {
        if (k == 2) {
            continue
        }
        t += k
    }
    for (var j: u64 = 0; j < 3; ) {
        t += 100
        j += 1
    }
    t += j
    for (; t > 1000; ) {
        t -= 1000
    }
    @expect(cycles_per_iter <= 900)
    for (k = 0; k < n && t < 5; ) {
        @branch(taken = 0.5)
        if (a[k] > 3) {
            t += 1
        }
        k += 1
    }
    for (k = 0; k < n; k += 1) {
        for (; t > 3; t -= 1) {
            a[k] += 1
        }
    }
    return t
}
