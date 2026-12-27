// aarch64 : vecteurs entiers lus et écrits (ldr q / str q), grande frame, &s[i] gardée comme valeur
fn copy32(d: ptr<u8>, s: ptr<u8>, n: u64) {
    var i: u64 = 0
    while (i + 32 <= n) {
        var a: u8x16 = s[i]
        var b: u8x16 = s[i + 16]
        d[i] = a
        d[i + 16] = b
        i += 32
    }
}

fn copy_words(d: ptr<i32>, s: ptr<i32>) {
    var x: i32x4 = s[0]
    var y: i32x4 = s[4]
    d[4] = x
    d[0] = y
}

extern fn write(fd: i32, p: ptr<u8>, n: u64) -> i64

fn show(s: ptr<u8>, at: ptr<u64>, k: u64) {
    var from: u64 = at[k]
    var text: ptr<u8> = &s[from]
    write(1, text, at[k + 1] - from)
}

fn big() -> u64 {
    var buf: [u8; 70000]
    buf[0] = 1
    buf[69999] = 2
    var tail: [u8; 64]
    tail[0] = 3
    write(1, &buf[0], 70000)
    write(1, &tail[0], 64)
    return 0
}
