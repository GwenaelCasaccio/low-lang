// Vectors in a function written by hand: x = [a + i*4] loads a written address, which also folds
// into an FMA (vfmadd231ps acc, x, [b + i*4]); in a comptime for, k*32 in an address becomes a
// displacement (+ 0 dropped). @same_as(ref) against a function written in registers: each typed
// parameter arrives where the other names it (exprs.arg_locations).

fn dot_ref(a: rdi, b: rsi, n: rdx) {
    vzeroupper
    ret
}

@same_as(dot_ref)
fn dot(a: ptr, b: ptr<f32>, n: u64) {
    comptime U = 3
    var i: u64 = 0
    var x: f32x8
    comptime for k in 0..U {
        var acc#k: f32x8 = 0
    }
    do {
        comptime for k in 0..U {
            x = [a + i*4 + k*32]
            acc#k += x * [b + i*4 + k*32]
        }
        i += 8 * U
    } while (i < n)
    comptime for k in 1..U {
        acc0 += acc#k
    }
    vzeroupper
    ret
}

fn peaks(a: ptr, n: u64) {
    var i: u64 = 0
    var x: f64x4
    var top: f64x4 = 0
    do {
        x = [a + 32 + i*8]
        top = max(top, x)
        top += [a + i*8]
        i += 4
    } while (i < n)
    vzeroupper
    ret
}
