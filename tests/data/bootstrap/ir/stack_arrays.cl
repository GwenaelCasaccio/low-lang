// `var buf: [T; n] on stack @max(N)` (#373): n > N jumps to the trap, sub rsp / sub sp by n *
// size_of(T), the start aligned on 64 bytes. The function keeps a frame pointer (rbp saved and
// taken, its frame addressed from rbp; x29 on aarch64, mov sp, x29 before the epilogue), and the
// IR carries the bytes at most (Frame dynamic, stack_arrays=). stack { } (#374): one mov at the
// entry, one at each exit. Here: by a parameter and by a constant, values spilled across calls,
// arguments passed on the stack, a stack { } block in a loop.

fn sum(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

fn eight(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    return a + b + c + d + e + f + g + h
}

fn bytes(n: u64) -> u64 {
    var d: [u8; n] on stack @max(64)
    for (var i: u64 = 0; i < n; i += 1) {
        d[i] = u8(i)
    }
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += u64(d[i])
    }
    return s
}

fn fixed(x: u64) -> u64 {
    var w: [u32; 10] on stack @max(16)
    for (var i: u64 = 0; i < 10; i += 1) {
        w[i] = u32(x + i)
    }
    return u64(w[3])
}

fn spilled(n: u64, k: u64) -> u64 {
    var a: u64 = n * 3
    var b: u64 = k * 5
    var c: u64 = n + k
    var buf: [u64; n] on stack @max(200)
    for (var i: u64 = 0; i < n; i += 1) {
        buf[i] = i + a
    }
    var s: u64 = sum(buf, n)
    s += sum(buf, n)
    return s + a + b + c + eight(a, b, c, n, k, s, 1, 2)
}

fn crowded(n: u64, k: u64) -> u64 {
    var buf: [u64; n] on stack @max(100)
    var a: u64 = 1
    var b: u64 = 2
    var c: u64 = 3
    var d: u64 = 4
    var e: u64 = 5
    var f: u64 = 6
    var g: u64 = 7
    for (var i: u64 = 0; i < n; i += 1) {
        buf[i] = sum(buf, i & 1)
        a += i
        b += a
        c += b
        d += c
        e += d
        f += e
        g += f
    }
    return a + b + c + d + e + f + g + buf[0] + k
}

fn rounds(r: u64) -> u64 {
    var acc: u64 = 0
    for (var j: u64 = 0; j < r; j += 1) {
        stack {
            var n: u64 = (j & 31) + 1
            var buf: [u64; n] on stack @max(32)
            for (var i: u64 = 0; i < n; i += 1) {
                buf[i] = i
            }
            acc += sum(buf, n)
        }
    }
    return acc
}

fn two(n: u64, m: u64) -> u64 {
    var x: [i32; n] on stack @max(100)
    var y: [f64; m] on stack @max(50)
    for (var i: u64 = 0; i < n; i += 1) {
        x[i] = i32(i)
    }
    for (var i: u64 = 0; i < m; i += 1) {
        y[i] = 2.5
    }
    var s: u64 = u64(x[0])
    if (y[0] > 1.0) {
        s += 1
    }
    return s
}

test "stack arrays" {
    assert(bytes(10) == 45)
    assert(fixed(4) == 7)
    assert(spilled(4, 2) > 0)
    assert(rounds(40) > 0)
    assert(crowded(5, 3) > 0)
    assert(two(5, 3) == 1)
}
