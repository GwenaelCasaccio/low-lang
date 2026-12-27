// A 16-digit float literal that is an exact integer up to 2^53: its 16-digit neighbour gives the
// same f64 (ties to even), yet the text is Python's repr, the f64 being exactly that integer.

fn exact(p: ptr<f64>, x: f64) {
    p[0] = x + 9007199254740992.0
    p[1] = x * 1234567890123456.0
}
