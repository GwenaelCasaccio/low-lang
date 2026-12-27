// Float struct fields (x86-64): p[i].x of a ptr<S> read and written by float instructions
// (vmovss / vmovsd at the field offset), a struct passed by value (structcalls), a struct copy
// (@copy) and an integer field read next to float fields, and a conversion of literals only.

struct Particle { x: f32, y: f32, vx: f32, vy: f32 }

struct Item { id: u32, weight: u8, price: f64 }

struct V { x: f32, y: f32 }

fn step(p: ptr<Particle>, n: u64, dt: f32) {
    for (var i: u64 = 0; i < n; i += 1) {
        p[i].x = p[i].x + p[i].vx * dt
        p[i].y = p[i].y + p[i].vy * dt
    }
}

fn total(items: ptr<Item>, n: u64) -> f64 {
    var s: f64 = 0.0
    for (var i: u64 = 0; i < n; i += 1) {
        s += items[i].price * items[i].price
    }
    return s
}

fn len2(v: V) -> f32 {
    return v.x * v.x + v.y * v.y
}

fn first(p: ptr<V>) -> f32 {
    return len2(p[0])
}

fn copy(p: ptr<Item>, q: ptr<Item>, n: u64) -> u64 {
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        @copy
        p[i] = q[i]
        c += u64(p[i].id)
    }
    return c
}

fn folded(p: ptr<f32>, x: f32) -> f32 {
    var k: i64 = i64(1.5 * 3.25 * 3.25)
    p[k] = x
    return x
}
