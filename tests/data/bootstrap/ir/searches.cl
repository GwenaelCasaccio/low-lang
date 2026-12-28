// find / any / all over a slice (iterators._search): a search loop, @vectorize when the elements
// compare by vectors; a constant key goes through a variable first; any / all set a bool.

fn first_byte(s: slice<u8>, c: u8) -> u64 {
    var i: u64
    @expect(golden_cove: cycles_per_iter <= 2.0)
    i = find(x in s) x == c
    return i
}

fn first_newline(s: slice<u8>) -> u64 {
    var at: u64 = 0
    at = find(x in s) '\n' == x
    return at
}

fn first_big(s: slice<i64>, lim: i64) -> u64 {
    var i: u64 = 0
    i = find(x in s) x > lim
    return i
}

fn any_negative(s: slice<f64>) -> u64 {
    var r: bool = 0
    r = any(x in s) x < 0.0
    if (r) {
        return 1
    }
    return 0
}

fn all_equal(s: slice<i32>, v: i32) -> u64 {
    var r: bool = 0
    r = all(x in s) x == v
    if (r) {
        return 1
    }
    return 0
}
