fn h(a: u64, b: u64, c: u64) -> u64 {
    var x: u64 = a * b + c
    var y: u64 = (a - c) & 255
    if (x < y) {
        x = y << 2
    } else {
        y = x >> 1
    }
    if (a == 0 && b != 3) {
        return 7
    }
    return x ^ y
}
