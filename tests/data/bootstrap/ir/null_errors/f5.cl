fn f(p: ?ptr<u64>, n: u64) -> u64 {
    match (n) {
        0 => {
            return p[0]
        }
        else => {
            return 1
        }
    }
    return 0
}
