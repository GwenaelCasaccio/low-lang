// bool : 0 ou 1 sur un octet, comme un u8 (aarch64 : jamais étendu, normalize) ; écrit de 0, 1, d'un bool
// ou d'un appel, lu par if (b), b == 1, b != 0, passé à un paramètre bool, rendu

fn g(n: u64) -> bool {
    if (n > 3) {
        return 1
    }
    var found: bool = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (i == 2) {
            found = 1
        }
    }
    return found
}

fn f3(n: u64) -> u64 {
    var any: bool = g(n)
    var t: u64 = n
    if (!any) {
        t += 5
    }
    var other: bool = any
    if (other) {
        t ^= 1
    }
    return t
}

fn pick(on: bool, a: u64, b: u64) -> u64 {
    if (on == 1) {
        return a
    }
    if (on != 0 && a > b) {
        return b
    }
    return a ^ b
}

fn flip(on: bool) -> bool {
    if (on) {
        return 0
    }
    return 1
}

fn f4(n: u64) -> u64 {
    var on: bool = 1
    var t: u64 = 0
    while (n > 0) {
        t += pick(on, n, t)
        on = flip(on)
        n -= 1
    }
    var last: bool = flip(flip(on))
    if (!last || n == 3) {
        t += 1
    }
    return t
}


fn pin_mask(pin: u64, mask: ptr<u64>, cpus: ptr<u64>) -> bool {
    var from: u64 = 1
    if ((pin & 255) == 2) {
        from = 5
    }
    var rank: u64 = pin >> 8
    var seen: u64 = 0
    var found: bool = 0
    for (var w: u64 = 0; w < 2; w += 1) {
        var bits: u64 = cpus[from + w]
        mask[w] = 0
        if (rank == 0) {
            mask[w] = bits
            if (bits != 0) {
                found = 1
            }
        } else {
            while (bits != 0) {
                var low: u64 = bits & (0 - bits)
                seen += 1
                if (seen == rank) {
                    mask[w] = low
                    found = 1
                }
                bits = bits ^ low
            }
        }
    }
    return found
}
