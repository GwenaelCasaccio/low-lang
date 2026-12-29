// An @inline function calling through a fn(...) variable: the renamed call stays indirect.
@inline
fn run(g: fn(u64) -> bool, c: u64, n: u64) -> u64 {
    var polls: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var f: fn(u64) -> bool = g
        var done: bool = f(c)
        if (done) {
            polls += 1
        }
    }
    return polls
}

fn step(frame: u64) -> bool {
    return frame > 10
}

fn top(c: u64) -> u64 {
    return run(&step, c, 4)
}
