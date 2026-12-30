// f64 fields of a struct: written through a pointer in a function with no float variable (it
// still goes through xmm on x86), and read from a local struct (a one-element array) inside an
// integer computation, u64(t.score * 4.0).
struct Tweet {
    id: u64
    score: f64
    ok: bool
}

fn fill(t: ptr<Tweet>) {
    t[0].id = 3
    t[0].score = 2.5
    t[0].ok = 1
}

fn total() -> u64 {
    var t: Tweet
    fill(&t)
    return t.id + u64(t.score * 4.0) + u64(t.ok)
}
