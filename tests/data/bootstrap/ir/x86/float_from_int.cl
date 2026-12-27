// Integer -> float conversions of something other than a name (x86-64, exprs.convert_float):
// the integer is computed in a temporary general register under its own type (gen_typed), then
// vxorps and vcvtsi2sd / vcvtsi2ss. A p[i] element, a struct field, a sum, a narrowed value.

struct Item { id: u32, weight: u8, price: f64 }

fn weighted(items: ptr<Item>, n: u64) -> f64 {
    var s: f64 = 0.0
    for (var i: u64 = 0; i < n; i += 1) {
        s += items[i].price * f64(items[i].weight)
    }
    return s
}

fn bytes(p: ptr<u8>, n: u64) -> f32 {
    var s: f32 = 0.0
    for (var i: u64 = 0; i < n; i += 1) {
        s += f32(p[i])
    }
    return s
}

fn sums(a: u64, b: u64, x: f64) -> f64 {
    var y: f64 = x * f64(a + b) + f64(a * 3) - f64(u32(b))
    return y
}

fn signed(q: ptr<i32>, k: u64) -> f64 {
    return f64(q[k]) + f64(i32(q[k + 1] - 2))
}
