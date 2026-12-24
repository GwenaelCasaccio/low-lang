import deep.count

global LAST: i64 = -1

fn from_right(x: u64, p: ptr<u32>) -> u64 {
    var never_called: u64 = x + 1           // une variable du nom d'une fonction : elle la cache
    LAST = i64(p[never_called])
    return hit(never_called)
}
