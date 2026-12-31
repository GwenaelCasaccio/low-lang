global SEEN: u64 = 0

fn bump(x: u64) -> u64 {
    SEEN += 1
    return x + 7
}
