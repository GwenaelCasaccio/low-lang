// A raw read [base + i*8 + disp] in a typed function, from an untyped ptr: the registers of
// its variables (sema.resolve_mem), the text as written.

fn find(data: ptr, n: u64, limit: u64) -> u64 {
    var i: u64 = 0
    var x: u64
    while (i < n) {
        x = [data + i*8]
        if (x > limit) { break }
        i += 1
    }
    return i
}

fn around(data: ptr, i: u64) -> u64 {
    var a: u64 = [data + 16]
    var b: u64 = [data + i*8 - 8]
    return a + b + [data + i]
}
