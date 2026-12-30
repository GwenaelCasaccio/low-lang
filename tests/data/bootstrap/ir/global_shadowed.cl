// A local variable or a parameter with the name of a global array hides it: assigning it is
// allowed (#850), in a nested block too.
global seen: [u64; 6]

fn local(n: u64) -> u64 {
    var seen: u64 = 0
    seen += n
    seen = seen * 3
    return seen
}

fn param(seen: u64) -> u64 {
    seen += 2
    return seen
}

fn nested(n: u64) -> u64 {
    if (n > 2) {
        var seen: u64 = 1
        seen = seen + n
        return seen
    }
    return 0
}
