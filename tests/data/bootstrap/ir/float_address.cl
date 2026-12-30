// &x of a float local: it lives in memory, each read a load.
fn bits32(x: f32) -> u64 {
    var held: f32 = x
    var b: ptr<u32> = ptr<u32>(&held)
    return u64(b[0])
}

fn bits64(x: f64, y: f64) -> u64 {
    var held: f64 = x + y
    var b: ptr<u64> = ptr<u64>(&held)
    held = held * 2.0
    return b[0] + u64(held)
}

fn caller(x: f32) -> u64 {
    var held: f32 = x
    var b: ptr<u32> = ptr<u32>(&held)
    var k: u64 = bits32(held)
    return k + u64(b[0])
}
