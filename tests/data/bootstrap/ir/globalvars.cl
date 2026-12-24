// globales u64 / i64 modifiables : lues et écrites en place, [rip + nom]
global COUNT: u64 = 0
global TOTAL: i64 = -1
global LIMIT: u64 = 100
const STEP = 3

fn bump(n: u64) -> u64 {
    COUNT += n
    TOTAL = TOTAL - i64(n)
    if (COUNT > LIMIT) {
        COUNT = 0
    }
    return COUNT + u64(TOTAL)
}

fn walk(a: ptr<u32>, n: u64) -> u64 {
    var s: u64 = 0
    for (COUNT = 0; COUNT < n; COUNT += STEP) {
        s += a[COUNT]
        if (a[COUNT + 1] == LIMIT) {
            break
        }
    }
    while (s < LIMIT) {
        s = s * 2 + COUNT
    }
    return s
}

fn divided(a: ptr<i64>, k: u64) -> i64 {
    TOTAL = TOTAL / -8
    a[k] = TOTAL % 5
    var lim: i64 = i64(LIMIT)
    a[COUNT] = lim / 3
    if (u8(TOTAL) != u8(a[COUNT + 2])) {
        return a[k] + TOTAL
    }
    return TOTAL
}

fn calls(a: ptr<u16>, n: u64) -> u64 {
    var x: u64 = bump(a[COUNT] + n)
    var y: i64 = divided(ptr<i64>(a), a[COUNT + 4] ^ LIMIT)
    LIMIT = walk(ptr<u32>(a), x + COUNT)
    return x + u64(y) + LIMIT
}
