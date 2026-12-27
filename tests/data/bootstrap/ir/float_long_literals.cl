// Float literals of 16 or 17 significant digits: kept when the text is Python's repr (no shorter
// text gives back the f64, which lies strictly within half a unit of the last digit, compared
// exactly on big integers); 0.10000000000000001 (repr 0.1) would be refused.

fn thirds(p: ptr<f64>, x: f64) {
    p[0] = x * 0.3333333333333333
    p[1] = x - 2.718281828459045
    p[2] = x / 6.283185307179586
    p[3] = x + 4.440892098500626e-16
    p[4] = x * 9.999999999999999e-05
    p[5] = x + 0.30000000000000004
    p[6] = x * 0.00000000000000011102230246251565
}
