// An interface and its impls written in the file itself (generics._impls): Type__f methods, a
// bounded generic total(u64, ...) calling T.score, and u64.score(a) written directly.

interface Score {
    fn score(x: Self) -> u64
    fn bonus(x: Self, k: u64) -> u64
}

impl Score for u64 {
    fn score(x: u64) -> u64 {
        return x * 3
    }

    fn bonus(x: u64, k: u64) -> u64 {
        return x + k
    }
}

impl Score for u32 {
    fn score(x: u32) -> u64 {
        return u64(x) + 7
    }

    fn bonus(x: u32, k: u64) -> u64 {
        return u64(x) ^ k
    }
}

fn total(comptime T: Score, a: T, b: T) -> u64 {
    return T.score(a) + T.bonus(b, 5)
}

fn main(a: u64, b: u32) -> u64 {
    return total(u64, a, a) + total(u32, b, b) + u64.score(a)
}
