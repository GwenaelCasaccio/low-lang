// for, while (1), @expect et @data

@data(n = 4096, a = uniform(0, 255))
fn expects(a: ptr<u8>, n: u64) -> u64 {
    var s: u64 = 0
    @expect(cycles_per_iter <= 1.5)
    @expect(bottleneck == ports)
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i]
    }
    var j: u64 = 0
    @expect(gracemont: cycles_per_iter <= 2)
    while (j < n) {
        j += 1
    }
    @expect(carried(s) <= 1)
    while (1 == 1) {
        s += 1
        if (s > n) {
            break
        }
    }
    return s + j
}

fn walk(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i] == 7) {
            continue
        }
        for (var j: u64 = i; j < n && s < 1000; j += 2) {
            s += p[j]
            if (s > 500) {
                break
            }
        }
    }
    var k: u64 = 0
    for (k = 3; k < n; k = k * 2) {
        s ^= k
    }
    return s
}

fn forever(n: u64) -> u64 {
    var s: u64 = 0
    while (1 == 1) {
        s += 3
        if (s > n) {
            break
        }
    }
    while (1) {
        s += 1
        if (s > 2 * n) {
            return s
        }
        if (s == 5) {
            continue
        }
    }
    return s
}
