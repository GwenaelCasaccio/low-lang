// barrier(b[i], n): the arrival's atomic_add marked section="barrier" (parser), in a for loop
// and in a do-while, the count a variable or a constant.

fn rounds(b: ptr<u64>, n: u64, r: u64) {
    for (var i: u64 = 0; i < r; i += 1) {
        barrier(b[0], n)
    }
}

fn pass_4(b: ptr<u64>, n: u64) {
    var r: u64 = 0
    do {
        barrier(b[8], 4)
        r += 1
    } while (r < n)
}
