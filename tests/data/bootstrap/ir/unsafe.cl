// unsafe { }, @unsafe, @trusted, @safety(ptr) sans opération brute dehors : rien dans l'IR (unsafes.py)

@safety(ptr)

@trusted("le bloc a 2 cases")
fn g1(p: ptr<u64>) -> u64 {
    return p[1]
}

fn f1(p: ptr<u64>) -> u64 {
    unsafe { var t: u64 = g1(p) + p[1] }
    return t
}

fn f2(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    unsafe {
        for (var i: u64 = 0; i < n; i += 1) {
            s += p[i]
        }
    }
    if (unsafe { p[0] } != 0) {
        s += 1
    }
    return s
}

@unsafe
fn f3(p: ptr<u64>) -> u64 {
    return p[2]
}
