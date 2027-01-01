// overflow(check) (#905): the JIT refuses these functions, the interpreter checks + - * exactly.
@comptime
fn wraps(a: u64) -> u64 {
    return a * 0x8000000000000000
}
@comptime
fn f(a: u64) -> u64 {
    var x: u64 = 0
    overflow(check) {
        x = a * 3 + wraps(a) / 2
        overflow(wrap) {
            x = x - 0xFFFFFFFFFFFFFFFF
        }
        x += 1
    }
    x = x * 0x8000000000000000
    return x
}
@comptime
fn s(a: u64) -> i32 {
    var x: u64 = 0
    overflow(check) {
        x = u64(i32(a) - i32(5))
    }
    return i32(x) * 2
}
@overflow(check)
@comptime
fn h(a: u64) -> u64 {
    var x: u64 = 0xFFFFFFFFFFFFFFF0
    var k: u64 = 0
    while (k < 4) {
        k += 1
        overflow(wrap) {
            if (k == 2) {
                continue
            }
        }
        x = x + a
    }
    return x
}
const T: [u64; 4] = |i| f(i)
const S: [i32; 8] = |i| s(i)
const H: [u64; 4] = |i| h(i)
