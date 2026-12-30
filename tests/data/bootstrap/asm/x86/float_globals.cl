// integers in float globals: written as repr(float(v)), rounded to the nearest f64 past 2^53
// (9007199254740993 -> 9007199254740992.0) and in e notation from 1e16 on (1.2345678901234568e+16)
global WIDE: [f64; 6] = [9007199254740993, 9007199254740995, 12345678901234567, -100000000000000000, 3, -9007199254740993]
global TOP: f32 = 18446744073709551615
global EDGE: f64 = 9999999999999999
// floats in integer globals: str(int(v)), truncated toward zero
global CUT: [i64; 6] = [1.5, -2.75, 0.5, -0.25, 1e18, -9.2e18]
global SMALL: [u8; 2] = [7.9, 255.0]

fn read(k: u64) -> f64 {
    return WIDE[k & 3] + EDGE
}

fn cut(k: u64) -> i64 {
    return CUT[k % 6] + i64(SMALL[k & 1])
}

fn top() -> f32 {
    return TOP
}
